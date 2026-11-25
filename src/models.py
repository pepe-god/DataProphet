from dataclasses import dataclass, fields
from typing import Any

from .utils import csv_cell

# Veritabanı sütun isimleri
DB_FIELDS_LIST = [
    "TC",
    "AD",
    "SOYAD",
    "GSM",
    "BABAADI",
    "BABATC",
    "ANNEADI",
    "ANNETC",
    "DOGUMTARIHI",
    "OLUMTARIHI",
    "DOGUMYERI",
    "MEMLEKETIL",
    "MEMLEKETILCE",
    "MEMLEKETKOY",
    "ADRESIL",
    "ADRESILCE",
    "AILESIRANO",
    "BIREYSIRANO",
    "MEDENIHAL",
    "CINSIYET",
]

# GUI için eşleştirme
SEARCH_FIELDS_MAP = {
    "TC": "TC",
    "Adı": "AD",
    "Soyadı": "SOYAD",
    "GSM": "GSM",
    "Baba Adı": "BABAADI",
    "Baba TC'si": "BABATC",
    "Anne Adı": "ANNEADI",
    "Anne TC'si": "ANNETC",
    "Doğum Tarihi": "DOGUMTARIHI",
    "Ölüm Tarihi": "OLUMTARIHI",
    "Doğum Yeri": "DOGUMYERI",
    "Memleket İli": "MEMLEKETIL",
    "Memleket İlçesi": "MEMLEKETILCE",
    "Memleket Köyü": "MEMLEKETKOY",
    "Adres İli": "ADRESIL",
    "Adres İlçesi": "ADRESILCE",
    "Aile Sıra No": "AILESIRANO",
    "Birey Sıra No": "BIREYSIRANO",
    "Medeni Hal": "MEDENIHAL",
    "Cinsiyet": "CINSIYET",
}

# Soy Ağacı Çıktısı İçin Başlıklar (alan → başlık)
FAMILY_COLUMNS: dict[str, str] = {
    "TC": "TC",
    "AD": "AD",
    "SOYAD": "SOYAD",
    "GSM": "GSM",
    "DOGUMTARIHI": "DOGUMTARIHI",
    "OLUMTARIHI": "OLUMTARIHI",
    "DOGUMYERI": "DOGUMYERI",
    "MEMLEKETIL": "MEMLEKETIL",
    "MEMLEKETILCE": "MEMLEKETILCE",
    "MEMLEKETKOY": "MEMLEKETKOY",
    "ADRESIL": "ADRESIL",
    "ADRESILCE": "ADRESILCE",
    "GUNCELADRES": "GUNCELADRES",
    "MEDENIHAL": "MEDENIHAL",
    "CINSIYET": "CINSIYET",
}

FAMILY_CSV_HEADER = ["Kategori", *FAMILY_COLUMNS.values()]


@dataclass
class Person:
    TC: str = ""
    AD: str = ""
    SOYAD: str = ""
    GSM: str = ""  # Ana veritabanındaki GSM
    GSM_LIST: list[str] | None = None  # GSMDATA'dan gelecek çoklu numaralar
    BABAADI: str = ""
    BABATC: str = ""
    ANNEADI: str = ""
    ANNETC: str = ""
    DOGUMTARIHI: str = ""
    OLUMTARIHI: str = ""
    DOGUMYERI: str = ""
    MEMLEKETIL: str = ""
    MEMLEKETILCE: str = ""
    MEMLEKETKOY: str = ""
    ADRESIL: str = ""
    ADRESILCE: str = ""
    AILESIRANO: str = ""
    BIREYSIRANO: str = ""
    MEDENIHAL: str = ""
    CINSIYET: str = ""
    GUNCELADRES: str = ""

    def __post_init__(self):
        if self.GSM_LIST is None:
            self.GSM_LIST = []

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Person:
        filtered_data = {k: v for k, v in data.items() if k in _PERSON_FIELD_NAMES}
        return cls(**filtered_data)

    def to_csv_row(self, category: str = "Veri") -> list[str]:
        # Çoklu GSM numaralarını birleştir
        all_gsms = [self.GSM] if self.GSM else []
        if self.GSM_LIST:
            all_gsms.extend([g for g in self.GSM_LIST if g != self.GSM])
        gsm_str = " | ".join(all_gsms)

        # Başlık sırasına göre hücreler; GSM birleşik değeri kullanır
        row = [category]
        for field in FAMILY_COLUMNS:
            row.append(gsm_str if field == "GSM" else getattr(self, field))

        # Temizle, sonra formül enjeksiyonunu etkisizleştir
        return [csv_cell(val) for val in row]


# Person alan adları (from_dict filtrelemesi için modül düzeyinde bir kez)
_PERSON_FIELD_NAMES = frozenset(f.name for f in fields(Person))
