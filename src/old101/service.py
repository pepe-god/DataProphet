import time
from collections.abc import Iterator
from datetime import datetime
from itertools import chain
from pathlib import Path

from ..database import DatabaseProvider
from ..paths import INDEX_DIR, ensure_index_dir
from ..services.base import WHERE_PARENTS, BaseService, build_conditions, parent_criteria
from ..services.gsm import GsmStore
from ..utils import (
    csv_cell,
    format_criteria,
    is_valid_tc,
    safe_filename,
    unique_path,
    write_csv,
)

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
# Akıtmalı aramada her `fetchmany` çağrısının satır sayısı.
FETCH_BATCH = 5000
_SELECT = f"SELECT {', '.join(FIELDS)} FROM `101m`"
_SEARCH_FIELD_VALUES = frozenset(SEARCH_FIELDS.values())


class Old101Service(BaseService):
    """101m arama ve soy ağacı işlemleri; sorgular ortak havuz üzerinden gider."""

    @property
    def _main_section(self) -> str:
        return "OLD101" if DatabaseProvider.has_section("OLD101") else "DATABASE"

    def _person(self, tc: str) -> dict | None:
        rows = self.execute_query(
            self._main_section,
            f"{_SELECT} WHERE TC = %s",
            (tc,),
        )
        return rows[0] if rows else None

    @staticmethod
    def _parent_tc(person: dict, field: str) -> str:
        value = str(person.get(field) or "")
        return value if is_valid_tc(value) else ""

    def _parent(self, person: dict, field: str) -> dict | None:
        tc = self._parent_tc(person, field)
        return self._person(tc) if tc else None

    def _children(self, tc: str) -> list[dict]:
        if not is_valid_tc(tc):
            return []
        return self.execute_query(
            self._main_section,
            f"{_SELECT} WHERE {WHERE_PARENTS}",
            (tc, tc),
        )

    def _siblings(self, person: dict) -> list[dict]:
        criteria, params = parent_criteria(
            str(person.get("ANNETC") or ""),
            str(person.get("BABATC") or ""),
            str(person.get("TC") or ""),
        )
        if not criteria:
            return []
        return self.execute_query(
            self._main_section,
            f"{_SELECT} WHERE {criteria}",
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

    def _relatives(self, main: dict) -> Iterator[tuple[dict, str]]:
        """Ana kaydın akrabalarını kategoriyle birlikte, tekrarsız üretir."""
        seen = {str(main.get("TC") or "")}
        mother = self._parent(main, "ANNETC")
        father = self._parent(main, "BABATC")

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
                grandparent = self._parent(parent, field)
                if grandparent is not None:
                    yield from emit(grandparent, label)

        for child in self._children(str(main.get("TC") or "")):
            yield from emit(child, "Çocuk")
            for grandchild in self._children(str(child.get("TC") or "")):
                yield from emit(grandchild, self._label(child, "'ın Çocuğu"))

        for sibling in self._siblings(main):
            yield from emit(sibling, "Kardeşi")
            for niece in self._children(str(sibling.get("TC") or "")):
                yield from emit(niece, "Yeğeni")
                for grandniece in self._children(str(niece.get("TC") or "")):
                    yield from emit(grandniece, self._label(niece, "'ın Çocuğu"))

        uncles: list[str] = []
        for parent, label in ((mother, "Dayı/Teyze"), (father, "Amca/Hala")):
            if parent is None:
                continue
            for uncle in self._siblings(parent):
                yield from emit(uncle, label)
                uncles.append(str(uncle.get("TC") or ""))

        for uncle_tc in uncles:
            for cousin in self._children(uncle_tc):
                yield from emit(cousin, "Kuzen")
                for child in self._children(str(cousin.get("TC") or "")):
                    yield from emit(child, self._label(cousin, "'ın Çocuğu"))

    def family_tree(self, tc: str) -> tuple[str, int]:
        """Soy ağacını CSV'ye yazar; (sonuç mesajı, satır sayısı) döner."""
        if not is_valid_tc(tc):
            raise ValueError("Geçersiz TC kimlik numarası.")

        main = self._person(tc)
        if main is None:
            return "Kayıt bulunamadı.", 0

        gsm_cache = GsmStore(lambda query, params: self.execute_query("GSMDATA", query, params))
        rows: list[list[str]] = []

        def add(person: dict, category: str) -> None:
            person_tc = str(person.get("TC") or "")
            gsm = self._gsm(person_tc, gsm_cache) if is_valid_tc(person_tc) else "Yok"
            rows.append(self._cell(person, category, gsm))

        add(main, "Ana Kayıt")
        for person, category in self._relatives(main):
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
        query = f"{_SELECT} WHERE {' AND '.join(clauses)}"
        # Sınırı sunucuda uygula: akıtmalı cursor'da istemci erken durursa
        # mysql-connector okunmamış sonuç nedeniyle close() sırasında hata verir.
        if limit is not None:
            query += " LIMIT %s"
            params.append(max(0, limit))

        start = time.monotonic()
        count = 0
        duration = 0.0

        # İlk parti sorgu başarıyla gelmeden dosya adı ayrılmaz; hatalı sorgu
        # durumunda boş bir CSV geride kalmaz.
        batches = self.iter_query(self._main_section, query, tuple(params), batch_size=FETCH_BATCH)
        first_batch = next(batches, None)
        path = self._target(f"search_{time.strftime('%Y%m%d_%H%M%S')}.csv")

        def rows():
            nonlocal count
            pending = [first_batch] if first_batch is not None else []
            for batch in chain(pending, batches):
                for row in batch:
                    count += 1
                    yield [csv_cell(row.get(field, "")) for field in FIELDS]

        def metadata():
            nonlocal duration
            duration = time.monotonic() - start
            return {
                "tarih": datetime.now().isoformat(timespec="seconds"),
                "kriter": format_criteria(conds, allowed=_SEARCH_FIELD_VALUES),
                "satir": str(count),
                "sure": f"{duration:.2f}s",
            }

        write_csv(path, CSV_HEADER_SEARCH, rows(), metadata_factory=metadata)
        return str(path), count, duration
