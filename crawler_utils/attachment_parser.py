"""Discover, download and parse public document attachments without executing them."""

from collections import OrderedDict
from dataclasses import dataclass, field
from email.message import Message
from hashlib import sha256
from io import BytesIO
import ipaddress
import json
from pathlib import Path, PurePosixPath
import re
import socket
import struct
import subprocess
import sys
import time
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
import zipfile
import zlib

import urllib3

from . import config
from .date_parser import ScheduleText, extract_schedule_text, html_schedule_text
from .info_extractor import CONTACT_VALUE, business_contacts, html_facts, public_excerpt
from .validator import valid_url


FORMATS = {".pdf": "PDF", ".hwp": "HWP", ".hwpx": "HWPX"}
OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
PARSER_VERSION = 1
MAX_EXPANDED = 32 * 1024 * 1024
MAX_MEMBERS = 500
MAX_RATIO = 150
MEDIA_TYPES = {
    "application/pdf": "PDF", "application/x-hwp": "HWP", "application/haansofthwp": "HWP",
    "application/hwp": "HWP", "application/hwpx": "HWPX", "application/x-hwpx": "HWPX",
}
BOARD_DOWNLOAD_PATH = "/skin/board/Valid.html"
# Public view.js routes its `down` branch here on these two boards.
PUBLIC_BOARDS = {"www.suwon.ac.kr": ("674", "37", "667"), "dsml.suwon.ac.kr": ("413", "28", "852")}
BOARD_DOWNLOAD_HANDLER = re.compile(
    r"""\s*return\s+submitForm\(\s*this\s*,\s*(['"])down\1\s*,"""
    r"""\s*([1-9][0-9]{0,9})\s*,\s*(['"])\3\s*\)\s*;?\s*"""
)
EMPTY_BOARD_FIELDS = ("cates", "key", "keyword", "subname")


@dataclass(frozen=True)
class BoardDownload:
    host: str
    file_id: str
    page_index: str
    ztag: str = field(repr=False)


@dataclass(frozen=True)
class Attachment:
    url: str | None
    filename: str
    reason: str | None = None
    notice_url: str | None = None
    post: BoardDownload | None = field(default=None, repr=False)


class AttachmentError(ValueError):
    """Expected rejection with a public, credential-free reason code."""

    def __init__(self, code, diagnostic=None):
        super().__init__(code)
        self.diagnostic = diagnostic


def safe_filename(raw):
    cleaned = unquote(raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", cleaned).strip(" .")
    if len(cleaned) > 180:
        suffix = PurePosixPath(cleaned).suffix
        cleaned = cleaned[:170] + suffix[:10]
    return cleaned or "attachment"


def filename_format(name):
    return FORMATS.get(PurePosixPath(name).suffix.lower())


def normalize_url(raw, page_url=""):
    if not raw or len(raw) > 4096 or any(ord(char) < 32 or char in "\\\x7f" for char in raw):
        raise AttachmentError("UNSAFE_URL")
    url = urljoin(page_url, quote(raw.strip(), safe="/:?&=#%+@!$'()*[],;-._~"))
    try:
        parts = urlsplit(url)
        if not valid_url(url) or parts.port not in {None, 80 if parts.scheme == "http" else 443}:
            raise ValueError
        if any(re.search(r"token|password|signature|session|credential|authorization|api[_-]?key", key, re.I)
               for key, _ in parse_qsl(parts.query, keep_blank_values=True)):
            raise ValueError
    except ValueError:
        raise AttachmentError("UNSAFE_URL") from None
    if parts.hostname not in config.ATTACHMENT_HOSTS:
        raise AttachmentError("HOST_NOT_ALLOWED")
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, parts.query, ""))


def board_payload(url, request):
    parts = urlsplit(normalize_url(url))
    if (
        not isinstance(request, BoardDownload) or request.host not in PUBLIC_BOARDS
        or parts.netloc != request.host or parts.scheme != "https" or parts.path != BOARD_DOWNLOAD_PATH
        or not re.fullmatch(r"[0-9]{1,3}", parts.query)
    ):
        raise AttachmentError("POST_ENDPOINT_NOT_ALLOWED")
    if (
        not all(isinstance(value, str) for value in (request.file_id, request.page_index, request.ztag))
        or not re.fullmatch(r"[1-9][0-9]{0,9}", request.file_id)
        or not re.fullmatch(r"[1-9][0-9]{0,5}", request.page_index)
        or not re.fullmatch(r"[!-~]{1,2048}", request.ztag)
    ):
        raise AttachmentError("INVALID_POST_FIELDS")
    _, site, board = PUBLIC_BOARDS[request.host]
    return urlencode({
        **dict.fromkeys(EMPTY_BOARD_FIELDS, ""),
        "siteno": site, "boardno": board, "pageIndex": request.page_index,
        "ztag": request.ztag, "act": "down", "fno": request.file_id,
    }).encode("ascii")


