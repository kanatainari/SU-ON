"""Bounded local OCR for notice images and raster portions of attachments."""

from collections import OrderedDict, defaultdict
from contextlib import closing
import base64
import binascii
import csv
from dataclasses import dataclass, field
from hashlib import sha256
import importlib.metadata
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qsl, unquote, urlsplit

import urllib3

from . import config
from .attachment_parser import AttachmentError, document_excerpt, download, normalize_url, open_public
from .date_parser import extract_schedule_text, legacy_status
from .info_extractor import Fact, field_for, labelled_facts
from .validator import valid_url


PARSER_VERSION = 1
LANGUAGES = "kor+eng"
ENGINE_LOCK = threading.BoundedSemaphore(config.OCR_CONCURRENCY)
HAZARD = re.compile(r"logo|banner|icon|sprite|sns|footer|header|facebook|instagram|button|장식|행사\s*사진", re.I)
PURPOSE = re.compile(r"모집|포스터|공모전|안내\s*이미지|신청|일정표|poster", re.I)
NUMERIC_LABEL = re.compile(r"기간|마감|일시|날짜|정원|인원|명|학년|비용|참가비|상금|금액|장학금|활동비")
LOOKALIKE = re.compile(r"(?<=\d)[OIlS]|[OIlS](?=\d)|(?<!\d)\d\s+\d(?!\d)|(?<!\d)20\d{6}(?!\d)")
URL_TEXT = re.compile(r"https?://\S+", re.I)
STANDING_WINDOW = re.compile(r"(?:신청|모집|접수)\s*기간\s*[:：]?\s*상\s*시(?:\s*(?:모집|접수|신청))?\s*$")
OCR_LABELS = (
    ("모집대상", "모집 대상"), ("모집정원", "모집 정원"), ("모집인원", "모집 인원"),
    ("신청마감", "신청 마감"), ("접수마감", "접수 마감"), ("신청방법", "신청 방법"),
    ("신청기간", "신청 기간"), ("모집기간", "모집 기간"), ("활동기간", "활동 기간"),
    ("수강기간", "교육 기간"), ("교육기간", "교육 기간"), ("활동장소", "활동 장소"),
    ("장소", "장소"), ("주최", "주최"), ("정원", "정원"), ("일시", "일시"),
    ("지원조건", "지원 조건"), ("지원자격", "지원 자격"), ("활동내용", "활동 내용"),
    ("참여혜택", "참여 혜택"), ("참가혜택", "참가 혜택"), ("문의처", "문의처"),
)
IMAGE_MIME = {"image/jpeg": "JPEG", "image/jpg": "JPEG", "image/png": "PNG", "image/webp": "WEBP",
              "image/gif": "GIF", "image/tiff": "TIFF", "image/bmp": "BMP"}
OCR_LABEL_PATTERNS = [
    (re.compile(r"^[\s*•◆▪◇◈-]*" + r"\s*".join(label) + r"(?:\s*[:：]\s*|\s+)(.+)$"), canonical)
    for label, canonical in OCR_LABELS
]


@dataclass(frozen=True)
class ImageCandidate:
    url: str | None
    reason: str
    error: str | None = None
    inline: str | None = field(default=None, repr=False)


class OCRError(ValueError):
    """A safe reason code suitable for evidence."""


