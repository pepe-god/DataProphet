"""dist/DataProphet klasörünü dağıtılabilir arşive çevirir."""

import os
import shutil
import subprocess
import tarfile
from compression import zstd
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
APP = DIST / "DataProphet"
RELEASE = ROOT / "release"


def _check_dist_config() -> None:
    """dist/DataProphet/config.ini'nin config.ini.example ile birebir aynı olduğunu doğrular.

    Yerel veritabanı kimlik bilgileri içeren config.ini'nin dağıtım arşivine sızmasını engeller.
    Hata mesajı yapılandırma içeriğini değil yalnızca yolu ve şablonu geri yükleme komutunu içerir.
    """
    config = APP / "config.ini"
    template = ROOT / "config.ini.example"
    restore = "Şablonu geri yükleyin: cp config.ini.example dist/DataProphet/config.ini"
    if not config.is_file():
        raise SystemExit(f"Paketleme iptal: {config} bulunamadı. {restore}")
    try:
        expected = template.read_bytes()
    except OSError:
        raise SystemExit(f"Paketleme iptal: şablon okunamadı: {template}") from None
    try:
        actual = config.read_bytes()
    except OSError:
        raise SystemExit(f"Paketleme iptal: {config} okunamadı. {restore}") from None
    if actual != expected:
        raise SystemExit(
            f"Paketleme iptal: {config} config.ini.example ile birebir aynı değil; "
            f"canlı yapılandırma paketlenemez. {restore}"
        )


def _tar_zst(target: Path) -> None:
    tar_path = target.with_name(target.name.removesuffix(".zst"))

    def _skip_index(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        if info.name == "DataProphet/index" or info.name.startswith("DataProphet/index/"):
            return None
        return info

    with tarfile.open(tar_path, "w") as tar:
        tar.add(APP, arcname="DataProphet", filter=_skip_index)
    with tar_path.open("rb") as src, zstd.open(target, "wb", level=19) as dst:
        shutil.copyfileobj(src, dst)
    tar_path.unlink(missing_ok=True)


def main() -> None:
    if not APP.is_dir():
        raise SystemExit(f"Derleme bulunamadı: {APP}")
    _check_dist_config()
    name = Path(os.environ.get("PACKAGE_NAME", "DataProphet.tar.zst")).name
    fmt = os.environ.get("PACKAGE_FORMAT", "zst").lower()
    RELEASE.mkdir(exist_ok=True)
    target = RELEASE / name
    if fmt == "7z":
        seven_zip = shutil.which("7z") or r"C:\Program Files\7-Zip\7z.exe"
        if not Path(seven_zip).is_file():
            raise SystemExit("7z bulunamadı")
        subprocess.run(
            [seven_zip, "a", "-t7z", "-mx=9", "-mmt=on", "-xr!index", str(target), "DataProphet"],
            cwd=DIST,
            check=True,
        )
    elif fmt == "zst":
        _tar_zst(target)
    else:
        raise SystemExit(f"Bilinmeyen format: {fmt}")
    print(f"Hazır: {target} ({target.stat().st_size / (1024 * 1024):.0f} MB)")


if __name__ == "__main__":
    main()