def board_attachment(anchor, page_url, filename):
    handler = BOARD_DOWNLOAD_HANDLER.fullmatch(anchor.get("onclick", ""))
    form = anchor.find_parent("form")
    parts = urlsplit(normalize_url(page_url))
    board = PUBLIC_BOARDS.get(parts.netloc)
    if (
        not handler or not form or form.get("id") != "frontBoardVo" or not board
        or anchor.get("href", "").strip() not in {"", "#", "###"}
    ):
        raise AttachmentError("FORM_DOWNLOAD_UNSUPPORTED")
    menu, site, board_id = board
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    query = dict(pairs)
    action = f"https://{parts.netloc}/index.html?menuno={menu}"
    if (
        parts.scheme != "https" or parts.path != "/index.html" or query.get("act") != "view"
        or len(pairs) != 4 or set(query) != {"menuno", "act", "boardno", "bbsno"}
        or query.get("menuno") != menu or query.get("boardno") != board_id
        or not re.fullmatch(r"[1-9][0-9]{0,9}", query.get("bbsno", ""))
        or form.get("method", "").lower() != "post"
        or normalize_url(form.get("action", ""), page_url) != action
    ):
        raise AttachmentError("POST_ENDPOINT_NOT_ALLOWED")
    hidden = form.select("input[type=hidden]")
    values = {node.get("name"): node.get("value", "") for node in hidden}
    # Other controls are never submitted. Reject unexpected hidden fields or routing context.
    if (
        len(hidden) != len(values) or set(values) != {*EMPTY_BOARD_FIELDS, "siteno", "boardno", "pageIndex", "ztag"}
        or any(values[name] for name in EMPTY_BOARD_FIELDS)
        or values["siteno"] != site or values["boardno"] != board_id
    ):
        raise AttachmentError("INVALID_POST_FIELDS")
    request = BoardDownload(parts.netloc, handler[2], values["pageIndex"], values["ztag"])
    url = f"https://{parts.netloc}{BOARD_DOWNLOAD_PATH}?{time.time_ns() // 1_000_000 % 1000}"
    board_payload(url, request)
    return Attachment(url, filename, notice_url=page_url, post=request)


def attachment_key(attachment):
    if attachment.post:
        return ("board_download", attachment.post.host, attachment.post.file_id)
    return attachment.url or (attachment.filename, attachment.reason)


def discover_attachments(soup, page_url):
    found = {}
    for anchor in soup.select("a[href], a[onclick]"):
        href = anchor.get("href", "").strip()
        label = anchor.get_text(" ", strip=True) or anchor.get("title", "")
        endpoint = re.search(r"download|(?:file|attach)[_-]?down|[?&]act=down", href, re.I)
        hints = (label, anchor.get("title", ""))
        if endpoint and re.search(r"다운로드|내려받기|첨부|download", label, re.I):
            neighbor = anchor.previous_sibling
            if isinstance(neighbor, str):
                hints += (neighbor,)
        displayed = next((match for hint in hints if (
            match := re.search(r"[^<>\r\n]*?\.(?:hwpx|hwp|pdf)(?![\w.])", hint, re.I)
        )), None)
        name = next((str(candidate) for candidate in (
            anchor.get("download"), displayed[0] if displayed else "", unquote(href.split("?", 1)[0]).rsplit("/", 1)[-1],
        ) if candidate), "")
        handler = anchor.get("onclick", "")
        if not (filename_format(safe_filename(name)) or endpoint and (
            anchor.has_attr("download") or re.search(r"다운로드|내려받기|첨부|download", label, re.I)
        )):
            continue
        name = safe_filename(name)
        if re.search(r"submitForm\s*\([^,]+,\s*['\"]down['\"]", handler, re.I):
            try:
                attachment = board_attachment(anchor, page_url, name)
            except AttachmentError as error:
                attachment = Attachment(None, name, str(error), page_url)
        elif href.startswith("#") or not href:
            attachment = Attachment(None, name, "NO_PUBLIC_GET_LINK", page_url)
        else:
            try:
                attachment = Attachment(normalize_url(href, page_url), name)
            except AttachmentError as error:
                attachment = Attachment(None, name, str(error), page_url)
        found.setdefault(attachment_key(attachment), attachment)
    return list(found.values())


def public_address(host, port):
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except socket.gaierror as error:
        raise AttachmentError("DNS_LOOKUP_FAILED", {"resolver_error": error.errno}) from error
    if not addresses:
        raise AttachmentError("NO_PUBLIC_ADDRESS")
    for address in sorted(addresses):
        ip = ipaddress.ip_address(address)
        rejected_by = [name for name, rejected in (
            ("not_global", not ip.is_global), ("multicast", ip.is_multicast),
            ("reserved", ip.is_reserved), ("loopback", ip.is_loopback),
            ("ipv4_mapped", getattr(ip, "ipv4_mapped", None) is not None),
        ) if rejected]
        if rejected_by:
            raise AttachmentError("NON_PUBLIC_ADDRESS", {"ip_version": ip.version, "rejected_by": rejected_by})
    return sorted(addresses, key=lambda address: (":" in address, address))[0]


