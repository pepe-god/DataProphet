import csv
import os
import stat
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.models import DB_FIELDS_LIST
from src.services.base import QueryError
from src.services.search import SearchService
from tests import TEST_TC, _live_ready

TC = TEST_TC
_SKIP = "canlı MariaDB ve DP_TEST_TC yok"

HEADER = list(DB_FIELDS_LIST)


def _empty_row():
    return dict.fromkeys(HEADER, "")


@contextmanager
def patched_search(tmp, batches=(), fail=None):
    """Ortak arama patch'leri; ``out`` ve ``iter_query`` mock'unu verir."""
    out = Path(tmp) / "search.csv"
    with (
        patch("src.services.search.unique_path", return_value=out),
        patch(
            "src.services.base.BaseService.iter_query",
            return_value=iter(batches),
            side_effect=fail,
        ) as iter_query,
    ):
        yield SimpleNamespace(out=out, iter_query=iter_query)


class TestSearchQueryBuilding(unittest.TestCase):
    def _run(self, conditions, limit=None, batches=()):
        with tempfile.TemporaryDirectory() as tmp, patched_search(tmp, batches) as patched:
            path, count, _ = SearchService().search(conditions, limit=limit)
            query, params = patched.iter_query.call_args.args[1:]
        return path, count, query, params

    def test_empty_conditions_use_where_true(self):
        _, count, query, params = self._run({})
        self.assertEqual(count, 0)
        self.assertIn("WHERE 1=1", query)
        self.assertEqual(params, ())

    def test_blank_values_are_ignored(self):
        _, _, query, params = self._run({"TC": "", "AD": ""})
        self.assertIn("WHERE 1=1", query)
        self.assertEqual(params, ())

    def test_blank_value_does_not_drop_later_conditions(self):
        _, _, query, params = self._run({"TC": "", "AD": "ALİ"})
        self.assertIn("WHERE AD = %s", query)
        self.assertEqual(params, ("ALİ",))

    def test_conditions_build_and_joined_clauses(self):
        _, _, query, params = self._run({"TC": "11111111111", "AD": "MEH%"})
        self.assertIn("WHERE TC = %s AND AD LIKE %s", query)
        self.assertEqual(params, ("11111111111", "MEH%"))

    def test_limit_appended_after_condition_params(self):
        _, _, query, params = self._run({"TC": "11111111111"}, limit=7)
        self.assertTrue(query.endswith(" WHERE TC = %s LIMIT %s"))
        self.assertEqual(params, ("11111111111", 7))

    def test_limit_without_conditions(self):
        _, _, query, params = self._run({}, limit=3)
        self.assertTrue(query.endswith(" WHERE 1=1 LIMIT %s"))
        self.assertEqual(params, (3,))

    def test_limit_none_omits_limit(self):
        _, _, query, params = self._run({}, limit=None)
        self.assertNotIn("LIMIT", query)
        self.assertEqual(params, ())

    def test_limit_zero_is_treated_as_none(self):
        _, _, query, params = self._run({}, limit=0)
        self.assertNotIn("LIMIT", query)
        self.assertEqual(params, ())

    def test_negative_limit_is_treated_as_none(self):
        _, _, query, params = self._run({"TC": "11111111111"}, limit=-5)
        self.assertNotIn("LIMIT", query)
        self.assertEqual(params, ("11111111111",))

    def test_selects_all_declared_fields_from_table(self):
        _, _, query, _ = self._run({})
        self.assertTrue(query.startswith(f"SELECT {', '.join(HEADER)} FROM `109m` WHERE"))
        select = query[len("SELECT ") :].split(" FROM `109m`", 1)[0]
        self.assertEqual(select.split(", "), HEADER)


