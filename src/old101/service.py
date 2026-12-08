import configparser
import contextlib
import logging
import os
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import mysql.connector

from ..paths import CONFIG_ENV, CONFIG_PATH, INDEX_DIR, ensure_index_dir
from ..services.base import WHERE_PARENTS, build_conditions, parent_criteria
from ..services.gsm import GsmStore
from ..utils import INT_PARAMS as INT_PARAMS
from ..utils import (
    coerce_ints,
    csv_cell,
    format_criteria,
    is_valid_tc,
    safe_filename,
    unique_path,
    write_csv,
)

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
# Tek sorgulu akıtmalı aramada her `fetchmany` çağrısının satır sayısı.
FETCH_BATCH = 5000


class Old101Error(RuntimeError):
    """Yapılandırma, bağlantı veya sorgu hatası."""


def read_config(path: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """`OLD101` (yoksa `DATABASE`) ve `GSMDATA` bölümlerini döner."""
    config_path = path or os.environ.get(CONFIG_ENV, str(CONFIG_PATH))
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(config_path, encoding="utf-8") as handle:
            parser.read_file(handle)
    except OSError as exc:
        raise Old101Error(f"Yapılandırma okunamadı: {config_path}") from exc

    section = "OLD101" if "OLD101" in parser else "DATABASE"
    if section not in parser or "GSMDATA" not in parser:
        raise Old101Error("OLD101 (veya DATABASE) ve GSMDATA bölümleri gerekli")

    return (
        coerce_ints(dict(parser[section]), section, Old101Error),
        coerce_ints(dict(parser["GSMDATA"]), "GSMDATA", Old101Error),
    )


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
            main_cursor = None
            gsm_cursor = None
            try:
                main_cursor = conn.cursor(dictionary=True)
                gsm_cursor = gsm_conn.cursor(dictionary=True)
                yield main_cursor, gsm_cursor
            finally:
                if main_cursor is not None:
                    main_cursor.close()
                if gsm_cursor is not None:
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
            f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE {WHERE_PARENTS}",
            (tc, tc),
        )

    @staticmethod
    def _siblings(cursor: Any, person: dict) -> list[dict]:
        criteria, params = parent_criteria(
            str(person.get("ANNETC") or ""),
            str(person.get("BABATC") or ""),
            str(person.get("TC") or ""),
        )
        if not criteria:
            return []
        return Old101Service._rows(
            cursor,
            f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE {criteria}",
            tuple(params),
        )

    @staticmethod
    def _gsm(tc: str, cache: GsmStore) -> str:
        return ", ".join(cache.for_tc(tc)) or "Yok"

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

    def _relatives(self, cursor: Any, main: dict) -> Iterator[tuple[dict, str]]:
        """Ana kaydın akrabalarını kategoriyle birlikte, tekrarsız üretir."""
        seen = {str(main.get("TC") or "")}
        mother = self._parent(cursor, main, "ANNETC")
        father = self._parent(cursor, main, "BABATC")

        def emit(person: dict, category: str) -> Iterator[tuple[dict, str]]:
            tc = str(person.get("TC") or "")
            if tc and tc in seen:
                return
            seen.add(tc)
            yield person, category

        for parent, side in ((mother, "Anne"), (father, "Baba")):
            if parent is None:
                continue
            yield from emit(parent, side)
            for field, label in (
                ("ANNETC", f"Büyükanne ({side}'nin Anne)"),
                ("BABATC", f"Büyükbaba ({side}'nin Baba)"),
            ):
                grandparent = self._parent(cursor, parent, field)
                if grandparent is not None:
                    yield from emit(grandparent, label)

        for child in self._children(cursor, str(main.get("TC") or "")):
            yield from emit(child, "Çocuk")
            for grandchild in self._children(cursor, str(child.get("TC") or "")):
                yield from emit(grandchild, self._label(child, "'ın Çocuğu"))

        for sibling in self._siblings(cursor, main):
            yield from emit(sibling, "Kardeşi")
            for niece in self._children(cursor, str(sibling.get("TC") or "")):
                yield from emit(niece, "Yeğeni")
                for grandniece in self._children(cursor, str(niece.get("TC") or "")):
                    yield from emit(grandniece, self._label(niece, "'ın Çocuğu"))

        uncles: list[str] = []
        for parent, label in ((mother, "Dayı/Teyze"), (father, "Amca/Hala")):
            if parent is None:
                continue
            for uncle in self._siblings(cursor, parent):
                yield from emit(uncle, label)
                uncles.append(str(uncle.get("TC") or ""))

        for uncle_tc in uncles:
            for cousin in self._children(cursor, uncle_tc):
                yield from emit(cousin, "Kuzen")
                for child in self._children(cursor, str(cousin.get("TC") or "")):
                    yield from emit(child, self._label(cousin, "'ın Çocuğu"))

    def family_tree(self, tc: str) -> tuple[str, int]:
        """Soy ağacını CSV'ye yazar; (sonuç mesajı, satır sayısı) döner."""
        if not is_valid_tc(tc):
            raise ValueError("Geçersiz TC kimlik numarası.")

        with self._cursors() as (cursor, gsm_cursor):
            main = self._person(cursor, tc)
            if main is None:
                return "Kayıt bulunamadı.", 0

            gsm_cache = GsmStore(lambda query, params: self._rows(gsm_cursor, query, params))
            rows: list[list[str]] = []

            def add(person: dict, category: str) -> None:
                person_tc = str(person.get("TC") or "")
                gsm = self._gsm(person_tc, gsm_cache) if is_valid_tc(person_tc) else "Yok"
                rows.append(self._cell(person, category, gsm))

            add(main, "Ana Kayıt")
            for person, category in self._relatives(cursor, main):
                add(person, category)

        name = safe_filename(f"{main.get('ADI', '')}_{main.get('SOYADI', '')}")
        path = self._target(f"{name}.csv")
        write_csv(path, CSV_HEADER_TREE, rows)
        return f"Kaydedildi: {path}", len(rows)

    def search(self, criteria: dict[str, str], limit: int | None = None) -> tuple[str, int, float]:
        """Kriterleri 101m'de arar, sonucu CSV'ye yazar; isteğe bağlı satır sınırı uygular."""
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
        for field in ("ANNETC", "BABATC"):
            if conds.get(field) and not is_valid_tc(conds[field]):
                raise ValueError("Geçersiz TC kimlik numarası.")

        clauses, params = build_conditions(conds)
        query = f"SELECT {', '.join(FIELDS)} FROM `101m` WHERE {' AND '.join(clauses)}"
        # Sınırı sunucuda uygula: akıtmalı cursor'da istemci erken durursa
        # mysql-connector okunmamış sonuç nedeniyle close() sırasında hata verir.
        if limit is not None:
            query += " LIMIT %s"
            params.append(max(0, limit))

        main_cfg, _ = read_config(self.config_path)
        conn = self._connect(main_cfg)
        start = time.monotonic()
        count = 0
        try:
            # Tek sorgu, sunucu tarafında akıtılır: OFFSET sayfalaması 100M satırlık
            # tabloda her sayfayı baştan tarar; ORDER BY yoksa satır sırası da garanti değil.
            cursor = conn.cursor(dictionary=True, buffered=False)
            try:
                try:
                    cursor.execute(query, tuple(params))
                except Exception as exc:
                    LOG.error("Sorgu hatası: %s", exc)
                    raise Old101Error(f"Sorgu hatası: {exc}") from exc

                # Sorgu başarıyla başladıktan sonra çıktı adını ayırır: hatalı sorgu
                # durumunda boş bir CSV dosyası geride kalmaz.
                path = self._target(f"search_{time.strftime('%Y%m%d_%H%M%S')}.csv")

                def rows():
                    nonlocal count
                    while True:
                        try:
                            batch = cursor.fetchmany(FETCH_BATCH)
                        except Exception as exc:
                            LOG.error("Sorgu hatası: %s", exc)
                            raise Old101Error(f"Sorgu hatası: {exc}") from exc
                        if not batch:
                            break
                        for row in batch:
                            count += 1
                            yield [csv_cell(row.get(field, "")) for field in FIELDS]

                def metadata():
                    # Satırlar tüketildikten sonra hesaplanır; count/süre ancak o zaman kesinleşir.
                    return {
                        "tarih": datetime.now().isoformat(timespec="seconds"),
                        "kriter": format_criteria(conds, allowed=set(SEARCH_FIELDS.values())),
                        "satir": str(count),
                        "sure": f"{time.monotonic() - start:.2f}s",
                    }

                write_csv(path, CSV_HEADER_SEARCH, rows(), metadata_factory=metadata)
            finally:
                # Akıtma yarıda kesilirse mysql-connector close() sırasında
                # "Unread result" verir; asıl CSV/sorgu hatasını maskelemesin.
                with contextlib.suppress(Exception):
                    cursor.close()
        finally:
            conn.close()
        return str(path), count, time.monotonic() - start