def open_public(url, headers, timeout, *, post=None):
    """Connect to the validated IP and retain hostname verification for TLS."""
    url = normalize_url(url)
    body = board_payload(url, post) if post is not None else None
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    ip = public_address(parts.hostname, port)
    settings = {"port": port, "timeout": urllib3.Timeout(connect=min(5, timeout), read=min(5, timeout))}
    if parts.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(ip, **settings, server_hostname=parts.hostname,
                                           assert_hostname=parts.hostname, cert_reqs="CERT_REQUIRED")
    else:
        pool = urllib3.HTTPConnectionPool(ip, **settings)
    try:
        path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
        request_headers = {**headers, "Host": parts.netloc}
        if body is not None:
            request_headers = {
                "Host": parts.netloc,
                "Accept-Encoding": "identity",
                "User-Agent": "SU-ON public attachment reader",
                "Content-Type": "application/x-www-form-urlencoded",
            }
        response = pool.urlopen("POST" if body is not None else "GET", path, body=body,
                                headers=request_headers, preload_content=False,
                                redirect=False, retries=False, decode_content=False)
        return response, pool
    except BaseException:
        pool.close()
        raise


def download(url, validators, opener, *, post=None, metadata=None, max_bytes=None):
    limit = min(config.ATTACHMENT_MAX_BYTES, max_bytes) if max_bytes is not None else config.ATTACHMENT_MAX_BYTES
    deadline = time.monotonic() + config.ATTACHMENT_DOWNLOAD_TIMEOUT
    original = normalize_url(url)
    if post is not None:
        board_payload(original, post)
        validators = {}
    current = original
    headers = {"Accept-Encoding": "identity", "User-Agent": "SU-ON public attachment reader"}
    for _ in range(4):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AttachmentError("DOWNLOAD_TIMEOUT")
        request_headers = {**headers, **(validators if current == original else {})}
        response, pool = (
            opener(current, request_headers, remaining, post=post) if post is not None
            else opener(current, request_headers, remaining)
        )
        try:
            if metadata is not None:
                metadata["http_status"] = response.status
            if response.status in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    raise AttachmentError("INVALID_REDIRECT")
                destination = normalize_url(location, current)
                if current.startswith("https:") and destination.startswith("http:"):
                    raise AttachmentError("INSECURE_REDIRECT")
                if post is not None:
                    raise AttachmentError("POST_REDIRECT_REFUSED")
                current = destination
                continue
            if response.status == 304 and validators and current == original:
                return None, {}
            if response.status != 200:
                raise AttachmentError(f"HTTP_{response.status}")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise AttachmentError("UNSUPPORTED_CONTENT_ENCODING")
            length = response.headers.get("Content-Length")
            if length is not None:
                if not length.isdecimal():
                    raise AttachmentError("INVALID_CONTENT_LENGTH")
                if int(length) > limit:
                    raise AttachmentError("FILE_TOO_LARGE")
            data = bytearray()
            for chunk in response.stream(65536, decode_content=False):
                if time.monotonic() > deadline:
                    raise AttachmentError("DOWNLOAD_TIMEOUT")
                if len(data) + len(chunk) > limit:
                    raise AttachmentError("FILE_TOO_LARGE")
                data.extend(chunk)
            return bytes(data), dict(response.headers.items())
        finally:
            try:
                response.close()
            finally:
                pool.close()
    raise AttachmentError("TOO_MANY_REDIRECTS")


def sniff_format(data, filename, headers, advertised_name=None):
    if data.startswith(b"%PDF-"):
        actual = "PDF"
    elif data.startswith(OLE_MAGIC):
        actual = "HWP"  # FileHeader is verified by the OLE parser.
    elif data.startswith(b"PK\x03\x04"):
        actual = "HWPX"  # OWPML package and body are verified by the ZIP parser.
    else:
        raise AttachmentError("UNSUPPORTED_FILE_SIGNATURE")
    headers = {k.lower(): v for k, v in headers.items()}
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    expected = {candidate for candidate in (filename_format(filename), filename_format(advertised_name or ""),
                                             MEDIA_TYPES.get(content_type)) if candidate}
    if expected - {actual} or content_type in {"text/html", "application/xhtml+xml"}:
        raise AttachmentError("FILE_TYPE_MISMATCH")
    return actual


