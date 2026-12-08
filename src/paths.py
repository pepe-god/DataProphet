import contextlib
import logging
import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
CONFIG_PATH = PACKAGE_DIR / "config.ini"

CONFIG_ENV = "DATAPROPHET_CONFIG"
ALLOW_REMOTE_ENV = "DATAPROPHET_ALLOW_REMOTE"
INDEX_TTL_ENV = "DATAPROPHET_INDEX_TTL_DAYS"
INDEX_DIR = PROJECT_ROOT / "index"


def index_ttl_days() -> float | None:
    """Ortam değişkeninden çıktı saklama süresini (gün) okur; kapalıysa None."""
    raw = os.environ.get(INDEX_TTL_ENV, "").strip()
    if not raw:
        return None
    try:
        days = float(raw)
    except ValueError:
        logging.warning("%s sayı değil: %r; temizlik kapalı", INDEX_TTL_ENV, raw)
        return None
    return days if days > 0 else None


def ensure_index_dir() -> Path:
    """Çıktı dizinini oluşturur ve yalnız sahibine okuma/yazma izni verir."""
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        INDEX_DIR.chmod(0o700)
    return INDEX_DIR
