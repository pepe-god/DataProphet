import contextlib
import csv
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable, Container, Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TextIO

_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
# CSV hücresinde formül olarak yorumlanabilecek başlangıç karakterleri
# (strip boşlukları kırptığı için \t ve \r buraya ulaşamaz)
_FORMULA_CHARS = frozenset("=+-@")
META_SUFFIX = ".meta.txt"
PART_SUFFIX = ".part"
# Yarım kalmış `.part` dosyaları bu yaştan sonra temizlenir; daha yeni olanlar
# çalışan bir işin geçici çıktısı olabilir.
STALE_PART_AGE_SECONDS = 24 * 60 * 60
_IS_POSIX = os.name == "posix"


def is_valid_tc(tc: str | None) -> bool:
    """TC numarasının geçerli bir formatta olup olmadığını kontrol eder."""
    return bool(tc and len(tc) == 11 and tc.isdigit() and tc != "00000000000")


def mask_tc(tc: object) -> str:
    """Loglarda TC'yi maskeler: 191*****74."""
    text = str(tc or "")
    return f"{text[:3]}*****{text[-2:]}" if len(text) >= 5 else "***"


def csv_cell(val: object) -> str:
    """Boş/'None'/'YOK' değerleri temizler ve formül enjeksiyonunu etkisizleştirir."""
    if val is None:
        return ""
    # DB'den gelen hücreler çoğunlukla str; str() çağrısını sıcak yolda atla.
    text = val.strip() if isinstance(val, str) else str(val).strip()
    if not text or text == "None":
        return ""
    if text == "YOK" or ("YOK" in text and all(w == "YOK" for w in text.split())):
        return ""
    # İlk karakter kontrolü startswith(tuple)'dan hızlı; text burada boş olamaz.
    return f"'{text}" if text[0] in _FORMULA_CHARS else text


def _set_owner_only(fd: int) -> None:
    """POSIX'te açık dosyanın iznini 0600'e sabitler."""
    if _IS_POSIX:
        os.fchmod(fd, 0o600)


def _open_owner_only(path: str | Path, flags: int) -> int:
    """Dosyayı 0600 açar; POSIX'te izni umask ne olursa olsun sabitler."""
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        _set_owner_only(fd)
    except OSError:
        os.close(fd)
        raise
    return fd


def _write_temp_file(target: Path, write: Callable[[TextIO], None]) -> Path:
    """Hedefin yanında 0600, öngörülemeyen `.part` dosyasına yazar; yayımlamaz."""
    fd, name = tempfile.mkstemp(prefix=f"{target.name}.", suffix=PART_SUFFIX, dir=target.parent)
    temp = Path(name)
    handle: TextIO | None = None
    try:
        _set_owner_only(fd)
        handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
        with handle:
            write(handle)
    except BaseException:
        if handle is None:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            temp.unlink()
        raise
    return temp


def safe_filename(name: str) -> str:
    """Dosya adında yol ayırıcı/denetim karakterlerini `_` ile değiştirir."""
    cleaned = _UNSAFE_FILENAME.sub("_", str(name)).strip()
    return cleaned or "dosya"