class TestSearchOutput(unittest.TestCase):
    def _search(self, batches, conditions=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patched_search(tmp.name, batches):
            return SearchService().search(conditions or {"TC": "1"})

    def test_rows_written_with_header_and_escaped_cells(self):
        row = _empty_row()
        row.update({"TC": "1", "AD": "=1+1", "SOYAD": "-2", "GSM": "+90"})
        path, count, _ = self._search([[row]])
        self.assertEqual(count, 1)
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], HEADER)
        self.assertEqual(rows[1][0], "1")
        self.assertEqual(rows[1][1:4], ["'=1+1", "'-2", "'+90"])

    def test_missing_fields_and_yok_become_empty_cells(self):
        path, count, _ = self._search([[{"TC": "1", "AD": "YOK", "SOYAD": None}]])
        self.assertEqual(count, 1)
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1][0], "1")
        self.assertEqual(rows[1][1:3], ["", ""])

    def test_count_sums_all_batches_and_rows(self):
        first = _empty_row()
        first["TC"] = "1"
        second = _empty_row()
        second["TC"] = "2"
        path, count, _ = self._search([[first], [second, dict(first)]])
        self.assertEqual(count, 3)
        with open(path, encoding="utf-8", newline="") as f:
            self.assertEqual(len(list(csv.reader(f))), 4)

    def test_output_file_is_owner_only(self):
        path, _, _ = self._search([[{"TC": "1"}]])
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_duration_is_non_negative(self):
        _, _, duration = self._search([[{"TC": "1"}]])
        self.assertGreaterEqual(duration, 0.0)

    def test_row_cells_follow_declared_column_order(self):
        values = {field: f"v{i}" for i, field in enumerate(HEADER)}
        row = dict(reversed(list(values.items())))
        path, _, _ = self._search([[row]])
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        expected = [values[field] for field in HEADER]
        self.assertEqual(rows[0], HEADER)
        self.assertEqual(rows[1], expected)

    def test_duration_is_end_minus_start(self):
        with tempfile.TemporaryDirectory() as tmp, patched_search(tmp) as patched:
            with patch("src.services.search.time.monotonic", side_effect=[2.0, 5.5]):
                _, _, duration = SearchService().search({})
            meta = Path(f"{patched.out}.meta.txt").read_text(encoding="utf-8")
        self.assertEqual(duration, 3.5)
        self.assertIn("sure\t3.50s", meta)

    def test_writer_failure_removes_partial_file(self):
        class _ExplodingRow(dict):
            def get(self, *_args):
                raise RuntimeError("hücre hatası")

        for label, batches, fail in (
            ("hücre", [[_ExplodingRow()]], None),
            ("sorgu", (), RuntimeError("sorgu hatası")),
        ):
            with (
                self.subTest(label=label),
                tempfile.TemporaryDirectory() as tmp,
                patched_search(tmp, batches, fail) as patched,
            ):
                with self.assertRaisesRegex(RuntimeError, "hatası"):
                    SearchService().search({"TC": "1"})
                self.assertFalse(patched.out.exists())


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
                self.assertRaises(QueryError) as raised,
            ):
                SearchService().search({"TC": TC})
            self.assertIn("bağlantı yok", str(raised.exception))
            self.assertFalse(fake_csv.exists())

    def test_successful_search_restricts_file_permissions(self):
        with tempfile.TemporaryDirectory() as tmp, patched_search(tmp, [[{"TC": "1"}]]) as patched:
            SearchService().search({"TC": "1"})
            mode = stat.S_IMODE(patched.out.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_taken_filename_gets_numeric_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            index_dir = Path(tmp) / "index"
            index_dir.mkdir()
            taken = index_dir / "search_20260101_000000_000000.csv"
            taken.write_text("eski", encoding="utf-8")
            with (
                patch("src.services.search.INDEX_DIR", index_dir),
                patch("src.paths.INDEX_DIR", index_dir),
                patch("src.services.search.datetime") as fake_datetime,
                patch("src.services.base.BaseService.iter_query", return_value=iter([[]])),
            ):
                fake_datetime.now.return_value = datetime(2026, 1, 1, 0, 0, 0, 0)
                path, count, _ = SearchService().search({})
            self.assertEqual(Path(path).name, "search_20260101_000000_000000_2.csv")
            self.assertEqual(count, 0)
            self.assertEqual(taken.read_text(encoding="utf-8"), "eski")


class TestSearchCsvEscaping(unittest.TestCase):
    def test_formula_cells_are_escaped(self):
        batch = [{"TC": "1", "AD": "=1+1", "SOYAD": "-2", "GSM": "+90"}]
        with tempfile.TemporaryDirectory() as tmp, patched_search(tmp, [batch]):
            path, count, _ = SearchService().search({"TC": "1"})
            self.assertEqual(count, 1)
            with open(path, encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[1][1:4], ["'=1+1", "'-2", "'+90"])


class TestSearchHardening(unittest.TestCase):
    def _search(self, conditions, tmp):
        with patched_search(tmp, [[{"TC": TC}]]):
            return SearchService().search(conditions)

    def test_unknown_field_is_not_used_in_sql(self):
        clauses, params = SearchService()._build_conditions({"TC = %s OR 1=1 --": "x"})
        self.assertEqual((clauses, params), ([], ()))

    def test_search_rejects_unknown_field(self):
        with self.assertRaises(ValueError):
            SearchService().search({"TC = %s OR 1=1 --": "x"})

    def test_full_search_logs_have_no_raw_pii(self):
        raw_tc = "12345678901"
        with (
            tempfile.TemporaryDirectory() as tmp,
            patched_search(tmp, [[{"TC": raw_tc, "AD": "GIZLIAD"}]]),
            self.assertLogs(level="DEBUG") as captured,
        ):
            SearchService().search({"TC": raw_tc, "AD": "GIZLIAD"})
        text = "\n".join(captured.output)
        self.assertNotIn(raw_tc, text)
        self.assertNotIn("GIZLIAD", text)
        self.assertIn("TC:", text)
        self.assertIn("AD:", text)

    def test_like_meta_characters_are_escaped(self):
        clauses, params = SearchService()._build_conditions({"AD": "%ali_"})
        self.assertIn("ESCAPE", clauses[0])
        self.assertEqual(params, ("%ali\\_",))

    def test_output_is_owner_only(self):
        with tempfile.TemporaryDirectory() as tmp, patched_search(tmp) as patched:
            SearchService().search({})
            mode = stat.S_IMODE(patched.out.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_meta_sidecar_is_masked(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._search({"TC": "12345678901"}, tmp)
            meta = (Path(tmp) / "search.csv.meta.txt").read_text(encoding="utf-8")
        self.assertIn("123*****01", meta)
        self.assertNotIn("12345678901", meta)
        self.assertIn("satir\t1", meta)


class TestSearchLive(unittest.TestCase):
    def setUp(self):
        if not _live_ready():
            self.skipTest(_SKIP)

    def _cleanup(self, path: str):
        for target in (Path(path), Path(f"{path}.meta.txt")):
            self.addCleanup(target.unlink, missing_ok=True)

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
