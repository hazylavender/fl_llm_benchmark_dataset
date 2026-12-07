import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from pipeline import (
    COLLECTORS, COUNTRY_ORDER, UnexpectedEmpty, collect_one, collector_path,
    expected_empty_rules, mark_complete, monthly_files, publish,
    validate_run, verify_completed_run,
)
from utils import retry_get
from ca_parliament_v2 import get_speech_data
from datetime import date


class CompletenessTests(unittest.TestCase):
    stamp = "2026-02"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def write(self, key, rows):
        path = collector_path(self.work, self.stamp, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8")

    def row(self, key):
        return {"country": COLLECTORS[key][1], "date_str": self.stamp + "-10", "data": key}

    def write_complete(self, empty=()):
        combined = []
        for key in COUNTRY_ORDER:
            rows = [] if key in empty else [self.row(key)]
            self.write(key, rows)
            combined.extend(rows)
        self.write("bio", [] if "bio" in empty else [{"abstract": "fixture"}])
        monthly_files(self.work, self.stamp)[0][0].write_text(json.dumps(combined))

    @patch("pipeline.time.sleep")
    @patch("pipeline.subprocess.run")
    def test_unexpected_empty_recovers_on_retry(self, run, sleep):
        outputs = iter([[], [self.row("ca")]])
        run.side_effect = lambda *a, **kw: self.write("ca", next(outputs))
        collect_one(self.work, self.stamp, "ca", {}, {})
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(60)

    @patch("pipeline.time.sleep")
    @patch("pipeline.subprocess.run")
    def test_persistent_empty_blocks_collection(self, run, sleep):
        run.side_effect = lambda *a, **kw: self.write("ca", [])
        with self.assertRaises(UnexpectedEmpty):
            collect_one(self.work, self.stamp, "ca", {}, {})
        self.assertEqual(run.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [60, 120])

    @patch("pipeline.time.sleep")
    @patch("pipeline.subprocess.run")
    def test_verified_empty_is_accepted_without_retry(self, run, sleep):
        run.side_effect = lambda *a, **kw: self.write("ca", [])
        rules = expected_empty_rules(["2026-02:ca=Verified no sittings (fixture)"], self.stamp)
        collect_one(self.work, self.stamp, "ca", rules, {})
        run.assert_called_once()
        sleep.assert_not_called()

    @patch("pipeline.time.sleep")
    @patch("pipeline.subprocess.run")
    def test_failure_never_accepted_as_expected_empty(self, run, sleep):
        def failed(*args, **kwargs):
            self.write("ca", [])
            raise subprocess.CalledProcessError(1, "collector")
        run.side_effect = failed
        with self.assertRaises(subprocess.CalledProcessError):
            collect_one(self.work, self.stamp, "ca", {"ca": "fixture"}, {})
        self.assertFalse(collector_path(self.work, self.stamp, "ca").exists())
        sleep.assert_not_called()

    @patch("pipeline.time.sleep")
    @patch("pipeline.subprocess.run")
    def test_missing_output_cannot_reuse_stale_file(self, run, sleep):
        self.write("ca", [self.row("ca")])
        with self.assertRaises(FileNotFoundError):
            collect_one(self.work, self.stamp, "ca", {}, {})
        self.assertEqual(run.call_count, 3)

    def test_rules_are_month_specific(self):
        for rule in ("2026-07:ca=recess", "2026-02:ca=", "2026-02:invalid=recess"):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                expected_empty_rules([rule], self.stamp)

    def test_combined_nonempty_does_not_hide_empty_country(self):
        self.write_complete(empty=("ca",))
        with self.assertRaises(UnexpectedEmpty):
            validate_run(self.work, self.stamp, {})
        self.assertEqual(validate_run(self.work, self.stamp, {"ca": "fixture"}), set())

    def test_biorxiv_empty_also_blocks(self):
        self.write_complete(empty=("bio",))
        with self.assertRaises(UnexpectedEmpty):
            validate_run(self.work, self.stamp, {})

    def test_combined_mismatch_rejected(self):
        self.write_complete()
        monthly_files(self.work, self.stamp)[0][0].write_text("[]")
        with self.assertRaises(ValueError):
            validate_run(self.work, self.stamp, {})

    def test_only_explicitly_expected_final_empty_can_publish(self):
        self.write_complete(empty=tuple(COLLECTORS))
        rules = {key: "verified fixture" for key in COLLECTORS}
        empty_paths = validate_run(self.work, self.stamp, rules)
        files = monthly_files(self.work, self.stamp)
        self.assertEqual(empty_paths, {path for path, _ in files})
        api = Mock()
        api.repo_info.return_value.sha = "head"
        api.file_exists.return_value = False
        publish(api, files, empty_paths)
        self.assertEqual(api.upload_file.call_count, 2)

    def test_upload_only_requires_completed_unchanged_run(self):
        self.write_complete()
        with self.assertRaises(ValueError):
            verify_completed_run(self.work, self.stamp, {})
        mark_complete(self.work, self.stamp, {})
        verify_completed_run(self.work, self.stamp, {})
        self.write("ca", [])
        with self.assertRaises(ValueError):
            verify_completed_run(self.work, self.stamp, {})

    @patch("ca_parliament_v2.retry_get")
    def test_canada_rejects_missing_objects(self, get):
        get.return_value.content = b"{}"
        get.return_value.json.return_value = {"pagination": {}}
        with self.assertRaises(ValueError):
            get_speech_data(date(2026, 2, 10))


class HttpRetryTests(unittest.TestCase):
    @patch("time.sleep")
    @patch("requests.get")
    def test_transient_connection_failure(self, get, sleep):
        response = Mock()
        get.side_effect = [requests.exceptions.ConnectionError(), response]
        self.assertIs(retry_get("https://example.com/data"), response)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once()

    @patch("time.sleep")
    @patch("requests.get")
    def test_rate_limit_respects_retry_after(self, get, sleep):
        limited = requests.Response()
        limited.status_code = 429
        limited.headers["Retry-After"] = "20"
        success = Mock()
        get.side_effect = [limited, success]
        self.assertIs(retry_get("https://example.com/data"), success)
        sleep.assert_called_once_with(20)

    @patch("time.sleep")
    @patch("requests.get")
    def test_auth_failure_is_not_retried_and_key_not_logged(self, get, sleep):
        response = requests.Response()
        response.status_code = 401
        get.return_value = response
        with self.assertRaisesRegex(RuntimeError, "HTTP 401") as exc:
            retry_get("https://example.com/data?api_key=secret")
        self.assertNotIn("secret", str(exc.exception))
        get.assert_called_once()
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