def header_filename(headers, fallback):
    disposition = next((value for key, value in headers.items() if key.lower() == "content-disposition"), None)
    if not disposition:
        return fallback
    message = Message()
    message["Content-Disposition"] = disposition
    name = message.get_filename() or fallback
    # The public board sends legacy Korean filenames in a header that HTTP exposes as Latin-1.
    if name != fallback and re.search(r"[가-힣]", fallback) and not re.search(r"[가-힣]", name):
        for encoding in ("utf-8", "cp949"):
            try:
                repaired = name.encode("latin-1").decode(encoding)
            except UnicodeError:
                continue
            if safe_filename(repaired) == fallback:
                name = repaired
                break
    return safe_filename(name)


def block(location, text="", rows=None, links=None):
    return {"location": location, "text": text, "rows": rows or [], "links": links or []}


def document_excerpt(text):
    """Retain explicitly public office contacts and suppress private identifiers."""
    text = re.sub(r"\b\d{6}[ -][1-8]\d{6}\b", "[identifier omitted]", text)
    text = re.sub(r"(?i)\b(?:password|access[_ -]?token|api[_ -]?key)\s*[:=]\s*\S+",
                  "[credential omitted]", text)
    # Apply the existing privacy filter to each fragment while retaining
    # endpoints already identified as public office contact information.
    supported = set((business_contacts(text, "") or "").split(" / "))
    pieces, start = [], 0
    for match in CONTACT_VALUE.finditer(text):
        pieces.append(public_excerpt(text[start:match.start()]))
        pieces.append(match[0] if match[0] in supported else public_excerpt(match[0]))
        start = match.end()
    return "".join([*pieces, public_excerpt(text[start:])])


class Document:
    def __init__(self):
        self.blocks = []
        self.ocr = []
        self.warnings = []
        self.remaining = config.ATTACHMENT_MAX_TEXT

    def add(self, item):
        if len(self.blocks) >= 2000 or self.remaining <= 0:
            self.remaining = 0
            if "TEXT_LIMIT" not in self.warnings:
                self.warnings.append("TEXT_LIMIT")
            return
        # Bound each serialization unit, as well as the document total.
        item["text"] = "\n".join(document_excerpt(line) for line in item["text"].splitlines())
        item["rows"] = [[[document_excerpt(cell) if cell else cell for cell in row]
                         for row in table] for table in item["rows"]]
        for link in item["links"]:
            link["label"] = document_excerpt(link["label"])
        item["text"] = item["text"][:self.remaining]
        size = len(json.dumps(item, ensure_ascii=False))
        if size > self.remaining:
            self.remaining = 0
            self.warnings.append("TEXT_LIMIT")
            return
        self.remaining -= size
        self.blocks.append(item)

    def result(self):
        return {"blocks": self.blocks, "ocr": self.ocr, "warnings": self.warnings}


def parse_pdf(data):
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect
    from pdfplumber.utils.exceptions import PdfminerException

    result = Document()
    try:
        with pdfplumber.open(BytesIO(data)) as pdf:
            if getattr(pdf.doc, "encryption", None):
                raise AttachmentError("ENCRYPTED_PDF")
            if len(pdf.pages) > config.ATTACHMENT_MAX_PAGES:
                result.warnings.append("PAGE_LIMIT")
            for page in pdf.pages[:config.ATTACHMENT_MAX_PAGES]:
                location = f"page:{page.page_number}"
                text = page.extract_text() or ""
                # Preserve the observed grid in addition to readable page text.
                tables = page.extract_tables()
                links = []
                for link in page.hyperlinks[:100]:
                    url = link.get("uri")
                    if valid_url(url):
                        bounds = link["x0"], link["top"], link["x1"], link["bottom"]
                        label = page.crop(bounds, strict=False).extract_text() or ""
                        if label:
                            links.append({"label": label, "url": url})
                result.add(block(location, text, tables, links))
                substantial_image = any((image["x1"] - image["x0"]) * (image["bottom"] - image["top"])
                                       >= page.width * page.height * 0.08 for image in page.images)
                if substantial_image or not text.strip():
                    result.ocr.append(location)
                if result.remaining <= 0:
                    break
    except PDFPasswordIncorrect:
        raise AttachmentError("ENCRYPTED_PDF") from None
    except PdfminerException as error:
        if any(isinstance(cause, PDFPasswordIncorrect) for cause in error.args):
            raise AttachmentError("ENCRYPTED_PDF") from None
        raise
    return result.result()


