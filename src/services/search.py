import contextlib
import csv
import logging
import time
from datetime import datetime

from ..models import DB_FIELDS_LIST
from ..paths import INDEX_DIR, ensure_index_dir
from ..utils import csv_cell, restrict_file, unique_path
from .base import BaseService, QueryError, build_query_condition

__all__ = ["QueryError", "SearchService"]


class SearchService(BaseService):
    def _build_conditions(self, conditions: dict[str, str]) -> tuple[list[str], list[object]]:
        clauses: list[str] = []
        params: list[object] = []
        for field, value in conditions.items():
            if not value:
                continue
            logging.debug(f"  [Kriter] {field}: {value}")
            clauses.append(build_query_condition(field, value))
            params.append(value)
        return clauses, params

    def search(
        self, conditions: dict[str, str], limit: int | None = None
    ) -> tuple[str, int, float]:
        """Sonucu belleğe almadan satır satır CSV'ye yazar; (yol, satır, süre) döner."""
        logging.info("--- Gelişmiş Arama Başlatıldı ---")
        clauses, params = self._build_conditions(conditions)

        where = " AND ".join(clauses) if clauses else "1=1"
        query = f"SELECT {', '.join(DB_FIELDS_LIST)} FROM `109m` WHERE {where}"
        if limit is not None:
            query += " LIMIT %s"
            params.append(limit)

        ensure_index_dir()
        filename = unique_path(
            INDEX_DIR / f"search_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.csv"
        )
        logging.info(f"Sorgu gönderiliyor; sonuçlar yazılacak: {filename}")

        start = time.monotonic()
        count = 0
        try:
            with open(filename, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(DB_FIELDS_LIST)
                for batch in self.iter_query("FULLDATA", query, tuple(params)):
                    for row in batch:
                        writer.writerow([csv_cell(row.get(field, "")) for field in DB_FIELDS_LIST])
                        count += 1
        except BaseException:
            # Yarım dosya PII taşır ve eksik olduğu halde tam sanılabilir.
            restrict_file(filename)
            with contextlib.suppress(OSError):
                filename.unlink()
            raise
        duration = time.monotonic() - start
        restrict_file(filename)

        logging.info(f"Sorgu tamamlandı. {count} kayıt bulundu. (Süre: {duration:.2f}s)")
        logging.info("--- Arama İşlemi Bitti ---")
        return str(filename), count, duration
