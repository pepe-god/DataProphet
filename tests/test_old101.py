import asyncio
import csv
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from nicegui.client import Client
from nicegui.page import page

from src.database import ConfigError, DatabaseProvider
from src.old101 import service as old_service
from src.old101.service import CSV_HEADER_TREE, SEARCH_FIELDS, Old101Service
from src.old101.ui import DEFAULT_RESULT_LIMIT, STATUS_READY, Old101App
from src.services.base import QueryError
from src.services.family import FamilyExportError
from src.utils import write_csv

VALID_TC = "10000000001"
CONFIG_TEXT = """[data109m]
database = 109m

[data101m]
database = 101m
port = 3307
connect_timeout = 10
read_timeout = 600

[GSMDATA]
database = 140gsm
port = 3307
connect_timeout = 10
"""


def person(tc, name, *, mother="", father="", dogum="19800101", adi=None):
    return {
        "TC": tc,
        "ADI": adi or name,
        "SOYADI": "Yaşar",
        "DOGUMTARIHI": dogum,
        "NUFUSIL": "İzmir",
        "NUFUSILCE": "Konak",
        "ANNEADI": "A_% Anne",
        "ANNETC": mother,
        "BABAADI": "Baba",
        "BABATC": father,
        "UYRUK": "T.C.",
    }


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.query = ""
        self.params: tuple = ()
        self.executed: list[tuple[str, tuple]] = []
        self.closed = False
        self.fail_on_call = None
        self.fail_on_fetch = None
        self.close_error: Exception | None = None
        self.fetch_sizes: list[int] = []
        self._fetch_offset = 0

    def fetchmany(self, size):
        """Akıtmalı aramayı taklit eder; SQL LIMIT'i de uygular."""
        self.fetch_sizes.append(size)
        if self.fail_on_fetch == len(self.fetch_sizes):
            raise RuntimeError("fetch boom")
        rows = self.db.search_rows
        if "LIMIT %s" in self.query:
            rows = rows[: int(self.params[-1])]
        batch = rows[self._fetch_offset : self._fetch_offset + size]
        self._fetch_offset += len(batch)
        return batch

    def execute(self, query, params=()):
        self.query = query
        self.params = tuple(params)
        self.executed.append((query, self.params))
        if self.fail_on_call == len(self.executed):
            raise RuntimeError("boom")

    def fetchall(self):
        query, params = self.query, self.params
        if "TC, GSM FROM" in query:
            return [
                {"TC": tc, "GSM": row.get("GSM")}
                for tc in params
                for row in self.db.gsm.get(str(tc), [])
                if row.get("GSM")
            ]
        if "GSM FROM" in query:
            return self.db.gsm.get(str(params[0]), [])
        if "WHERE TC IN" in query:
            return [self.db.people[str(tc)] for tc in params if str(tc) in self.db.people]
        if "ANNETC IN" in query:
            half = len(params) // 2
            mothers, fathers = set(params[:half]), set(params[half:])
            return [
                row
                for row in self.db.people.values()
                if row.get("ANNETC") in mothers or row.get("BABATC") in fathers
            ]
        if "TC != %s" in query:
            fields = []
            if "ANNETC = %s" in query:
                fields.append("ANNETC")
            if "BABATC = %s" in query:
                fields.append("BABATC")
            values = [str(p) for p in params[:-1]]
            own = str(params[-1])
            return [
                row
                for row in self.db.people.values()
                if str(row.get("TC") or "") != own
                and any(str(row.get(field) or "") in values for field in fields)
            ]
        if "LIMIT %s OFFSET %s" in query:
            limit, offset = params[-2], params[-1]
            return self.db.search_rows[int(offset) : int(offset) + int(limit)]
        if "ANNETC = %s OR BABATC = %s" in query:
            return [
                row
                for row in self.db.people.values()
                if row.get("ANNETC") == params[0] or row.get("BABATC") == params[1]
            ]
        if "WHERE TC = %s" in query:
            row = self.db.people.get(str(params[0]))
            return [row] if row else []
        return []

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        self.close()
        return False

    def close(self):
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


class FakeConnection:
    def __init__(self, db):
        self.db = db
        self.cursors: list[FakeCursor] = []
        self.closed = False

    def cursor(self, **_kwargs):
        cursor = FakeCursor(self.db)
        self.cursors.append(cursor)
        return cursor

    def close(self):
        self.closed = True


