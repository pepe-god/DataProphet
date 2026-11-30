import contextlib
import logging
import re
from collections.abc import Container
from contextlib import contextmanager
from typing import Any, NoReturn

from ..database import DatabaseProvider
from ..utils import is_valid_tc, write_csv

WHERE_PARENTS = "ANNETC = %s OR BABATC = %s"


def _raise_query_error(
    query: str, exc: Exception, *, section: str = "", level: int | None = None
) -> NoReturn:
    """Sorgu hatasını loglar ve `QueryError` olarak yeniden fırlatır."""
    prefix = f"[{section}] " if section else ""
    if level is None:
        level = logging.ERROR if section == "FULLDATA" else logging.WARNING
    logging.log(level, f"{prefix}Sorgu hatası: {exc}\nSorgu: {query}")
    raise QueryError(f"{prefix}sorgu hatası: {exc}\nSorgu: {query}") from exc


def build_query_condition(field: str, value: str) -> str:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", field):
        raise ValueError(f"Geçersiz alan adı: {field}")
    if field == "DOGUMTARIHI" and len(value) == 4 and value.isdigit():
        return "LEFT(DOGUMTARIHI, 4) = %s"
    if "%" in value:
        # SQL tarafında ESCAPE '\\' görünmesi için Python'da dört ters eğik çizgi kullanılır.
        return f"{field} LIKE %s ESCAPE '\\\\'"
    return f"{field} = %s"


def like_param(value: str) -> str:
    """LIKE jokerlerinden '%' dışında kalan meta karakterleri kaçırır."""
    return value.replace("\\", "\\\\").replace("_", "\\_")


def build_conditions(
    items: dict[str, str], *, allowed: Container[str] | None = None, skip_empty: bool = False
) -> tuple[list[str], list[object]]:
    """Koşul ve parametre listelerini tek kuraldan üretir."""
    clauses: list[str] = []
    params: list[object] = []
    for field, value in items.items():
        if allowed is not None and field not in allowed:
            continue
        if skip_empty and not value:
            continue
        like = "%" in value
        clauses.append(build_query_condition(field, value))
        params.append(like_param(value) if like else value)
    return clauses, params


def parent_criteria(
    mother_tc: str | None, father_tc: str | None, self_tc: str
) -> tuple[str, list[str]]:
    """Geçerli ebeveyn TC'lerinden `ANNETC/BABATC` koşulunu kurar."""
    clauses: list[str] = []
    params: list[str] = []
    if is_valid_tc(mother_tc):
        clauses.append("ANNETC = %s")
        params.append(mother_tc or "")
    if is_valid_tc(father_tc):
        clauses.append("BABATC = %s")
        params.append(father_tc or "")
    if not clauses:
        return "", []
    return f"({' OR '.join(clauses)}) AND TC != %s", [*params, self_tc]


def build_parent_criteria(person) -> tuple[str, list]:
    return parent_criteria(person.ANNETC, person.BABATC, person.TC)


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
                _raise_query_error(query, e, section=section)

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
                    _raise_query_error(query, e, section=section)
                while True:
                    try:
                        batch = cursor.fetchmany(batch_size)
                    except Exception as e:
                        # Yalnız sürücü hatası QueryError'a dönüşür; tüketici
                        # (CSV yazımı) hataları olduğu gibi yukarı çıkar.
                        _raise_query_error(query, e, section=section)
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
        return write_csv(filename, header, rows, metadata=metadata)
