"""Actual local OCR engine tests and independent mocked pipeline tests."""

from contextlib import ExitStack
import base64
from datetime import date
import io
import json
import struct
from pathlib import Path
import subprocess
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

from crawler_utils import ocr_parser as ocr
from crawler_utils.attachment_parser import Attachment, AttachmentReader, parse_document
from crawler_utils.date_parser import ScheduleText, build_schedule
from crawler_utils.info_extractor import Fact, annotate_information
from scripts import test_crawlers as fixtures
from scripts.evaluate_ocr import inventory
from scripts.test_attachment_parser import hwp_document, pdf_document, response


PAGE = "https://www.suwon.ac.kr/view/42"
IMAGE_URL = "https://www.suwon.ac.kr/images/notice.png"


def recognized(text, *, confidence=95, line=1, block=1, variant="primary"):
    return {"text": text, "confidence": confidence, "min_confidence": confidence,
            "line": line, "block": block, "paragraph": 1, "variant": variant,
            "box": [20, 30 * line, 500, 30 * line + 24]}


def mock_engine(lines):
    engine = MagicMock()
    engine.identity.return_value = {"engine": "mock-fixture", "languages": "kor+eng", "models": {}}
    engine.recognize.side_effect = lambda image, steps, deadline: (lines, steps)
    return engine


def basic_image():
    return ocr.png(Image.new("RGB", (450, 300), "white"))


def hwpx_with_picture():
    png = basic_image()
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("Contents/content.hpf",
                         '<package><manifest><item id="p1" href="BinData/guide.png"/></manifest></package>')
        archive.writestr("Contents/section0.xml",
                         '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
                         'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
                         '<hp:p><hp:t>안내</hp:t><hp:pic><hp:img binaryItemIDRef="p1"/></hp:pic></hp:p></hs:sec>')
        archive.writestr("BinData/guide.png", png)
    return data.getvalue(), png


def hwp_with_picture():
    # Extend the minimal 512-byte compound-file directory by one sector.
    raw = bytearray(hwp_document("synthetic HWP 5 image fixture"))
    raw[1536:1536] = bytes(512)
    end, free, fat_sector = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
    fat = [fat_sector, 2, end, *range(4, 11), end, *range(12, 19), end, *range(20, 27), end]
    struct.pack_into("<128I", raw, 512, *fat, *([free] * (128 - len(fat))))
    struct.pack_into("<I", raw, 1024 + 128 + 116, 3)
    struct.pack_into("<I", raw, 1024 + 256 + 68, 4)
    struct.pack_into("<I", raw, 1024 + 384 + 116, 11)
    for index, name, kind, child, start, size in (
        (0, "BinData", 1, 5, end, 0), (1, "BIN0001.png", 2, free, 19, 4096),
    ):
        offset = 1536 + index * 128
        encoded = name.encode("utf-16-le") + b"\0\0"
        raw[offset:offset + len(encoded)] = encoded
        struct.pack_into("<HBBIII", raw, offset + 64, len(encoded), kind, 1, free, free, child)
        struct.pack_into("<IQ", raw, offset + 116, start, size)
    image = basic_image().ljust(4096, b"\0")
    raw.extend(image)
    return bytes(raw), image


def active_record(schedule):
    return {"notice_id": "suwon_42", "site": "통합공지", "title": "대학생 실무교육 모집",
            "link": PAGE, "verification_status": "PENDING", **schedule}


class ActualEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ocr.Tesseract()
        try:
            cls.engine.identity()
        except ocr.OCRError as error:
            raise unittest.SkipTest(str(error))
        font_paths = [
            Path("C:/Windows/Fonts/malgun.ttf"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        ]
        cls.font_path = next((path for path in font_paths if path.is_file()), None)

    def poster(self, lines, rotate=False):
        if self.font_path is None:
            self.skipTest("Korean fixture font not available")
        image = Image.new("RGB", (1350, 180 + len(lines) * 75), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(str(self.font_path), 46)
        for number, line in enumerate(lines):
            draw.text((60, 50 + 75 * number), line, fill="black", font=font)
        if rotate:
            rotated = image.rotate(90, expand=True)
            buffer = io.BytesIO()
            exif = Image.Exif()
            exif[274] = 6
            rotated.save(buffer, format="JPEG", exif=exif)
            return buffer.getvalue()
        return ocr.png(image)

    def test_tesseract_reads_korean_english_and_numbers(self):
        data = self.poster(["SUON PROGRAM 2026", "모집 대상: 대학생", "모집 정원: 총 30명",
                            "신청 기간: 2026-12-01 ~ 2026-12-10", "마감 시각: 17:00"])
        result = ocr.OCRReader(engine=self.engine).read(data)
        text = " ".join(line["text"] for line in result["lines"])
        for item in ("SUON", "2026", "대학생", "30", "17:00"):
            self.assertIn(item, text)
        self.assertIn("2026-12-10", text)
        self.assertTrue(all(len(line["box"]) == 4 for line in result["lines"]))

    def test_tesseract_reads_exif_rotated_image(self):
        data = self.poster(["SUON PROGRAM 2026", "모집 대상: 대학생"], rotate=True)
        result = ocr.OCRReader(engine=self.engine).read(data)
        self.assertIn("exif_transpose", result["steps"])
        self.assertIn("SUON", " ".join(line["text"] for line in result["lines"]))

    def test_scan_pdf_raster_and_actual_local_ocr(self):
        original = self.poster(["SUON PROGRAM 2026", "모집 대상: 대학생"])
        buffer = io.BytesIO()
        with Image.open(io.BytesIO(original)) as image:
            image.save(buffer, format="PDF")
        document = buffer.getvalue()
        parsed = parse_document(document, "PDF")
        self.assertEqual(parsed["ocr"], ["page:1"])
        location, raster = ocr.isolated_rasters(document, "PDF", parsed["ocr"], 1)[0]
        self.assertEqual(location, "page:1")
        text = " ".join(line["text"] for line in ocr.OCRReader(engine=self.engine).read(raster)["lines"])
        self.assertIn("SUON", text)


class OCRPipelineTests(unittest.TestCase):
    def test_image_discovery_filters_decorations_and_bounds_uncertainty(self):
        html = BeautifulSoup('<img src="/logo.png" alt="학교 로고"><img src="/poster.png" alt="모집 포스터">'
                             '<img src="/a.png"><img src="/b.png">', "html.parser")
        items = ocr.discover_images(html, PAGE)
        self.assertEqual([item.url.rsplit("/", 1)[-1] for item in items], ["poster.png", "a.png"])
        self.assertEqual(items[1].reason, "unverified_notice_image")

    def test_image_limits_low_resolution_and_damage(self):
        tiny = ocr.png(Image.new("RGB", (50, 40), "gray"))
        _, steps = ocr.prepare_image(tiny)
        self.assertIn("upscale_small", steps)
        with patch.object(ocr.config, "OCR_MAX_PIXELS", 10):
            with self.assertRaisesRegex(ocr.OCRError, "IMAGE_PIXEL_LIMIT"):
                ocr.prepare_image(tiny)
        with self.assertRaisesRegex(ocr.OCRError, "DAMAGED_IMAGE"):
            ocr.prepare_image(b"\x89PNG\r\n\x1a\ninvalid")
        with self.assertRaisesRegex(ocr.OCRError, "UNSUPPORTED_IMAGE_SIGNATURE"):
            ocr.prepare_image(b"<svg/>")

    def test_download_size_count_and_unsafe_url(self):
        reader = ocr.OCRReader(engine=mock_engine([]), opener=MagicMock(return_value=response(b"large byte stream")))
        batch = ocr.OCRBatch(enabled=True, reader=reader)
        with patch.object(ocr.config, "OCR_MAX_BYTES", 8), patch.object(ocr.config, "OCR_MAX_IMAGES", 1):
            batch.urls([ocr.ImageCandidate(IMAGE_URL, "fixture"), ocr.ImageCandidate(IMAGE_URL + "?id=2", "fixture")])
        self.assertEqual([item["error"] for item in batch.images], ["FILE_TOO_LARGE", "OCR_IMAGE_LIMIT"])
        batch = ocr.OCRBatch(enabled=True, reader=reader)
        batch.urls([ocr.ImageCandidate("http://127.0.0.1/poster.png", "fixture")])
        self.assertEqual(batch.images[0]["error"], "HOST_NOT_ALLOWED")

    def test_career_posters_include_lazy_and_inline_and_deduplicate_bytes(self):
        poster = io.BytesIO()
        Image.new("RGB", (450, 300), "white").save(poster, "WEBP")
        data = poster.getvalue()
        encoded = base64.b64encode(data).decode()
        html = BeautifulSoup(
            '<div id="Info"><img src="/p.jpg"><img data-src="../lazy.gif" src="/noImg.jpg">'
            '<picture><source srcset="/low.png 1x, /large.png 2x"><img src="/blank.gif"></picture>'
            f'<img src="data:image/webp;base64,{encoded}"><img src="http://127.0.0.1/private.png"></div>'
            '<img id="cover" src="/cover.png">', "html.parser")
        page = "https://career.suwon.ac.kr/community/Program/view.aspx"
        items = fixtures.crawler_career.career_images(html.select_one("#Info"), html.select("#cover"), page)
        self.assertEqual([item.url for item in items], [
            "https://career.suwon.ac.kr/p.jpg", "https://career.suwon.ac.kr/community/lazy.gif",
            "https://career.suwon.ac.kr/large.png", None, "https://career.suwon.ac.kr/cover.png",
        ])
        self.assertEqual(items[-1].reason, "career_representative_image")
        engine = mock_engine([recognized("모집 인원: 20명")])
        reader = ocr.OCRReader(engine=engine, opener=MagicMock(return_value=response(data)))
        batch = ocr.OCRBatch(enabled=True, reader=reader, deduplicate=True)
        batch.urls([items[3], items[0]])
        self.assertEqual([item["status"] for item in batch.images], ["PARSED", "DUPLICATE"])
        self.assertEqual(batch.images[0]["format"], "WEBP")
        engine.recognize.assert_called_once()
        with self.assertRaisesRegex(ocr.OCRError, "IMAGE_TYPE_MISMATCH"):
            ocr.inline_image(f"data:image/svg+xml;base64,{encoded}")
        with patch.object(ocr.config, "OCR_MAX_BYTES", 6):
            with self.assertRaisesRegex(ocr.OCRError, "IMAGE_SIZE_LIMIT"):
                ocr.inline_image(f"data:image/webp;base64,{encoded}")

    def test_career_poster_standalone_headings_stay_in_their_column(self):
        lines = [
            {**recognized(text, line=i, block=i), "box": [x, y, x + 100, y + 20]}
            for i, (text, x, y) in enumerate([
                ("신 청 기 간", 100, 10), ("별도 문구", 320, 30), ("상시", 100, 40),
                ("모 집 대 상", 100, 90), ("본교 재학생", 103, 120),
            ], 1)
        ]
        reader = ocr.OCRReader(engine=mock_engine(lines))
        batch = ocr.OCRBatch(enabled=True, reader=reader, deduplicate=True)
        batch.analyze(basic_image(), {"reason": "career_detail_poster"})
        self.assertEqual(batch.standing[0]["raw"], "신청 기간: 상시")
        self.assertEqual([(fact.field, fact.raw) for fact in batch.facts], [("target", "본교 재학생")])
        record = {"link": PAGE}
        annotate_information(record, [
            Fact("target", "대상", "재학생", "detail_application", "labelled_text"),
            Fact("target", "모집 대상", "본교 재학생", "detail", "labelled_text"),
            Fact("target", "모집 대상", "본 교 재 학 생", "ocr:1", "poster_heading_block"),
        ])
        self.assertEqual(record["target"], "본교 재학생")

    def test_timeout_and_missing_engine_preserve_existing_fields(self):
        engine = ocr.Tesseract()
        engine.executable = "fixture-tesseract.exe"
        with patch.object(ocr.subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 1)):
            with self.assertRaisesRegex(ocr.OCRError, "OCR_TIMEOUT"):
                engine.run(["--version"], ocr.time.monotonic() + 1)
        engine.executable = None
        opener = MagicMock()
        batch = ocr.OCRBatch(enabled=True, reader=ocr.OCRReader(engine=engine, opener=opener))
        batch.urls([ocr.ImageCandidate(IMAGE_URL, "fixture")])
        schedule = build_schedule([ScheduleText("apply", "2026-12-01~2026-12-10", "html")])
        batch.merge(schedule)
        self.assertEqual(schedule["apply_end"], "2026-12-10")
        self.assertIn("OCR_ENGINE_UNAVAILABLE", schedule["review_reasons"])
        opener.assert_not_called()

    def test_actual_qr_decoder_and_unsafe_candidates(self):
        import zxingcpp
        code = zxingcpp.create_barcode("https://example.org/apply", zxingcpp.BarcodeFormat.QRCode)
        image = Image.fromarray(code.to_image(scale=8))
        result = ocr.scan_qr(image, [recognized("신청 QR")])
        self.assertEqual(result["candidates"][0]["kind"], "APPLICATION_CANDIDATE")
        self.assertIn("polygon", result["candidates"][0])
        self.assertEqual(ocr.qr_candidate("javascript:alert(1)")["kind"], "UNSUPPORTED_SCHEME")
        self.assertEqual(ocr.qr_candidate("https://127.0.0.1/apply")["kind"], "UNSAFE_URL")
        self.assertEqual(ocr.qr_candidate("https://example.org/")["kind"], "HOMEPAGE")
        self.assertNotIn("url", ocr.qr_candidate("private text"))

    def test_mixed_pdf_retains_text_and_renders_only_flagged_page(self):
        data = pdf_document("q 400 0 0 400 0 0 cm /I Do Q BT /F1 12 Tf 40 700 Td (Existing text) Tj ET", image=True)
        parsed = parse_document(data, "PDF")
        self.assertIn("Existing text", parsed["blocks"][0]["text"])
        self.assertEqual(ocr.extract_rasters(data, "PDF", [], 3), [])
        images = ocr.extract_rasters(data, "PDF", parsed["ocr"], 3)
        self.assertEqual([location for location, _ in images], ["page:1"])

    def test_hwpx_reference_and_unsupported_hwp_image(self):
        data, image = hwpx_with_picture()
        self.assertEqual(ocr.isolated_rasters(data, "HWPX", ["section0"], 1),
                         [("section0:picture:1:guide.png", image)])
        hwp = hwp_document("body without embedded images")
        batch = ocr.OCRBatch(enabled=True, reader=ocr.OCRReader(engine=mock_engine([]), rasterizer=ocr.extract_rasters))
        batch.document({"filename": "fixture.hwp", "url": PAGE, "format": "HWP", "sha256": "fixture"}, {"ocr": ["embedded_images"]}, hwp)
        self.assertEqual(batch.images[0]["error"], "UNSUPPORTED_HWP_IMAGE")

    def test_hwp5_ole_raster_stream(self):
        document, image = hwp_with_picture()
        parsed = parse_document(document, "HWP")
        self.assertEqual(parsed["ocr"], ["embedded_images"])
        self.assertEqual(ocr.isolated_rasters(document, "HWP", parsed["ocr"], 1), [("BinData/BIN0001.png", image)])

    def test_failed_optional_raster_refresh_keeps_cached_attachment_text(self):
        document, _ = hwpx_with_picture()
        item = Attachment(PAGE + "?file=guide.hwpx", "guide.hwpx")
        downloader = AttachmentReader(
            opener=MagicMock(side_effect=[response(document), response(status=503)]), parser=parse_document,
        )
        _, first = downloader.get(item)
        ocr_batch = ocr.OCRBatch(enabled=True, reader=ocr.OCRReader(engine=mock_engine([])))
        info, second = downloader.get(item, document_hook=ocr_batch)
        self.assertEqual(info["status"], "PARSED")
        self.assertEqual(first["blocks"], second["blocks"])
        self.assertEqual(ocr_batch.images[0]["error"], "OCR_DOCUMENT_REFRESH_FAILED")

    def test_hash_cache_and_conflicting_ocr_candidates_preserve_origins(self):
        lines = [recognized("정원: 총 30명"), recognized("모집 대상: 재학생", line=2),
                 recognized("신청 마감: 2026-12-1O", line=3),
                 recognized("정원: 총 38명", line=1, variant="sparse")]
        engine = mock_engine(lines)
        reader = ocr.OCRReader(engine=engine)
        batch = ocr.OCRBatch(enabled=True, reader=reader)
        data = basic_image()
        batch.analyze(data, {"url": IMAGE_URL})
        self.assertTrue(reader.read(data)["cache_hit"])
        self.assertEqual(engine.recognize.call_count, 1)
        schedule = build_schedule([ScheduleText("program", "2026-12-01~2026-12-10", "html"), *batch.dates])
        schedule["evidence"]["classification"] = {"fixture": True}
        batch.merge(schedule)
        record = active_record(schedule)
        annotate_information(record, [Fact("capacity", "정원", "총 25명", "detail", "html_structure"), *batch.facts])
        self.assertEqual(record["capacity"], "")
        self.assertEqual(record["target"], "재학생")
        self.assertEqual(record["verification_status"], "PENDING")
        self.assertEqual(record["evidence"]["classification"], {"fixture": True})
        self.assertEqual(record["evidence"]["schedule"]["candidates"]["program"][0]["source"], "html")
        self.assertIn("OCR_AMBIGUOUS_NUMERIC_TEXT", record["review_reasons"])
        self.assertEqual(len(record["evidence"]["information"]["conflicts"]["capacity"]), 3)

    def test_qr_conflict_stays_candidate_and_keeps_html_url(self):
        batch = ocr.OCRBatch(enabled=True)
        batch.images.append({"status": "QR_ONLY", "qr": {"candidates": [{"kind": "APPLICATION_CANDIDATE",
                                                                       "url": "https://example.org/alternate"}]}})
        schedule = build_schedule([])
        batch.merge(schedule)
        record = active_record(schedule)
        record["application_url"] = "https://example.org/confirmed"
        batch.check_qr(record)
        self.assertEqual(record["application_url"], "https://example.org/confirmed")
        self.assertIn("OCR_QR_APPLICATION_CONFLICT", record["review_reasons"])

    def test_stored_inventory_does_not_fetch_and_crawlers_keep_feed_contract(self):
        self.assertEqual(inventory(date(2026, 11, 29))["stored_poster_urls"], 47)
        self.assertEqual(inventory(date(2026, 11, 29))["analyzed"], 0)
        for module in fixtures.CRAWLERS:
            with self.subTest(site=fixtures.NAMES[module]), ExitStack() as stack:
                image = '<img src="/poster.png" alt="모집 포스터">'
                detail = fixtures.detail(module)
                if module is fixtures.crawler_career:
                    detail = detail.replace("상세 안내", "상세 안내" + image)
                else:
                    detail = detail.replace("행사 일시:", image + "행사 일시:")
                reader = ocr.OCRReader(engine=mock_engine([recognized("정원: 총 30명")]),
                                       opener=MagicMock(return_value=response(basic_image())))
                stack.enter_context(patch.dict(ocr.os.environ, {"SUON_OCR": "1"}))
                stack.enter_context(patch.object(ocr, "DEFAULT_READER", reader))
                json_path, js_path, _ = fixtures.CrawlerTests.setup_crawl(self, stack, module, [
                    fixtures.response(fixtures.listing(module, [(42, "프로그램 안내")])),
                    fixtures.response(detail),
                ])
                module.crawl()
                rows = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertEqual(rows[0]["capacity"], "총 30명")
                self.assertIn("ocr", rows[0]["evidence"])
                payload = js_path.read_text(encoding="utf-8").split(" = ", 1)[1].rstrip().removesuffix(";")
                self.assertEqual(json.loads(payload), rows)


if __name__ == "__main__":
    unittest.main()
