import contextlib
import logging
from collections.abc import Callable
from itertools import batched
from pathlib import Path

from ..models import DB_FIELDS_LIST, FAMILY_CSV_HEADER, Person
from ..paths import INDEX_DIR, ensure_index_dir
from ..utils import in_clause, is_valid_tc, mask_tc, safe_filename, unique_path, write_csv
from .base import IN_CHUNK_SIZE, WHERE_PARENTS, BaseService, QueryError, parent_criteria
from .gsm import GsmStore

PERSON_SELECT = f"SELECT {', '.join(DB_FIELDS_LIST)} FROM `109m`"


class FamilyExportError(RuntimeError):
    """Soy ağacı CSV'si yazılamadı; ham hata metnini/yolu taşımaz."""

    def __init__(self, cause_type: str):
        self.cause_type = cause_type
        super().__init__(f"Soy ağacı CSV'si yazılamadı ({cause_type})")


def export_failure(exc: Exception) -> FamilyExportError:
    """Dosya yolu/kişi adı içerebilecek hata metnini yalnız tür adıyla sınırlar."""
    return FamilyExportError(exc.__class__.__name__)


class FamilyService(BaseService):
    def __init__(self):
        self._person_cache: dict[str, Person] = {}
        self._warned: set[str] = set()
        self._gsm_store = GsmStore(
            lambda query, params: self.execute_query("GSMDATA", query, params)
        )

    def _log_optional_failure(self, kind: str, message: str) -> None:
        """Opsiyonel veri kaynağı hatasını hizmet ömründe bir kez loglar."""
        if kind in self._warned:
            return
        self._warned.add(kind)
        logging.warning(message)

    def get_full_person(self, tc: str) -> Person | None:
        if not is_valid_tc(tc):
            return None

        if tc in self._person_cache:
            return self._person_cache[tc]

        res = self.execute_query("data109m", f"{PERSON_SELECT} WHERE TC = %s", (tc,))
        if not res:
            return None
        row = res[0]

        addr_res = []
        try:
            addr_res = self.execute_query(
                "ADRESSDATA",
                "SELECT GUNCELADRES FROM adresv2 WHERE TC = %s ORDER BY ID DESC LIMIT 1",
                (tc,),
            )
        except QueryError as e:
            self._log_optional_failure("address", f"Adres verisi alınamadı ({mask_tc(tc)}): {e}")
        address = addr_res[0]["GUNCELADRES"] if addr_res else ""
        return self._materialize_one(row, address, self._fetch_gsm_numbers(tc))

    def _fetch_gsm_numbers(self, tc: str) -> list[str]:
        try:
            return self._gsm_store.for_tc(tc)
        except QueryError as e:
            self._log_optional_failure("gsm", f"GSM verisi alınamadı ({mask_tc(tc)}): {e}")
            return []

    def get_relatives(self, criteria: str, params: tuple) -> list[Person]:
        res = self.execute_query(
            "data109m",
            f"{PERSON_SELECT} WHERE {criteria}",
            params,
        )
        return self._materialize(res)

    def _materialize(self, rows: list[dict]) -> list[Person]:
        uncached_tcs = []
        for r in rows:
            tc = str(r["TC"])
            if tc not in self._person_cache:
                uncached_tcs.append(tc)
        addr_map, gsm_map = self._batch_fetch_details(uncached_tcs)
        return [self._resolve_person(r, addr_map, gsm_map) for r in rows]

    def _materialize_one(self, row: dict, address: str, gsms: list[str]) -> Person:
        """Tek satırı temiz adres ve GSM listesiyle nesneye çevirip önbelleğe alır."""
        tc = str(row["TC"])
        cached = self._person_cache.get(tc)
        if cached is not None:
            return cached
        person = Person.from_dict(row)
        person.GUNCELADRES = address or ""
        person.GSM_LIST = gsms
        self._person_cache[tc] = person
        return person

    def _log_gsm_info(self, person: Person):
        if person.GSM:
            logging.info("    [109M Verisi] GSM alanı dolu")
        if person.GSM_LIST:
            extra_gsms = [g for g in person.GSM_LIST if g != person.GSM]
            if extra_gsms:
                logging.info(f"    [GSMDATA Ek Veri] {len(extra_gsms)} ek numara")

    def _fetch_ancestors(self, main_p: Person) -> list[tuple[str, Person]]:
        parent_tcs = [(main_p.ANNETC, "Anne"), (main_p.BABATC, "Baba")]
        parent_tcs = [(tc, label) for tc, label in parent_tcs if is_valid_tc(tc)]
        if not parent_tcs:
            return []

        # Ebeveynler tam satır olarak bir kez çekilir; ANNETC/BABATC zaten PERSON_SELECT içinde.
        parent_ids = list(dict.fromkeys(tc for tc, _ in parent_tcs))
        ph, ph_params = in_clause(parent_ids)
        parent_rows = self.execute_query(
            "data109m",
            f"{PERSON_SELECT} WHERE TC IN ({ph})",
            ph_params,
        )
        parent_map: dict[str, dict] = {str(r["TC"]): r for r in parent_rows}

        # Yalnız ebeveynlerde bulunmayan geçerli büyükanne/büyükbaba TC'leri ayrıca sorulur.
        grandparent_ids = list(
            dict.fromkeys(
                str(gt_tc)
                for r in parent_rows
                for gt_tc in (r["ANNETC"], r["BABATC"])
                if is_valid_tc(gt_tc) and str(gt_tc) not in parent_map
            )
        )
        rows = list(parent_rows)
        if grandparent_ids:
            ph2, ph2_params = in_clause(grandparent_ids)
            rows.extend(
                self.execute_query(
                    "data109m",
                    f"{PERSON_SELECT} WHERE TC IN ({ph2})",
                    ph2_params,
                )
            )

        person_map: dict[str, Person] = {}
        for p in self._materialize(rows):
            person_map[p.TC] = p

        entries: list[tuple[str, Person]] = []
        for tc, label in parent_tcs:
            if tc not in person_map:
                continue
            p = person_map[tc]
            entries.append((label, p))
            logging.info(f"--- {label} bulundu")

            parent = parent_map[tc]
            grandmother = "Babaanne" if label == "Baba" else "Anneanne"
            for gt_tc, gt_label in [
                (parent["ANNETC"], f"{grandmother}({label})"),
                (parent["BABATC"], f"Dede({label})"),
            ]:
                if is_valid_tc(gt_tc) and gt_tc in person_map:
                    gp = person_map[gt_tc]
                    entries.append((gt_label, gp))
                    logging.info(f"  --- {gt_label} bulundu")

        return entries

    def generate_tree(self, main_tc: str) -> str:
        self._person_cache.clear()
        main_p = self.get_full_person(main_tc)
        if not main_p:
            return "Kayıt bulunamadı."

        logging.info(f"!!! Soy ağacı oluşturuluyor: {mask_tc(main_tc)}")
        self._log_gsm_info(main_p)

        rows: list[tuple[str, Person]] = [("Ana Kayıt", main_p)]

        logging.info(">>> Üst soylar çekiliyor...")
        ancestors = self._fetch_ancestors(main_p)
        rows.extend(ancestors)
        parents = [(p.TC, label) for label, p in ancestors if label in ("Anne", "Baba")]

        logging.info(">>> Kardeşler ve yeğenler çekiliyor...")
        rows.extend(self._add_siblings(main_p))

        logging.info(">>> Çocuklar çekiliyor...")
        rows.extend(self._add_children(main_p))

        logging.info(">>> Geniş aile çekiliyor...")
        for p_tc, p_label in parents:
            logging.info(f"[{p_label}] tarafı geniş aile aranıyor...")
            rows.extend(self._add_extended(p_tc, p_label))

        filename: Path | None = None
        try:
            ensure_index_dir()
            name = safe_filename(f"{main_p.AD or ''}_{main_p.SOYAD or ''}")
            filename = unique_path(INDEX_DIR / f"{name}.csv")
            logging.info("Dosya kaydediliyor...")
            csv_rows = [r[1].to_csv_row(r[0]) for r in rows]
            write_csv(str(filename), FAMILY_CSV_HEADER, csv_rows)
        except QueryError:
            if filename is not None:
                with contextlib.suppress(OSError):
                    filename.unlink(missing_ok=True)
            raise
        except Exception as exc:
            if filename is not None:
                with contextlib.suppress(OSError):
                    filename.unlink(missing_ok=True)
            raise export_failure(exc) from None
        logging.info(f"!!! İşlem Tamamlandı. Toplam {len(rows)} kayıt yazıldı.")
        return f"Kaydedildi: {filename}"

    def _get_children_by_parents(self, parent_tcs: list) -> dict[str, list[Person]]:
        if not parent_tcs:
            return {}
        grouped: dict[str, list[Person]] = {}
        unique_tcs = list(dict.fromkeys(parent_tcs))
        parent_set = set(unique_tcs)
        seen: set[tuple[str, str]] = set()
        for chunk in batched(unique_tcs, IN_CHUNK_SIZE, strict=False):
            placeholders, params = in_clause(chunk)
            res = self.execute_query(
                "data109m",
                f"{PERSON_SELECT} WHERE ANNETC IN ({placeholders}) OR BABATC IN ({placeholders})",
                params * 2,
            )
            for p in self._materialize(res):
                child_tc = str(p.TC)
                for parent_tc in {p.ANNETC, p.BABATC} & parent_set:
                    key = (parent_tc, child_tc)
                    if key in seen:
                        continue
                    seen.add(key)
                    grouped.setdefault(parent_tc, []).append(p)
        return grouped

    def _batch_fetch_details(self, tcs: list) -> tuple[dict[str, str], dict[str, list[str]]]:
        addr_map: dict[str, str] = {}
        gsm_map: dict[str, list[str]] = {}
        if not tcs:
            return addr_map, gsm_map
        unique_tcs = list(dict.fromkeys(tcs))
        for chunk in batched(unique_tcs, IN_CHUNK_SIZE, strict=False):
            placeholders, params = in_clause(chunk)
            try:
                addr_res = self.execute_query(
                    "ADRESSDATA",
                    f"SELECT TC, GUNCELADRES FROM adresv2 WHERE TC IN ({placeholders}) "
                    "ORDER BY TC, ID DESC",
                    params,
                )
            except QueryError:
                self._log_optional_failure(
                    "address", "ADRESSDATA sorgusu başarısız; adresler atlandı"
                )
                continue
            for r in addr_res:
                # Aynı TC için en yeni adres ilk sırada; ilk değeri koru.
                addr_map.setdefault(str(r["TC"]), r["GUNCELADRES"])
        try:
            for chunk in batched(unique_tcs, IN_CHUNK_SIZE, strict=False):
                gsm_map.update(self._gsm_store.for_tcs(chunk))
        except QueryError:
            self._log_optional_failure("gsm", "GSMDATA sorgusu başarısız; GSM numaraları atlandı")
        return addr_map, gsm_map

    def _resolve_person(self, row: dict, addr_map: dict, gsm_map: dict) -> Person:
        tc = str(row["TC"])
        return self._materialize_one(row, addr_map.get(tc, ""), gsm_map.get(tc, []))

    def _with_children(
        self,
        people: list[Person],
        label_for: Callable[[Person], str],
        child_label_for: Callable[[Person, Person], str],
    ) -> list[tuple[str, Person]]:
        """Kişileri etiketleriyle ve çocuklarıyla birlikte listeler."""
        entries: list[tuple[str, Person]] = []
        children_map = self._get_children_by_parents([p.TC for p in people])
        for p in people:
            label = label_for(p)
            entries.append((label, p))
            logging.info(f"  - {label}: {mask_tc(p.TC)}")
            kids = children_map.get(p.TC, [])
            if kids:
                logging.info(f"    * {len(kids)} çocuk bulundu.")
                for c in kids:
                    entries.append((child_label_for(p, c), c))
        return entries

    def _add_siblings(self, person: Person) -> list[tuple[str, Person]]:
        criteria, params = parent_criteria(person.ANNETC, person.BABATC, person.TC)
        if not criteria:
            return []

        siblings = self.get_relatives(criteria, tuple(params))
        if not siblings:
            return []

        logging.info(f"Kardeşler listeleniyor ({len(siblings)} kişi bulundu):")
        return self._with_children(
            siblings,
            lambda s: self._sibling_label(s, person),
            lambda _p, _c: "Yeğen",
        )

    def _sibling_label(self, sibling: Person, person: Person) -> str:
        gender = "Erkek" if sibling.CINSIYET == "Erkek" else "Kız"
        label = f"{gender} Kardeş"
        is_step = sibling.ANNETC != person.ANNETC or sibling.BABATC != person.BABATC
        return f"{label} (Üvey)" if is_step else label

    def _add_children(self, person: Person) -> list[tuple[str, Person]]:
        if not is_valid_tc(person.TC):
            return []
        children = self.get_relatives(WHERE_PARENTS, (person.TC, person.TC))
        if not children:
            return []

        logging.info(f"Çocuklar listeleniyor ({len(children)} kişi bulundu):")
        return self._with_children(
            children,
            lambda c: "Oğlu" if c.CINSIYET == "Erkek" else "Kızı",
            lambda c, _gc: f"{c.AD} {c.SOYAD}'in Çocuğu",
        )

    def _get_extended_label(self, p_label: str, gender: str) -> str:
        if p_label == "Baba":
            return "Amca" if gender == "Erkek" else "Hala"
        return "Dayı" if gender == "Erkek" else "Teyze"

    def _add_extended(self, p_tc: str, p_label: str) -> list[tuple[str, Person]]:
        parent = self.get_full_person(p_tc)
        if not parent:
            return []

        criteria, params = parent_criteria(parent.ANNETC, parent.BABATC, parent.TC)
        if not criteria:
            return []

        relatives = self.get_relatives(criteria, tuple(params))
        if not relatives:
            return []

        logging.info(f"  {p_label} tarafı kardeşleri ({len(relatives)} kişi bulundu):")
        return self._with_children(
            relatives,
            lambda r: self._get_extended_label(p_label, r.CINSIYET),
            lambda _p, _c: "Kuzen",
        )
