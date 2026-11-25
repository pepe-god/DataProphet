import contextlib
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
CONFIG_PATH = PACKAGE_DIR / "config.ini"
INDEX_DIR = PROJECT_ROOT / "index"


def ensure_index_dir() -> Path:
    """Çıktı dizinini oluşturur ve yalnız sahibine okuma/yazma izni verir."""
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        INDEX_DIR.chmod(0o700)
    return INDEX_DIR
