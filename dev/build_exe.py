"""Hedef işletim sistemi için tek klasörlük çalıştırılabilir sürüm üretir."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
# Uygulamada kullanılmayan ağır/opsiyonel paketler; çıktı boyutunu ve analiz süresini düşürür.
EXCLUDES = (
    "uvloop",
    "httptools",
    "watchfiles",
    "aiohttp",
    "aiohappyeyeballs",
    "aiosignal",
    "attrs",
    "yaml",
    "django",
    "fido2",
    "gssapi",
    "oci",
    "cryptography",
    "dns",
    "sspi",
    "sspicon",
    "tkinter",
    "pytest",
    "IPython",
    "jupyter",
    "matplotlib",
    "plotly",
    "pandas",
    "numpy",
    "scipy",
    "PIL",
    "cv2",
    "webview",
    "setuptools",
    "pkg_resources",
    "mysql.connector.aio",
    "mysql.connector.django",
)


def main() -> None:
    import nicegui

    started = time.monotonic()
    BUILD.mkdir(exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--onedir",
        "--name",
        "DataProphet",
        "--specpath",
        str(BUILD),
        "--paths",
        str(ROOT),
        "--add-data",
        f"{Path(nicegui.__file__).parent}{os.pathsep}nicegui",
        "--collect-submodules",
        "mysql.connector.plugins",
        "--collect-submodules",
        "mysql.connector.locales",
    ]
    for module in EXCLUDES:
        command.extend(["--exclude-module", module])
    if "--clean" in sys.argv[1:]:
        command.append("--clean")
    # Sembol tablosu temizliği yalnız Linux'ta güvenli; macOS imzasını bozabilir.
    if sys.platform.startswith("linux") and shutil.which("strip"):
        command.append("--strip")
    command.append(str(ROOT / "dev" / "entry_data.py"))
    subprocess.run(command, check=True, cwd=ROOT)
    target = DIST / "DataProphet"
    config = target / "config.ini"
    if not config.exists():
        shutil.copyfile(ROOT / "config.ini.example", config)
    if os.name == "posix":
        config.chmod(0o600)
    size_mb = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) / (1024 * 1024)
    print(f"Hazır: {target} ({size_mb:.0f} MB, {time.monotonic() - started:.1f} sn)")


if __name__ == "__main__":
    main()
