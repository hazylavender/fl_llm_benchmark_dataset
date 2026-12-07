import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock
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

if __name__ == "__main__":
    unittest.main()
