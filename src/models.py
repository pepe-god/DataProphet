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

# 109m şemasında index yok; bu alanlarda arama tüm tabloyu tarar.
UNINDEXED_SEARCH_FIELDS = frozenset({"GSM", "DOGUMYERI", "MEMLEKETKOY"})

# Soy ağacı çıktısındaki Person alanları; başlıklar alan adlarının kendisidir
FAMILY_FIELDS = [
    "TC",
    "AD",
    "SOYAD",
    "GSM",
    "DOGUMTARIHI",
    "OLUMTARIHI",
    "DOGUMYERI",
    "MEMLEKETIL",
    "MEMLEKETILCE",
    "MEMLEKETKOY",
    "ADRESIL",
    "ADRESILCE",
    "GUNCELADRES",
    "MEDENIHAL",
    "CINSIYET",
]

FAMILY_CSV_HEADER = ["Kategori", *FAMILY_FIELDS]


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
        # Sorgular yalnızca bilinen sütunları döndürür: filtre kopyası gerekmez
        if _PERSON_FIELD_NAMES.issuperset(data):
            return cls(**data)
        filtered_data = {k: v for k, v in data.items() if k in _PERSON_FIELD_NAMES}
        return cls(**filtered_data)

    def to_csv_row(self, category: str = "Veri") -> list[str]:
        # Çoklu GSM numaralarını birleştir
        gsm = self.GSM
        all_gsms = [gsm] if gsm else []
        if self.GSM_LIST:
            all_gsms.extend([g for g in self.GSM_LIST if g != gsm])

        # Sıra FAMILY_FIELDS ile aynı tutulmalı (test bunu doğrular); GSM birleşik değer
        row = [
            category,
            self.TC,
            self.AD,
            self.SOYAD,
            " | ".join(all_gsms),
            self.DOGUMTARIHI,
            self.OLUMTARIHI,
            self.DOGUMYERI,
            self.MEMLEKETIL,
            self.MEMLEKETILCE,
            self.MEMLEKETKOY,
            self.ADRESIL,
            self.ADRESILCE,
            self.GUNCELADRES,
            self.MEDENIHAL,
            self.CINSIYET,
        ]

        # Temizle, sonra formül enjeksiyonunu etkisizleştir
        return [csv_cell(val) for val in row]


# Person alan adları (from_dict filtrelemesi için modül düzeyinde bir kez)
_PERSON_FIELD_NAMES = frozenset(f.name for f in fields(Person))
