import os
import stat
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
# POSIX dışı platformlarda POSIX izinleri uygulanmaz; testler bu sabiti
# yamalayarak davranışı sınayabilir.
_IS_POSIX = os.name == "posix"


def _tighten_index_dir(index_dir: Path) -> None:
    """Dizini 0700 yapar ve etkin izin bitlerini doğrular (fail closed)."""
    index_dir.chmod(0o700)
    mode = stat.S_IMODE(index_dir.stat().st_mode)
    if mode != 0o700:
        raise PermissionError(f"index dizini 0700 değil: {mode:04o} ({index_dir})")


def ensure_index_dir() -> Path:
    """Çıktı dizinini oluşturur; POSIX'te yalnız sahibine 0700 izni verir."""
    if _IS_POSIX:
        INDEX_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        _tighten_index_dir(INDEX_DIR)
    else:
        INDEX_DIR.mkdir(parents=True, exist_ok=True)
    return INDEX_DIR
