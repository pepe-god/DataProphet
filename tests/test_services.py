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
    build_conditions,
    build_parent_criteria,
    build_query_condition,
    like_param,
    parent_criteria,
)
from tests import _runtime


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


def _service_with_conn(testcase, conn):
    """`_get_connection`'ı sahte bağlantıyla değiştirilmiş servis döndürür."""
    patcher = patch.object(
        BaseService, "_get_connection", return_value=contextlib.nullcontext(conn)
    )
    patcher.start()
    testcase.addCleanup(patcher.stop)
    return BaseService()


class TestGetConnection(unittest.TestCase):
    def test_provider_exception_becomes_query_error(self):
        with (
            patch(
                "src.services.base.DatabaseProvider.get_connection",
                side_effect=RuntimeError("havuz yok"),
            ),
            self.assertRaises(QueryError) as ctx,
            BaseService()._get_connection("FULLDATA"),
        ):
            pass
        self.assertIn("[FULLDATA]", str(ctx.exception))
        self.assertIn("havuz yok", str(ctx.exception))

    def test_none_connection_becomes_query_error(self):
        with (
            patch("src.services.base.DatabaseProvider.get_connection", return_value=None),
            self.assertRaises(QueryError) as ctx,
            BaseService()._get_connection("109m"),
        ):
            pass
        self.assertIn("[109m]", str(ctx.exception))
        self.assertIn("bağlantı havuzu yok", str(ctx.exception))

    def test_yields_connection_and_closes_it(self):
        conn = _FakeConn(_FakeCursor())
        with (
            patch("src.services.base.DatabaseProvider.get_connection", return_value=conn),
            BaseService()._get_connection("FULLDATA") as yielded,
        ):
            self.assertIs(yielded, conn)
            self.assertFalse(conn.closed)
        self.assertTrue(conn.closed)

    def test_connection_closed_when_body_raises(self):
        conn = _FakeConn(_FakeCursor())
        with (
            patch("src.services.base.DatabaseProvider.get_connection", return_value=conn),
            self.assertRaises(ValueError),
            BaseService()._get_connection("FULLDATA"),
        ):
            raise ValueError("gövde hatası")
        self.assertTrue(conn.closed)

    def test_close_error_is_suppressed(self):
        conn = _FakeConn(_FakeCursor(), close_error=RuntimeError("kapanmadı"))
        with (
            patch("src.services.base.DatabaseProvider.get_connection", return_value=conn),
            BaseService()._get_connection("FULLDATA") as yielded,
        ):
            self.assertIs(yielded, conn)
        self.assertTrue(conn.closed)


class TestExecuteQuery(unittest.TestCase):
    def test_returns_rows_and_closes_cursor(self):
        cursor = _FakeCursor(rows=[{"TC": "1"}])
        conn = _FakeConn(cursor)
        service = _service_with_conn(self, conn)
        rows = service.execute_query("FULLDATA", "SELECT 1", ("p",))
        self.assertEqual(rows, [{"TC": "1"}])
        self.assertEqual(cursor.executed, [("SELECT 1", ("p",))])
        self.assertEqual(conn.cursor_kwargs, [{"dictionary": True}])
        self.assertTrue(cursor.closed)

    def test_execute_error_becomes_query_error(self):
        cursor = _FakeCursor(fail_on_execute=True)
        service = _service_with_conn(self, _FakeConn(cursor))
        with self.assertRaises(QueryError) as ctx:
            service.execute_query("FULLDATA", "SELECT 1")
        self.assertIn("Sorgu: SELECT 1", str(ctx.exception))
        self.assertTrue(cursor.closed)

    def test_fetch_error_becomes_query_error(self):
        cursor = _FakeCursor(fail_on_fetchall=True)
        service = _service_with_conn(self, _FakeConn(cursor))
        with self.assertRaises(QueryError) as ctx:
            service.execute_query("109m", "SELECT 2")
        self.assertIn("[109m]", str(ctx.exception))
        self.assertIn("fetchall patladı", str(ctx.exception))

    def test_full_data_errors_log_at_error_level(self):
        service = _service_with_conn(self, _FakeConn(_FakeCursor(fail_on_execute=True)))
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            service.execute_query("FULLDATA", "SELECT 1")
        self.assertEqual(captured.records[0].levelno, logging.ERROR)

    def test_other_sections_log_at_warning_level(self):
        service = _service_with_conn(self, _FakeConn(_FakeCursor(fail_on_execute=True)))
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            service.execute_query("109m", "SELECT 1")
        self.assertEqual(captured.records[0].levelno, logging.WARNING)

    def test_dynamic_full_data_name_logs_at_error_level(self):
        section = "".join(["FULL", "DATA"])
        service = _service_with_conn(self, _FakeConn(_FakeCursor(fail_on_execute=True)))
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            service.execute_query(section, "SELECT 1")
        self.assertEqual(captured.records[0].levelno, logging.ERROR)

    def test_section_name_sorting_does_not_decide_level(self):
        # Yalnızca tam FULLDATA eşleşmesi ERROR üretmeli; "ZZZ" >= "FULLDATA" olsa da değil.
        service = _service_with_conn(self, _FakeConn(_FakeCursor(fail_on_execute=True)))
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            service.execute_query("ZZZ", "SELECT 1")
        self.assertEqual(captured.records[0].levelno, logging.WARNING)

    def test_error_level_is_keyword_only(self):
        with self.assertRaises(TypeError):
            _raise_query_error("SELECT 1", RuntimeError("x"), "109m")


