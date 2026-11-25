import csv
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.models import DB_FIELDS_LIST
from src.services.base import QueryError
from src.services.search import SearchService
from tests import TEST_TC, _live_ready

TC = TEST_TC
_DB_UP = _live_ready()
_SKIP = "canlı MariaDB ve DP_TEST_TC yok"

HEADER = list(DB_FIELDS_LIST)

class TestSearchErrorPath(unittest.TestCase):
    def test_connection_failure_raises_query_error_without_live_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_csv = Path(tmp) / "search_hata.csv"
            with (
                patch(
                    "src.services.base.DatabaseProvider.get_connection",
                    side_effect=RuntimeError("bağlantı yok"),
                ),
                patch("src.services.search.unique_path", return_value=fake_csv),
                self.assertRaises(QueryError),
            ):
                SearchService().search({"TC": TC})
            self.assertFalse(fake_csv.exists())

    def test_successful_search_restricts_file_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "search_izin.csv"
            with (
                patch("src.services.search.unique_path", return_value=out),
                patch(
                    "src.services.base.BaseService.iter_query",
                    return_value=iter([[{"TC": "1"}]]),
                ),
            ):
                SearchService().search({"TC": "1"})
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)



class TestSearchCsvEscaping(unittest.TestCase):
    def test_formula_cells_are_escaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "search_formul.csv"
            batch = [{"TC": "1", "AD": "=1+1", "SOYAD": "-2", "GSM": "+90"}]
            with (
                patch("src.services.search.unique_path", return_value=out),
                patch("src.services.base.BaseService.iter_query", return_value=iter([batch])),
            ):
                path, count, _ = SearchService().search({"TC": "1"})
            self.assertEqual(count, 1)
            with open(path, encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[1][1:4], ["'=1+1", "'-2", "'+90"])


@unittest.skipUnless(_DB_UP, _SKIP)
class TestSearchLive(unittest.TestCase):
    def _cleanup(self, path: str):
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))

    def test_single_tc_returns_one_row(self):
        path, count, duration = SearchService().search({"TC": TC}, limit=5)
        self._cleanup(path)
        self.assertEqual(count, 1)
        self.assertGreaterEqual(duration, 0.0)
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 2)
        self.assertIn(TC, lines[1])

    def test_repeated_search_uses_distinct_filenames(self):
        first, count_first, _ = SearchService().search({"TC": TC}, limit=5)
        self._cleanup(first)
        second, count_second, _ = SearchService().search({"TC": TC}, limit=5)
        self._cleanup(second)
        self.assertEqual(count_first, 1)
        self.assertEqual(count_second, 1)
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
