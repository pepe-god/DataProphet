import configparser
import csv
import logging
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import mysql.connector

from ..paths import CONFIG_PATH, INDEX_DIR, ensure_index_dir
from ..services.base import build_query_condition, like_param
from ..utils import csv_cell, is_valid_tc, restrict_file, safe_filename, unique_path

LOG = logging.getLogger(__name__)

FIELDS = (
    "TC",
    "ADI",
    "SOYADI",
    "DOGUMTARIHI",
    "NUFUSIL",
    "NUFUSILCE",
    "ANNEADI",
    "ANNETC",
    "BABAADI",
    "BABATC",
    "UYRUK",
)

SEARCH_FIELDS: dict[str, str] = {
    "TC": "TC",
    "Adı": "ADI",
    "Soyadı": "SOYADI",
    "Doğum Tarihi": "DOGUMTARIHI",
    "Nüfus İli": "NUFUSIL",
    "Nüfus İlçesi": "NUFUSILCE",
    "Anne Adı": "ANNEADI",
    "Anne TC'si": "ANNETC",
    "Baba Adı": "BABAADI",
    "Baba TC'si": "BABATC",
    "Uyruk": "UYRUK",
}

CSV_HEADER_SEARCH = [
    "TC",
    "Adı",
    "Soyadı",
    "Doğum Tarihi",
    "Nüfus İli",
    "Nüfus İlçesi",
    "Anne Adı",
    "Anne TC",
    "Baba Adı",
    "Baba TC",
    "Uyruk",
]
CSV_HEADER_TREE = ["Kategori", *CSV_HEADER_SEARCH, "GSM"]
PAGE_SIZE = 5000
INT_PARAMS = ("port", "connect_timeout", "read_timeout")


class Old101Error(RuntimeError):
    """Yapılandırma, bağlantı veya sorgu hatası."""


