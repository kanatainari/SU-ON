"""Policy and integration tests for the two public board download forms."""

import json
import socket
import unittest
from urllib.parse import parse_qs
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup

from crawler_utils import attachment_parser as parser
from crawler_utils.date_parser import build_schedule
from crawler_utils.info_extractor import Fact, annotate_information
from scripts.test_attachment_parser import hwp_document, response


HOST = "www.suwon.ac.kr"
PAGE = f"https://{HOST}/index.html?menuno=674&act=view&boardno=667&bbsno=12"
ENDPOINT = f"https://{HOST}/skin/board/Valid.html?42"
MARKER = "fixture-only-tag"


def board_html(*, action="/index.html?menuno=674", method="post", extra="", file_id="24", tag=MARKER):
    fields = {"ztag": tag, "cates": "", "key": "", "keyword": "", "siteno": "37",
              "pageIndex": "1", "subname": "", "boardno": "667"}
    hidden = "".join(f'<input type="hidden" name="{name}" value="{value}">' for name, value in fields.items())
    return BeautifulSoup(
        f'<form id="frontBoardVo" method="{method}" action="{action}">{hidden}{extra}'
        f'<a href="#" onclick="return submitForm(this,\'down\',{file_id},\'\')">guide.hwp</a></form>',
        "html.parser",
    )


