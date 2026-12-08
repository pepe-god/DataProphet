import contextlib
import csv
import os
import re
import time
from collections.abc import Callable, Container, Iterable, Iterator, Sequence
from pathlib import Path

_ADDRESS_PATTERN = re.compile(r"\s+(\S+\s+){2}\S+$")
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
# CSV hücresinde formül olarak yorumlanabilecek başlangıç karakterleri
# (clean_value boşlukları kırptığı için \t ve \r buraya ulaşamaz)
_FORMULA_PREFIXES = ("=", "+", "-", "@")
META_SUFFIX = ".meta.txt"


def is_valid_tc(tc: str | None) -> bool:
    """TC numarasının geçerli bir formatta olup olmadığını kontrol eder."""
    return bool(tc and tc.isdigit() and len(tc) == 11 and tc != "00000000000")


def clean_address(address: str | None) -> str:
    """Adres bilgisindeki gereksiz desenleri temizler."""
    if not address:
        return ""
    return _ADDRESS_PATTERN.sub("", address).strip()


def clean_value(val: object) -> str:
    """Boş, 'None' veya yalnızca 'YOK' kelimelerinden oluşan değeri boşa çevirir."""
    s_val = str(val).strip()
    if not s_val or s_val == "None" or all(word == "YOK" for word in s_val.split()):
        return ""
    return s_val


def mask_tc(tc: object) -> str:
    """Loglarda TC'yi maskeler: 191*****74."""
    text = str(tc or "")
    return f"{text[:3]}*****{text[-2:]}" if len(text) >= 5 else "***"


def csv_cell(val: object) -> str:
    """CSV hücresini temizler ve formül enjeksiyonunu etkisizleştirir."""
    text = clean_value(val)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def restrict_file(path: str | Path) -> None:
    """PII içeren çıktı dosyasını yalnız sahibine okutur."""
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def _open_owner_only(path: str | Path, flags: int) -> int:
    """Dosyayı 0600 açar; umask ne olursa olsun izni sabitler."""
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        os.close(fd)
        raise
    return fd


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
    return ",".join(["%s"] * len(values)), tuple(values)


def batched[T](values: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    """Bir diziyi en fazla `size` öğeli parçalara böler."""
    if size <= 0:
        raise ValueError("parça boyutu pozitif olmalı")
    for start in range(0, len(values), size):
        yield values[start : start + size]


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


def write_metadata(filename: str | Path, metadata: dict) -> None:
    """Metadata'yı CSV'nin yanına `k\\tv` satırlarıyla yazar."""
    meta_path = Path(f"{filename}.meta.txt")
    fd = _open_owner_only(meta_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    with os.fdopen(fd, "w", encoding="utf-8") as meta:
        for key, value in metadata.items():
            meta.write(f"{key}\t{value}\n")


def write_csv(
    filename: str | Path,
    header: list[str],
    rows: Iterable[Sequence[object]],
    *,
    metadata: dict | None = None,
    metadata_factory: Callable[[], dict] | None = None,
) -> str:
    """CSV'yi 0600 açıp akıtarak yazar; hatada CSV ve metadata'yı siler."""
    path = Path(filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = _open_owner_only(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
        values = metadata_factory() if metadata_factory is not None else metadata
        if values:
            write_metadata(path, values)
    except BaseException:
        restrict_file(path)
        for stray in (path, Path(f"{path}.meta.txt")):
            with contextlib.suppress(OSError):
                stray.unlink()
        raise
    restrict_file(path)
    return str(path)


def _unlink(path: Path) -> Path | None:
    with contextlib.suppress(OSError):
        path.unlink()
        return path
    return None


def cleanup_index(
    index_dir: Path, *, now: float | None = None, ttl_days: float | None = None
) -> list[Path]:
    """Yetim meta dosyalarını ve TTL'yi aşan çıktıları siler; silinenleri döner.

    Eşleşen CSV'si olmayan `.meta.txt` dosyaları her çağrıda temizlenir. CSV'ler
    yalnızca `ttl_days` verilirse ve dosya değişiklik zamanı bu süreyi aşarsa silinir.
    Uygulama açılışında çağrılır; çalışan işlerin çıktısına dokunmaz.
    """
    index_dir = Path(index_dir)
    if not index_dir.is_dir():
        return []
    current = time.time() if now is None else now
    removed: list[Path] = []
    for path in index_dir.iterdir():
        if not path.is_file():
            continue
        if path.name.endswith(META_SUFFIX):
            csv_name = path.name[: -len(META_SUFFIX)]
            # `.meta.txt` gibi boş bir CSV adı with_name()'de ValueError verir.
            csv_path = path.with_name(csv_name) if csv_name else None
            if csv_path is None or not csv_path.exists():
                deleted = _unlink(path)
                if deleted is not None:
                    removed.append(deleted)
            continue
        if ttl_days is None:
            continue
        try:
            age = current - path.stat().st_mtime
        except OSError:
            continue
        if age > ttl_days * 86400:
            sidecar = Path(f"{path}{META_SUFFIX}")
            for candidate in (path, sidecar):
                deleted = _unlink(candidate)
                if deleted is not None:
                    removed.append(deleted)
    return removed