def _reserve(path: Path) -> bool:
    """Atomik olarak boş dosya ayırır; ad mevcutsa False döner."""
    try:
        fd = _open_owner_only(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        return False
    os.close(fd)
    return True


def unique_path(path: Path) -> Path:
    """Dosya varsa `_2`, `_3` … eklenmiş ilk boş adı ayırır (yarış güvenli)."""
    path = Path(path)
    if _reserve(path):
        return path
    for i in range(2, 10_000):
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if _reserve(candidate):
            return candidate
    raise RuntimeError(f"Boş dosya adı bulunamadı: {path}")


INT_PARAMS = ("port", "connect_timeout", "read_timeout")


def coerce_ints(values: dict, section: str, error: type[Exception]) -> dict:
    """Belirtilen sayısal alanları int'e çevirir; hata sınıfını çağıran seçer."""
    result: dict = {}
    for key, value in values.items():
        if key in INT_PARAMS:
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise error(f"'{section}' bölümünde {key} sayı değil: {value!r}") from exc
        result[key] = value
    return result


def in_clause(values: Sequence[object]) -> tuple[str, tuple]:
    """`IN (%s, %s, …)` için yer tutucu ve parametreleri üretir."""
    return ("%s," * len(values))[:-1], tuple(values)


def mask_value(field: str, value: str) -> str:
    """Kriter değerini log/meta için güvenli hale getirir."""
    return mask_tc(value) if field == "TC" else "***"


def format_criteria(conditions: dict[str, str], *, allowed: Container[str] | None = None) -> str:
    """Kriterleri maskelenmiş olarak `alan=değer, …` biçiminde birleştirir."""
    items = (
        conditions.items()
        if allowed is None
        else ((key, value) for key, value in conditions.items() if key in allowed)
    )
    return ", ".join(f"{key}={mask_value(key, value)}" for key, value in items if value) or "yok"


def search_metadata(
    conditions: dict[str, str],
    *,
    allowed: Container[str] | None,
    count: int,
    duration: float,
) -> dict[str, str]:
    """Arama çıktısının `.meta.txt` içeriğini ortak biçimde üretir."""
    return {
        "tarih": datetime.now().isoformat(timespec="seconds"),
        "kriter": format_criteria(conditions, allowed=allowed),
        "satir": str(count),
        "sure": f"{duration:.2f}s",
    }


def write_metadata(filename: str | Path, metadata: dict) -> None:
    """Metadata'yı CSV'nin yanına `k\\tv` satırlarıyla atomik olarak yazar."""
    meta_path = Path(f"{filename}{META_SUFFIX}")

    def write(handle: TextIO) -> None:
        for key, value in metadata.items():
            handle.write(f"{key}\t{value}\n")

    temp = _write_temp_file(meta_path, write)
    try:
        os.replace(temp, meta_path)
    except BaseException:
        with contextlib.suppress(OSError):
            temp.unlink()
        raise


def write_csv(
    filename: str | Path,
    header: list[str],
    rows: Iterable[Sequence[object]],
    *,
    metadata: dict | None = None,
    metadata_factory: Callable[[], dict] | None = None,
) -> str:
    """CSV'yi 0600 açıp akıtarak yazar; yarım içerik yayımlamaz.

    Veri satırları `.part` dosyasına yazılır ve ancak tamamlanınca son ada
    taşınır. Metadata da aynı biçimde atomik yazılır; yazılamazsa CSV korunur.
    """
    # son ad `unique_path` ile önceden ayrıldığı için iş sürerken ve çökme
    # sonrası 0 bayt görünür; eski `.part` artıkları cleanup_index tarafından
    # mtime kontrolüyle temizlenir.
    path = Path(filename)
    meta_path = Path(f"{path}{META_SUFFIX}")
    path.parent.mkdir(parents=True, exist_ok=True)

    def write(handle: TextIO) -> None:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)

    part: Path | None = None
    try:
        part = _write_temp_file(path, write)
        os.replace(part, path)
    except BaseException:
        for stray in (part, path, meta_path):
            if stray is not None:
                with contextlib.suppress(OSError):
                    stray.unlink()
        raise

    try:
        values = metadata_factory() if metadata_factory is not None else metadata
        if values:
            write_metadata(path, values)
    except Exception as exc:
        # Veri tamamlandı; yan bilgi dosyası yüzünden CSV'yi silme.
        with contextlib.suppress(OSError):
            meta_path.unlink()
        logging.warning("Metadata yazılamadı: %s (%s)", meta_path, exc)
    return str(path)


def _unlink(path: Path) -> Path | None:
    with contextlib.suppress(OSError):
        path.unlink()
        return path
    return None


def cleanup_index(index_dir: Path) -> list[Path]:
    """Eşleşen CSV'si olmayan `.meta.txt` ve eski `.part` dosyalarını siler.

    Uygulama açılışında çağrılır; tamamlanmış CSV'lere ve çalışan işlerin çıktısına
    dokunmaz. `.part` dosyaları yalnız mtime'ı `STALE_PART_AGE_SECONDS`'tan eskiyse
    silinir.
    """
    index_dir = Path(index_dir)
    if not index_dir.is_dir():
        return []
    cutoff = time.time() - STALE_PART_AGE_SECONDS
    with os.scandir(index_dir) as it:
        entries = list(it)
    removed: list[Path] = []
    for entry in entries:
        if not entry.is_file():
            continue
        if entry.name.endswith(PART_SUFFIX):
            try:
                stale = entry.stat().st_mtime < cutoff
            except OSError:
                continue
            if stale:
                deleted = _unlink(Path(entry.path))
                if deleted is not None:
                    removed.append(deleted)
            continue
        if not entry.name.endswith(META_SUFFIX):
            continue
        # Meta yalnız CSV son ada taşındıktan sonra yazılır; silmeden önce CSV'yi
        # yeniden kontrol et, çünkü başka süreç tarama sırasında yazmış olabilir.
        csv_name = entry.name[: -len(META_SUFFIX)]
        if csv_name and (index_dir / csv_name).exists():
            continue
        deleted = _unlink(Path(entry.path))
        if deleted is not None:
            removed.append(deleted)
    return removed
