import contextlib
import os
import re
from pathlib import Path

_ADDRESS_PATTERN = re.compile(r"\s+(\S+\s+){2}\S+$")
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
# CSV hücresinde formül olarak yorumlanabilecek başlangıç karakterleri
# (clean_value boşlukları kırptığı için \t ve \r buraya ulaşamaz)
_FORMULA_PREFIXES = ("=", "+", "-", "@")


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


def safe_filename(name: str) -> str:
    """Dosya adında yol ayırıcı/denetim karakterlerini `_` ile değiştirir."""
    cleaned = _UNSAFE_FILENAME.sub("_", str(name)).strip()
    return cleaned or "dosya"


def _reserve(path: Path) -> bool:
    """Atomik olarak boş dosya ayırır; ad mevcutsa False döner."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
