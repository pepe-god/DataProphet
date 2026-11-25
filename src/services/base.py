import contextlib
import csv
import logging
import os
from contextlib import contextmanager
from typing import Any, NoReturn

from ..database import DatabaseProvider
from ..utils import is_valid_tc, restrict_file

WHERE_PARENTS = "ANNETC = %s OR BABATC = %s"


def _raise_query_error(
    query: str, exc: Exception, *, section: str = "", level: int = logging.WARNING
) -> NoReturn:
    """Sorgu hatasını loglar ve `QueryError` olarak yeniden fırlatır."""
    prefix = f"[{section}] " if section else ""
    logging.log(level, f"{prefix}Sorgu hatası: {exc}\nSorgu: {query}")
    raise QueryError(f"{prefix}sorgu hatası: {exc}\nSorgu: {query}") from exc


def build_query_condition(field: str, value: str) -> str:
    if field == "DOGUMTARIHI" and len(value) == 4 and value.isdigit():
        return "LEFT(DOGUMTARIHI, 4) = %s"
    if "%" in value:
        return f"{field} LIKE %s ESCAPE '\\'"
    return f"{field} = %s"


def like_param(value: str) -> str:
    """LIKE jokerlerinden '%' dışında kalan meta karakterleri kaçırır."""
    return value.replace("\\", "\\\\").replace("_", "\\_")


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
                _raise_query_error(
                    query,
                    e,
                    section=section,
                    level=logging.ERROR if section == "FULLDATA" else logging.WARNING,
                )

    def execute_query_with_conn(self, conn, query: str, params: tuple = ()) -> list[dict]:
        if not conn:
            raise QueryError(f"Bağlantı yok, sorgu çalıştırılamadı: {query}")
        try:
            with conn.cursor(dictionary=True) as cursor:
                cursor.execute(query, params)
                return cursor.fetchall()
        except Exception as e:
            _raise_query_error(query, e)

    def iter_query(self, section: str, query: str, params: tuple = (), batch_size: int = 5000):
        """Sorgu sonucunu belleğe tamamını almadan parti parti üretir."""
        with self._get_connection(section) as conn:
            # buffered=False: 108M satırlık tabloda tüm sonucu RAM'e almamak için
            cursor = conn.cursor(dictionary=True, buffered=False)
            try:
                try:
                    cursor.execute(query, params)
                except Exception as e:
                    _raise_query_error(
                        query,
                        e,
                        section=section,
                        level=logging.ERROR if section == "FULLDATA" else logging.WARNING,
                    )
                while True:
                    try:
                        batch = cursor.fetchmany(batch_size)
                    except Exception as e:
                        # Yalnız sürücü hatası QueryError'a dönüşür; tüketici
                        # (CSV yazımı) hataları olduğu gibi yukarı çıkar.
                        _raise_query_error(
                            query,
                            e,
                            section=section,
                            level=logging.ERROR if section == "FULLDATA" else logging.WARNING,
                        )
                    if not batch:
                        break
                    yield batch
            finally:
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
        try:
            fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                os.fchmod(f.fileno(), 0o600)
                writer = csv.writer(f)
                writer.writerow(header)
                writer.writerows(rows)
            if metadata:
                self._write_metadata(filename, metadata)
        except BaseException:
            restrict_file(filename)
            for stray in (filename, f"{filename}.meta.txt"):
                with contextlib.suppress(OSError):
                    os.remove(stray)
            raise
        restrict_file(filename)
        return filename

    @staticmethod
    def _write_metadata(filename: str, metadata: dict):
        """Metadata'yı CSV'nin yanına `k\tv` satırlarıyla yan dosya olarak yazar."""
        meta_path = f"{filename}.meta.txt"
        fd = os.open(meta_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as meta:
            os.fchmod(meta.fileno(), 0o600)
            for k, v in metadata.items():
                meta.write(f"{k}\t{v}\n")
        restrict_file(meta_path)
