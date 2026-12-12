import contextlib
import csv
import os
import re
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
    return bool(tc and len(tc) == 11 and tc.isdigit() and tc != "00000000000")


def clean_address(address: str | None) -> str:
    """Adres bilgisindeki gereksiz desenleri temizler."""
    if not address:
        return ""
    return _ADDRESS_PATTERN.sub("", address).strip()


def clean_value(val: object) -> str:
    """Boş, 'None' veya yalnızca 'YOK' kelimelerinden oluşan değeri boşa çevirir."""
    s_val = str(val).strip()
    # "YOK" içermeyen değerde all(...split()) boşuna liste üretir; önce alt dize bak.
    if not s_val or s_val == "None" or ("YOK" in s_val and all(w == "YOK" for w in s_val.split())):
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
    return ("%s," * len(values))[:-1], tuple(values)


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
        for stray in (path, Path(f"{path}.meta.txt")):
            with contextlib.suppress(OSError):
                stray.unlink()
        raise
    return str(path)


def _unlink(path: Path) -> Path | None:
    with contextlib.suppress(OSError):
        path.unlink()
        return path
    return None


def cleanup_index(index_dir: Path) -> list[Path]:
    """Eşleşen CSV'si olmayan `.meta.txt` dosyalarını siler; silinenleri döner.

    Uygulama açılışında çağrılır; CSV'lere ve çalışan işlerin çıktısına dokunmaz.
    """
    index_dir = Path(index_dir)
    if not index_dir.is_dir():
        return []
    # Tek scandir geçişi: is_file() dizin girişinden gelir, dosya başına ayrıca stat gerekmez.
    # shortcut: isim kümesi tarama anlık görüntüsüdür; açılışta eşzamanlı yazan yok.
    with os.scandir(index_dir) as it:
        entries = list(it)
    names = {entry.name for entry in entries}
    removed: list[Path] = []
    for entry in entries:
        if not entry.is_file() or not entry.name.endswith(META_SUFFIX):
            continue
        # `.meta.txt` gibi boş bir CSV adı names kümesinde yoktur.
        if entry.name[: -len(META_SUFFIX)] not in names:
            deleted = _unlink(Path(entry.path))
            if deleted is not None:
                removed.append(deleted)
    return removed