class PublicBoardTests(unittest.TestCase):
    def test_published_form_sends_fixed_operation_fields_and_no_cookies(self):
        attachment, = parser.discover_attachments(board_html(), PAGE)
        self.assertIsNotNone(attachment.post)
        self.assertNotIn(MARKER, repr(attachment))
        mock_pool = MagicMock()
        mock_pool.urlopen.return_value = response()[0]
        with patch.object(parser.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), \
             patch.object(parser.urllib3, "HTTPSConnectionPool", return_value=mock_pool) as factory:
            parser.open_public(attachment.url, {"Cookie": "fixture", "Authorization": "fixture"}, 10, post=attachment.post)
        self.assertEqual(factory.call_args.args, ("8.8.8.8",))
        self.assertEqual(factory.call_args.kwargs["server_hostname"], HOST)
        self.assertEqual(factory.call_args.kwargs["assert_hostname"], HOST)
        self.assertEqual(factory.call_args.kwargs["cert_reqs"], "CERT_REQUIRED")
        args, kwargs = mock_pool.urlopen.call_args
        self.assertEqual(args, ("POST", parser.BOARD_DOWNLOAD_PATH + "?" + attachment.url.split("?")[1]))
        self.assertEqual(parse_qs(kwargs["body"].decode(), keep_blank_values=True), {
            "act": ["down"], "fno": ["24"], "pageIndex": ["1"], "boardno": ["667"], "siteno": ["37"],
            "ztag": [MARKER], "cates": [""], "key": [""], "keyword": [""], "subname": [""],
        })
        self.assertNotIn("Cookie", kwargs["headers"])
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertFalse(kwargs["redirect"])

    def test_unapproved_endpoint_is_rejected_before_any_transport(self):
        post = parser.BoardDownload(HOST, "24", "1", MARKER)
        for url in (f"https://{HOST}/index.html", f"https://{HOST}/skin/board/Valid.html?act=down",
                    "https://dsml.suwon.ac.kr/skin/board/Valid.html?42", f"http://{HOST}/skin/board/Valid.html?42"):
            with self.subTest(url=url):
                opener = MagicMock()
                result, _ = parser.AttachmentReader(opener).get(parser.Attachment(url, "guide.hwp", post=post))
                self.assertEqual(result["error"], "POST_ENDPOINT_NOT_ALLOWED")
                opener.assert_not_called()

    def test_form_rejects_unexpected_or_duplicate_parameters_and_invalid_file_id(self):
        for form in (
            board_html(action="/membership/login"), board_html(method="get"),
            board_html(extra='<input type="hidden" name="act" value="write">'),
            board_html(extra='<input type="hidden" name="ztag" value="another">'),
            board_html(file_id="0"), board_html(tag=""),
        ):
            candidate, = parser.discover_attachments(form, PAGE)
            self.assertIsNone(candidate.post)
            self.assertIsNotNone(candidate.reason)

    def test_ipv4_ipv6_and_mixed_dns_answers(self):
        for address in ("8.8.8.8", "2606:4700:4700::1111"):
            with self.subTest(address=address), patch.object(
                parser.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, 443))],
            ):
                self.assertEqual(parser.public_address(HOST, 443), address)
        for address in ("127.0.0.1", "10.1.2.3", "198.18.0.1", "::1", "fc00::1", "::ffff:8.8.8.8"):
            with self.subTest(address=address), patch.object(
                parser.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, 443)), (0, 0, 0, "", ("8.8.8.8", 443))],
            ), self.assertRaisesRegex(parser.AttachmentError, "NON_PUBLIC_ADDRESS"):
                parser.public_address(HOST, 443)

    def test_dns_failure_is_distinct_from_rejected_addresses(self):
        with patch.object(parser.socket, "getaddrinfo", side_effect=socket.gaierror(11001, "fixture")):
            info, _ = parser.AttachmentReader().get(parser.Attachment(f"https://{HOST}/guide.hwp", "guide.hwp"))
        self.assertEqual(info["error"], "DNS_LOOKUP_FAILED")
        self.assertEqual(info["diagnostic"], {"resolver_error": 11001})
        self.assertIsNone(info["http_status"])

    def test_redirect_checks_destination_and_never_replays_post(self):
        post = parser.BoardDownload(HOST, "24", "1", MARKER)
        for target, reason in (
            ("http://127.0.0.1/file.hwp", "HOST_NOT_ALLOWED"),
            (f"http://{HOST}/file.hwp", "INSECURE_REDIRECT"),
            (f"https://{HOST}/file.hwp", "POST_REDIRECT_REFUSED"),
        ):
            with self.subTest(target=target):
                opener = MagicMock(return_value=response(headers={"Location": target}, status=307))
                result, _ = parser.AttachmentReader(opener).get(parser.Attachment(ENDPOINT, "guide.hwp", post=post))
                self.assertEqual(result["error"], reason)
                self.assertEqual(result["http_status"], 307)
                self.assertEqual(opener.call_count, 1)

    def test_post_size_limit_and_failure_preserve_html(self):
        attachment = parser.Attachment(ENDPOINT, "guide.hwp", post=parser.BoardDownload(HOST, "24", "1", MARKER))
        for mock_reply, reason in (
            (response(status=403), "HTTP_403"),
            (response(b"large body", {"Content-Length": "9999"}), "FILE_TOO_LARGE"),
            (response(b"large body"), "FILE_TOO_LARGE"),
        ):
            with self.subTest(reason=reason), patch.object(parser.config, "ATTACHMENT_MAX_BYTES", 5):
                packet, dates, facts = parser.enrich_attachments([attachment], parser.AttachmentReader(
                    MagicMock(return_value=mock_reply),
                ))
                schedule = build_schedule(dates)
                parser.merge_attachment_packet(schedule, packet)
                record = {"notice_id": "suwon_1", "site": "수원", "title": "프로그램", "link": PAGE, **schedule}
                annotate_information(record, [Fact("location", "장소", "학생회관", "detail", "html_structure"), *facts])
                self.assertEqual(record["location"], "학생회관")
                self.assertFalse(record["attachments"][0]["downloaded"])
                self.assertIn("ATTACHMENT_" + reason, record["review_reasons"])

    def test_post_parses_ole_bytes_and_cache_excludes_form_context(self):
        raw = hwp_document("정원: 총 30명")
        name = "모집안내.hwp"
        wire_name = name.encode("cp949").decode("latin-1")
        opener = MagicMock(return_value=response(raw, {"Content-Disposition": f'attachment; filename="{wire_name}"'}))
        reader = parser.AttachmentReader(opener, parser.parse_document)
        post = parser.BoardDownload(HOST, "24", "1", MARKER)
        packet, _, facts = parser.enrich_attachments([parser.Attachment(ENDPOINT, name, post=post)], reader)
        self.assertEqual(packet["attachments"][0]["filename"], name)
        self.assertEqual(packet["attachments"][0]["format"], "HWP")
        self.assertEqual(packet["attachments"][0]["status"], "PARSED")
        self.assertEqual(packet["attachments"][0]["http_status"], 200)
        self.assertTrue(any(fact.field == "capacity" and "30명" in fact.raw for fact in facts))
        reader.get(parser.Attachment(ENDPOINT.replace("?42", "?43"), name,
                                     post=parser.BoardDownload(HOST, "24", "1", "another-fixture-tag")))
        opener.assert_called_once()
        self.assertNotIn(MARKER, json.dumps(packet))
        self.assertNotIn(MARKER, repr(reader.urls))


if __name__ == "__main__":
    unittest.main()