def image_format(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "WEBP"
    if data.startswith((b"II*\0", b"MM\0*")):
        return "TIFF"
    if data.startswith(b"BM"):
        return "BMP"
    raise OCRError("UNSUPPORTED_IMAGE_SIGNATURE")


def inline_image(value):
    header, _, encoded = value.partition(",")
    mime = header.lower().removeprefix("data:").removesuffix(";base64")
    if not header.lower().endswith(";base64") or mime not in IMAGE_MIME:
        raise OCRError("IMAGE_TYPE_MISMATCH")
    limit = config.OCR_MAX_BYTES
    if len(encoded) > 4 * ((limit + 2) // 3):
        raise OCRError("IMAGE_SIZE_LIMIT")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise OCRError("DAMAGED_IMAGE") from None
    if len(data) > limit:
        raise OCRError("IMAGE_SIZE_LIMIT")
    return data, mime


def discover_images(root, page_url, poster_url=""):
    """Prefer an explicitly labelled program image inside the notice."""
    candidates = {}
    if poster_url:
        try:
            direct = normalize_url(poster_url, page_url)
            candidates[direct] = ImageCandidate(direct, "explicit_program_poster")
        except AttachmentError as error:
            candidates[None] = ImageCandidate(None, "explicit_program_poster", str(error))
    if root is None:
        return list(candidates.values())
    for image in root.select("img[src]"):
        if image.find_parent(["nav", "header", "footer"]):
            continue
        src = image["src"].strip()
        if not src or src.startswith(("data:", "#")):
            continue
        alt = " ".join([image.get("alt", ""), image.get("title", ""), " ".join(image.get("class", []))])
        if HAZARD.search(alt + " " + src.partition("?")[0]):
            continue
        context = image.parent.get_text(" ", strip=True)[:200]
        reason = "labelled_notice_image" if PURPOSE.search(alt) else (
            "notice_image_context" if PURPOSE.search(context) else "unverified_notice_image"
        )
        # Decorative thumbnail dimensions alone never establish poster status.
        width, height = (str(image.get(name, "")) for name in ("width", "height"))
        if not PURPOSE.search(alt) and width.isdigit() and height.isdigit() and min(int(width), int(height)) < 100:
            continue
        try:
            url = normalize_url(src, page_url)
            candidates.setdefault(url, ImageCandidate(url, reason))
        except AttachmentError as error:
            if reason != "unverified_notice_image":
                candidates.setdefault((reason, str(error)), ImageCandidate(None, reason, str(error)))
    ordered = sorted(candidates.values(), key=lambda item: item.reason == "unverified_notice_image")
    # Try at most one uncertain in-body image per notice, to avoid event galleries.
    seen_unverified = False
    results = []
    for item in ordered:
        if item.reason == "unverified_notice_image":
            if seen_unverified:
                continue
            seen_unverified = True
        results.append(item)
    return results


def discover_posters(content, representative, page_url, *, source):
    """Use one resource per image element, putting detail posters before the cover."""
    candidates = {}
    detail = content.select("img") if content else []
    for role, images in ((f"{source}_detail_poster", detail), (f"{source}_representative_image", representative)):
        for image in images:
            if image.find_parent(["header", "nav", "footer"]):
                continue
            label = " ".join((image.get("alt", ""), image.get("title", ""), " ".join(image.get("class", []))))
            width, height = (str(image.get(key, "")) for key in ("width", "height"))
            if HAZARD.search(label) or width.isdigit() and height.isdigit() and min(int(width), int(height)) < 100:
                continue
            attrs = ("data-src", "data-original", "data-lazy-src", "data-srcset", "srcset", "src")
            urls = []
            picture = image.find_parent("picture")
            sources = [image, *picture.find_all("source", recursive=False)] if picture else [image]
            for element, attr in (
                (element, attr) for attr in attrs for element in (sources if attr.endswith("srcset") else [image])
            ):
                raw = element.get(attr, "").strip()
                if not raw:
                    continue
                if attr.endswith("srcset") and not raw.lower().startswith("data:"):
                    parts = [part.split() for part in raw.split(",") if part.strip()]
                    urls.extend(part[0] for part in reversed(parts))
                else:
                    urls.append(raw)
            error = None
            for raw in urls:
                if raw.lower().startswith("data:"):
                    if re.match(r"data:image/(?:png|jpe?g|webp|gif|tiff|bmp);base64,", raw, re.I):
                        candidates.setdefault(raw, ImageCandidate(None, role, inline=raw))
                        break
                    error = "IMAGE_TYPE_MISMATCH"
                    continue
                path = raw.partition("?")[0]
                if HAZARD.search(path) or re.search(r"(?:noimg|noimage|placeholder|spacer|blank)\.", path, re.I):
                    continue
                try:
                    url = normalize_url(raw, page_url)
                except AttachmentError as exc:
                    error = str(exc)
                    continue
                candidates.setdefault(url, ImageCandidate(url, role))
                break
            else:
                if error and source == "board":
                    candidates.setdefault((role, error), ImageCandidate(None, role, error))
    return list(candidates.values())


def prepare_image(data):
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data or len(data) > config.OCR_MAX_BYTES:
        raise OCRError("IMAGE_SIZE_LIMIT")
    expected = image_format(data)
    try:
        with Image.open(io.BytesIO(data)) as original:
            if original.format != expected:
                raise OCRError("IMAGE_TYPE_MISMATCH")
            reduced = False
            if original.width * original.height > config.OCR_MAX_PIXELS:
                width, height = original.size
                # JPEG can reduce resolution before allocating the decoded raster.
                # Keep the original dimension bound as well as the decoded pixel cap.
                if original.format != "JPEG" or width * height > 64_000_000 or max(width, height) > 16000:
                    raise OCRError("IMAGE_PIXEL_LIMIT")
                scale = 2 if width * height <= 4 * config.OCR_MAX_PIXELS else 4
                original.draft("RGB", (width // scale, height // scale))
                if original.width * original.height > config.OCR_MAX_PIXELS:
                    raise OCRError("IMAGE_PIXEL_LIMIT")
                reduced = True
            orientation = original.getexif().get(274, 1)
            image = ImageOps.exif_transpose(original).convert("RGB")
    except Image.DecompressionBombError:
        raise OCRError("IMAGE_PIXEL_LIMIT") from None
    except OCRError:
        raise
    except (UnidentifiedImageError, OSError, ValueError):
        raise OCRError("DAMAGED_IMAGE") from None
    steps = ["exif_transpose"] if orientation != 1 else []
    if reduced:
        steps.append("jpeg_decoder_reduce")
    longest = max(image.size)
    limit = 5000 if longest >= 4 * min(image.size) else 2400
    if longest > limit:
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        steps.append(f"downscale_{limit}")
    elif longest < 980:
        scale = min(2, 980 / longest)
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
        steps.append("upscale_small")
    gray = ImageOps.grayscale(image)
    hist = gray.histogram()
    populated = [index for index, count in enumerate(hist) if count > image.width * image.height * .001]
    if populated and populated[-1] - populated[0] < 110:
        image = ImageOps.autocontrast(gray, cutoff=1)
        steps.append("grayscale_autocontrast")
    return image, steps


def png(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def tsv_lines(data, variant):
    groups = {}
    for row in csv.DictReader(io.StringIO(data), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            confidence = float(row["conf"])
            left, top, width, height = (int(row[key]) for key in ("left", "top", "width", "height"))
            order = tuple(int(row[key]) for key in ("block_num", "par_num", "line_num"))
        except (KeyError, ValueError, TypeError):
            continue
        if len(groups) >= 350 and order not in groups:
            break
        groups.setdefault(order, []).append((row["text"].strip(), confidence, left, top, left + width, top + height))
    result = []
    for index, (order, words) in enumerate(groups.items(), 1):
        if len(words) > 120:
            continue
        text = document_excerpt(" ".join(word[0] for word in words))
        result.append({
            "line": index, "block": order[0], "paragraph": order[1], "variant": variant,
            "text": text[:500], "confidence": round(sum(w[1] for w in words) / len(words), 1),
            "min_confidence": round(min(w[1] for w in words), 1),
            "box": [min(w[2] for w in words), min(w[3] for w in words),
                    max(w[4] for w in words), max(w[5] for w in words)],
        })
    return result


class Tesseract:
    def __init__(self):
        self.executable = os.environ.get("SUON_TESSERACT") or shutil.which("tesseract")
        if not self.executable and os.name == "nt":
            path = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
            if path.is_file():
                self.executable = str(path)
        self._identity = None

    def run(self, args, deadline, data=None):
        if not self.executable:
            raise OCRError("OCR_ENGINE_UNAVAILABLE")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise OCRError("OCR_TIMEOUT")
        try:
            result = subprocess.run(
                [self.executable, *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=remaining, check=False, env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except subprocess.TimeoutExpired:
            raise OCRError("OCR_TIMEOUT") from None
        except OSError:
            raise OCRError("OCR_ENGINE_UNAVAILABLE") from None
        if result.returncode:
            raise OCRError("OCR_ENGINE_FAILED")
        return result.stdout.decode("utf-8", errors="replace")

    def identity(self):
        if self._identity is None:
            deadline = time.monotonic() + 8
            version = self.run(["--version"], deadline).splitlines()[0].strip()
            listing = self.run(["--list-langs"], deadline)
            if not {"kor", "eng"} <= set(listing.splitlines()[1:]):
                raise OCRError("OCR_LANGUAGE_UNAVAILABLE")
            match = re.search(r'"([^"]+)"', listing)
            if not match:
                raise OCRError("OCR_MODEL_PATH_UNAVAILABLE")
            directory = Path(match[1])
            models = {}
            for language in ("kor", "eng", "osd"):
                path = directory / f"{language}.traineddata"
                try:
                    with path.open("rb") as model:
                        size = path.stat().st_size
                        models[language] = {"bytes": size, "sha256": sha256_stream(model)}
                except OSError:
                    if language != "osd":
                        raise OCRError("OCR_LANGUAGE_UNAVAILABLE") from None
            self._identity = {"engine": version, "languages": LANGUAGES, "models": models}
        return self._identity

    def recognize(self, image, steps, deadline):
        identity = self.identity()
        orientations = []
        if "osd" in identity["models"] and min(image.size) >= 450:
            try:
                osd = self.run(["stdin", "stdout", "--psm", "0", "-l", "osd", "--dpi", "200"],
                               min(deadline, time.monotonic() + 5), png(image))
                angle = re.search(r"Rotate:\s*(90|180|270)\b", osd)
                confidence = re.search(r"Orientation confidence:\s*([\d.]+)", osd)
                if angle and confidence and float(confidence[1]) >= 8:
                    orientations.append(int(angle[1]))
            except OCRError:
                pass
        mode = "primary"
        if orientations:
            image = image.rotate(-orientations[0], expand=True)
            steps = [*steps, f"osd_rotate_{orientations[0]}"]
        lines = self.read_lines(image, deadline, mode)
        if not lines or sum(line["confidence"] for line in lines) / len(lines) < 65:
            # Sparse text mode helps isolated labels. Keep both readings, not a fabricated correction.
            alternate = self.read_lines(image, deadline, "sparse", psm="11")
            if alternate:
                lines += alternate
                steps = [*steps, "sparse_text_retry"]
        return lines, steps

    def read_lines(self, image, deadline, variant, *, psm="3"):
        data = self.run(["stdin", "stdout", "-l", LANGUAGES, "--psm", psm, "--dpi", "200", "tsv"],
                        deadline, png(image))
        return tsv_lines(data, variant)


def sha256_stream(stream):
    digest = sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def qr_candidate(text, *, application_context=False):
    if not valid_url(text) or len(text) > 2048 or "\\" in text:
        return {"kind": "UNSUPPORTED_SCHEME" if re.match(r"^[\w+.-]+:", text) else "NON_URL"}
    parts = urlsplit(text)
    host = parts.hostname
    if host == "localhost" or host.endswith((".local", ".localhost")) or "." not in host and ":" not in host:
        return {"kind": "UNSAFE_URL"}
    try:
        if not ipaddress.ip_address(host).is_global:
            return {"kind": "UNSAFE_URL"}
    except ValueError:
        pass
    private = r"token|password|auth|signature|session|credential|api[_-]?key"
    if any(re.search(private, key, re.I) for key, _ in parse_qsl(parts.query, keep_blank_values=True)) or (
        parts.fragment and re.search(private, unquote(parts.fragment), re.I)
    ):
        return {"kind": "SENSITIVE_URL"}
    if not parts.path.strip("/") and not parts.query:
        kind = "HOMEPAGE"
    elif application_context:
        kind = "APPLICATION_CANDIDATE"
    else:
        kind = "INFORMATION_URL"
    return {"kind": kind, "url": text}


def scan_qr(image, lines):
    try:
        import zxingcpp
    except ImportError:
        return {"status": "QR_ENGINE_UNAVAILABLE", "candidates": []}
    context = any(re.search(r"(?:신청|접수).{0,22}QR|QR.{0,22}(?:신청|접수)", line["text"], re.I) for line in lines)
    try:
        decoded = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode)
    except (ValueError, TypeError, RuntimeError):
        return {"status": "QR_SCAN_FAILED", "candidates": []}
    candidates = []
    for barcode in decoded[:10]:
        item = qr_candidate(barcode.text, application_context=context)
        position = barcode.position
        item["polygon"] = [[getattr(position, name).x, getattr(position, name).y]
                           for name in ("top_left", "top_right", "bottom_right", "bottom_left")]
        candidates.append(item)
    return {"status": "DECODED" if candidates else "NO_QR", "candidates": candidates,
            "coordinate_basis": "pre_osd_pixels"}


def numeric_reason(line):
    text = line["text"]
    if re.search(r"\b20\d{2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{1,2}\s+\d{5,}\b", text):
        return "OCR_AMBIGUOUS_NUMERIC_TEXT"
    if not NUMERIC_LABEL.search(text):
        return None
    if LOOKALIKE.search(URL_TEXT.sub("", text)):
        return "OCR_AMBIGUOUS_NUMERIC_TEXT"
    if re.search(r"\d", text) and line["min_confidence"] < config.OCR_MIN_NUMERIC_CONFIDENCE:
        return "OCR_LOW_NUMERIC_CONFIDENCE"
    return None


def restore_label_spacing(text):
    """Canonicalize known labels; keep the observed value and digits intact."""
    for pattern, canonical in OCR_LABEL_PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            return f"{canonical}: {match[1]}"
    return text


def poster_sections(lines):
    """Read text under a standalone heading in the same poster column."""
    labels = dict(OCR_LABELS)
    headings = {key: value for key, value in labels.items() if field_for(value) or value.endswith(" 기간")}
    by_variant = defaultdict(list)
    for line in lines:
        if line["confidence"] >= 55 and not numeric_reason(line):
            by_variant[line["variant"]].append(line)
    for variant in by_variant.values():
        for heading in variant:
            label = headings.get(re.sub(r"[\s:：]", "", heading["text"]))
            if not label:
                continue
            left, _, _, bottom = heading["box"]
            height = max(1, bottom - heading["box"][1])
            column = sorted((line for line in variant if line is not heading and line["box"][1] >= bottom - height / 3
                             and abs(line["box"][0] - left) <= 2 * height), key=lambda line: line["box"][1])
            body = []
            for line in column:
                text = line["text"].strip()
                if line["box"][1] - bottom > 3 * height or re.sub(r"[\s:：]", "", text) in headings:
                    break
                if text.startswith(("*", "※")):
                    if label != "신청 방법" or not body:
                        break
                    bottom = line["box"][3]
                    continue
                body.append(line)
                bottom = line["box"][3]
                if len(body) == 6:
                    break
            if body:
                yield label, heading, body


def pdf_image_units(data, locations, limit):
    import pypdfium2

    with pypdfium2.PdfDocument(data) as document:
        pages = sorted({int(match[1]) for item in locations if (match := re.fullmatch(r"page:(\d+)", item))})
        for number in pages[:min(config.OCR_MAX_PDF_PAGES, limit)]:
            if not 1 <= number <= len(document):
                continue
            page = document[number - 1]
            try:
                width, height = page.get_size()
                if width <= 0 or height <= 0:
                    raise OCRError("INVALID_PDF_PAGE_SIZE")
                scale = min(200 / 72, 2400 / max(width, height), (config.OCR_MAX_PIXELS / (width * height)) ** .5 * .98)
                bitmap = page.render(scale=scale)
                try:
                    raster = png(bitmap.to_pil().convert("RGB"))
                finally:
                    bitmap.close()
                yield f"page:{number}", raster
            finally:
                page.close()


def hwpx_image_units(data, locations, limit):
    from pathlib import PurePosixPath
    import zipfile
    from defusedxml.ElementTree import fromstring
    from .attachment_parser import checked_zip_members

    def xml(raw):
        return fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        paths = checked_zip_members(archive)
        manifest = {}
        if "Contents/content.hpf" in paths:
            for item in xml(archive.read("Contents/content.hpf")).iter():
                if item.tag.rsplit("}", 1)[-1] == "item":
                    href = item.get("href", "")
                    for name in (href, "Contents/" + href):
                        if name.startswith(("BinData/", "Contents/BinData/")) and name in paths:
                            manifest[item.get("id")] = name
        found = 0
        if not manifest:
            return
        for section in locations[:config.ATTACHMENT_MAX_PAGES]:
            if not re.fullmatch(r"section\d+", section):
                continue
            path = f"Contents/{section}.xml"
            if path not in paths:
                continue
            root = xml(archive.read(path))
            for index, picture in enumerate((node for node in root.iter()
                                            if node.tag.rsplit("}", 1)[-1] == "pic"), 1):
                for node in picture.iter():
                    reference = next((value for key, value in node.attrib.items()
                                      if key.rsplit("}", 1)[-1] == "binaryItemIDRef"), None)
                    asset = manifest.get(reference)
                    if asset is None:
                        continue
                    location = f"{section}:picture:{index}:{PurePosixPath(asset).name}"
                    if archive.getinfo(asset).file_size > config.OCR_MAX_BYTES:
                        yield location, None
                    else:
                        yield location, archive.read(asset)
                    found += 1
                    break
                if found >= limit:
                    return


def hwp_image_units(data, locations, limit):
    import olefile
    import struct
    import zlib

    with olefile.OleFileIO(io.BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as ole:
        if not ole.exists("FileHeader") or ole.get_size("FileHeader") > 4096:
            raise OCRError("UNSUPPORTED_HWP_IMAGE")
        header = ole.openstream("FileHeader").read()
        if len(header) < 40 or header[:32].rstrip(b"\0") != b"HWP Document File" or header[35] != 5:
            raise OCRError("UNSUPPORTED_HWP_IMAGE")
        flags = struct.unpack_from("<I", header, 36)[0]
        if flags & (2 | 4 | 16 | 256 | 1024):
            raise OCRError("PROTECTED_HWP_IMAGE")
        paths = sorted(path for path in ole.listdir() if len(path) == 2 and path[0] == "BinData")
        for path in paths[:limit]:
            label = "/".join(path)
            if ole.get_size(path) > config.OCR_MAX_BYTES:
                yield label, None
                continue
            raw = ole.openstream(path).read()
            try:
                image_format(raw)
            except OCRError:
                if flags & 1:
                    try:
                        decoder = zlib.decompressobj(-15)
                        decoded = decoder.decompress(raw, config.OCR_MAX_BYTES + 1)
                        raw = decoded if decoder.eof and len(decoded) <= config.OCR_MAX_BYTES else None
                    except zlib.error:
                        raw = None
                else:
                    raw = None
            if raw:
                try:
                    image_format(raw)
                except OCRError:
                    raw = None
            yield label, raw


def extract_rasters(data, kind, locations, limit):
    extractor = {"PDF": pdf_image_units, "HWPX": hwpx_image_units, "HWP": hwp_image_units}.get(kind)
    if not extractor:
        raise OCRError("UNSUPPORTED_DOCUMENT_IMAGES")
    return list(extractor(data, locations, limit))


def raster_worker():
    import base64
    import sys
    if sys.platform.startswith("linux"):
        import resource
        memory = 768 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    kind, locations, limit = json.loads(sys.argv[2])
    try:
        data = sys.stdin.buffer.read(config.ATTACHMENT_MAX_BYTES + 1)
        if len(data) > config.ATTACHMENT_MAX_BYTES:
            raise OCRError("DOCUMENT_SIZE_LIMIT")
        raw = extract_rasters(data, kind, locations, limit)
        units, total = [], 0
        for location, image in raw:
            size = len(image) if image else 0
            total += size
            units.append([location, base64.b64encode(image).decode() if image and total <= 12 * 1024 * 1024 else None])
        reply = {"units": units}
    except (OCRError, AttachmentError) as error:
        reply = {"error": str(error)}
    except Exception:
        reply = {"error": "DOCUMENT_RASTER_FAILED"}
    sys.stdout.buffer.write(json.dumps(reply).encode())


def isolated_rasters(data, kind, locations, limit):
    import base64
    import sys
    try:
        result = subprocess.run(
            [sys.executable, "-m", "crawler_utils.ocr_parser", "--rasters", json.dumps([kind, locations, limit])],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
            timeout=min(config.OCR_TIMEOUT, config.ATTACHMENT_PARSE_TIMEOUT),
            cwd=Path(__file__).resolve().parents[1],
        )
        decoded = json.loads(result.stdout)
        if "error" in decoded:
            raise OCRError(decoded["error"])
        return [(location, base64.b64decode(encoded) if encoded else None) for location, encoded in decoded["units"]]
    except subprocess.TimeoutExpired:
        raise OCRError("DOCUMENT_RASTER_TIMEOUT") from None
    except OCRError:
        raise
    except (KeyError, OSError, ValueError):
        raise OCRError("DOCUMENT_RASTER_FAILED") from None


class BoundedCache:
    def __init__(self):
        self.items = OrderedDict()
        self.weight = 0

    def get(self, key):
        if key in self.items:
            self.items.move_to_end(key)
            return self.items[key][0]
        return None

    def put(self, key, value, weight):
        if weight > config.OCR_CACHE_BYTES:
            return
        if key in self.items:
            self.weight -= self.items.pop(key)[1]
        while self.items and self.weight + weight > config.OCR_CACHE_BYTES:
            self.weight -= self.items.popitem(last=False)[1][1]
        self.items[key] = (value, weight)
        self.weight += weight


class OCRReader:
    def __init__(self, engine=None, opener=None, rasterizer=None):
        self.engine = engine or Tesseract()
        self.opener = opener or open_public
        self.rasterizer = rasterizer or isolated_rasters
        self.cache = BoundedCache()
        self.document_cache = BoundedCache()
        self.disk_path = None
        self.seed = {}

    def seed_from_evidence(self, records):
        if self.disk_path is None:
            return
        seed = {}
        for record in records:
            ocr = (record["evidence"] or {}).get("ocr") or {}
            by_image = defaultdict(dict)
            for group in (ocr.get("sources") or {}).values():
                for line in [*group.get("excerpts", []), *group.get("rejected", [])]:
                    if all(key in line for key in ("variant","block","paragraph","line","text","box","confidence","min_confidence")):
                        by_image[group.get("image")][(line["variant"],line["block"],line["paragraph"],line["line"])] = line
            for index, image in enumerate(ocr.get("images") or [],1):
                if image.get("hash") and image.get("engine") and image.get("qr"):
                    seed[image["hash"]] = {"hash":image["hash"],"engine":image["engine"],
                        "steps":image.get("steps",[]),"qr":image["qr"],"lines":list(by_image[index].values()),
                        "previously_parsed":image.get("status")=="PARSED",
                        "coordinate_basis":image.get("coordinate_basis","ocr_preprocessed_pixels")}
        self.seed = seed

    def disk_result(self, digest, result=None):
        if self.disk_path is None:
            return None
        try:
            self.disk_path.parent.mkdir(parents=True,exist_ok=True)
            with closing(sqlite3.connect(self.disk_path,timeout=5)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS image_results (hash TEXT PRIMARY KEY, data TEXT)")
                if result is not None:
                    db.execute("INSERT OR IGNORE INTO image_results VALUES (?,?)",(digest,json.dumps(result,ensure_ascii=False)))
                    return None
                row=db.execute("SELECT data FROM image_results WHERE hash=?",(digest,)).fetchone()
                return json.loads(row[0]) if row else None
        except (sqlite3.Error,OSError,ValueError):
            raise OCRError("OCR_CACHE_UNAVAILABLE") from None

    def read(self, data):
        started = time.monotonic()
        deadline = started + config.OCR_TIMEOUT
        if not ENGINE_LOCK.acquire(timeout=config.OCR_TIMEOUT):
            raise OCRError("OCR_TIMEOUT")
        try:
            digest = sha256(data).hexdigest()
            saved = self.disk_result(digest) or self.seed.get(digest)
            if saved is not None:
                if "error" in saved:
                    raise OCRError(saved["error"])
                return {**saved,"cache_hit":True,"seconds":round(time.monotonic()-started,3)}
            identity = self.engine.identity()
            try:
                qr_version = importlib.metadata.version("zxing-cpp")
            except importlib.metadata.PackageNotFoundError:
                qr_version = None
            key = (PARSER_VERSION, digest, json.dumps(identity, sort_keys=True), qr_version,
                   config.OCR_MAX_BYTES, config.OCR_MAX_PIXELS)
            cached = self.cache.get(key)
            if cached is not None:
                return {**cached, "cache_hit": True, "seconds": round(time.monotonic() - started, 3)}
            try:
                if isinstance(self.engine, Tesseract):
                    lines, steps, qr = isolated_image(data, self.engine, identity, deadline)
                else:
                    lines, steps, qr = recognize_pixels(data, self.engine, deadline)
            except OCRError as error:
                self.disk_result(digest,{"error":str(error)})
                raise
            result = {"hash": digest, "engine": identity, "steps": steps, "lines": lines, "qr": qr,
                      "coordinate_basis": "ocr_preprocessed_pixels", "cache_hit": False,
                      "seconds": round(time.monotonic() - started, 3)}
            self.disk_result(digest,result)
            if lines or qr["candidates"]:
                self.cache.put(key, result, len(json.dumps(result, ensure_ascii=False).encode("utf-8")))
            return result
        finally:
            ENGINE_LOCK.release()


def recognize_pixels(data, engine, deadline):
    image, steps = prepare_image(data)
    lines, steps = engine.recognize(image, steps, deadline)
    if time.monotonic() >= deadline:
        raise OCRError("OCR_TIMEOUT")
    return lines, steps, scan_qr(image, lines)


def isolated_image(data, engine, identity, deadline):
    if len(data) > config.OCR_MAX_BYTES:
        raise OCRError("IMAGE_SIZE_LIMIT")
    remaining = deadline - time.monotonic()
    if remaining <= 1:
        raise OCRError("OCR_TIMEOUT")
    args = [remaining - 1, config.OCR_MAX_BYTES, config.OCR_MAX_PIXELS, engine.executable, identity]
    try:
        result = subprocess.run(
            [sys.executable, "-m", "crawler_utils.ocr_parser", "--image", json.dumps(args)],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
            timeout=remaining, cwd=Path(__file__).resolve().parents[1],
        )
        message = json.loads(result.stdout)
        if "error" in message:
            raise OCRError(message["error"])
        return message["result"]
    except subprocess.TimeoutExpired:
        raise OCRError("OCR_TIMEOUT") from None
    except OCRError:
        raise
    except (KeyError, OSError, ValueError):
        raise OCRError("OCR_WORKER_FAILED") from None


def image_worker():
    if sys.platform.startswith("linux"):
        import resource
        memory = 768 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    seconds, config.OCR_MAX_BYTES, config.OCR_MAX_PIXELS, executable, identity = json.loads(sys.argv[2])
    engine = Tesseract()
    engine.executable = executable
    engine._identity = identity
    try:
        data = sys.stdin.buffer.read(config.OCR_MAX_BYTES + 1)
        result = recognize_pixels(data, engine, time.monotonic() + seconds)
        message = {"result": result}
    except OCRError as error:
        message = {"error": str(error)}
    except MemoryError:
        message = {"error": "OCR_MEMORY_LIMIT"}
    sys.stdout.buffer.write(json.dumps(message, ensure_ascii=False).encode("utf-8"))


DEFAULT_READER = OCRReader()


class OCRBatch:
    """One notice's image budget, provenance and OCR-derived extractor inputs."""

    def __init__(self, enabled=None, reader=None, *, deduplicate=False, track_posters=False):
        self.enabled = os.environ.get("SUON_OCR") == "1" if enabled is None else enabled
        self.reader = reader or DEFAULT_READER
        self.images = []
        self.sources = {}
        self.reasons = []
        self.dates = []
        self.facts = []
        self.standing = []
        self.attempted = 0
        self.urls_seen = set()
        self.image_digests = set() if deduplicate else None
        self.track_posters = track_posters

    def failure(self, source, reason):
        self.images.append({**source, "status": "FAILED", "error": reason})
        self.reasons.append(reason)

    def available(self):
        self.reader.engine.identity()

    def urls(self, candidates, *, request_headers=None):
        for item in candidates:
            if item.url and item.url in self.urls_seen:
                continue
            if item.url:
                self.urls_seen.add(item.url)
            source = {"url": item.url, "reason": item.reason}
            if item.inline is not None:
                source["inline"] = True
            if not self.enabled:
                self.images.append({**source, "status": "DISABLED"})
                continue
            if item.error:
                self.failure(source, item.error)
                continue
            if self.attempted >= config.OCR_MAX_IMAGES:
                self.failure(source, "OCR_IMAGE_LIMIT")
                if self.image_digests is not None:
                    continue
                break
            self.attempted += 1
            try:
                self.available()
                if item.inline is not None:
                    data, content_type = inline_image(item.inline)
                else:
                    extra_headers = request_headers(item.url) if request_headers else {}
                    data, headers = download(
                        item.url, extra_headers, self.reader.opener, metadata=source, max_bytes=config.OCR_MAX_BYTES,
                    )
                    if extra_headers and len(data or b"") <= 3 * 1024 * 1024:
                        source["inline"] = True
                    content_type = next((value for key, value in headers.items() if key.lower() == "content-type"), "")
                if not data or content_type.lower().startswith(("text/", "application/xhtml")):
                    raise OCRError("IMAGE_TYPE_MISMATCH")
                expected = IMAGE_MIME.get(content_type.lower().split(";", 1)[0].strip())
                if expected and expected != image_format(data):
                    raise OCRError("IMAGE_TYPE_MISMATCH")
                self.analyze(data, source)
            except (AttachmentError, OCRError) as error:
                self.failure(source, str(error))
            except (TimeoutError, urllib3.exceptions.TimeoutError):
                self.failure(source, "IMAGE_DOWNLOAD_TIMEOUT")
            except (OSError, urllib3.exceptions.HTTPError):
                self.failure(source, "IMAGE_DOWNLOAD_FAILED")

    def needs_document(self, digest, result):
        if not self.enabled or not result["ocr"] or self.attempted >= config.OCR_MAX_IMAGES:
            return False
        try:
            self.available()
        except OCRError:
            return False
        return self.reader.document_cache.get(self.raster_key(digest)) is None

    def raster_key(self, digest):
        return (PARSER_VERSION, digest, config.OCR_MAX_IMAGES - self.attempted,
                config.OCR_MAX_PDF_PAGES, config.OCR_MAX_PIXELS)

    def document(self, metadata, result, raw):
        source = {"attachment": metadata["filename"], "url": metadata["url"], "attachment_sha256": metadata["sha256"]}
        if not self.enabled:
            self.images.append({**source, "status": "DISABLED", "locations": result["ocr"]})
            return
        if self.attempted >= config.OCR_MAX_IMAGES:
            self.failure(source, "OCR_IMAGE_LIMIT")
            return
        try:
            self.available()
            key = self.raster_key(metadata["sha256"])
            units = self.reader.document_cache.get(key)
            if units is None:
                if raw is None:
                    raise OCRError(metadata.get("ocr_refresh_error") or "OCR_DOCUMENT_BYTES_UNAVAILABLE")
                units = self.reader.rasterizer(raw, metadata["format"], result["ocr"],
                                               config.OCR_MAX_IMAGES - self.attempted)
                if units:
                    self.reader.document_cache.put(key, units, sum(len(data or b"") + len(loc) for loc, data in units))
            if not units:
                raise OCRError("UNSUPPORTED_HWP_IMAGE" if metadata["format"] == "HWP" else "UNRESOLVED_DOCUMENT_IMAGES")
            if metadata["format"] == "PDF" and len(result["ocr"]) > min(
                config.OCR_MAX_IMAGES - self.attempted, config.OCR_MAX_PDF_PAGES,
            ):
                self.reasons.append("OCR_PDF_PAGE_LIMIT")
            for location, data in units:
                if self.attempted >= config.OCR_MAX_IMAGES:
                    self.failure(source, "OCR_IMAGE_LIMIT")
                    break
                self.attempted += 1
                if not data:
                    self.failure({**source, "location": location}, "UNSUPPORTED_OR_OVERSIZE_DOCUMENT_IMAGE")
                    continue
                self.analyze(data, {**source, "location": location})
        except OCRError as error:
            self.failure(source, str(error))

    def analyze(self, data, source):
        try:
            digest = sha256(data).hexdigest()
            source = {**source, "format": image_format(data), "bytes": len(data), "hash":digest}
            if self.image_digests is not None:
                if digest in self.image_digests:
                    self.images.append({**source, "hash": digest, "status": "DUPLICATE"})
                    return
                self.image_digests.add(digest)
            result = self.reader.read(data)
        except OCRError as error:
            self.failure(source, str(error))
            return
        entry = {**source, **{key: result[key] for key in ("hash", "engine", "steps", "qr", "cache_hit", "seconds",
                                                              "coordinate_basis")}}
        if self.track_posters and source.get("inline") and source["format"] in {"PNG", "JPEG", "GIF", "WEBP"}:
            entry["inline_poster"] = f"data:image/{source['format'].lower()};base64," + base64.b64encode(data).decode("ascii")
        if not result["lines"] and not result["qr"]["candidates"] and not result.get("previously_parsed"):
            self.failure(entry, "OCR_NO_TEXT")
            return
        entry["status"] = "PARSED" if result["lines"] or result.get("previously_parsed") else "QR_ONLY"
        self.images.append(entry)
        if result["qr"]["status"] in {"QR_ENGINE_UNAVAILABLE", "QR_SCAN_FAILED"}:
            self.reasons.append(result["qr"]["status"])
        if any(item["kind"] in {"UNSUPPORTED_SCHEME", "UNSAFE_URL", "SENSITIVE_URL"}
               for item in result["qr"]["candidates"]):
            self.reasons.append("OCR_QR_URL_REJECTED")

        chunks = defaultdict(list)
        def safe_text_link(match):
            if "url" in qr_candidate(match[0].rstrip(".,)")):
                return match[0]
            self.reasons.append("OCR_TEXT_URL_REJECTED")
            return "[link omitted]"

        safe_lines = [{**line, "text": URL_TEXT.sub(safe_text_link, line["text"])} for line in result["lines"]]
        for line in safe_lines:
            chunks[(line["variant"], line["block"], line["paragraph"])].append(line)
        for lines in chunks.values():
            key = f"ocr:{len(self.images)}:{lines[0]['variant']}:{lines[0]['line']}"
            # Blank barriers preserve boundaries even if one line is unsafe for extraction.
            filtered = []
            rejected = []
            for line in lines:
                reason = numeric_reason(line)
                if reason:
                    self.reasons.append(reason)
                    rejected.append({**line, "reason": reason})
                    filtered.append("")
                else:
                    filtered.append(restore_label_spacing(line["text"]) if line["confidence"] >= 55 else "")
            dates, facts = [], []
            start = 0
            # Extract independently across rejection barriers to avoid joining two unrelated clauses.
            for end, text in enumerate([*filtered, ""]):
                if text:
                    continue
                segment = filtered[start:end]
                if segment:
                    dates.extend(extract_schedule_text(segment, key))
                    facts.extend(labelled_facts("\n".join(segment), key))
                start = end + 1
            standing = [line for line in filtered if STANDING_WINDOW.search(line)]
            if dates or facts or rejected or standing:
                # Emit only short source excerpts for fields that were observed.
                excerpts = [line for line in lines if any(
                    line["text"] in candidate.raw or candidate.raw in line["text"]
                    or restore_label_spacing(line["text"]) in candidate.raw
                    for candidate in [*dates, *facts]
                ) or STANDING_WINDOW.search(line["text"])][:15]
                self.sources[key] = {"image": len(self.images), "sha256": result["hash"], "excerpts": excerpts,
                                     "rejected": rejected[:10]}
                self.dates.extend(dates)
                self.facts.extend(facts)
                self.standing.extend({"source": key, "raw": line} for line in standing)

        if source.get("reason") in {"career_detail_poster", "board_detail_poster", "board_representative_image"}:
            for label, heading, body in poster_sections(safe_lines):
                key = f"ocr:{len(self.images)}:{heading['variant']}:{heading['line']}:section"
                text = " ".join(line["text"].strip() for line in body)
                combined = f"{label}: {text}"
                dates = list(extract_schedule_text([combined], key))
                if STANDING_WINDOW.fullmatch(combined):
                    self.standing.append({"source": key, "raw": combined})
                elif not dates and (field := field_for(label)):
                    parts = re.split(r"\s+(?=\d+[.)]\s*\S)", text) if field in {"benefits", "requirements"} else [text]
                    self.facts.extend(Fact(field, label, item, key, "poster_heading_block") for item in parts)
                elif not dates:
                    continue
                self.dates.extend(dates)
                self.sources[key] = {"image": len(self.images), "sha256": result["hash"],
                                     "excerpts": [heading, *body], "rejected": []}

    def merge(self, schedule):
        if self.track_posters:
            candidates = [image for image in self.images if image.get("reason") in {
                "board_detail_poster", "board_representative_image", "career_detail_poster",
            }]
            collected = sum(image.get("status") in {"PARSED", "QR_ONLY"} or image.get("error") == "OCR_NO_TEXT"
                            for image in candidates)
            failures = sum(image.get("status") == "FAILED" and image.get("error") != "OCR_NO_TEXT"
                           for image in candidates)
            status = ("NO_POSTER" if not candidates else "NOT_CHECKED" if not self.enabled
                      else "PARTIAL" if collected and failures else "FOUND" if collected else "FAILED")
            schedule["evidence"]["poster_collection"] = {"status": status, "collected": collected, "failed": failures}
        if not self.images:
            return
        schedule["evidence"]["ocr"] = {"images": self.images, "sources": self.sources,
                                       "engine_confidence_is_probability": False}
        if self.dates or self.facts:
            self.reasons.append("OCR_CANDIDATES_REVIEW")
        schedule["review_reasons"] = list(dict.fromkeys([*schedule["review_reasons"], *self.reasons]))
        if any(image["status"] in {"PARSED", "QR_ONLY"} for image in self.images):
            schedule["extraction_method"] = list(dict.fromkeys([*(schedule.get("extraction_method") or []), "local_ocr"]))
        evidence = schedule["evidence"]["schedule"]
        if schedule["recruitment_status"] in {"OPEN", "ALWAYS_OPEN", "FIRST_COME"}:
            for bound in ("start", "end"):
                selected = schedule.get(f"apply_{bound}")
                if selected and not any(
                    candidate[bound] == selected and not candidate["source"].startswith("ocr:")
                    for candidate in evidence["candidates"].get("apply", [])
                ):
                    schedule["recruitment_status"] = "UNKNOWN"
                    schedule["status"] = legacy_status("UNKNOWN")
                    evidence["recruitment_status"] = {"value": "UNKNOWN", "source": "ocr_only_date"}
                    break

    def check_qr(self, record):
        link = record.get("application_url")
        if link and any(item.get("url") != link for image in self.images
                        for item in image.get("qr", {}).get("candidates", []) if item["kind"] == "APPLICATION_CANDIDATE"):
            record["review_reasons"] = list(dict.fromkeys([*record["review_reasons"], "OCR_QR_APPLICATION_CONFLICT"]))
            if "ocr" in record["evidence"]:
                record["evidence"]["ocr"]["qr_application_conflict"] = True


if __name__ == "__main__":
    if sys.argv[1:2] == ["--rasters"]:
        raster_worker()
    elif sys.argv[1:2] == ["--image"]:
        image_worker()