def parse_hwp(data):
    import olefile

    result = Document()
    with olefile.OleFileIO(BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as ole:
        if not ole.exists("FileHeader") or ole.get_size("FileHeader") > 4096:
            raise AttachmentError("INVALID_HWP_HEADER")
        header = ole.openstream("FileHeader").read()
        if len(header) < 40 or header[:32].rstrip(b"\0") != b"HWP Document File":
            raise AttachmentError("INVALID_HWP_HEADER")
        if header[35] != 5:
            raise AttachmentError("UNSUPPORTED_HWP_VERSION")
        properties = struct.unpack_from("<I", header, 36)[0]
        if properties & 2:
            raise AttachmentError("ENCRYPTED_HWP")
        if properties & 4:
            raise AttachmentError("DISTRIBUTION_HWP")
        if properties & ((1 << 4) | (1 << 8) | (1 << 10)):
            raise AttachmentError("PROTECTED_HWP")
        streams = ole.listdir()
        sections = sorted((path for path in streams if len(path) == 2 and path[0] == "BodyText"
                           and re.fullmatch(r"Section\d+", path[1])), key=lambda path: int(path[1][7:]))
        if not sections:
            raise AttachmentError("MISSING_HWP_BODY")
        if len(sections) > config.ATTACHMENT_MAX_PAGES:
            result.warnings.append("SECTION_LIMIT")
        expanded = 0
        for path in sections[:config.ATTACHMENT_MAX_PAGES]:
            if ole.get_size(path) > config.ATTACHMENT_MAX_BYTES:
                raise AttachmentError("HWP_EXPANSION_LIMIT")
            raw = ole.openstream(path).read()
            if properties & 1:
                decoder = zlib.decompressobj(-15)
                raw = decoder.decompress(raw, MAX_EXPANDED - expanded + 1)
                if not decoder.eof:
                    raise AttachmentError("HWP_EXPANSION_LIMIT" if decoder.unconsumed_tail else "DAMAGED_HWP")
            expanded += len(raw)
            if expanded > MAX_EXPANDED:
                raise AttachmentError("HWP_EXPANSION_LIMIT")
            offset, paragraph = 0, 0
            while offset < len(raw):
                code = struct.unpack_from("<I", raw, offset)[0]
                offset += 4
                tag, size = code & 1023, code >> 20
                if size == 4095:
                    size = struct.unpack_from("<I", raw, offset)[0]
                    offset += 4
                if offset + size > len(raw):
                    raise AttachmentError("DAMAGED_HWP_RECORD")
                if tag == 67:
                    paragraph += 1
                    result.add(block(f"{path[1]}:paragraph:{paragraph}", hwp_text(raw[offset:offset + size])))
                elif tag == 77 and "HWP_TABLE_LINEARIZED" not in result.warnings:
                    result.warnings.append("HWP_TABLE_LINEARIZED")
                offset += size
                if result.remaining <= 0:
                    break
            if result.remaining <= 0:
                break
        if any(path[0] == "BinData" and re.search(r"\.(?:png|jpe?g|bmp|gif|tiff?|wmf|emf)$", path[-1], re.I)
               for path in streams):
            result.ocr.append("embedded_images")
    return result.result()


def hwp_text(raw):
    # HWP 5 paragraph inline/extended control codes occupy eight UTF-16 units.
    units = list(struct.unpack(f"<{len(raw) // 2}H", raw))
    output, index = [], 0
    wide = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23}
    while index < len(units):
        value = units[index]
        if value >= 32:
            output.append(value)
        elif value in {9, 10, 13}:
            output.append(9 if value == 9 else 10)
        index += 8 if value in wide else 1
    return struct.pack(f"<{len(output)}H", *output).decode("utf-16-le", errors="replace").strip()


def checked_zip_members(archive):
    members = archive.infolist()
    if len(members) > MAX_MEMBERS or sum(member.file_size for member in members) > MAX_EXPANDED:
        raise AttachmentError("ZIP_EXPANSION_LIMIT")
    paths = set()
    for member in members:
        path = PurePosixPath(member.filename)
        mode = (member.external_attr >> 16) & 0o170000
        if (path.is_absolute() or ".." in path.parts or "\\" in member.filename
                or ":" in member.filename or mode == 0o120000 or member.filename in paths):
            raise AttachmentError("UNSAFE_ZIP_PATH")
        paths.add(member.filename)
        if member.flag_bits & 1:
            raise AttachmentError("ENCRYPTED_HWPX")
        if member.file_size > max(1, member.compress_size) * MAX_RATIO:
            raise AttachmentError("ZIP_EXPANSION_LIMIT")
    if {"META-INF/encryption.xml", "EncryptedPackage", "EncryptionInfo"} & paths:
        raise AttachmentError("ENCRYPTED_HWPX")
    return paths


