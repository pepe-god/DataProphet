import contextlib
import os
from functools import lru_cache

# Canlı testler gerçek kişi verisi taşımasın: TC ortamdan gelir.
TEST_TC = os.environ.get("DP_TEST_TC", "")


def _runtime(text: str) -> str:
    """DB'den gelen gibi yeni bir str üretir; kimlik karşılaştırmasını yakalar."""
    return "".join([text[:2], text[2:]])


@lru_cache(maxsize=1)
def _db_up() -> bool:
    """Canlı MariaDB'ye bir kez bağlanmayı dener; sonucu modül yüklenirken önbellekler."""
    from src.database import DatabaseProvider

    try:
        conn = DatabaseProvider.get_connection("FULLDATA")
    except Exception:
        return False
    if not conn:
        return False
    with contextlib.suppress(Exception):
        conn.close()
    return True


def _live_ready() -> bool:
    """Canlı testler yalnız DB açıkken ve test TC'si ortamda verilmişken koşar."""
    return _db_up() and bool(TEST_TC)
