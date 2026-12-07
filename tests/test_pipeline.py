import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch
from datetime import datetime
import requests
from gbr_parliament import fetch_url, getDebateUrls, DEBATES_URL
from pipeline import collection_month, monthly_files, publish

class PipelineTests(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(collection_month({}, date(2026, 1, 1)), (2025, 12))
        self.assertEqual(collection_month({"YEAR": "2026", "MONTH": "4"}), (2026, 4))
        with self.assertRaises(ValueError):
            collection_month({"YEAR": "2026"})
        with self.assertRaises(ValueError):
            collection_month({"YEAR": "2026", "MONTH": "13"})

    def test_upload_and_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = monthly_files(Path(tmp), "2026-04")
            for path, _ in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps([{"data": "fixture"}]))
            api = Mock()
            api.repo_info.return_value.sha = "head"
            api.file_exists.side_effect = [True, False]
            publish(api, files)
            api.upload_file.assert_called_once()
            self.assertEqual(api.upload_file.call_args.kwargs["repo_id"], "hazylavender/biorxiv-abstract")
            self.assertEqual(api.upload_file.call_args.kwargs["path_in_repo"], "biorxiv_result_2026-04.json")
            api.reset_mock()
            files[1][0].write_text("[]")
            with self.assertRaises(ValueError):
                publish(api, files)
            api.upload_file.assert_not_called()


class UKCollectorTests(unittest.TestCase):
    @patch("gbr_parliament.time.sleep")
    @patch("gbr_parliament.requests.get")
    def test_retry_remote_disconnect(self, get, sleep):
        response = Mock()
        get.side_effect = [requests.ConnectionError("remote disconnected"), response]
        self.assertIs(fetch_url(DEBATES_URL), response)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(5)

    @patch("gbr_parliament.time.sleep")
    @patch("gbr_parliament.requests.get")
    def test_retry_exhaustion_fails(self, get, sleep):
        get.side_effect = requests.ConnectionError("remote disconnected")
        with self.assertRaises(requests.ConnectionError):
            fetch_url(DEBATES_URL, attempts=3)
        self.assertEqual(get.call_count, 3)

    @patch("gbr_parliament.fetch_url")
    def test_listing_filters_month_and_rejects_invalid_html(self, fetch):
        fetch.return_value.content = b'<a href="debates2026-03-26b.xml">March</a><a href="debates2026-04-13a.xml">April</a><a href="debates2026-04-13b.xml">April</a>'
        self.assertEqual(getDebateUrls(datetime(2026,4,1), datetime(2026,4,30)),
                         [DEBATES_URL + "debates2026-04-13a.xml", DEBATES_URL + "debates2026-04-13b.xml"])
        fetch.return_value.content = b'<html>Unavailable</html>'
        with self.assertRaises(RuntimeError):
            getDebateUrls(datetime(2026,4,1), datetime(2026,4,30))

if __name__ == "__main__":
    unittest.main()