def parse_hwpx(data):
    from defusedxml.ElementTree import fromstring
    from defusedxml.common import DefusedXmlException

    result = Document()

    def xml(raw):
        try:
            return fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        except DefusedXmlException:
            raise AttachmentError("UNSAFE_XML") from None

    def name(node):
        return node.tag.rsplit("}", 1)[-1]

    def paragraph(node):
        return "".join(child.text or "" for child in node.iter() if name(child) == "t").strip()

    with zipfile.ZipFile(BytesIO(data)) as archive:
        paths = checked_zip_members(archive)
        sections = sorted(
            (path for path in paths if re.fullmatch(r"Contents/section\d+\.xml", path)),
            key=lambda path: int(re.search(r"\d+", path)[0]),
        )
        if not sections:
            raise AttachmentError("INVALID_HWPX_PACKAGE")
        if "Contents/content.hpf" in paths:
            opf = xml(archive.read("Contents/content.hpf"))
            manifest = {n.get("id"): n.get("href", "") for n in opf.iter() if name(n) == "item"}
            spine = []
            for node in opf.iter():
                if name(node) != "itemref":
                    continue
                href = manifest.get(node.get("idref"), "")
                candidate = href if href.startswith("Contents/") else f"Contents/{href}"
                if candidate in sections and candidate not in spine:
                    spine.append(candidate)
            if spine:
                sections = spine
        if len(sections) > config.ATTACHMENT_MAX_PAGES:
            result.warnings.append("SECTION_LIMIT")
        for path in sections[:config.ATTACHMENT_MAX_PAGES]:
            root = xml(archive.read(path))
            if name(root) != "sec" or not root.tag.startswith("{http://www.hancom.co.kr/hwpml/"):
                raise AttachmentError("INVALID_HWPX_SECTION")
            section = PurePosixPath(path).stem
            if any(name(node) == "pic" for node in root.iter()):
                result.ocr.append(section)
            for index, node in enumerate(root, 1):
                if name(node) != "p":
                    continue
                location = f"{section}:paragraph:{index}"
                text_parts, tables, links = [], [], []
                stack = [node]
                while stack:
                    child = stack.pop()
                    kind = name(child)
                    if kind == "tbl":
                        rows = []
                        for row in child:
                            if name(row) == "tr":
                                rows.append([paragraph(cell) for cell in row if name(cell) == "tc"])
                        tables.append(rows)
                        continue
                    if kind == "t":
                        text_parts.append(child.text or "")
                    label = paragraph(child) if kind in {"hyperlink", "link"} else ""
                    if label:
                        url = next((value for key, value in child.attrib.items()
                                    if key.rsplit("}", 1)[-1] in {"href", "url"} and valid_url(value)), None)
                        if url:
                            links.append({"label": label, "url": url})
                    stack.extend(reversed(list(child)))
                result.add(block(location, "".join(text_parts), tables, links))
                if result.remaining <= 0:
                    break
            if result.remaining <= 0:
                break
    return result.result()


def parse_document(data, kind):
    parsers = {"PDF": parse_pdf, "HWP": parse_hwp, "HWPX": parse_hwpx}
    try:
        return parsers[kind](data)
    except ImportError:
        raise AttachmentError("PARSER_DEPENDENCY_MISSING") from None
    except AttachmentError:
        raise
    except MemoryError:
        raise AttachmentError("PARSER_MEMORY_LIMIT") from None
    except Exception:
        raise AttachmentError(f"DAMAGED_{kind}") from None


def parse_isolated(data, kind):
    # Child receives only bytes and never contacts a network or opens document-provided paths.
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "crawler_utils.attachment_parser", "--worker", kind,
             str(config.ATTACHMENT_MAX_PAGES), str(config.ATTACHMENT_MAX_TEXT)],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=config.ATTACHMENT_PARSE_TIMEOUT, check=False, cwd=Path(__file__).resolve().parents[1],
        )
    except subprocess.TimeoutExpired:
        raise AttachmentError("PARSER_TIMEOUT") from None
    except OSError:
        raise AttachmentError("PARSER_START_FAILED") from None
    try:
        reply = json.loads(completed.stdout)
        if "error" in reply:
            raise AttachmentError(reply["error"])
        return reply["result"]
    except (KeyError, ValueError) as error:
        if isinstance(error, AttachmentError):
            raise
        raise AttachmentError("PARSER_WORKER_FAILED") from None


