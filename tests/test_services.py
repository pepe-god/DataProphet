import contextlib
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.services.base import (
    BaseService,
    QueryError,
    build_parent_criteria,
    build_query_condition,
)


class _FakeCursor:
    def __init__(self, batches, fail_on_fetch=False):
        self._batches = list(batches)
        self._fail_on_fetch = fail_on_fetch
        self.closed = False

    def execute(self, query, params):
        self.query = query

    def fetchmany(self, size):
        if self._fail_on_fetch:
            raise RuntimeError("sürücü koptu")
        return self._batches.pop(0) if self._batches else []

    def close(self):
        self.closed = True


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, **_kwargs):
        return self._cursor


class TestIterQuery(unittest.TestCase):
    def _service(self, cursor):
        service = BaseService()
        cm = contextlib.nullcontext(_FakeConn(cursor))
        patcher = patch.object(BaseService, "_get_connection", return_value=cm)
        patcher.start()
        self.addCleanup(patcher.stop)
        return service

    def test_consumer_error_is_not_wrapped_as_query_error(self):
        cursor = _FakeCursor([[{"TC": "1"}]])
        with self.assertRaises(ValueError):
            for _ in self._service(cursor).iter_query("FULLDATA", "SELECT 1"):
                raise ValueError("yazma hatası")
        self.assertTrue(cursor.closed)

    def test_driver_error_becomes_query_error(self):
        cursor = _FakeCursor([], fail_on_fetch=True)
        with self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("FULLDATA", "SELECT 1"))
        self.assertTrue(cursor.closed)


class TestBuildQueryCondition(unittest.TestCase):
    def test_birth_year_uses_left(self):
        self.assertEqual(
            build_query_condition("DOGUMTARIHI", "1985"),
            "LEFT(DOGUMTARIHI, 4) = %s",
        )

    def test_full_birth_date_uses_equality(self):
        self.assertEqual(
            build_query_condition("DOGUMTARIHI", "1985-01-02"),
            "DOGUMTARIHI = %s",
        )

    def test_wildcard_uses_like(self):
        self.assertEqual(build_query_condition("AD", "MEH%"), "AD LIKE %s")

    def test_plain_value_uses_equality(self):
        self.assertEqual(build_query_condition("SOYAD", "YILMAZ"), "SOYAD = %s")


class TestBuildParentCriteria(unittest.TestCase):
    def test_invalid_anne_tc_is_skipped(self):
        person = SimpleNamespace(ANNETC="ABC", BABATC="12345678901", TC="12345678901")
        criteria, params = build_parent_criteria(person)
        self.assertEqual(criteria, "(BABATC = %s) AND TC != %s")
        self.assertEqual(params, ["12345678901", "12345678901"])

    def test_both_parents_valid(self):
        person = SimpleNamespace(ANNETC="11111111111", BABATC="12345678901", TC="12345678901")
        criteria, params = build_parent_criteria(person)
        self.assertEqual(criteria, "(ANNETC = %s OR BABATC = %s) AND TC != %s")
        self.assertEqual(params, ["11111111111", "12345678901", "12345678901"])

    def test_no_valid_parents_returns_empty(self):
        person = SimpleNamespace(ANNETC=None, BABATC="", TC="12345678901")
        self.assertEqual(build_parent_criteria(person), ("", []))


class TestSaveToCsv(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        os.chdir(self._tmp.name)
        self.addCleanup(os.chdir, self._old_cwd)

    def test_bare_filename_works_in_cwd(self):
        result = BaseService().save_to_csv("arama.csv", ["AD", "SOYAD"], [["ALİ", "YILMAZ"]])
        self.assertEqual(result, "arama.csv")
        self.assertTrue(os.path.exists("arama.csv"))
        with open("arama.csv", encoding="utf-8", newline="") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "AD,SOYAD")
        self.assertIn("ALİ,YILMAZ", lines[1])

    def test_metadata_sidecar_written(self):
        BaseService().save_to_csv(
            "aile.csv",
            ["AD"],
            [["ALİ"]],
            metadata={"kaynak": "109m", "adet": 1},
        )
        meta_path = "aile.csv.meta.txt"
        self.assertTrue(os.path.exists(meta_path))
        with open(meta_path, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("kaynak\t109m", content)
        self.assertIn("adet\t1", content)


if __name__ == "__main__":
    unittest.main()
