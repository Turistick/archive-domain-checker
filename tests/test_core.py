"""Regression fixtures for archive failures and evidence classification."""
import gzip
import threading
import unittest
from unittest.mock import patch

from archive_domain_checker import core


class Checks(unittest.TestCase):
    def test_domain_input(self):
        domains, invalid = core.parse_domains('Домен;URL\nhttps://www.example.com/a\nexample.com\n"example.net"\nfoo.invalid/path')
        self.assertEqual(domains, ["example.com", "example.net", "foo.invalid"])
        self.assertEqual(len(invalid), 0)
        self.assertFalse(core.belongs("https://example.com.outside.invalid", "example.com"))
        self.assertTrue(core.belongs("https://a.example.com", "example.com"))

    def test_paste_from_documents_and_tables(self):
        text = 'Сайт\tЯзык\n1. https://www.example.com/a\tNL\n• example.net; example.org, example.com\n[источник](https://sample.invalid/test)\nНапишите info@example.invalid'
        domains, invalid = core.parse_domains(text)
        self.assertEqual(domains, ["example.com", "example.net", "example.org", "sample.invalid"])

    def test_chinese_lottery_inside_title_and_adult_title(self):
        chinese = core.analyze_html('<title>示例彩票-示例彩票官网-示例彩票app</title><p>欢迎访问</p>', list(core.PATTERNS))
        self.assertTrue(any(f["term"] == "彩票" and f["location"] == "Title" for f in chinese["findings"]))
        adult = core.analyze_html('<title>Home | Sex With Fictional Characters</title>', list(core.PATTERNS))
        self.assertTrue(any(f["term"] == "Sex" for f in adult["findings"]))

    def test_custom_terms_are_literal_and_unicode(self):
        terms = core.parse_keywords('eigen woord; 私人彩票\nmy.term\nC++\neigen woord')
        self.assertEqual(len(terms), 4)
        findings = core.scan_terms('EIGEN WOORD, 私人彩票 and my.term C++', [], terms)
        self.assertEqual(len(findings), 4)
        self.assertFalse(core.scan_terms('myXterm', [], ['my.term']))

    def test_language_dates_and_saved_data_rescan(self):
        pages = []
        for date, language, title in [('20181023000000','en','Welcome'), ('20200919000000','zh-cn','示例彩票'), ('20240719000000','en','Home | Sex With Fictional Characters')]:
            pages.append(dict(timestamp=date, language=language, confidence=1, title=title,
                              text=title, url='https://example.com/', evidence='https://web.archive.org/', findings=[]))
        result = dict(options={'language':''}, pages=pages, url_findings=[], errors=[], redirects=[])
        core.rescan_result(result, list(core.PATTERNS), [])
        timeline = core.language_history(result)
        self.assertEqual(timeline['baseline'],'en')
        self.assertEqual(len(timeline['other_pages']),1)
        self.assertTrue(result['pages'][1]['findings'])
        self.assertTrue(result['pages'][2]['findings'])
        self.assertEqual(result['status'],'Page matches')

    def test_html_language_and_context(self):
        text = ('This research project studies the history of education in schools. '
                'Teachers and students work together to improve their learning. ') * 6
        result = core.analyze_html('<html lang="en"><title>Research</title><script>casino</script><body>' + text + '</body></html>', list(core.PATTERNS))
        self.assertEqual(result["language"], "en")
        self.assertFalse(result["findings"])
        result = core.analyze_html('<title>Problem gambling</title><p>We help people with gambling addiction.</p>', list(core.PATTERNS))
        self.assertTrue(result["findings"])
        self.assertTrue(any("addiction" in f["excerpt"] for f in result["findings"]))

    def test_parking_frames_redirect(self):
        result = core.analyze_html('<script>window.park = "x"</script><iframe src="https://other.invalid"></iframe><meta http-equiv="refresh" content="0; URL=https://new.invalid/">', [])
        self.assertTrue(result["parking"])
        self.assertEqual(result["frames"], ["https://other.invalid"])
        self.assertEqual(result["meta_redirect"], "https://new.invalid/")

    def test_common_crawl_warc_range(self):
        client = core.ArchiveClient(threading.Event(), lambda message: None)
        html = b'<html><title>History</title><p>Preserved page</p></html>'
        warc = b'WARC/1.0\r\nContent-Type: application/http\r\n\r\nHTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n' + html
        compressed = gzip.compress(warc)
        class Response:
            status_code = 206
        record = {"source": "Common Crawl", "timestamp": "20200101000000", "warc": {"offset": "20", "length": str(len(compressed)), "filename": "crawl-data/example.warc.gz"}}
        with patch.object(client, "get", return_value=(compressed, Response())) as get:
            content, url, stamp, redirect = client.fetch_capture(record)
        self.assertIn("Preserved page", content)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], f"bytes=20-{20+len(compressed)-1}")
        self.assertEqual(stamp, "20200101000000")

    def test_unavailable_archive_is_not_clean(self):
        options = {"start": 2010, "end": 2020, "wayback": True, "common": False,
                   "pages": 3, "indexes": 1, "categories": list(core.PATTERNS), "language": "nl"}
        with patch.object(core.ArchiveClient, "wayback_index", side_effect=ValueError("offline")), patch.object(core.ArchiveClient, "wayback_home", return_value=None):
            result = core.run_domain("example.com", options, threading.Event(), lambda message: None)
        self.assertEqual(result["status"], "Insufficient data")
        self.assertTrue(result["errors"])

    def test_url_evidence_does_not_confirm_content(self):
        options = {"start": 2010, "end": 2020, "wayback": True, "common": False,
                   "pages": 3, "indexes": 1, "categories": list(core.PATTERNS), "language": ""}
        records = [{"source": "Wayback", "timestamp": "20150505000000", "url": "https://example.org/casino/", "status": "404", "mime": "text/html"}]
        with patch.object(core.ArchiveClient, "wayback_index", return_value=records), patch.object(core.ArchiveClient, "wayback_home", return_value=None):
            result = core.run_domain("example.org", options, threading.Event(), lambda message: None)
        self.assertEqual(result["status"], "URL matches only")
        self.assertFalse(result["pages"])

    def test_cancellation(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(core.Cancelled):
            core.ArchiveClient(stop, print).get("https://example.org")

