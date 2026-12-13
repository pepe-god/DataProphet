import logging
import time
from datetime import datetime

from ..models import DB_FIELDS_LIST
from ..paths import INDEX_DIR, ensure_index_dir
from ..utils import csv_cell, format_criteria, mask_value, unique_path, write_csv
from .base import BaseService, QueryError, build_conditions

__all__ = ["QueryError", "SearchService"]
# Satır başına yeniden hesaplanmasın: sütun sırası, SELECT listesi ve alan kümesi.
_FIELDS = tuple(DB_FIELDS_LIST)
_SELECT = ", ".join(_FIELDS)
_SEARCH_FIELDS = frozenset(_FIELDS)


class SearchService(BaseService):
    def _build_conditions(self, conditions: dict[str, str]) -> tuple[list[str], tuple[object, ...]]:
        for field, value in conditions.items():
            if field in _SEARCH_FIELDS and value:
                logging.debug(f"  [Kriter] {field}: {mask_value(field, value)}")
        clauses, params = build_conditions(conditions, allowed=_SEARCH_FIELDS, skip_empty=True)
        return clauses, tuple(params)

    def search(
        self, conditions: dict[str, str], limit: int | None = None
    ) -> tuple[str, int, float]:
        """Sonucu belleğe almadan satır satır CSV'ye yazar; (yol, satır, süre) döner."""
        if limit is not None and limit <= 0:
            limit = None
        logging.info("--- Gelişmiş Arama Başlatıldı ---")
        unknown = set(conditions) - _SEARCH_FIELDS
        if unknown:
            raise ValueError(f"Geçersiz arama alanı: {', '.join(sorted(map(str, unknown)))}")
        clauses, params = self._build_conditions(conditions)

        where = " AND ".join(clauses) if clauses else "1=1"
        query = f"SELECT {_SELECT} FROM `109m` WHERE {where}"
        if limit is not None:
            query += " LIMIT %s"
            params = (*params, limit)

        ensure_index_dir()
        filename = unique_path(
            INDEX_DIR / f"search_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.csv"
        )
        logging.info(f"Sorgu gönderiliyor; sonuçlar yazılacak: {filename}")

        start = time.monotonic()
        count = 0
        duration = 0.0

        def rows():
            nonlocal count
            cell = csv_cell
            fields = _FIELDS
            for batch in self.iter_query("FULLDATA", query, tuple(params)):
                for row in batch:
                    count += 1
                    get = row.get
                    yield [cell(get(field, "")) for field in fields]

        def metadata():
            nonlocal duration
            duration = time.monotonic() - start
            return {
                "tarih": datetime.now().isoformat(timespec="seconds"),
                "kriter": format_criteria(conditions, allowed=_SEARCH_FIELDS),
                "satir": str(count),
                "sure": f"{duration:.2f}s",
            }

        write_csv(filename, list(_FIELDS), rows(), metadata_factory=metadata)

        logging.info(f"Sorgu tamamlandı. {count} kayıt bulundu. (Süre: {duration:.2f}s)")
        logging.info("--- Arama İşlemi Bitti ---")
        return str(filename), count, duration
