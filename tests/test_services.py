import contextlib
import logging
import os
import stat
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.services.base import (
    BaseService,
    QueryError,
    _raise_query_error,
    build_parent_criteria,
    build_query_condition,
)


def _runtime(text: str) -> str:
    """DB'den gelen gibi yeni bir str üretir; kimlik karşılaştırmasını yakalar."""
    return "".join([text[:2], text[2:]])


class _FakeCursor:
    """Sahte imleç; hataları isteğe bağlı olarak tetikler."""

    def __init__(
        self,
        batches=(),
        rows=(),
        *,
        fail_on_execute=False,
        fail_on_fetch=False,
        fail_on_fetchall=False,
        fail_on_close=False,
    ):
        self._batches = [list(batch) for batch in batches]
        self._rows = list(rows)
        self._fail_on_execute = fail_on_execute
        self._fail_on_fetch = fail_on_fetch
        self._fail_on_fetchall = fail_on_fetchall
        self._fail_on_close = fail_on_close
        self.closed = False
        self.executed = []
        self.fetch_sizes = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        self.close()
        return False

    def execute(self, query, params):
        if self._fail_on_execute:
            raise RuntimeError("execute patladı")
        self.executed.append((query, params))

    def fetchall(self):
        if self._fail_on_fetchall:
            raise RuntimeError("fetchall patladı")
        return self._rows

    def fetchmany(self, size):
        self.fetch_sizes.append(size)
        if self._fail_on_fetch:
            raise RuntimeError("sürücü koptu")
        return self._batches.pop(0) if self._batches else []

    def close(self):
        if self._fail_on_close:
            raise RuntimeError("kapatma hatası")
        self.closed = True


class _FakeConn:
    def __init__(self, cursor, close_error=None):
        self._cursor = cursor
        self._close_error = close_error
        self.closed = False
        self.cursor_kwargs = []

    def cursor(self, **kwargs):
        self.cursor_kwargs.append(kwargs)
        return self._cursor

    def close(self):
        self.closed = True
        if self._close_error:
            raise self._close_error

class TestIterQuery(unittest.TestCase):
    def _service(self, cursor):
        return _service_with_conn(self, _FakeConn(cursor))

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

    def test_execute_error_becomes_query_error(self):
        cursor = _FakeCursor(fail_on_execute=True)
        with self.assertRaises(QueryError) as ctx:
            list(self._service(cursor).iter_query("109m", "SELECT 1"))
        self.assertIn("Sorgu: SELECT 1", str(ctx.exception))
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

    def test_longer_numeric_birth_value_is_not_a_year(self):
        self.assertEqual(build_query_condition("DOGUMTARIHI", "19850"), "DOGUMTARIHI = %s")

    def test_shorter_numeric_birth_value_is_not_a_year(self):
        self.assertEqual(build_query_condition("DOGUMTARIHI", "198"), "DOGUMTARIHI = %s")

    def test_four_digit_value_of_other_field_stays_equality(self):
        # Alan adı karşılaştırması yıl kısaltmasını yalnız DOGUMTARIHI'ye uygulamalı.
        self.assertEqual(build_query_condition("TC", "1985"), "TC = %s")
        self.assertEqual(build_query_condition("AD", "1985"), "AD = %s")

    def test_runtime_field_name_value_is_compared_by_equality(self):
        self.assertEqual(
            build_query_condition(_runtime("DOGUMTARIHI"), "1985"),
            "LEFT(DOGUMTARIHI, 4) = %s",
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

    def test_successful_file_is_owner_only(self):
        BaseService().save_to_csv("izin.csv", ["AD"], [["ALİ"]])
        self.assertEqual(stat.S_IMODE(os.stat("izin.csv").st_mode), 0o600)

if __name__ == "__main__":
    unittest.main()
