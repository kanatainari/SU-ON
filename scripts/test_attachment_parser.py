import io
import struct
import subprocess
import json
from contextlib import ExitStack
import unittest
from datetime import date
from unittest.mock import MagicMock, patch
import zipfile

from bs4 import BeautifulSoup
import urllib3

from crawler_utils import attachment_parser as parser
from crawler_utils.date_parser import build_schedule
from crawler_utils.info_extractor import Fact, annotate_information
from crawler_utils.normalizer import normalize_program
from scripts.evaluate_attachments import evaluate_inventory
from scripts import test_crawlers as fixtures


PAGE = "https://www.suwon.ac.kr/index.html?act=view"
DOWNLOAD = "https://www.suwon.ac.kr/files/program.pdf"
SECTION = "http://www.hancom.co.kr/hwpml/2011/section"
PARAGRAPH = "http://www.hancom.co.kr/hwpml/2011/paragraph"


def zip_document(body, extra=None, headers=""):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Contents/section0.xml", headers + f'<hs:sec xmlns:hs="{SECTION}" xmlns:hp="{PARAGRAPH}">{body}</hs:sec>')
        for path, content in (extra or {}).items():
            archive.writestr(path, content)
    return data.getvalue()


def pdf_document(content, *, image=False, encrypted=False):
    stream = content.encode("ascii")
    resources = "/Font << /F1 4 0 R >>" + (" /XObject << /I 6 0 R >>" if image else "")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << {resources} >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    if image:
        objects.append(b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Length 3 >>\nstream\nabc\nendstream")
    trailer = ""
    if encrypted:
        objects.append(b"<< /Filter /Standard /V 1 /R 2 /Length 40 /O <" + b"11" * 32
                       + b"> /U <" + b"22" * 32 + b"> /P -4 >>")
        trailer = f" /Encrypt {len(objects)} 0 R /ID [<01020304><01020304>]"
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, value in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{index} 0 obj\n".encode() + value + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        data.extend(f"{offset:010} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R{trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


def hwp_document(text, *, version=5, flags=0):
    """Minimal OLE compound file test fixture with uncompressed HWP 5 records."""
    end, free, fat_sector = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
    header = bytearray(512)
    header[:8] = parser.OLE_MAGIC
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<9I", header, 40, 0, 1, 1, 0, 4096, end, 0, end, 0)
    struct.pack_into("<109I", header, 76, 0, *([free] * 108))
    fat = [fat_sector, end, *range(3, 10), end, *range(11, 18), end]
    fat += [free] * (128 - len(fat))

    def directory(name, kind, *, left=free, child=free, sector=end, size=0):
        entry = bytearray(128)
        raw = name.encode("utf-16-le") + b"\0\0"
        entry[:len(raw)] = raw
        struct.pack_into("<HBBIII", entry, 64, len(raw), kind, 1, left, free, child)
        struct.pack_into("<IQ", entry, 116, sector, size)
        return entry

    indexes = (directory("Root Entry", 5, child=1)
               + directory("FileHeader", 2, left=2, sector=2, size=4096)
               + directory("BodyText", 1, child=3)
               + directory("Section0", 2, sector=10, size=4096))
    file_header = bytearray(4096)
    file_header[:17] = b"HWP Document File"
    file_header[35] = version
    struct.pack_into("<I", file_header, 36, flags)
    raw = text.encode("utf-16-le")
    remaining = 4096 - len(raw) - 8
    body = struct.pack("<I", 67 | len(raw) << 20) + raw + struct.pack("<I", 66 | remaining << 20)
    return header + struct.pack("<128I", *fat) + indexes + file_header + body + bytes(remaining)


def response(data=b"", headers=None, status=200):
    return urllib3.response.HTTPResponse(
        body=io.BytesIO(data), headers=headers or {}, status=status, preload_content=False,
    ), MagicMock()


class AttachmentTests(unittest.TestCase):
    def test_pdf_text_table_and_page_locator(self):
        grid = ("100 600 m 300 600 l S 100 630 m 300 630 l S 100 660 m 300 660 l S "
                "100 600 m 100 660 l S 200 600 m 200 660 l S 300 600 m 300 660 l S ")
        content = grid + "".join(f"BT /F1 12 Tf {x} {y} Td ({text}) Tj ET "
                                 for x, y, text in [(110, 642, "Capacity"), (210, 642, "30"),
                                                    (110, 612, "Location"), (210, 612, "Room 2")])
        document = parser.parse_isolated(pdf_document(content), "PDF")
        first = document["blocks"][0]
        self.assertEqual(first["location"], "page:1")
        self.assertIn("Capacity", first["text"])
        self.assertEqual(first["rows"][0], [["Capacity", "30"], ["Location", "Room 2"]])

    def test_pdf_scan_and_mixed_text_needs_ocr(self):
        image = "q 400 0 0 400 0 0 cm /I Do Q "
        scan = parser.parse_document(pdf_document(image, image=True), "PDF")
        mixed = parser.parse_document(pdf_document(image + "BT /F1 12 Tf 40 700 Td (Text) Tj ET", image=True), "PDF")
        self.assertEqual(scan["ocr"], ["page:1"])
        self.assertEqual(scan["blocks"][0]["text"], "")
        self.assertIn("Text", mixed["blocks"][0]["text"])
        self.assertEqual(mixed["ocr"], ["page:1"])

    def test_encrypted_pdf_and_invalid_document(self):
        with self.assertRaisesRegex(parser.AttachmentError, "ENCRYPTED_PDF"):
            parser.parse_document(pdf_document("", encrypted=True), "PDF")
        with self.assertRaisesRegex(parser.AttachmentError, "DAMAGED_PDF"):
            parser.parse_document(b"%PDF-1.4", "PDF")
        with self.assertRaisesRegex(parser.AttachmentError, "UNSUPPORTED_FILE_SIGNATURE"):
            parser.sniff_format(b"<html>login</html>", "file.pdf", {})
        with self.assertRaisesRegex(parser.AttachmentError, "FILE_TYPE_MISMATCH"):
            parser.sniff_format(b"%PDF-1.4", "file.hwp", {})

    def test_hwp_reads_real_ole_container_and_rejects_protection(self):
        valid = parser.parse_document(hwp_document("모집 대상: 대학생"), "HWP")
        self.assertEqual(valid["blocks"][0]["text"], "모집 대상: 대학생")
        for kwargs, reason in [
            ({"version": 4}, "UNSUPPORTED_HWP_VERSION"), ({"flags": 2}, "ENCRYPTED_HWP"),
            ({"flags": 4}, "DISTRIBUTION_HWP"),
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(parser.AttachmentError, reason):
                parser.parse_document(hwp_document("모집 안내", **kwargs), "HWP")

    def test_hwpx_paragraphs_table_links_and_image(self):
        data = zip_document(
            '<hp:p><hp:run><hp:t>프로그램 안내</hp:t><hp:tbl><hp:tr>'
            '<hp:tc><hp:p><hp:run><hp:t>정원</hp:t></hp:run></hp:p></hp:tc>'
            '<hp:tc><hp:p><hp:run><hp:t>총 30명</hp:t></hp:run></hp:p></hp:tc>'
            '</hp:tr></hp:tbl><hp:pic/></hp:run></hp:p>'
            '<hp:p><hp:hyperlink href="https://example.org/apply"><hp:t>신청하기</hp:t></hp:hyperlink></hp:p>',
            {"Contents/header.xml": "<ignored>metadata</ignored>"},
        )
        result = parser.parse_isolated(data, "HWPX")
        self.assertEqual(result["blocks"][0]["text"], "프로그램 안내")
        self.assertEqual(result["blocks"][0]["rows"], [[["정원", "총 30명"]]])
        self.assertEqual(result["blocks"][1]["links"][0]["url"], "https://example.org/apply")
        self.assertEqual(result["ocr"], ["section0"])

    def test_hwpx_rejects_unsafe_archive_and_xml(self):
        for raw, reason in [
            (zip_document("", {"../outside.txt": "synthetic"}), "UNSAFE_ZIP_PATH"),
            (zip_document("", {"extra.txt": "a" * 200_000}), "ZIP_EXPANSION_LIMIT"),
            (zip_document("", headers="<!DOCTYPE sec []>"), "UNSAFE_XML"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(parser.AttachmentError, reason):
                parser.parse_document(raw, "HWPX")
        with self.assertRaisesRegex(parser.AttachmentError, "DAMAGED_HWPX"):
            parser.parse_document(b"PK\x03\x04broken", "HWPX")

    def test_discovery_relative_unknown_extension_duplicate_and_form(self):
        html = BeautifulSoup(
            '<a href="/download?id=3">../원서.PDF</a><a href="/download?id=3#copy">원서.pdf</a>'
            '<a href="#" onclick="return submitForm(this,\'down\',7,\'\')">양식.hwp</a>', "html.parser",
        )
        actual = parser.discover_attachments(html, PAGE)
        self.assertEqual(len(actual), 2)
        self.assertEqual(actual[0], parser.Attachment("https://www.suwon.ac.kr/download?id=3", "원서.PDF"))
        self.assertEqual(actual[1].reason, "FORM_DOWNLOAD_UNSUPPORTED")
        self.assertEqual(parser.safe_filename("..%5C..%5Cprogram.pdf"), "program.pdf")

    def test_url_policy_real_resolver_and_redirect_validation(self):
        for url in ("file:///private/document.pdf", "http://localhost/a.pdf",
                    "https://www.suwon.ac.kr/a.pdf?access_token=fixture"):
            with self.subTest(url=url), self.assertRaises(parser.AttachmentError):
                parser.normalize_url(url)
        private = [(0, 0, 0, "", ("127.0.0.1", 443))]
        with patch.object(parser.socket, "getaddrinfo", return_value=private), self.assertRaisesRegex(
            parser.AttachmentError, "NON_PUBLIC_ADDRESS",
        ):
            parser.public_address("www.suwon.ac.kr", 443)
        opener = MagicMock(return_value=response(headers={"Location": "http://localhost/a.pdf"}, status=302))
        metadata, _ = parser.AttachmentReader(opener=opener).get(parser.Attachment(DOWNLOAD, "a.pdf"))
        self.assertEqual(metadata["error"], "HOST_NOT_ALLOWED")
        self.assertEqual(opener.call_count, 1)

    def test_timeout_size_and_notice_limit(self):
        timeout = MagicMock(side_effect=urllib3.exceptions.ReadTimeoutError(None, DOWNLOAD, "timeout"))
        result, _ = parser.AttachmentReader(opener=timeout).get(parser.Attachment(DOWNLOAD, "a.pdf"))
        self.assertEqual(result["error"], "DOWNLOAD_TIMEOUT")
        for headers in ({}, {"Content-Length": "9000"}):
            opener = MagicMock(return_value=response(b"0123456789", headers))
            with patch.object(parser.config, "ATTACHMENT_MAX_BYTES", 5):
                value, _ = parser.AttachmentReader(opener=opener).get(parser.Attachment(DOWNLOAD, "a.pdf"))
            self.assertEqual(value["error"], "FILE_TOO_LARGE")
        reader = MagicMock()
        reader.get.return_value = ({"error": "HTTP_404", "status": "FAILED", "warnings": [], "sha256": None,
                                    "ocr_required": False, "method": None}, None)
        packet, _, _ = parser.enrich_attachments(
            [parser.Attachment(f"{DOWNLOAD}?id={i}", "a.pdf") for i in range(6)], reader,
        )
        self.assertEqual(reader.get.call_count, 5)
        self.assertEqual(packet["attachments"][-1]["error"], "ATTACHMENT_LIMIT")
        with patch.object(parser.subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 1)):
            with self.assertRaisesRegex(parser.AttachmentError, "PARSER_TIMEOUT"):
                parser.parse_isolated(b"fixture", "PDF")

    def test_filename_and_format_from_extensionless_response(self):
        payload = pdf_document("BT /F1 12 Tf 40 700 Td (Text) Tj ET")
        headers = {"Content-Type": "application/pdf", "Content-Disposition": "attachment; filename=program.pdf"}
        reader = parser.AttachmentReader(MagicMock(return_value=response(payload, headers)), parser.parse_document)
        info, data = reader.get(parser.Attachment(DOWNLOAD.replace(".pdf", "?id=1"), "download"))
        self.assertEqual((info["filename"], info["format"], info["status"]), ("program.pdf", "PDF", "PARSED"))
        self.assertTrue(data["blocks"][0]["text"])

    def test_cache_by_hash_revalidation_and_content_change(self):
        first, second = b"%PDF-first", b"%PDF-second"
        opener = MagicMock(side_effect=[
            response(first, {"ETag": '"first"'}), response(first),
            response(status=304), response(second, {"ETag": '"second"'}),
        ])
        analyze = MagicMock(return_value={"blocks": [parser.block("page:1", "Text")], "ocr": [], "warnings": []})
        reader = parser.AttachmentReader(opener, analyze)
        a = parser.Attachment(DOWNLOAD, "a.pdf")
        b = parser.Attachment(DOWNLOAD + "?id=2", "b.pdf")
        before, _ = reader.get(a)
        reader.get(a)
        reader.get(b)
        self.assertEqual(analyze.call_count, 1)
        with patch.object(parser.config, "ATTACHMENT_CACHE_TTL", 0):
            again, _ = reader.get(a)
            changed, _ = reader.get(a)
        self.assertEqual(before["sha256"], again["sha256"])
        self.assertNotEqual(changed["sha256"], before["sha256"])
        self.assertEqual(analyze.call_count, 2)
        self.assertEqual(opener.call_args_list[2].args[1]["If-None-Match"], '"first"')

    def test_merges_html_and_document_evidence_without_losing_html(self):
        data = zip_document('<hp:p><hp:t>정원: 총 30명</hp:t></hp:p><hp:p><hp:t>신청 기간: 2026-11-20 ~ 2026-12-10</hp:t></hp:p>')
        good = parser.Attachment(DOWNLOAD.replace(".pdf", ".hwpx"), "a.hwpx")
        denied = parser.Attachment(None, "b.hwp", "FORM_DOWNLOAD_UNSUPPORTED")
        reader = parser.AttachmentReader(MagicMock(return_value=response(data)), parser.parse_document)
        packet, dates, facts = parser.enrich_attachments([good, denied], reader)
        schedule = build_schedule(dates)
        parser.merge_attachment_packet(schedule, packet)
        record = {"notice_id": "suwon_42", "title": "프로그램", "site": "통합공지", "link": PAGE, **schedule}
        annotate_information(record, [*facts, Fact("location", "장소", "학생회관", "detail", "html_structure"),
                                      Fact("capacity", "정원", "총 25명", "detail", "html_structure")])
        model = normalize_program(record).program
        self.assertEqual(model.location, "학생회관")
        self.assertIsNone(model.capacity)
        self.assertEqual(model.apply_end, date(2026, 12, 10))
        self.assertEqual(model.verification_status, "PENDING")
        self.assertIn("ATTACHMENT_FORM_DOWNLOAD_UNSUPPORTED", model.review_reasons)
        field = model.evidence["information"]["conflicts"]["capacity"]
        document_source = next(row["source"] for row in field if row["source"].startswith("attachment:"))
        self.assertEqual(model.evidence["attachments"]["sources"][document_source]["url"], good.url)

    def test_existing_67_inventory_does_not_fetch(self):
        with patch.object(parser, "open_public", side_effect=AssertionError("no network")):
            rows, coverage, files = evaluate_inventory(date(2026, 11, 29))
        self.assertEqual(len(rows), 67)
        self.assertEqual(coverage, 0)
        self.assertEqual(files, [])

    def test_three_crawlers_keep_json_js_contract_with_attachment_results(self):
        document = zip_document('<hp:p><hp:t>정원: 총 30명</hp:t></hp:p>')
        for module in fixtures.CRAWLERS:
            with self.subTest(site=fixtures.NAMES[module]), ExitStack() as stack:
                detail = fixtures.detail(module)
                anchor = '<a href="/download/guide.hwpx">guide.hwpx</a>'
                if module is fixtures.crawler_career:
                    detail += anchor
                else:
                    detail = detail.replace("행사 일시:", anchor + "행사 일시:")
                reader = parser.AttachmentReader(MagicMock(return_value=response(document)), parser.parse_document)
                stack.enter_context(patch.object(parser, "DEFAULT_READER", reader))
                json_path, js_path, _ = fixtures.CrawlerTests.setup_crawl(self, stack, module, [
                    fixtures.response(fixtures.listing(module, [(42, "프로그램 안내")])),
                    fixtures.response(detail),
                ])
                module.crawl()
                rows = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertEqual(rows[0]["capacity"], "총 30명")
                self.assertEqual(rows[0]["attachments"][0]["status"], "PARSED")
                self.assertIn("schedule", rows[0]["evidence"])
                self.assertIn("classification", rows[0]["evidence"])
                body = js_path.read_text(encoding="utf-8").split(" = ", 1)[1].rstrip().removesuffix(";")
                self.assertEqual(json.loads(body), rows)


if __name__ == "__main__":
    unittest.main()
