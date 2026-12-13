"""Hedef işletim sistemi için tek klasörlük çalıştırılabilir sürüm üretir."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
STAMP = BUILD / ".fingerprint"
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


def _fingerprint() -> str:
    """Derlemeyi etkileyen dosya ve sürümlerin içerik parmak izini döner."""
    digest = hashlib.sha256()
    paths = [
        *(ROOT / "src").rglob("*.py"),
        ROOT / "dev" / "build_exe.py",
        ROOT / "dev" / "entry_data.py",
        ROOT / "pyproject.toml",
        ROOT / "uv.lock",
        ROOT / "config.ini.example",
    ]
    for path in sorted(paths):
        relative = path.relative_to(ROOT).as_posix()
        digest.update(relative.encode())
        digest.update(path.read_bytes())
    digest.update(sys.version.encode())
    digest.update(sys.platform.encode())
    digest.update(platform.machine().encode())
    try:
        from importlib.metadata import version

        digest.update(version("pyinstaller").encode())
        digest.update(version("pyinstaller-hooks-contrib").encode())
        digest.update(version("nicegui").encode())
        digest.update(version("mysql-connector-python").encode())
    except Exception:
        pass
    return digest.hexdigest()


def _build_command(nicegui_dir: Path, *, clean: bool) -> list[str]:
    """PyInstaller komut satırını üretir; test edilebilir tek nokta."""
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
        f"{nicegui_dir}{os.pathsep}nicegui",
        "--collect-submodules",
        "mysql.connector.plugins",
        "--collect-submodules",
        "mysql.connector.locales",
    ]
    for module in EXCLUDES:
        command.extend(["--exclude-module", module])
    if clean:
        command.append("--clean")
    # Sembol tablosu temizliği yalnız Linux'ta güvenli; macOS imzasını bozabilir.
    if sys.platform.startswith("linux") and shutil.which("strip"):
        command.append("--strip")
    command.append(str(ROOT / "dev" / "entry_data.py"))
    return command


def main() -> None:
    import nicegui

    clean = "--clean" in sys.argv[1:]
    BUILD.mkdir(exist_ok=True)
    target = DIST / "DataProphet"
    fingerprint = _fingerprint()
    if (
        not clean
        and target.is_dir()
        and STAMP.is_file()
        and STAMP.read_text(encoding="utf-8").strip() == fingerprint
    ):
        print(f"Değişiklik yok; mevcut derleme kullanılıyor: {target}")
        return

    started = time.monotonic()
    command = _build_command(Path(nicegui.__file__).parent, clean=clean)
    subprocess.run(command, check=True, cwd=ROOT)
    config = target / "config.ini"
    if not config.exists():
        shutil.copyfile(ROOT / "config.ini.example", config)
    if os.name == "posix":
        config.chmod(0o600)
    STAMP.write_text(fingerprint, encoding="utf-8")
    size_mb = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) / (1024 * 1024)
    print(f"Hazır: {target} ({size_mb:.0f} MB, {time.monotonic() - started:.1f} sn)")


if __name__ == "__main__":
    main()
