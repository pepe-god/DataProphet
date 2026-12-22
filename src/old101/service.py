import contextlib
import logging
import time
from collections.abc import Iterator, Sequence
from itertools import batched, chain
from pathlib import Path

from ..paths import INDEX_DIR, ensure_index_dir
from ..services.base import (
    IN_CHUNK_SIZE,
    BaseService,
    QueryError,
    build_conditions,
    parent_criteria,
)
from ..services.family import export_failure
from ..services.gsm import GsmStore
from ..utils import (
    csv_cell,
    in_clause,
    is_valid_tc,
    safe_filename,
    search_metadata,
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
        return "data101m"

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

    def _people_by_tc(self, tcs: Sequence[str]) -> dict[str, dict]:
        """TC listesini parçalı `IN` sorgusuyla çekip TC -> kişi haritası döner."""
        found: dict[str, dict] = {}
        valid = [tc for tc in dict.fromkeys(tcs) if is_valid_tc(tc)]
        for chunk in batched(valid, IN_CHUNK_SIZE, strict=False):
            placeholders, params = in_clause(chunk)
            rows = self.execute_query(
                self._main_section,
                f"{_SELECT} WHERE TC IN ({placeholders})",
                params,
            )
            for row in rows:
                found.setdefault(str(row.get("TC") or ""), row)
        return found

    def _children_by_parent(self, tcs: Sequence[str]) -> dict[str, list[dict]]:
        """Ebeveyn TC'lerinin çocuklarını parçalı sorgularla ebeveyne göre gruplar."""
        grouped: dict[str, list[dict]] = {}
        valid = [tc for tc in dict.fromkeys(tcs) if is_valid_tc(tc)]
        for chunk in batched(valid, IN_CHUNK_SIZE, strict=False):
            placeholders, params = in_clause(chunk)
            rows = self.execute_query(
                self._main_section,
                f"{_SELECT} WHERE ANNETC IN ({placeholders}) OR BABATC IN ({placeholders})",
                params * 2,
            )
            parents = set(chunk)
            for row in rows:
                # Eski tek-TC sorgusu satırı hem anne hem baba eşleşmesinde bir kez
                # döndürürdü; küme birleşimi aynı davranışı korur.
                for key in {str(row.get(f) or "") for f in ("ANNETC", "BABATC")} & parents:
                    grouped.setdefault(key, []).append(row)
        return grouped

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
    def _cell(person: dict, category: str, gsm: str) -> list[str]:
        return [csv_cell(value) for value in [category, *[person.get(f, "") for f in FIELDS], gsm]]

    @staticmethod
    def _label(person: dict, suffix: str) -> str:
        return f"{person.get('ADI') or ''} {person.get('SOYADI') or ''}".strip() + suffix

    @staticmethod
    def _target(name: str) -> Path:
        ensure_index_dir()
        return unique_path(INDEX_DIR / name)

    def _relatives(self, main: dict) -> Iterator[tuple[dict, str]]:
        """Ana kaydın akrabalarını kategoriyle birlikte, tekrarsız üretir."""
        seen = {str(main.get("TC") or "")}

        def emit(person: dict, category: str) -> Iterator[tuple[dict, str]]:
            tc = str(person.get("TC") or "")
            if tc and tc in seen:
                return
            seen.add(tc)
            yield person, category

        main_tc = str(main.get("TC") or "")
        mother_tc = self._parent_tc(main, "ANNETC")
        father_tc = self._parent_tc(main, "BABATC")
        parents = self._people_by_tc([mother_tc, father_tc])
        mother = parents.get(mother_tc) if mother_tc else None
        father = parents.get(father_tc) if father_tc else None

        grandparent_tcs = [
            self._parent_tc(parent, field)
            for parent in (mother, father)
            if parent is not None
            for field in ("ANNETC", "BABATC")
        ]
        grandparents = self._people_by_tc(grandparent_tcs)
        for parent, side in ((mother, "Anne"), (father, "Baba")):
            if parent is None:
                continue
            yield from emit(parent, side)
            for field, label in (
                ("ANNETC", f"Büyükanne ({side}'nin Anne)"),
                ("BABATC", f"Büyükbaba ({side}'nin Baba)"),
            ):
                grandparent = grandparents.get(self._parent_tc(parent, field))
                if grandparent is not None:
                    yield from emit(grandparent, label)

        children = self._children_by_parent([main_tc]).get(main_tc, [])
        grandchildren = self._children_by_parent([str(child.get("TC") or "") for child in children])
        for child in children:
            yield from emit(child, "Çocuk")
            for grandchild in grandchildren.get(str(child.get("TC") or ""), []):
                yield from emit(grandchild, self._label(child, "'ın Çocuğu"))

        siblings = self._siblings(main)
        nieces = self._children_by_parent([str(sibling.get("TC") or "") for sibling in siblings])
        grandnieces = self._children_by_parent(
            [
                str(niece.get("TC") or "")
                for sibling in siblings
                for niece in nieces.get(str(sibling.get("TC") or ""), [])
            ]
        )
        for sibling in siblings:
            yield from emit(sibling, "Kardeşi")
            for niece in nieces.get(str(sibling.get("TC") or ""), []):
                yield from emit(niece, "Yeğeni")
                for grandniece in grandnieces.get(str(niece.get("TC") or ""), []):
                    yield from emit(grandniece, self._label(niece, "'ın Çocuğu"))

        uncles: list[str] = []
        for parent, label in ((mother, "Dayı/Teyze"), (father, "Amca/Hala")):
            if parent is None:
                continue
            for uncle in self._siblings(parent):
                yield from emit(uncle, label)
                uncles.append(str(uncle.get("TC") or ""))

        cousins = self._children_by_parent(uncles)
        cousin_children = self._children_by_parent(
            [
                str(cousin.get("TC") or "")
                for uncle_tc in uncles
                for cousin in cousins.get(uncle_tc, [])
            ]
        )
        for uncle_tc in uncles:
            for cousin in cousins.get(uncle_tc, []):
                yield from emit(cousin, "Kuzen")
                for child in cousin_children.get(str(cousin.get("TC") or ""), []):
                    yield from emit(child, self._label(cousin, "'ın Çocuğu"))

    def family_tree(self, tc: str) -> tuple[str, int]:
        """Soy ağacını CSV'ye yazar; (sonuç mesajı, satır sayısı) döner."""
        if not is_valid_tc(tc):
            raise ValueError("Geçersiz TC kimlik numarası.")

        main = self._person(tc)
        if main is None:
            return "Kayıt bulunamadı.", 0

        entries = [(main, "Ana Kayıt"), *self._relatives(main)]
        gsm_cache = GsmStore(lambda query, params: self.execute_query("GSMDATA", query, params))
        gsm_map: dict[str, list[str]] = {}
        gsm_failed = False
        tcs = [str(person.get("TC") or "") for person, _ in entries]
        try:
            for chunk in batched(
                [tc for tc in dict.fromkeys(tcs) if is_valid_tc(tc)],
                IN_CHUNK_SIZE,
                strict=False,
            ):
                gsm_map.update(gsm_cache.for_tcs(chunk))
        except QueryError:
            gsm_failed = True
            logging.warning("GSMDATA sorgusu başarısız; GSM numaraları atlandı")

        def gsm_text(person: dict) -> str:
            if gsm_failed:
                return "GSM alınamadı"
            return ", ".join(gsm_map.get(str(person.get("TC") or ""), [])) or "Yok"

        name = safe_filename(f"{main.get('ADI') or ''}_{main.get('SOYADI') or ''}")
        path: Path | None = None
        try:
            path = self._target(f"{name}.csv")
            rows = (self._cell(person, category, gsm_text(person)) for person, category in entries)
            logging.info("Dosya kaydediliyor...")
            write_csv(path, CSV_HEADER_TREE, rows)
        except QueryError:
            if path is not None:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            if path is not None:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
            raise export_failure(exc) from None
        logging.info("!!! İşlem Tamamlandı. Toplam %d kayıt yazıldı.", len(entries))
        return f"Kaydedildi: {path}", len(entries)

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
            return search_metadata(
                conds, allowed=_SEARCH_FIELD_VALUES, count=count, duration=duration
            )

        write_csv(path, CSV_HEADER_SEARCH, rows(), metadata_factory=metadata)
        return str(path), count, duration