class TestExecuteQueryWithConn(unittest.TestCase):
    def test_missing_connection_raises_query_error(self):
        with self.assertRaises(QueryError) as ctx:
            BaseService().execute_query_with_conn(None, "SELECT 1")
        self.assertIn("SELECT 1", str(ctx.exception))
        self.assertIn("Bağlantı yok", str(ctx.exception))

    def test_returns_rows(self):
        cursor = _FakeCursor(rows=[{"AD": "ALİ"}])
        conn = _FakeConn(cursor)
        rows = BaseService().execute_query_with_conn(conn, "SELECT 1", ("p",))
        self.assertEqual(rows, [{"AD": "ALİ"}])
        self.assertEqual(cursor.executed, [("SELECT 1", ("p",))])
        self.assertEqual(conn.cursor_kwargs, [{"dictionary": True}])
        self.assertTrue(cursor.closed)

    def test_query_error_has_no_section_prefix(self):
        cursor = _FakeCursor(fail_on_execute=True)
        with self.assertRaises(QueryError) as ctx:
            BaseService().execute_query_with_conn(_FakeConn(cursor), "SELECT 3")
        message = str(ctx.exception)
        self.assertTrue(message.startswith("sorgu hatası: execute patladı"))
        self.assertIn("Sorgu: SELECT 3", message)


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

    def test_yields_batches_until_empty_with_batch_size_and_params(self):
        cursor = _FakeCursor([[{"TC": "1"}], [{"TC": "2"}]])
        conn = _FakeConn(cursor)
        batches = list(
            _service_with_conn(self, conn).iter_query("109m", "SELECT 1", ("p",), batch_size=2)
        )
        self.assertEqual(batches, [[{"TC": "1"}], [{"TC": "2"}]])
        self.assertEqual(cursor.executed, [("SELECT 1", ("p",))])
        self.assertEqual(cursor.fetch_sizes, [2, 2, 2])
        self.assertEqual(conn.cursor_kwargs, [{"dictionary": True, "buffered": False}])
        self.assertTrue(cursor.closed)

    def test_default_batch_size_is_5000(self):
        cursor = _FakeCursor([[{"TC": "1"}]])
        list(self._service(cursor).iter_query("109m", "SELECT 1"))
        self.assertEqual(cursor.fetch_sizes, [5000, 5000])

    def test_full_data_logs_error_on_execute_failure(self):
        cursor = _FakeCursor(fail_on_execute=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("FULLDATA", "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.ERROR)

    def test_other_sections_log_warning_on_execute_failure(self):
        cursor = _FakeCursor(fail_on_execute=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("109m", "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.WARNING)

    def test_dynamic_full_data_name_still_logs_error(self):
        # Değer eşitliği (identity değil) ölçülür: DB'den gelen section adı
        # sabit literal ile aynı nesne olmak zorunda değildir.
        section = "".join(["FULL", "DATA"])
        cursor = _FakeCursor(fail_on_execute=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query(section, "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.ERROR)

    def test_full_data_logs_error_on_fetch_failure(self):
        cursor = _FakeCursor(fail_on_fetch=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("FULLDATA", "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.ERROR)

    def test_other_sections_log_warning_on_fetch_failure(self):
        cursor = _FakeCursor(fail_on_fetch=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("109m", "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.WARNING)

    def test_dynamic_full_data_name_logs_error_on_fetch_failure(self):
        section = "".join(["FULL", "DATA"])
        cursor = _FakeCursor(fail_on_fetch=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query(section, "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.ERROR)

    def test_section_sorting_does_not_decide_execute_level(self):
        cursor = _FakeCursor(fail_on_execute=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("ZZZ", "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.WARNING)

    def test_section_sorting_does_not_decide_fetch_level(self):
        cursor = _FakeCursor(fail_on_fetch=True)
        with self.assertLogs(level="DEBUG") as captured, self.assertRaises(QueryError):
            list(self._service(cursor).iter_query("ZZZ", "SELECT 1"))
        self.assertEqual(captured.records[-1].levelno, logging.WARNING)

    def test_cursor_close_error_is_suppressed(self):
        cursor = _FakeCursor([[{"TC": "1"}]], fail_on_close=True)
        batches = list(self._service(cursor).iter_query("109m", "SELECT 1"))
        self.assertEqual(batches, [[{"TC": "1"}]])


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
        self.assertEqual(build_query_condition("AD", "MEH%"), "AD LIKE %s ESCAPE '\\\\'")

    def test_like_meta_characters_are_escaped(self):
        self.assertEqual(like_param("%ali_"), "%ali\\_")
        self.assertEqual(like_param("a\\b"), "a\\\\b")

    def test_plain_value_uses_equality(self):
        self.assertEqual(build_query_condition("SOYAD", "YILMAZ"), "SOYAD = %s")

    def test_injected_field_is_rejected(self):
        with self.assertRaises(ValueError):
            build_query_condition("TC = %s OR 1=1 --", "x")

    def test_malformed_fields_are_rejected(self):
        for field in ("ad", "1AD", "AD-TC", "", "AD TC"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                build_query_condition(field, "x")

    def test_all_declared_and_mapped_fields_are_accepted(self):
        from src.models import DB_FIELDS_LIST
        from src.old101.service import SEARCH_FIELDS

        for field in (*DB_FIELDS_LIST, *SEARCH_FIELDS.values()):
            with self.subTest(field=field):
                self.assertEqual(build_query_condition(field, "x"), f"{field} = %s")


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

    def test_missing_parent_directories_are_created(self):
        path = os.path.join("alt", "dizin", "arama.csv")
        self.assertEqual(BaseService().save_to_csv(path, ["AD"], [["ALİ"]]), path)
        self.assertTrue(os.path.isdir(os.path.join("alt", "dizin")))
        self.assertTrue(os.path.exists(path))

    def test_existing_parent_directory_is_reused(self):
        os.makedirs("mevcut")
        path = os.path.join("mevcut", "arama.csv")
        self.assertEqual(BaseService().save_to_csv(path, ["AD"], [["ALİ"]]), path)
        self.assertTrue(os.path.exists(path))

    def test_metadata_skipped_when_not_given(self):
        BaseService().save_to_csv("sade.csv", ["AD"], [["ALİ"]])
        self.assertFalse(os.path.exists("sade.csv.meta.txt"))

    def test_metadata_write_failure_removes_csv_and_restricts_it(self):
        from src.utils import restrict_file as real_restrict_file

        observed = {}

        def _spy(path):
            real_restrict_file(path)
            with contextlib.suppress(OSError):
                observed["mode"] = stat.S_IMODE(os.stat(path).st_mode)

        with (
            patch("src.utils.write_metadata", side_effect=OSError("disk dolu")),
            patch("src.utils.restrict_file", side_effect=_spy),
            self.assertRaises(OSError),
        ):
            BaseService().save_to_csv("meta.csv", ["AD"], [["ALİ"]], metadata={"adet": 1})
        self.assertEqual(observed["mode"], 0o600)
        self.assertFalse(os.path.exists("meta.csv"))
        self.assertFalse(os.path.exists("meta.csv.meta.txt"))

    def test_row_write_failure_removes_partial_file(self):
        def _rows():
            yield ["ALİ"]
            raise RuntimeError("disk doldu")

        with self.assertRaises(RuntimeError):
            BaseService().save_to_csv("bozuk.csv", ["AD"], _rows())
        self.assertFalse(os.path.exists("bozuk.csv"))


class TestBuildConditions(unittest.TestCase):
    def test_whitelist_skip_empty_and_like_escape(self):
        clauses, params = build_conditions(
            {"AD": "%ali_", "BAD": "x", "SOYAD": ""},
            allowed={"AD", "SOYAD"},
            skip_empty=True,
        )
        self.assertEqual(clauses, ["AD LIKE %s ESCAPE '\\\\'"])
        self.assertEqual(params, ["%ali\\_"])

    def test_parent_criteria_matches_person_wrapper(self):
        person = SimpleNamespace(ANNETC="11111111111", BABATC="", TC="12345678901")
        self.assertEqual(
            parent_criteria(person.ANNETC, person.BABATC, person.TC),
            build_parent_criteria(person),
        )

    def test_build_conditions_without_whitelist_rejects_injected_field(self):
        with self.assertRaises(ValueError):
            build_conditions({"TC = %s OR 1=1 --": "x"})

    def test_build_conditions_without_whitelist_accepts_valid_field(self):
        self.assertEqual(build_conditions({"AD": "YILMAZ"}), (["AD = %s"], ["YILMAZ"]))


if __name__ == "__main__":
    unittest.main()