class AttachmentReader:
    """Bounded per-process URL/validator index and content-addressed analysis cache."""

    def __init__(self, opener=None, parser=None):
        self.opener = opener or open_public
        self.parser = parser or parse_isolated
        self.urls = OrderedDict()
        self.documents = OrderedDict()
        self.cache_bytes = 0

    def get(self, attachment, *, document_hook=None):
        metadata = {
            "filename": attachment.filename, "url": attachment.url, "format": filename_format(attachment.filename),
            "size": None, "sha256": None, "status": "FAILED", "method": None, "error": None,
            "ocr_required": False, "ocr_locations": [], "warnings": [],
            "http_status": None, "download_method": "POST" if attachment.post else "GET" if attachment.url else None,
            "downloaded": False,
        }
        if attachment.post:
            metadata["file_id"] = attachment.post.file_id
        if attachment.reason or not attachment.url:
            metadata["error"] = attachment.reason or "NO_PUBLIC_GET_LINK"
            if attachment.notice_url:
                metadata["notice_url"] = attachment.notice_url
            return metadata, None
        try:
            return self.read(attachment, metadata, document_hook=document_hook)
        except AttachmentError as error:
            metadata["error"] = str(error)
            if error.diagnostic:
                metadata["diagnostic"] = error.diagnostic
        except (urllib3.exceptions.TimeoutError, TimeoutError):
            metadata["error"] = "DOWNLOAD_TIMEOUT"
        except (urllib3.exceptions.HTTPError, OSError):
            metadata["error"] = "DOWNLOAD_FAILED"
        return metadata, None

    def read(self, attachment, metadata, *, document_hook=None):
        url = normalize_url(attachment.url)
        if attachment.post is not None:
            board_payload(url, attachment.post)
        request_key = attachment_key(attachment)
        prior = self.urls.get(request_key)
        cached = self.documents.get(prior["key"]) if prior else None
        raw_document = None
        needs_bytes = bool(cached and "result" in cached and document_hook and
                           document_hook.needs_document(prior["key"][2], cached["result"]))
        if cached and not needs_bytes and time.monotonic() - prior["time"] < config.ATTACHMENT_CACHE_TTL:
            entry = prior
        else:
            try:
                data, headers = download(url, prior["validators"] if cached and not needs_bytes else {}, self.opener,
                                         post=attachment.post, metadata=metadata)
                if needs_bytes and data is not None:
                    sniff_format(data, header_filename(headers, attachment.filename), headers, attachment.filename)
            except (AttachmentError, urllib3.exceptions.HTTPError, OSError):
                if not needs_bytes:
                    raise
                # An optional OCR byte refresh must not discard an already parsed text layer.
                data, headers = None, {}
                metadata["ocr_refresh_error"] = "OCR_DOCUMENT_REFRESH_FAILED"
            if data is None:
                if not cached:
                    raise AttachmentError("UNEXPECTED_NOT_MODIFIED")
                entry = prior if metadata.get("ocr_refresh_error") else {**prior, "time": time.monotonic()}
            else:
                name = header_filename(headers, attachment.filename)
                digest = sha256(data).hexdigest()
                metadata.update(filename=name, size=len(data), sha256=digest)
                kind = sniff_format(data, name, headers, attachment.filename)
                metadata.update(format=kind, downloaded=True)
                if document_hook:
                    raw_document = data
                key = (PARSER_VERSION, kind, digest, config.ATTACHMENT_MAX_PAGES, config.ATTACHMENT_MAX_TEXT)
                cached = self.documents.get(key)
                if not cached:
                    try:
                        parsed = self.parser(data, kind)
                        cached = {"result": parsed}
                    except AttachmentError as error:
                        cached = {"error": str(error)}
                    weight = len(json.dumps(cached, ensure_ascii=False).encode("utf-8"))
                    if weight <= config.ATTACHMENT_CACHE_BYTES:
                        while self.documents and self.cache_bytes + weight > config.ATTACHMENT_CACHE_BYTES:
                            _, removed = self.documents.popitem(last=False)
                            self.cache_bytes -= removed["weight"]
                        cached["weight"] = weight
                        self.documents[key] = cached
                        self.cache_bytes += weight
                headers = {name.lower(): value for name, value in headers.items()}
                validators = {}
                for response_name, request_name in (("etag", "If-None-Match"), ("last-modified", "If-Modified-Since")):
                    value = headers.get(response_name, "")
                    if value and len(value) <= 512 and all(32 <= ord(char) < 127 for char in value):
                        validators[request_name] = value
                entry = {"key": key, "filename": name, "size": len(data), "validators": validators,
                         "time": time.monotonic(), "http_status": metadata["http_status"]}
        self.urls[request_key] = entry
        self.urls.move_to_end(request_key)
        if len(self.urls) > 128:
            self.urls.popitem(last=False)
        key = entry["key"]
        if key in self.documents:
            self.documents.move_to_end(key)
        metadata.update(filename=entry["filename"], size=entry["size"], format=key[1], sha256=key[2],
                        method={"PDF": "pdfplumber", "HWP": "olefile_hwp5", "HWPX": "zip_defusedxml"}[key[1]])
        metadata["http_status"] = metadata["http_status"] or entry["http_status"]
        metadata["downloaded"] = True
        if "error" in cached:
            metadata["error"] = cached["error"]
            return metadata, None
        result = cached["result"]
        readable = any(
            item["text"].strip() or any(cell and cell.strip() for table in item["rows"] for row in table for cell in row)
            for item in result["blocks"]
        )
        metadata.update(
            status="PARSED" if readable else "OCR_REQUIRED" if result["ocr"] else "NO_TEXT",
            ocr_required=bool(result["ocr"]), ocr_locations=result["ocr"], warnings=result["warnings"],
        )
        if document_hook and result["ocr"]:
            document_hook.document(metadata, result, raw_document)
        return metadata, result