def read_config(path: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """`OLD101` (yoksa `DATABASE`) ve `GSMDATA` bölümlerini döner."""
    config_path = path or CONFIG_PATH
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(config_path, encoding="utf-8") as handle:
            parser.read_file(handle)
    except OSError as exc:
        raise Old101Error(f"Yapılandırma okunamadı: {config_path}") from exc

    section = "OLD101" if "OLD101" in parser else "DATABASE"
    if section not in parser or "GSMDATA" not in parser:
        raise Old101Error("OLD101 (veya DATABASE) ve GSMDATA bölümleri gerekli")

    def params(name: str) -> dict[str, Any]:
        values: dict[str, Any] = dict(parser[name])
        for key in INT_PARAMS:
            if key in values:
                try:
                    values[key] = int(values[key])
                except (TypeError, ValueError) as exc:
                    raise Old101Error(
                        f"'{name}' bölümünde {key} sayı değil: {values[key]!r}"
                    ) from exc
        return values

    return params(section), params("GSMDATA")


class Old101Service:
    """101m arama ve soy ağacı işlemleri; bağlantıyı iş başına açar/kapatır."""

    def __init__(self, *, config_path: Path | None = None, connect: Any = None):
        self.config_path = config_path
        self.connect = connect or mysql.connector.connect

    def _connect(self, params: dict[str, str]) -> Any:
        try:
            return self.connect(**params)
        except Exception as exc:
            raise Old101Error(f"Veritabanına bağlanılamadı: {exc}") from exc

    @contextmanager
    def _cursors(self) -> Generator[tuple[Any, Any]]:
        main_cfg, gsm_cfg = read_config(self.config_path)
        conn = None
        gsm_conn = None
        try:
            conn = self._connect(main_cfg)
            gsm_conn = self._connect(gsm_cfg)
            main_cursor = conn.cursor(dictionary=True)
            gsm_cursor = gsm_conn.cursor(dictionary=True)
            try:
                yield main_cursor, gsm_cursor
            finally:
                main_cursor.close()
                gsm_cursor.close()
        finally:
            if conn is not None:
                conn.close()
            if gsm_conn is not None:
                gsm_conn.close()

    @staticmethod
    def _rows(cursor: Any, query: str, params: tuple = ()) -> list[dict]:
        try:
            cursor.execute(query, tuple(params))
            return cursor.fetchall()
        except Exception as exc:
            LOG.error("Sorgu hatası: %s", exc)
            raise Old101Error(f"Sorgu hatası: {exc}") from exc

    def _person(self, cursor: Any, tc: str) -> dict | None:
        rows = self._rows(cursor, f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE TC = %s", (tc,))
        return rows[0] if rows else None

    @staticmethod
    def _parent_tc(person: dict, field: str) -> str:
        value = str(person.get(field) or "")
        return value if is_valid_tc(value) else ""

    def _parent(self, cursor: Any, person: dict, field: str) -> dict | None:
        tc = self._parent_tc(person, field)
        return self._person(cursor, tc) if tc else None

    @staticmethod
    def _children(cursor: Any, tc: str) -> list[dict]:
        if not is_valid_tc(tc):
            return []
        return Old101Service._rows(
            cursor,
            f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE ANNETC = %s OR BABATC = %s",
            (tc, tc),
        )

    @staticmethod
    def _siblings(cursor: Any, person: dict) -> list[dict]:
        clauses: list[str] = []
        params: list[str] = []
        for field in ("ANNETC", "BABATC"):
            value = str(person.get(field) or "")
            if is_valid_tc(value):
                clauses.append(f"{field} = %s")
                params.append(value)
        if not clauses:
            return []
        params.append(str(person.get("TC") or ""))
        return Old101Service._rows(
            cursor,
            f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE ({' OR '.join(clauses)}) AND TC != %s",
            tuple(params),
        )

    @staticmethod
    def _gsm(cursor: Any, tc: str, cache: dict[str, str]) -> str:
        if tc in cache:
            return cache[tc]
        rows = Old101Service._rows(cursor, "SELECT GSM FROM `140gsm` WHERE TC = %s", (tc,))
        value = ", ".join(str(row["GSM"]) for row in rows if row.get("GSM")) or "Yok"
        cache[tc] = value
        return value

    @staticmethod
    def _cell(person: dict, category: str, gsm: str) -> list[str]:
        return [csv_cell(value) for value in [category, *[person.get(f, "") for f in FIELDS], gsm]]

    @staticmethod
    def _label(person: dict, suffix: str) -> str:
        return f"{person.get('ADI', '')} {person.get('SOYADI', '')}".strip() + suffix

    @staticmethod
    def _target(name: str) -> Path:
        ensure_index_dir()
        return unique_path(INDEX_DIR / name)

    @staticmethod
    def _write(path: Path, header: list[str], rows: list[list[str]]) -> None:
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                writer.writerows(rows)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            restrict_file(path)

    def family_tree(self, tc: str) -> tuple[str, int]:
        """Soy ağacını CSV'ye yazar; (sonuç mesajı, satır sayısı) döner."""
        if not is_valid_tc(tc):
            raise ValueError("Geçersiz TC kimlik numarası.")

        with self._cursors() as (cursor, gsm_cursor):
            main = self._person(cursor, tc)
            if main is None:
                return "Kayıt bulunamadı.", 0

            gsm_cache: dict[str, str] = {}
            rows: list[list[str]] = []

            def add(person: dict, category: str) -> None:
                person_tc = str(person.get("TC") or "")
                gsm = (
                    self._gsm(gsm_cursor, person_tc, gsm_cache) if is_valid_tc(person_tc) else "Yok"
                )
                rows.append(self._cell(person, category, gsm))

            add(main, "Ana Kayıt")
            mother = self._parent(cursor, main, "ANNETC")
            father = self._parent(cursor, main, "BABATC")

            for parent, side in ((mother, "Anne"), (father, "Baba")):
                if parent is None:
                    continue
                add(parent, side)
                for field, label in (
                    ("ANNETC", f"Büyükanne ({side}'nin Anne)"),
                    ("BABATC", f"Büyükbaba ({side}'nin Baba)"),
                ):
                    grandparent = self._parent(cursor, parent, field)
                    if grandparent is not None:
                        add(grandparent, label)

            for child in self._children(cursor, tc):
                add(child, "Çocuk")
                for grandchild in self._children(cursor, str(child.get("TC") or "")):
                    add(grandchild, self._label(child, "'ın Çocuğu"))

            for sibling in self._siblings(cursor, main):
                add(sibling, "Kardeşi")
                for niece in self._children(cursor, str(sibling.get("TC") or "")):
                    add(niece, "Yeğeni")
                    for grandniece in self._children(cursor, str(niece.get("TC") or "")):
                        add(grandniece, self._label(niece, "'ın Çocuğu"))

            uncles: list[str] = []
            for parent, label in ((mother, "Dayı/Teyze"), (father, "Amca/Hala")):
                if parent is None:
                    continue
                for uncle in self._siblings(cursor, parent):
                    add(uncle, label)
                    uncles.append(str(uncle.get("TC") or ""))

            for uncle_tc in uncles:
                for cousin in self._children(cursor, uncle_tc):
                    add(cousin, "Kuzen")
                    for child in self._children(cursor, str(cousin.get("TC") or "")):
                        add(child, self._label(cousin, "'ın Çocuğu"))

        name = safe_filename(f"{main.get('ADI', '')}_{main.get('SOYADI', '')}")
        path = self._target(f"{name}.csv")
        self._write(path, CSV_HEADER_TREE, rows)
        return f"Kaydedildi: {path}", len(rows)

    def search(self, criteria: dict[str, str]) -> tuple[str, int, float]:
        """Kriterleri 101m'de arar, sonucu CSV'ye yazar; (yol, sayı, süre) döner."""
        conds: dict[str, str] = {}
        for label, value in criteria.items():
            field = SEARCH_FIELDS.get(label)
            cleaned = (value or "").strip()
            if field and cleaned:
                conds[field] = cleaned
        if not conds:
            raise ValueError("Lütfen en az bir arama kriteri girin.")
        if conds.get("TC") and not is_valid_tc(conds["TC"]):
            raise ValueError("Geçersiz TC kimlik numarası.")

        clauses: list[str] = []
        params: list[str] = []
        for field, value in conds.items():
            like = "%" in value
            clauses.append(build_query_condition(field, value))
            params.append(like_param(value) if like else value)
        query = f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE {' AND '.join(clauses)}"

        main_cfg, _ = read_config(self.config_path)
        path = self._target(f"search_{time.strftime('%Y%m%d_%H%M%S')}.csv")
        conn = self._connect(main_cfg)
        start = time.monotonic()
        count = 0
        try:
            cursor = conn.cursor(dictionary=True)
            try:
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(CSV_HEADER_SEARCH)
                    offset = 0
                    while True:
                        batch = self._rows(
                            cursor,
                            f"{query} LIMIT %s OFFSET %s",
                            (*params, PAGE_SIZE, offset),
                        )
                        if not batch:
                            break
                        for row in batch:
                            writer.writerow([csv_cell(row.get(field, "")) for field in FIELDS])
                        count += len(batch)
                        offset += PAGE_SIZE
                    writer.writerow([])
                    writer.writerow(
                        [
                            "Arama Kriterleri",
                            ", ".join(f"{k}={csv_cell(v)}" for k, v in conds.items()),
                        ]
                    )
                    writer.writerow(["Toplam Kayıt Sayısı", count])
            finally:
                cursor.close()
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            conn.close()
            restrict_file(path)
        return str(path), count, time.monotonic() - start