class FakeDB:
    def __init__(self, *, people=None, gsm=None, search_rows=None):
        self.people = people or {}
        self.gsm = gsm or {}
        self.search_rows = search_rows or []
        self.connections: list[FakeConnection] = []

    def connect(self, **_params):
        conn = FakeConnection(self)
        self.connections.append(conn)
        return conn


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "config.ini"
        self.config_path.write_text(CONFIG_TEXT, encoding="utf-8")
        self.index_patch = patch.object(old_service, "INDEX_DIR", self.root)
        self.index_patch.start()
        self.addCleanup(self.index_patch.stop)
        self.env_patch = patch.dict(os.environ, {"DATAPROPHET_CONFIG": str(self.config_path)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        DatabaseProvider.closeall()
        self.addCleanup(DatabaseProvider.closeall)

        self.db = FakeDB()
        self._next_conn = None
        self._conn_by_section = {}
        self._conn_errors = {}
        conn_patch = patch.object(
            DatabaseProvider, "get_connection", side_effect=self._fake_connection
        )
        conn_patch.start()
        self.addCleanup(conn_patch.stop)
        self.service = Old101Service()

    def _fake_connection(self, section):
        if section in self._conn_errors:
            raise self._conn_errors.pop(section)
        if section in self._conn_by_section:
            return self._conn_by_section.pop(section)
        if self._next_conn is not None:
            conn, self._next_conn = self._next_conn, None
            return conn
        conn = FakeConnection(self.db)
        self.db.connections.append(conn)
        return conn

    def _broken_conn(self, *, fail_on_call=0, fail_on_fetch=0, close_error=None):
        conn = FakeConnection(self.db)
        cursor = FakeCursor(self.db)
        cursor.fail_on_call = fail_on_call
        cursor.fail_on_fetch = fail_on_fetch
        cursor.close_error = close_error
        conn.cursor = Mock(return_value=cursor)
        self._next_conn = conn
        return conn, cursor

    def make_family_db(self):
        main = person(VALID_TC, "Ali", mother="20000000001", father="30000000001")
        mother = person("20000000001", "Ayşe", mother="40000000001", father="50000000001")
        father = person(
            "30000000001", "Mehmet", mother="17000000001", father="18000000001", adi="Mehmet"
        )
        people = {
            row["TC"]: row
            for row in [
                main,
                mother,
                father,
                person("40000000001", "Büyükanne", adi="Büyükanne"),
                person("50000000001", "Büyükbaba", adi="Büyükbaba"),
                person("17000000001", "Anneanne", adi="Anneanne"),
                person("18000000001", "Dede", adi="Dede"),
                person("60000000001", "Çocuk", mother=VALID_TC, adi="Çocuk"),
                person("14000000001", "Torun", mother="60000000001", adi="Torun"),
                person("70000000001", "Kardeş", mother="20000000001", adi="Kardeş"),
                person("80000000001", "Yeğen", mother="70000000001", adi="Yeğen"),
                person("13000000001", "Torun Yeğen", mother="80000000001", adi="Torun Yeğen"),
                person("90000000001", "Dayı", mother="40000000001", adi="Dayı"),
                person("11000000001", "Kuzen", mother="90000000001", adi="Kuzen"),
                person("12000000001", "Kuzen Çocuk", mother="11000000001", adi="Kuzen Çocuk"),
                person("15000000001", "Amca", mother="17000000001", adi="Amca"),
                person("16000000001", "Amca Kuzen", mother="15000000001", adi="Amca Kuzen"),
            ]
        }
        self.db.people = people
        self.db.gsm = {
            VALID_TC: [{"GSM": "555"}, {"GSM": ""}],
            "20000000001": [{"GSM": "111"}],
        }
        return people

    def _search_cursor(self):
        return self.db.connections[0].cursors[0]

    @staticmethod
    def _gsm_values(path: Path) -> set[str]:
        with path.open(encoding="utf-8", newline="") as handle:
            return {row["GSM"] for row in csv.DictReader(handle)}

    def test_connect_error_is_wrapped(self):
        self._conn_errors["data101m"] = RuntimeError("no db")
        with self.assertRaisesRegex(QueryError, "bağlantı kurulamadı"):
            self.service.search({"Adı": "Ali"})
        self.assertEqual(list(self.root.glob("search_*.csv")), [])

    def test_query_error_is_wrapped_and_resources_close(self):
        conn, cursor = self._broken_conn(fail_on_call=1)
        with self.assertRaisesRegex(QueryError, "sorgu hatası"):
            self.service.family_tree(VALID_TC)
        self.assertTrue(cursor.closed)
        self.assertTrue(conn.closed)

    def test_batch_helpers_group_people(self):
        self.make_family_db()
        self.assertEqual(self.service._parent_tc({"ANNETC": None}, "ANNETC"), "")
        self.assertEqual(set(self.service._people_by_tc([VALID_TC, "99999999999"])), {VALID_TC})
        self.assertEqual(len(self.service._children_by_parent([VALID_TC])[VALID_TC]), 1)
        self.assertEqual(self.service._children_by_parent(["bad"]), {})
        self.assertEqual(len(self.service._siblings(self.db.people[VALID_TC])), 1)

        executed = [
            (query, params)
            for conn in self.db.connections
            for cursor in conn.cursors
            for query, params in cursor.executed
        ]
        self.assertIn(
            (f"{old_service._SELECT} WHERE TC IN (%s,%s)", (VALID_TC, "99999999999")),
            executed,
        )
        self.assertTrue(
            any(
                "ANNETC IN (%s) OR BABATC IN (%s)" in query and params == (VALID_TC, VALID_TC)
                for query, params in executed
            )
        )

    def test_batch_helpers_split_chunks_at_limit(self):
        self.make_family_db()
        tcs = [VALID_TC, "20000000001", "30000000001"]
        with patch.object(old_service, "IN_CHUNK_SIZE", 2):
            people = self.service._people_by_tc(tcs)
            grouped = self.service._children_by_parent(tcs)

        self.assertEqual(set(people), set(tcs))
        self.assertIn("60000000001", [row["TC"] for row in grouped[VALID_TC]])
        # Son dilim (yalnız baba) de gruplanmalı: sınır taşması regresyonunu yakalar.
        self.assertIn(VALID_TC, [row["TC"] for row in grouped["30000000001"]])
        executed = [
            (query, params)
            for conn in self.db.connections
            for cursor in conn.cursors
            for query, params in cursor.executed
        ]
        tc_chunks = [params for query, params in executed if "WHERE TC IN" in query]
        self.assertEqual([len(chunk) for chunk in tc_chunks], [2, 1])
        child_chunks = [params for query, params in executed if "ANNETC IN" in query]
        self.assertEqual([len(chunk) // 2 for chunk in child_chunks], [2, 1])
        self.assertTrue(
            all(chunk[: len(chunk) // 2] == chunk[len(chunk) // 2 :] for chunk in child_chunks)
        )

    def test_cell_sanitizes_formula_and_label_strips(self):
        self.assertEqual(self.service._cell({"ADI": "=BAD"}, "Kategori", "Yok")[2], "'=BAD")
        self.assertEqual(
            self.service._label({"ADI": "Ali", "SOYADI": "Yaşar"}, "'ın Çocuğu"),
            "Ali Yaşar'ın Çocuğu",
        )
        self.assertEqual(
            self.service._label({"ADI": "Ali", "SOYADI": None}, "'ın Çocuğu"),
            "Ali'ın Çocuğu",
        )

    def test_write_failure_removes_partial_file(self):
        path = self.root / "partial.csv"
        path.write_text("x", encoding="utf-8")
        with patch("src.utils.os.open", side_effect=OSError("disk")), self.assertRaises(OSError):
            write_csv(path, ["h"], [["v"]])
        self.assertFalse(path.exists())

    def test_family_tree_writes_full_relations(self):
        self.make_family_db()
        message, count = self.service.family_tree(VALID_TC)
        self.assertEqual(count, 17)
        self.assertIn("Kaydedildi:", message)
        path = next(self.root.glob("Ali_Yaşar*.csv"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        text = path.read_text(encoding="utf-8")
        rows = list(csv.reader(text.splitlines()))
        header = rows[0]
        self.assertEqual(header, CSV_HEADER_TREE)
        tc_index, gsm_index = header.index("TC"), header.index("GSM")
        gsm_by_tc = {row[tc_index]: row[gsm_index] for row in rows[1:]}
        self.assertEqual(gsm_by_tc[VALID_TC], "555")
        self.assertEqual(gsm_by_tc["20000000001"], "111")
        self.assertEqual(gsm_by_tc["60000000001"], "Yok")
        for expected in (
            "Ana Kayıt",
            "Anne",
            "Baba",
            "Büyükanne (Anne'nin Anne)",
            "Büyükbaba (Anne'nin Baba)",
            "Çocuk",
            "Kardeşi",
            "Yeğeni",
            "Dayı/Teyze",
            "Amca/Hala",
            "Kuzen",
            "Çocuk Yaşar'ın Çocuğu",
        ):
            self.assertIn(expected, text)

    def test_family_tree_without_relatives_and_bad_parent_tc(self):
        main = person(VALID_TC, "Ali", mother="123", father="")
        self.db.people = {VALID_TC: main}
        message, count = self.service.family_tree(VALID_TC)
        self.assertEqual(count, 1)
        self.assertIn("Kaydedildi:", message)
        path = next(self.root.glob("Ali_Yaşar*.csv"))
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("Anne\n", text)
        self.assertIn("Ana Kayıt", text)

    def test_family_tree_deduplicates_same_parent_tc(self):
        parent_tc = "20000000001"
        self.db.people = {
            VALID_TC: person(VALID_TC, "Ali", mother=parent_tc, father=parent_tc),
            parent_tc: person(parent_tc, "Ebeveyn"),
        }
        message, count = self.service.family_tree(VALID_TC)
        self.assertTrue(message.startswith("Kaydedildi: "))
        self.assertEqual(count, 2)
        path = next(self.root.glob("Ali_Yaşar*.csv"))
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["Kategori"] for row in rows], ["Ana Kayıt", "Anne"])

    def test_family_tree_skips_missing_grandparent(self):
        mother_tc = "20000000001"
        self.db.people = {
            VALID_TC: person(VALID_TC, "Ali", mother=mother_tc),
            mother_tc: person(mother_tc, "Ayşe", mother="40000000001", father="50000000001"),
        }
        message, count = self.service.family_tree(VALID_TC)
        self.assertTrue(message.startswith("Kaydedildi: "))
        self.assertEqual(count, 2)
        path = next(self.root.glob("Ali_Yaşar*.csv"))
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["Kategori"] for row in rows], ["Ana Kayıt", "Anne"])

    def test_family_tree_missing_record_and_invalid_tc(self):
        with self.assertRaisesRegex(ValueError, "Geçersiz TC"):
            self.service.family_tree("123")
        self.assertEqual(self.service.family_tree("99999999999"), ("Kayıt bulunamadı.", 0))
        self.assertEqual(list(self.root.glob("*.csv")), [])

    def test_family_tree_uses_unique_path(self):
        self.make_family_db()
        self.service.family_tree(VALID_TC)
        self.service.family_tree(VALID_TC)
        self.assertEqual(len(list(self.root.glob("Ali_Yaşar*.csv"))), 2)
        self.assertTrue((self.root / "Ali_Yaşar_2.csv").exists())

    def test_family_tree_success_logs_omit_person_name_and_output_path(self):
        self.make_family_db()
        with self.assertLogs(level="INFO") as logs:
            message, count = self.service.family_tree(VALID_TC)
        self.assertEqual(count, 17)
        self.assertIn("Kaydedildi:", message)
        output = "\n".join(logs.output)
        for leaked in ("Ali", "Yaşar", "Ali_Yaşar", str(self.root)):
            self.assertNotIn(leaked, output)

    def test_family_tree_write_failure_hides_output_path(self):
        self.make_family_db()
        path = self.root / "Ali_Yaşar.csv"
        error = OSError(f"[Errno 28] No space left on device: '{path}'")
        with (
            patch.object(old_service, "write_csv", side_effect=error),
            self.assertRaises(FamilyExportError) as ctx,
        ):
            self.service.family_tree(VALID_TC)
        self.assertEqual(ctx.exception.cause_type, "OSError")
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        for leaked in ("Ali", "Yaşar", str(path)):
            self.assertNotIn(leaked, str(ctx.exception))
        self.assertEqual(list(self.root.glob("*.csv")), [])

    def test_family_tree_query_error_removes_partial_file(self):
        self.make_family_db()
        with (
            patch.object(old_service, "write_csv", side_effect=QueryError("disk dolu")),
            self.assertRaisesRegex(QueryError, "disk dolu"),
        ):
            self.service.family_tree(VALID_TC)
        self.assertEqual(list(self.root.glob("*.csv")), [])

    def test_main_section_is_data101m(self):
        self.assertEqual(self.service._main_section, "data101m")

    def test_search_validation(self):
        with self.assertRaisesRegex(ValueError, "en az bir"):
            self.service.search({})
        with self.assertRaisesRegex(ValueError, "Geçersiz TC"):
            self.service.search({"TC": "123"})

    def test_search_rejects_invalid_parent_tcs(self):
        for label in ("Anne TC'si", "Baba TC'si"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "Geçersiz TC"):
                self.service.search({label: "123"})

    def test_search_ignores_blank_and_unknown_labels(self):
        with self.assertRaisesRegex(ValueError, "en az bir"):
            self.service.search({"Adı": "   ", "Bilinmeyen": "x"})
        self.db.search_rows = [person("2000000000", "Ali")]
        path, count, _ = self.service.search({"Adı": "Ali", "Soyadı": " ", "Bilinmeyen": "x"})
        self.assertEqual(count, 1)
        query, params = self._search_cursor().executed[0]
        self.assertEqual(query.split(" WHERE ", 1)[1], "ADI = %s")
        self.assertEqual(params, ("Ali",))
        meta = Path(f"{path}.meta.txt").read_text(encoding="utf-8")
        self.assertIn("ADI=***", meta)
        self.assertNotIn("Bilinmeyen", meta)

    def test_search_paginates_and_writes_metadata(self):
        self.db.search_rows = [person(f"2000000000{i}", "Ali", adi="=BAD") for i in range(3)]
        with patch.object(old_service, "FETCH_BATCH", 2):
            path, count, duration = self.service.search(
                {
                    "Adı": "  Ali  ",
                    "Doğum Tarihi": "1980",
                    "Anne Adı": "A_%",
                    "Soyadı": '=HYPERLINK("x")',
                }
            )
        self.assertEqual(count, 3)
        self.assertGreaterEqual(duration, 0)
        self.assertEqual(Path(path).stat().st_mode & 0o777, 0o600)
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("'=BAD", text)
        self.assertEqual(len(text.splitlines()), 4)
        meta = Path(f"{path}.meta.txt").read_text(encoding="utf-8")
        self.assertIn("satir\t3", meta)
        self.assertIn("ADI=***", meta)
        self.assertIn("DOGUMTARIHI=***", meta)
        self.assertNotIn("=HYPERLINK", meta)
        cursor = self._search_cursor()
        queries = [q for q, _ in cursor.executed]
        self.assertEqual(len(queries), 1)
        self.assertNotIn("OFFSET", queries[0])
        self.assertTrue(any("LEFT(DOGUMTARIHI, 4) = %s" in q for q in queries))
        self.assertTrue(any("ANNEADI LIKE %s ESCAPE '\\\\'" in q for q in queries))
        self.assertEqual(cursor.fetch_sizes, [2, 2, 2])

    def test_search_applies_sql_limit_and_consumes_to_eof(self):
        cases = (
            (5, 3, [2, 2, 2], 3),
            (3, 10, [2, 2, 2], 3),
            (4, 4, [2, 2, 2], 4),
        )
        for rows, limit, fetch_sizes, count in cases:
            with self.subTest(rows=rows, limit=limit):
                self.db = FakeDB(search_rows=[person(f"200000000{i}", "Ali") for i in range(rows)])
                service = Old101Service()
                with patch.object(old_service, "FETCH_BATCH", 2):
                    path, actual_count, duration = service.search({"Adı": "Ali"}, limit=limit)
                self.assertEqual(actual_count, count)
                self.assertGreaterEqual(duration, 0)
                cursor = self._search_cursor()
                query, params = cursor.executed[0]
                self.assertIn("LIMIT %s", query)
                self.assertNotIn("OFFSET", query)
                self.assertEqual(params[-1], limit)
                self.assertEqual(cursor.fetch_sizes, fetch_sizes)
                meta = Path(f"{path}.meta.txt").read_text(encoding="utf-8")
                self.assertIn(f"satir\t{count}", meta)

    def test_search_streams_every_row_including_duplicate_tcs(self):
        # TC tekil olmayabilir: satırları anahtar üzerinden sayfalarsak tekrarlar kaybolur.
        self.db.search_rows = [person("10000000001", "Ali") for _ in range(5)]
        with patch.object(old_service, "FETCH_BATCH", 2):
            path, count, _ = self.service.search({"Adı": "Ali"})
        self.assertEqual(count, 5)
        self.assertEqual(len(Path(path).read_text(encoding="utf-8").splitlines()), 6)
        cursor = self._search_cursor()
        self.assertEqual(len(cursor.executed), 1)
        self.assertNotIn("OFFSET", cursor.executed[0][0])

    def test_search_removes_partial_file_on_query_error(self):
        self.db.search_rows = [person(f"2000000000{i}", "Ali") for i in range(4)]
        conn, _cursor = self._broken_conn(fail_on_call=1)
        with self.assertRaisesRegex(QueryError, "sorgu hatası"):
            self.service.search({"Adı": "Ali"})
        self.assertEqual(list(self.root.glob("search_*.csv")), [])
        self.assertTrue(conn.closed)

    def test_fetch_failure_is_wrapped_and_partial_file_removed(self):
        self.db.search_rows = [person(f"200000000{i}", "Ali") for i in range(4)]
        conn, cursor = self._broken_conn(fail_on_fetch=1)
        with self.assertRaisesRegex(QueryError, "sorgu hatası"):
            self.service.search({"Adı": "Ali"})
        self.assertEqual(list(self.root.glob("search_*.csv")), [])
        self.assertTrue(conn.closed)
        self.assertTrue(cursor.closed)

    def test_cursor_close_failure_does_not_mask_search_result(self):
        self.db.search_rows = [person("2000000000", "Ali")]
        _conn, cursor = self._broken_conn(close_error=RuntimeError("close boom"))
        path, count, _ = self.service.search({"Adı": "Ali"})
        self.assertEqual(count, 1)
        self.assertTrue(Path(path).exists())
        self.assertTrue(cursor.closed)

    def test_gsm_connect_failure_keeps_tree_without_gsm(self):
        self.make_family_db()
        main_conn = FakeConnection(self.db)
        self._conn_by_section["data101m"] = main_conn
        self._conn_errors["GSMDATA"] = RuntimeError("gsm down")
        message, count = self.service.family_tree(VALID_TC)
        self.assertTrue(message.startswith("Kaydedildi: "))
        self.assertEqual(count, 17)
        path = Path(message.removeprefix("Kaydedildi: "))
        self.assertTrue(path.exists())
        self.assertEqual(self._gsm_values(path), {"GSM alınamadı"})
        self.assertTrue(main_conn.closed)

    def test_gsm_cursor_failure_keeps_tree_without_gsm(self):
        self.make_family_db()
        main_conn = FakeConnection(self.db)
        main_cursor = FakeCursor(self.db)
        main_conn.cursor = Mock(return_value=main_cursor)
        gsm_conn = FakeConnection(self.db)
        gsm_conn.cursor = Mock(side_effect=RuntimeError("gsm cursor"))
        self._conn_by_section = {"data101m": main_conn, "GSMDATA": gsm_conn}
        message, count = self.service.family_tree(VALID_TC)
        self.assertTrue(message.startswith("Kaydedildi: "))
        self.assertEqual(count, 17)
        path = Path(message.removeprefix("Kaydedildi: "))
        self.assertTrue(path.exists())
        self.assertEqual(self._gsm_values(path), {"GSM alınamadı"})
        self.assertTrue(main_cursor.closed)
        self.assertTrue(main_conn.closed)
        self.assertTrue(gsm_conn.closed)

    def test_family_query_error_closes_connection(self):
        self.make_family_db()
        conn, cursor = self._broken_conn(fail_on_call=1)
        with self.assertRaisesRegex(QueryError, "sorgu hatası"):
            self.service.family_tree(VALID_TC)
        self.assertTrue(cursor.closed)
        self.assertTrue(conn.closed)

    def test_family_tree_batches_queries_for_large_family(self):
        children = [person(f"55{i:09d}", f"Çocuk{i}", mother=VALID_TC) for i in range(200)]
        grandchildren = [person(f"56{i:09d}", f"Torun{i}", mother=f"55{i:09d}") for i in range(200)]
        self.db.people = {
            row["TC"]: row for row in [person(VALID_TC, "Ali"), *children, *grandchildren]
        }
        self.db.gsm = {VALID_TC: [{"GSM": "555"}]}
        _message, count = self.service.family_tree(VALID_TC)
        self.assertEqual(count, 401)
        queries = [
            query
            for conn in self.db.connections
            for cursor in conn.cursors
            for query, _params in cursor.executed
        ]
        self.assertEqual(len([q for q in queries if "TC, GSM FROM" in q]), 1)
        self.assertFalse([q for q in queries if "GSM FROM" in q and "TC, GSM FROM" not in q])
        # Ana kayıt + çocuklar + torunlar + tek GSM sorgusu.
        self.assertEqual(len(queries), 4)

    def test_invalid_parent_tcs_are_not_queried(self):
        self.db.people = {
            VALID_TC: person(VALID_TC, "Ali"),
            "70000000001": person("70000000001", "Orphan"),
        }
        self.assertEqual(self.service._children_by_parent(["bad"]), {})
        self.assertEqual(self.service._people_by_tc(["", "bad"]), {})
        self.assertEqual(self.service._siblings(self.db.people[VALID_TC]), [])
        self.assertEqual(self.db.connections, [])

    def test_search_metadata_masks_formula_criteria(self):
        self.db.search_rows = [person("2000000000", "Ali")]
        formula = '=HYPERLINK("x")'
        path, count, _ = self.service.search({"Adı": "Ali", "Soyadı": formula})
        self.assertEqual(count, 1)
        text = Path(path).read_text(encoding="utf-8")
        self.assertNotIn("HYPERLINK", text)
        meta = Path(f"{path}.meta.txt").read_text(encoding="utf-8")
        self.assertIn("SOYADI=***", meta)
        self.assertNotIn("HYPERLINK", meta)


class FakeDialogs:
    def __init__(self, *, confirm_result: bool = True):
        self.messages: list[tuple[str, str, str]] = []
        self.confirm_result = confirm_result
        self.confirmations: list[tuple[str, str]] = []

    async def confirm(self, title, message):
        self.confirmations.append((title, message))
        return self.confirm_result

    def info(self, title, message):
        self.messages.append(("info", title, message))

    def warn(self, title, message):
        self.messages.append(("warn", title, message))

    def error(self, title, message):
        self.messages.append(("error", title, message))


async def inline_io(callback, *args, **kwargs):
    return callback(*args, **kwargs)


class Old101GuiTestCase(unittest.IsolatedAsyncioTestCase):
    def make_app(self, *, service=None, dialogs=None):
        self.dialogs = dialogs or FakeDialogs()
        self.service = service or Mock(
            family_tree=Mock(return_value=("Kaydedildi: /tmp/a.csv", 2)),
            search=Mock(return_value=("/tmp/o.csv", 3, 1.5)),
        )
        app = Old101App(service=self.service, io_runner=inline_io, dialogs=self.dialogs)
        with Client(page("/")):
            app.build()
        return app

    async def test_layout_and_constants(self):
        self.assertEqual(STATUS_READY, "Hazır")
        self.assertEqual(len(SEARCH_FIELDS), 11)
        self.assertIn("TC", SEARCH_FIELDS)
        app = self.make_app()
        self.assertEqual(set(app.search_entries), set(SEARCH_FIELDS))
        self.assertEqual(app.limit_entry.value, str(DEFAULT_RESULT_LIMIT))
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.search_button.enabled)
        self.assertTrue(app.family_button.enabled)

    async def test_empty_search_and_invalid_tc_warn(self):
        app = self.make_app()
        await app._on_search_click()
        await app._on_family_click()
        self.assertEqual([m[0] for m in self.dialogs.messages], ["warn", "warn"])
        self.service.search.assert_not_called()
        self.service.family_tree.assert_not_called()
        self.assertFalse(app._busy)

    async def test_valid_family_submits_trimmed_tc(self):
        app = self.make_app()
        app.family_entry.value = f" {VALID_TC} "
        await app._on_family_click()
        self.service.family_tree.assert_called_once_with(VALID_TC)
        level, title, message = self.dialogs.messages[-1]
        self.assertEqual((level, title), ("info", "Başarılı"))
        self.assertIn("2 kayıt yazıldı.", message)
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.family_button.enabled)

    async def test_family_missing_record_reports_without_count(self):
        service = Mock(family_tree=Mock(return_value=("Kayıt bulunamadı.", 0)))
        app = self.make_app(service=service)
        app.family_entry.value = VALID_TC
        await app._on_family_click()
        self.assertEqual(self.dialogs.messages, [("info", "Başarılı", "Kayıt bulunamadı.")])
        self.assertFalse(app._busy)
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.family_button.enabled)

    async def test_search_submits_filled_criteria_without_confirmation(self):
        app = self.make_app()
        app.search_entries["Adı"].value = "  Ali  "
        app.search_entries["Soyadı"].value = "   "
        await app._on_search_click()
        self.service.search.assert_called_once_with({"Adı": "  Ali  "}, limit=DEFAULT_RESULT_LIMIT)
        self.assertEqual(self.dialogs.confirmations, [])
        self.assertIn("3", self.dialogs.messages[-1][2])
        self.assertIn("1.50s", self.dialogs.messages[-1][2])
        self.assertFalse(app._busy)

    async def test_wildcard_confirmation_cancel_does_no_work(self):
        dialogs = FakeDialogs(confirm_result=False)
        app = self.make_app(dialogs=dialogs)
        app.search_entries["Adı"].value = "%ali%"
        await app._on_search_click()
        self.assertEqual([c[0] for c in dialogs.confirmations], ["Geniş Tarama"])
        self.service.search.assert_not_called()
        self.assertFalse(app._busy)
        self.assertEqual(app._active_jobs, 0)
        self.assertFalse(app._confirming)

    async def test_wildcard_confirmation_accept_runs_once(self):
        app = self.make_app()
        app.search_entries["Adı"].value = "%ali%"
        await app._on_search_click()
        self.assertEqual([c[0] for c in self.dialogs.confirmations], ["Geniş Tarama"])
        self.service.search.assert_called_once_with({"Adı": "%ali%"}, limit=DEFAULT_RESULT_LIMIT)

    async def test_invalid_limit_warns_and_uses_default(self):
        app = self.make_app()
        app.search_entries["Adı"].value = "Ali"
        app.limit_entry.value = "abc"
        await app._on_search_click()
        self.assertEqual(self.dialogs.confirmations, [])
        self.assertEqual(self.dialogs.messages[0][0], "warn")
        self.assertIn("Geçersiz satır sınırı", self.dialogs.messages[0][1])
        self.service.search.assert_called_once_with({"Adı": "Ali"}, limit=DEFAULT_RESULT_LIMIT)

    async def test_unlimited_keyword_asks_confirmation(self):
        app = self.make_app()
        app.search_entries["Adı"].value = "Ali"
        app.limit_entry.value = "sınırsız"
        await app._on_search_click()
        self.assertEqual([c[0] for c in self.dialogs.confirmations], ["Geniş Tarama"])
        self.service.search.assert_called_once_with({"Adı": "Ali"}, limit=None)

    async def test_enter_key_binds_search_inputs(self):
        app = self.make_app()
        app.search_entries["Adı"].value = "Ali"
        for label, entry in app.search_entries.items():
            handlers = [
                listener.handler
                for listener in entry._event_listeners.values()
                if listener.type == "keydown.enter"
            ]
            self.assertEqual(len(handlers), 1, label)
            self.assertEqual(handlers[0], app._on_search_click)
        handlers = [
            listener.handler
            for listener in app.limit_entry._event_listeners.values()
            if listener.type == "keydown.enter"
        ]
        self.assertEqual(len(handlers), 1)
        self.assertEqual(handlers[0], app._on_search_click)
        await handlers[0]()
        self.service.search.assert_called_once_with({"Adı": "Ali"}, limit=DEFAULT_RESULT_LIMIT)

    async def test_concurrent_search_clicks_confirm_once(self):
        class BlockingDialogs(FakeDialogs):
            def __init__(self):
                super().__init__()
                self.entered = asyncio.Event()
                self.release = asyncio.Event()

            async def confirm(self, title, message):
                self.confirmations.append((title, message))
                self.entered.set()
                await self.release.wait()
                return self.confirm_result

        dialogs = BlockingDialogs()
        app = self.make_app(dialogs=dialogs)
        app.search_entries["Adı"].value = "%ali%"
        first = asyncio.create_task(app._on_search_click())
        await dialogs.entered.wait()
        second = asyncio.create_task(app._on_search_click())
        for _ in range(2):
            await asyncio.sleep(0)
        self.assertEqual(len(dialogs.confirmations), 1)
        dialogs.release.set()
        await first
        await second
        self.assertEqual(len(dialogs.confirmations), 1)
        self.service.search.assert_called_once_with({"Adı": "%ali%"}, limit=DEFAULT_RESULT_LIMIT)
        self.assertFalse(app._busy)
        self.assertEqual(app._active_jobs, 0)

    async def test_busy_after_confirm_warns(self):
        app = self.make_app()
        app.search_entries["Adı"].value = "%ali%"

        async def confirm_and_busy(_title, _message):
            app._set_busy()
            return True

        app._dialogs.confirm = confirm_and_busy
        await app._on_search_click()
        self.assertEqual(
            self.dialogs.messages[-1],
            ("warn", "Uyarı", "Başka bir iş sürerken arama başlatılamadı."),
        )
        self.service.search.assert_not_called()

    async def test_busy_family_click_warns_and_stays_idle(self):
        app = self.make_app()
        app.family_entry.value = VALID_TC
        app._set_busy()
        await app._on_family_click()
        self.assertEqual(
            self.dialogs.messages[-1],
            ("warn", "Uyarı", "Başka bir iş sürerken arama başlatılamadı."),
        )
        self.service.family_tree.assert_not_called()
        self.assertEqual(app._active_jobs, 0)

    async def test_busy_click_is_ignored(self):
        app = self.make_app()
        app._busy = True
        app.family_entry.value = VALID_TC
        app.search_entries["Adı"].value = "Ali"
        await app._on_family_click()
        await app._on_search_click()
        self.service.family_tree.assert_not_called()
        self.service.search.assert_not_called()

    async def test_confirm_latch_blocks_family_click(self):
        app = self.make_app()
        app._confirming = True
        await app._on_family_click()
        self.service.family_tree.assert_not_called()

    async def test_worker_error_reports_and_releases_busy(self):
        service = Mock(
            family_tree=Mock(side_effect=RuntimeError("boom")),
            search=Mock(side_effect=RuntimeError("search boom")),
        )
        app = self.make_app(service=service)
        app._set_busy()
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "RuntimeError"))
        self.assertTrue(app.family_button.enabled)
        self.assertTrue(app.search_button.enabled)
        self.assertEqual(app.status_label.text, STATUS_READY)
        app._set_busy()
        await app._run_search({"Adı": "Ali"})
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "RuntimeError"))
        self.assertTrue(app.family_button.enabled)
        self.assertTrue(app.search_button.enabled)
        self.assertEqual(app.status_label.text, STATUS_READY)

    async def test_family_write_failure_logs_no_pii_and_resets_state(self):
        path = "/proje/index/Ali_Yaşar.csv"
        service = Mock(
            family_tree=Mock(side_effect=OSError(f"[Errno 28] No space left on device: '{path}'"))
        )
        app = self.make_app(service=service)
        app._set_busy()
        with self.assertLogs(level="ERROR") as logs:
            await app._run_family(VALID_TC)
        output = "\n".join(logs.output)
        for leaked in ("Ali", "Yaşar", path):
            self.assertNotIn(leaked, output)
        self.assertIn("OSError", output)
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "OSError"))
        self.assertTrue(app.family_button.enabled)
        self.assertTrue(app.search_button.enabled)
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertFalse(app._busy)

    async def test_worker_db_errors_report_friendly_labels(self):
        service = Mock(
            family_tree=Mock(side_effect=QueryError("sorgu hatası")),
            search=Mock(side_effect=ConfigError("config yok")),
        )
        app = self.make_app(service=service)
        app._set_busy()
        await app._run_family(VALID_TC)
        self.assertEqual(
            self.dialogs.messages[-1],
            ("error", "Hata", "Veritabanına ulaşılamadı; bağlantıyı kontrol edin."),
        )
        app._set_busy()
        await app._run_search({"Adı": "Ali"})
        self.assertEqual(
            self.dialogs.messages[-1],
            ("error", "Hata", "Yapılandırma hatası; config.ini'yi kontrol edin."),
        )

    async def test_destroy_suppresses_notifications(self):
        app = self.make_app()
        app.destroy()
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages, [])

    async def test_destroy_suppresses_search_notifications(self):
        app = self.make_app()
        app._set_busy()
        app.destroy()
        await app._run_search({"Adı": "Ali"})
        self.assertEqual(self.dialogs.messages, [])
        self.assertEqual(app._active_jobs, 0)

    async def test_run_search_keeps_busy_until_last_job(self):
        app = self.make_app()
        app._set_busy()
        app._active_jobs = 2
        app._set_status("Arama yapılıyor...")
        await app._run_search({"Adı": "Ali"})
        self.assertEqual(app._active_jobs, 1)
        self.assertTrue(app._busy)
        self.assertEqual(app.status_label.text, "Arama yapılıyor...")
        app._finish_job()
        self.assertFalse(app._busy)
        self.assertEqual(app.status_label.text, STATUS_READY)

    async def test_run_wires_shutdown_and_factory(self):
        app = self.make_app()
        with (
            patch("src.gui.app.on_shutdown") as on_shutdown,
            patch("src.gui.ui.run") as ui_run,
            patch("src.gui.cleanup_index"),
            patch("src.gui.DatabaseProvider.closeall") as closeall,
        ):
            app.run(port=9090, show=False)
            on_shutdown.assert_called_once()
            kwargs = ui_run.call_args.kwargs
            self.assertTrue(callable(kwargs["root"]))
            self.assertEqual(
                (kwargs["host"], kwargs["port"], kwargs["show"], kwargs["reload"]),
                ("127.0.0.1", 9090, False, False),
            )
            created: list[tuple[Mock, dict]] = []

            def factory(**values):
                client_app = Mock()
                client_app.build = Mock(return_value=None)
                created.append((client_app, values))
                return client_app

            with patch("src.old101.ui.Old101App", side_effect=factory):
                kwargs["root"]()
                kwargs["root"]()
            self.assertEqual(on_shutdown.call_count, 1)
            shutdown = on_shutdown.call_args.args[0]
            shutdown()
            for client, _ in created:
                client.destroy.assert_called_once_with()
            self.assertEqual(len(created), 2)
            self.assertIsNot(created[0][0], created[1][0])
            self.assertIs(created[0][1]["service"], app.service)
            self.assertIs(created[0][1]["dialogs"], app._dialogs)
            closeall.assert_called_once_with()


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestOld101ImportSideEffects(unittest.TestCase):
    def _run(self, code: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_import_adds_no_root_logging_handler(self):
        proc = self._run(
            "import logging, src.old101; "
            "raise SystemExit(0 if not logging.getLogger().handlers else 1)"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_module_logger_has_no_handlers(self):
        proc = self._run(
            "import logging, src.old101; "
            "raise SystemExit(0 if not logging.getLogger('src.old101').handlers else 1)"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_import_does_not_load_tkinter(self):
        proc = self._run(
            "import sys, src.old101; raise SystemExit(0 if 'tkinter' not in sys.modules else 1)"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
