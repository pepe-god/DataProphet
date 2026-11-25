import contextlib
import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.models import DB_FIELDS_LIST, FAMILY_CSV_HEADER, Person
from src.services.base import WHERE_PARENTS, QueryError
from src.services.family import FamilyService

TC_MAIN = "12345678901"
TC_MOTHER = "22345678901"
TC_FATHER = "32345678901"
TC_GM = "42345678901"
TC_GF = "52345678901"
TC_CHILD = "62345678901"
TC_SIB = "72345678901"
TC_NEPHEW = "82345678901"
TC_UNCLE = "92345678901"
TC_AUNT = "13345678901"
TC_COUSIN = "14345678901"
TC_GC = "15345678901"


def _runtime(text: str) -> str:
    """DB'den gelen gibi yeni bir str üretir; kimlik karşılaştırmasını yakalar."""
    return "".join([text[:2], text[2:]])


def _row(tc="", ad="AD", soyad="SOYAD", annetc="", babatc="", cinsiyet="Erkek", gsm=""):
    row = {field: "" for field in DB_FIELDS_LIST}
    row.update(
        TC=tc,
        AD=ad,
        SOYAD=soyad,
        ANNETC=annetc,
        BABATC=babatc,
        CINSIYET=cinsiyet,
        GSM=gsm,
    )
    return row


class _FakeFamily(FamilyService):
    """DB'siz FamilyService: bağlantı ve sorgular sahte sonuçlarla beslenir."""

    def __init__(self):
        super().__init__()
        self.conn = object()
        self.conn_missing = False
        self.conn_requests = []
        self.conn_rows = []
        self.full_rows = []
        self.full_queue = []
        self.address_rows = []
        self.gsm_rows = []
        self.gsm_error = None
        self.calls = []

    def _get_connection(self, section):
        self.conn_requests.append(section)
        if self.conn_missing:
            raise QueryError(f"[{section}] bağlantı kurulamadı: bağlantı havuzu yok")
        return contextlib.nullcontext(self.conn)

    def execute_query_with_conn(self, conn, query, params=()):
        self.calls.append(("conn", query, params))
        return list(self.conn_rows)

    def execute_query(self, section, query, params=()):
        self.calls.append((section, query, params))
        if section == "ADRESSDATA":
            return list(self.address_rows)
        if section == "GSMDATA":
            if self.gsm_error is not None:
                raise self.gsm_error
            return list(self.gsm_rows)
        if self.full_queue:
            return self.full_queue.pop(0)
        return list(self.full_rows)

    def section_calls(self, section):
        return [call for call in self.calls if call[0] == section]


if __name__ == "__main__":
    unittest.main()