DEFAULT_READER = AttachmentReader()


def enrich_attachments(attachments, reader=None, *, document_hook=None):
    """Return ordinary extractor inputs and JSON-safe attachment metadata."""
    from bs4 import BeautifulSoup
    from html import escape
    from .date_parser import LABEL
    from .info_extractor import field_for

    reader = reader or DEFAULT_READER
    records, dates, facts, sources, reasons = [], [], [], {}, []
    analyzed_hashes = set()
    unique_attachments = {}
    for item in attachments:
        unique_attachments.setdefault(attachment_key(item), item)
    for index, item in enumerate(unique_attachments.values(), 1):
        if index > config.ATTACHMENT_MAX_FILES:
            records.append({"filename": item.filename, "url": item.url, "format": filename_format(item.filename),
                            "status": "SKIPPED", "error": "ATTACHMENT_LIMIT", "ocr_required": False,
                            "size": None, "sha256": None, "method": None})
            reasons.append("ATTACHMENT_LIMIT")
            continue
        metadata, result = reader.get(item, document_hook=document_hook) if document_hook else reader.get(item)
        records.append(metadata)
        if metadata["error"]:
            reasons.append("ATTACHMENT_" + metadata["error"])
        elif metadata["status"] == "NO_TEXT":
            reasons.append("ATTACHMENT_NO_TEXT")
        reasons.extend("ATTACHMENT_" + warning for warning in metadata["warnings"])
        if metadata["ocr_required"]:
            reasons.append("ATTACHMENT_OCR_REQUIRED")
        digest = metadata["sha256"]
        if not result or digest in analyzed_hashes:
            continue
        analyzed_hashes.add(digest)

        # Group sequential paragraphs for labelled heading/value pairs. Keep the
        # constituent locations in the provenance, including PDF page numbers.
        for segment in document_segments(result["blocks"]):
            html = ""
            locations = []
            for part in segment:
                locations.append(part["location"])
                html += "".join(f"<p>{escape(line)}</p>" for line in part["text"].splitlines())
                for table in part["rows"]:
                    html += "<table>"
                    for index_, row in enumerate(table):
                        tag = "th" if index_ == 0 and row and all(
                            cell and (field_for(cell) or LABEL.search(cell + ":")) for cell in row
                        ) else "td"
                        html += "<tr>" + "".join(
                            f"<{tag}>{escape(cell or '')}</{tag}>" for cell in row
                        ) + "</tr>"
                    html += "</table>"
                for link in part["links"]:
                    html += f'<a href="{escape(link["url"], quote=True)}">{escape(link["label"])}</a>'
            source = f"attachment:{index}:{locations[0]}"
            sources[source] = {
                "filename": metadata["filename"], "url": metadata["url"], "format": metadata["format"],
                "sha256": digest, "locations": locations, "method": metadata["method"],
            }
            root = BeautifulSoup(html, "html.parser")
            table, lines = html_schedule_text(root)
            dates.extend(extract_schedule_text(table + lines, source))
            facts.extend(html_facts(root, source=source))
    packet = {
        "attachments": records, "evidence": {"attachments": {"sources": sources}},
        "review_reasons": list(dict.fromkeys(reasons)),
        "extraction_method": sorted({item["method"] for item in records if item["status"] == "PARSED"}),
    }
    return packet, dates, facts


def document_segments(blocks):
    group = []
    for part in blocks:
        if part["location"].startswith("page:"):
            if group:
                yield group
                group = []
            yield [part]
        else:
            if len(group) == 16 or group and part["location"].split(":")[0] != group[0]["location"].split(":")[0]:
                yield group
                group = []
            group.append(part)
    if group:
        yield group


def merge_attachment_packet(schedule, packet):
    schedule["attachments"] = packet["attachments"]
    schedule["evidence"].update(packet["evidence"])
    schedule["review_reasons"] = list(dict.fromkeys([*schedule["review_reasons"], *packet["review_reasons"]]))
    schedule["extraction_method"] = list(dict.fromkeys([*(schedule.get("extraction_method") or []),
                                                        *packet["extraction_method"]]))


def worker():
    if sys.platform.startswith("linux"):
        import resource

        memory = 768 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    config.ATTACHMENT_MAX_PAGES = int(sys.argv[3])
    config.ATTACHMENT_MAX_TEXT = int(sys.argv[4])
    try:
        result = parse_document(sys.stdin.buffer.read(), sys.argv[2])
        reply = {"result": result}
    except AttachmentError as error:
        reply = {"error": str(error)}
    sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__" and sys.argv[1:2] == ["--worker"]:
    worker()
