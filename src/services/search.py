import contextlib
import csv
import logging
import os
import time
from datetime import datetime
from pathlib import Path

from ..models import DB_FIELDS_LIST
from ..paths import INDEX_DIR, ensure_index_dir
from ..utils import csv_cell, mask_tc, restrict_file, unique_path
from .base import BaseService, QueryError, build_query_condition, like_param

__all__ = ["QueryError", "SearchService"]
_SEARCH_FIELDS = frozenset(DB_FIELDS_LIST)


class SearchService(BaseService):
    def _build_conditions(self, conditions: dict[str, str]) -> tuple[list[str], tuple[object, ...]]:
        clauses: list[str] = []
        params: list[object] = []
        for field, value in conditions.items():
            if field not in _SEARCH_FIELDS or not value:
                continue
            shown = mask_tc(value) if field == "TC" else "***"
            logging.debug(f"  [Kriter] {field}: {shown}")
            like = "%" in value
            clauses.append(build_query_condition(field, value))
            params.append(like_param(value) if like else value)
        return clauses, tuple(params)

    def search(
        self, conditions: dict[str, str], limit: int | None = None
    ) -> tuple[str, int, float]:
        """Sonucu belleğe almadan satır satır CSV'ye yazar; (yol, satır, süre) döner."""
        logging.info("--- Gelişmiş Arama Başlatıldı ---")
        unknown = set(conditions) - _SEARCH_FIELDS
        if unknown:
            raise ValueError(f"Geçersiz arama alanı: {', '.join(sorted(map(str, unknown)))}")
        clauses, params = self._build_conditions(conditions)

        where = " AND ".join(clauses) if clauses else "1=1"
        query = f"SELECT {', '.join(DB_FIELDS_LIST)} FROM `109m` WHERE {where}"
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
        try:
            fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                os.fchmod(f.fileno(), 0o600)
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
            with contextlib.suppress(OSError):
                Path(f"{filename}.meta.txt").unlink()
            raise
        duration = time.monotonic() - start
        restrict_file(filename)
        self._write_metadata(
            str(filename),
            {
                "tarih": datetime.now().isoformat(timespec="seconds"),
                "kriter": ", ".join(
                    f"{k}={mask_tc(v) if k == 'TC' else '***'}"
                    for k, v in conditions.items()
                    if v and k in _SEARCH_FIELDS
                )
                or "yok",
                "satir": str(count),
                "sure": f"{duration:.2f}s",
            },
        )

        logging.info(f"Sorgu tamamlandı. {count} kayıt bulundu. (Süre: {duration:.2f}s)")
        logging.info("--- Arama İşlemi Bitti ---")
        return str(filename), count, duration
