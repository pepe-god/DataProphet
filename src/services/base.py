import contextlib
import csv
import logging
import os
from contextlib import contextmanager
from typing import Any

from ..database import DatabaseProvider
from ..utils import is_valid_tc, restrict_file

WHERE_PARENTS = "ANNETC = %s OR BABATC = %s"


def build_query_condition(field: str, value: str) -> str:
    if field == "DOGUMTARIHI" and len(value) == 4 and value.isdigit():
        return "LEFT(DOGUMTARIHI, 4) = %s"
    if "%" in value:
        return f"{field} LIKE %s"
    return f"{field} = %s"


def build_parent_criteria(person) -> tuple[str, list]:
    clauses, params = [], []
    if is_valid_tc(person.ANNETC):
        clauses.append("ANNETC = %s")
        params.append(person.ANNETC)
    if is_valid_tc(person.BABATC):
        clauses.append("BABATC = %s")
        params.append(person.BABATC)
    if not clauses:
        return "", []
    criteria = f"({' OR '.join(clauses)}) AND TC != %s"
    params.append(person.TC)
    return criteria, params


class QueryError(RuntimeError):
    """Bağlantı veya sorgu başarısız olduğunda fırlatılır."""


class BaseService:
    """Ortak veritabanı işlemlerini içeren temel servis sınıfı."""

    @contextmanager
    def _get_connection(self, section: str):
        try:
            conn = DatabaseProvider.get_connection(section)
        except Exception as e:
            raise QueryError(f"[{section}] bağlantı kurulamadı: {e}") from e
        if not conn:
            raise QueryError(f"[{section}] bağlantı kurulamadı: bağlantı havuzu yok")
        try:
            yield conn
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    def execute_query(self, section: str, query: str, params: tuple = ()) -> list[dict]:
        with self._get_connection(section) as conn:
            try:
                with conn.cursor(dictionary=True) as cursor:
                    cursor.execute(query, params)
                    return cursor.fetchall()
            except Exception as e:
                level = logging.ERROR if section == "FULLDATA" else logging.WARNING
                logging.log(level, f"[{section}] Sorgu hatası: {e}\nSorgu: {query}")
                raise QueryError(f"[{section}] sorgu hatası: {e}\nSorgu: {query}") from e

    def execute_query_with_conn(self, conn, query: str, params: tuple = ()) -> list[dict]:
        if not conn:
            raise QueryError(f"Bağlantı yok, sorgu çalıştırılamadı: {query}")
        try:
            with conn.cursor(dictionary=True) as cursor:
                cursor.execute(query, params)
                return cursor.fetchall()
        except Exception as e:
            logging.warning(f"Sorgu hatası: {e}\nSorgu: {query}")
            raise QueryError(f"sorgu hatası: {e}\nSorgu: {query}") from e

    def iter_query(self, section: str, query: str, params: tuple = (), batch_size: int = 5000):
        """Sorgu sonucunu belleğe tamamını almadan parti parti üretir."""
        with self._get_connection(section) as conn:
            cursor = None
            try:
                # buffered=False: 108M satırlık tabloda tüm sonucu RAM'e almamak için
                cursor = conn.cursor(dictionary=True, buffered=False)
                cursor.execute(query, params)
                while True:
                    batch = cursor.fetchmany(batch_size)
                    if not batch:
                        break
                    yield batch
            except Exception as e:
                level = logging.ERROR if section == "FULLDATA" else logging.WARNING
                logging.log(level, f"[{section}] Sorgu hatası: {e}\nSorgu: {query}")
                raise QueryError(f"[{section}] sorgu hatası: {e}\nSorgu: {query}") from e
            finally:
                if cursor is not None:
                    with contextlib.suppress(Exception):
                        cursor.close()

    def save_to_csv(
        self,
        filename: str,
        header: list[str],
        rows: list[list[Any]],
        metadata: dict | None = None,
    ):
        parent = os.path.dirname(filename)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(filename, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        if metadata:
            self._write_metadata(filename, metadata)
        restrict_file(filename)
        return filename

    @staticmethod
    def _write_metadata(filename: str, metadata: dict):
        """Metadata'yı CSV'nin yanına `k\tv` satırlarıyla yan dosya olarak yazar."""
        meta_path = f"{filename}.meta.txt"
        with open(meta_path, "w", encoding="utf-8") as meta:
            for k, v in metadata.items():
                meta.write(f"{k}\t{v}\n")
        restrict_file(meta_path)
