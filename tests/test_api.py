import json
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from archive_domain_checker import analyze_html, check_domain, core


class PublicAPI(unittest.TestCase):
    def test_title_not_counted_as_body(self):
        result = analyze_html("<title>Tea</title><p>Coffee</p>", keywords=["Tea"])
        self.assertEqual([f["location"] for f in result["findings"]], ["Title"])

    def test_bounds(self):
        for kw in ({"pages": 0}, {"start": 2020, "end": 2019}, {"pages": 51}):
            with self.assertRaises(ValueError):
                check_domain("example.org", **kw)

    def test_external_endpoint_blocked(self):
        client = core.ArchiveClient(threading.Event(), print)
        with patch.object(client.session, "get") as get:
            with self.assertRaises(ValueError):
                client.get("https://web.archive.org.invalid/")
            get.assert_not_called()

    def test_redirect_not_followed(self):
        client = core.ArchiveClient(threading.Event(), print)
        with patch.object(client.session, "get") as get:
            get.return_value.__enter__.return_value.status_code = 302
            with self.assertRaises(ValueError):
                client.get("https://web.archive.org/")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_cli(self):
        output = subprocess.check_output([sys.executable, "-m", "archive_domain_checker.cli",
                                          "--html", "examples/sample.html", "--keyword", "library"])
        self.assertEqual(len(json.loads(output)["findings"]), 2)
