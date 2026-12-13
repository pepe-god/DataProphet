import contextlib
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
# Kaynak ağacında proje kökü, kurulu pakette çalışma dizini.
_IS_SOURCE = (PROJECT_ROOT / "pyproject.toml").is_file()
_FROZEN = bool(getattr(sys, "frozen", False))

# Derlenmiş sürümde dosyalar çalıştırılabilir dosyanın yanında aranır.
_BASE_DIR = (
    Path(sys.executable).resolve().parent
    if _FROZEN
    else (PROJECT_ROOT if _IS_SOURCE else Path.cwd())
)
CONFIG_PATH = _BASE_DIR / "config.ini"
INDEX_DIR = _BASE_DIR / "index"

CONFIG_ENV = "DATAPROPHET_CONFIG"
ALLOW_REMOTE_ENV = "DATAPROPHET_ALLOW_REMOTE"


def ensure_index_dir() -> Path:
    """Çıktı dizinini oluşturur ve yalnız sahibine okuma/yazma izni verir."""
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        INDEX_DIR.chmod(0o700)
    return INDEX_DIR
