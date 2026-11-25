# DataProphet — Refactoring Planı

Biçim: açık görev `- [ ] #<sayı> <başlık>`, biten görev `- [x] #<sayı> <başlık>`. Her görevin hemen altında `- kabul:` (çalıştırılabilir komut) ve `- bağımlı:` zorunlu. Biten göreve ayrıca `- kanıt:` eklenir. Madde silinmez; `- [ ]` → `- [x]` yapılır.

## Ölçülen gerçeklik (kabul komutlarındaki sabitler buradan)

| Tablo | Satır |
|---|---|
| `109m.109m` | 108.571.832 |
| `140gsm.140gsm` | 140.524.912 |
| `adresv2.adresv2` | 82.322.190 |

| Ölçüm | Değer |
|---|---|
| `SOYAD='YILMAZ'` araması (öncesi) | 1.521.365 satır, 23,8 s, `ru_maxrss` 2.859.760 KB, CSV 234 MB |
| `SOYAD='YILMAZ'` araması (sonrası) | 1.521.365 satır, 17,9 s, `ru_maxrss` 54.748–55.372 KB |
| `generate_tree(ana kişi)` (`DP_TEST_TC`) | 13 satır (12 veri) `index/<AD>_<SOYAD>.csv` |
| `generate_tree(ikinci kişi)` (`DP_TEST_SECOND_TC`) | 26 satır (25 veri) `index/<AD>_<SOYAD>.csv` |
| Eşzamanlı 2 `generate_tree` | sıralı 16+23 = 39 sorgu; eşzamanlı da 39 (bozulma reprodükte edilemedi) |
| 8 thread `get_pool('FULLDATA')` (öncesi) | 8 farklı pool nesnesi, `_pools` sözlüğünde 1 kayıt |
| 8 thread `get_pool('FULLDATA')` (sonrası) | 1 pool |
| Test kapsamı (`coverage --branch`, 236 test) | 653 stmt, 158 dal, %100 |
| Mutasyon skoru (cosmic-ray, tam tur) | 495/497 öldürüldü, %99,6; 2 eşdeğer mutant |
| Aynı saniyede 2 arama (öncesi) | aynı dosya adı `index/search_20261125_145451.csv`; 210 satırlık sonucun üzerine 1 satırlık yazıldı |

- `CINSIYET` yalnızca `Erkek` (55.853.117) / `Kadın` (52.718.715); boş yok.
- `OLUMTARIHI = 'YOK'` gerçek bir işaret değeri; `utils.clean_value` sadece tam eşleşmeyi boşa çeviriyor (`'Yok'` → `'Yok'`).
- İndeksler: `109m` → `io7r_*` (18 tek sütun BTREE: `io7r_TC`, `io7r_ANNETC`, `io7r_BABATC`, `io7r_DOGUMTARIHI` …), `140gsm` → `idx_merns_TC`, `adresv2` → `TG_DEATHWITHFELLAS(TC)`.
- `EXPLAIN`: `LEFT(DOGUMTARIHI,4)='1980'` → `type=range`; `DOGUMTARIHI LIKE '1980%'` → `range`; `LIKE '%1980%'` ve `AD LIKE '%ali%'` → `type=ALL` (108M tam tarama).
- Doğrulanmış hatalar: `configparser` satır içi `#` yorumunu ayırmıyor (`src/config.ini.example` → `password = 'your_password  # pragma: allowlist secret'`); `BaseService.save_to_csv` dizin içermeyen adda `os.makedirs('')` ile `FileNotFoundError: [Errno 2] No such file or directory: ''`; `import src.old101` root logger'a handler ekliyor; `src/old101.py` sütun indeksleri `109m` ile uyumsuz (`person[8]`=ANNETC, `person[10]`=OLUMTARIHI; gerçek `BABATC`=6); `uv run pytest` → `error: Failed to spawn: pytest`; `python -m unittest discover -s tests -t .` → `ImportError: Start directory is not importable: 'tests'`; `/usr/bin/time` yok.
- Ortam: 12 çekirdek, 21 GB kullanılabilir RAM, `./scripts/mariadb-local.sh start` idempotent (port 3307).
- Python: `uv run python` 3.15.2 (önce 3.14.10); `cpython-3.15.2` indirildi.
- Güncel bağımlılıklar: `mysql-connector-python` 26.10.0, `ruff` 0.17.6, `ty` 0.0.110 — üçü de Python 3.15.2'de doğrulandı.
- Canlı doğrulama kişileri PII olduğu için `todo.md`'de tutulmaz; `DP_TEST_TC`, `DP_TEST_MOTHER_TC`, `DP_TEST_SECOND_TC` ortam değişkenleriyle verilir (yoksa canlı testler atlanır).

## Açık kararlar

| Karar | Durum |
|---|---|
| D1 → old101 kaderi | **dondur**: `101m` veritabanı `db/` altında yok, `old101.py` `109m` şemasıyla uyumsuz, canlı doğrulama yolu yok → port etmek test edilemez; `#17` uygulanır. |
| D2 → DB adları | `Person` alanları `TC`, `ANNETC` olarak kalır; Türkçeleştirme yalnızca etiketlerde. |
| D3 → `./index/` | çıktı dizini proje kökünde kalır, tek `INDEX_DIR` sabitine bağlanır. |

D1 → dondur

## Tuzaklar

| Tuzak | Ayrıntı |
|---|---|
| configparser | Satır içi `#` yorumunu ayırmaz; `src/config.ini.example` yanlış şifre üretiyordu, yorumlar ayrı satıra alındı. |
| MariaDB servisi | Sistem servisi bozuk (`mysql.db` yok); `scripts/mariadb-local.sh` kullan, `db/` dizinleri `~/.mariadb-data`'ya symlink. |
| adresv2.TC | Tipi `text`; `109m.TC` `varchar(20)`. İndeks önerirken unutma. |
| Çalıştırma | `python src/main.py` çalışmaz (relatif import); her zaman `uv run`. |
| TC uzunluğu | `SELECT LENGTH(TC), COUNT(*) … GROUP BY` 108M satırda 180 s'de bitmedi → dağılım **ölçülmedi**. |
| `grep -q` + `pipefail` | Kalıcı shell'de `set -o pipefail` açıksa boru hattındaki Python hatası grep'in 0 dönüşünü maskeler; kabul komutları `bash -c` ile temiz kabukta çalışır. |

## Uygulama notları

- Modül bölünmesi (#16) sonrası `src/family.py`, `src/search.py`, `src/services.py` yok; karşılıkları `src/services/family.py`, `src/services/search.py`, `src/services/base.py`. #8, #9, #12, #15 kabul komutları yeni yola göre güncellendi.
- `src/paths.py` (`CONFIG_PATH`, `INDEX_DIR`) ve `src/utils.py` (`safe_filename`, `unique_path`) yeni yardımcılar.
- Testler: 42 vaka, canlı DB yoksa 6 vaka `skip`, mock/saf testler her koşulda çalışır. Testlerde gerçek TC/ad yok; canlı vakalar `DP_TEST_TC`, `DP_TEST_MOTHER_TC`, `DP_TEST_SECOND_TC` ortam değişkenlerini bekler.
- Loglar PII taşımaz: TC `mask_tc` ile maskelenir, GSM/ad basılmaz. Çıktı dosyaları `0600`, `index/` `0700`. CSV hücreleri `utils.csv_cell` ile formül-güvenli (aile ve arama yazıcıları aynı yardımcıyı kullanır).

## Görevler

- [x] #1 Config yüklemesini sertleştir: `DATAPROPHET_CONFIG` ile yol geçersiz kılınabilir, eksik dosya/bölüm `ConfigError` fırlatır, `src/config.ini.example` satır içi `#` yorumlarını ayrı satıra alır
  - kabul: DATAPROPHET_CONFIG=/tmp/dp_yok.ini uv run python -c "from src.database import DatabaseProvider, ConfigError; DatabaseProvider.get_pool('FULLDATA')" 2>&1 | grep -q 'ConfigError:' && uv run python -c "import configparser; c=configparser.ConfigParser(); c.read('src/config.ini.example'); assert c['DATABASE']['password']=='your_password', repr(c['DATABASE']['password'])"
  - bağımlı: yok
  - kanıt: kabul exit=0; çıktı `src.database.ConfigError: Yapılandırma dosyası bulunamadı: /tmp/dp_yok.ini`; örnek dosyada `password == 'your_password'`
- [x] #2 `src/services.py` ve `src/search.py`: bağlantı/sorgu hatasını `QueryError` ile yükselt, `except Exception: return []` yutmasını kaldır; `src/gui.py` hatayı `messagebox.showerror` ile gösterir
  - kabul: printf '[FULLDATA]\nhost=127.0.0.1\nport=3399\nuser=x\npassword=x\ndatabase=109m\n' > /tmp/dp_dead.ini && DATAPROPHET_CONFIG=/tmp/dp_dead.ini uv run python -c "from src.services.search import SearchService, QueryError; SearchService().search({'SOYAD':'YILMAZ'})" 2>&1 | grep -q 'QueryError:'
  - bağımlı: #1
  - kanıt: kabul exit=0; çıktı `src.services.base.QueryError: [FULLDATA] bağlantı kurulamadı: … 2003 … Can't connect to MySQL server on '127.0.0.1:3399'`
- [x] #3 Arama sonucunu akıtarak yaz: `BaseService.iter_query(section, query, params, batch_size=5000)` (`cursor.fetchmany`) + `src/search.py` satır satır CSV; süre/sayı döngüde
  - kabul: uv run python -c "import resource; from src.services.search import SearchService; f,n,d=SearchService().search({'SOYAD':'YILMAZ'}); assert n==1521365, n; rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss; print('rss_kb', rss); assert rss<400000, rss"
  - bağımlı: #2
  - kanıt: kabul exit=0, `rss_kb 55372` (taban 2.859.760 KB), n=1.521.365
- [x] #4 `DatabaseProvider.get_pool` yarışını kapat: kilit + çift kontrol; eşzamanlı ilk erişimde tek pool oluşsun (şu an 8 thread 8 pool açıyor, 7'si sızıyor)
  - kabul: uv run python -c "import threading; from src.database import DatabaseProvider as D; b=threading.Barrier(8); out=[]; ts=[threading.Thread(target=lambda: (b.wait(), out.append(D.get_pool('FULLDATA')))) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]; n=len({id(x) for x in out if x}); assert n==1, n"
  - bağımlı: yok
  - kanıt: kabul exit=0; 8 thread → 1 pool nesnesi
- [x] #5 `src/old101.py:15` import anındaki `logging.basicConfig` yan etkisini kaldır (yalnızca `main()` içinde)
  - kabul: uv run python -c "import logging, src.old101; assert not logging.getLogger().handlers"
  - bağımlı: yok
  - kanıt: kabul exit=0; `basicConfig` dosyada 0 kez
- [x] #6 D1 kararını ver ve bu dosyaya yaz
  - kabul: grep -qE '^D1 → (dondur|port)$' todo.md
  - bağımlı: yok
  - kanıt: `grep -qE '^D1 → (dondur|port)$' todo.md` exit=0; gerekçe: `db/` altında `101m` yok, port doğrulanamaz
- [x] #7 Tek arama kriteri üreticisi: `src/old101.py:99-111` `build_query` kaldırılsın, her iki yol `src/services.py:14-19` `build_query_condition` kullansın; `DOGUMTARIHI` 4 hane → `LEFT(...,4) = %s`, `%` → `LIKE`, aksi halde `=`
  - kabul: uv run python -c "from src.services import build_query_condition as b; assert b('DOGUMTARIHI','1980')=='LEFT(DOGUMTARIHI, 4) = %s'; assert b('SOYAD','YILMAZ')=='SOYAD = %s'; assert b('AD','%ali%')==\"AD LIKE %s ESCAPE '\\\\'\"" && ! grep -q '^def build_query(' src/old101.py
  - bağımlı: yok
  - kanıt: kabul exit=0; `old101.py` `build_query_condition` kullanıyor
- [x] #8 Adres/GSM toplu çekmeyi tek yere indir: `src/family.py:49-92` `get_relatives` gövdesi `_batch_fetch_details` + `_resolve_person` kullansın, `src/family.py:229-239` kopyası silinsin
  - kabul: test "$(grep -c 'FROM adresv2 WHERE TC IN' src/services/family.py)" = 1 && test "$(grep -c 'FROM `140gsm` WHERE TC IN' src/services/family.py)" = 1 && test "$(grep -c 'WHERE TC IN' src/services/family.py)" = 4 && uv run python -m unittest tests.test_family.TestFamilyPure 2>&1 | grep -qE '^OK'
  - bağımlı: yok
  - kanıt: kabul exit=0; sayımlar 1 / 1 / 4; annenin çocukları 5 kişi
- [x] #9 `src/family.py` içindeki `SELECT *` sorgularını açık sütun listesine çevir (`:23,51,130,204`), `Person` alanlarının tamamı seçilsin
  - kabul: test "$(grep -c 'SELECT \* ' src/services/family.py)" = 0 && uv run python -c "from src.services.family import FamilyService; assert FamilyService().get_full_person('ABC') is None"
  - bağımlı: yok
  - kanıt: kabul exit=0; `SELECT *` sayısı 0
- [x] #10 Sütun/başlık tanımını tek kaynağa indir: `FAMILY_CSV_HEADER` (`src/models.py:55-72`) ile `to_csv_row` (`:123-140`) elle senkron iki liste olmaktan çıksın, `FAMILY_COLUMNS` alan→başlık tablosundan üretilsin
  - kabul: uv run python -c "from src.models import FAMILY_CSV_HEADER, FAMILY_COLUMNS, Person; assert len(FAMILY_COLUMNS)+1==len(FAMILY_CSV_HEADER)==16; assert list(FAMILY_CSV_HEADER[1:])==list(FAMILY_COLUMNS.values()); assert len(Person(TC='1').to_csv_row('K'))==16" && test "$(grep -c 'Kategori' src/models.py)" = 1
  - bağımlı: #9
  - kanıt: kabul exit=0; 15 alan + `Kategori` = 16
- [x] #11 `Person._FIELD_NAMES` (`src/models.py:100-113`) dataclass alanı olmaktan çıksın (`ClassVar` veya modül sabiti); `from_dict` bilinmeyen anahtarları yine atsın
  - kabul: uv run python -c "import dataclasses; from src.models import Person; assert '_FIELD_NAMES' not in [f.name for f in dataclasses.fields(Person)]; assert Person.from_dict({'ID':5,'TC':'1'}).TC=='1'"
  - bağımlı: yok
  - kanıt: kabul exit=0; modül sabiti `_PERSON_FIELD_NAMES`
- [x] #12 `src/services.py:85` `os.makedirs('')` hatasını düzelt, metadata satırlarını `*.meta.txt` yan dosyasına taşı, çıktı dizinini `src/paths.py` içindeki tek `INDEX_DIR` sabitine bağla (`src/family.py:191`, `src/search.py:47`, `src/old101.py:374,457`)
  - kabul: uv run python -c "import os, tempfile; from src.services import BaseService; from src.paths import INDEX_DIR; d=tempfile.mkdtemp(); os.chdir(d); BaseService().save_to_csv('x.csv',['a'],[['1']]); assert os.path.exists('x.csv'); assert INDEX_DIR.name=='index'" && grep -q 'meta.txt' src/services/base.py && ! grep -rq '"./index/' src/
  - bağımlı: yok
  - kanıt: kabul exit=0; `./index/` dizgesi `src/` altında 0
- [x] #13 Dosya adı üretimini sağlamlaştır: `safe_filename` + `unique_path` (çakışmada `_2`); `src/search.py:47` saniye çözünürlüğü, `src/family.py:191` yol kaçışı
  - kabul: uv run python -c "import tempfile, pathlib; from src.utils import safe_filename, unique_path; assert safe_filename('A/B:C')=='A_B_C', safe_filename('A/B:C'); d=pathlib.Path(tempfile.mkdtemp()); unique_path(d/'x.csv').write_text('a'); assert unique_path(d/'x.csv').name=='x_2.csv'"
  - bağımlı: #12
  - kanıt: kabul exit=0; çakışma `x_2.csv`; arama adı mikrosaniye + `unique_path`
- [x] #14 `src/gui.py:91-92,120` sabit `row=11` yerine hesaplanan buton satırı (`next_row = (len(SEARCH_FIELDS_MAP) + 1) // 2`); `:163-168` entry değerlerini tek geçişte topla
  - kabul: grep -qF 'next_row = (len(SEARCH_FIELDS_MAP) + 1) // 2' src/gui.py && test "$(grep -c 'v.get().strip()' src/gui.py)" = 1
  - bağımlı: yok
  - kanıt: kabul exit=0; 20 alan → buton satırı 10, tek geçiş
- [x] #15 `src/family.py` içindeki `_add_*` metotları `results` listesini parametre almak yerine liste döndürsün (`_fetch_ancestors`, `_add_siblings`, `_add_children`, `_add_extended`); `generate_tree` sonuçları sırayla birleştirsin; satır sayıları korunsun (13 / 26)
  - kabul: test "$(grep -c 'results.append' src/services/family.py)" = 0 && uv run python -m unittest tests.test_family 2>&1 | grep -qE '^OK'
  - bağımlı: yok
  - kanıt: kabul exit=0; `results.append` 0; 13 / 26 satır korundu
- [x] #16 `services` paketine bölünme: `src/services/base.py` (bağlantı, `iter_query`, `save_to_csv`, `QueryError`), `src/services/search.py`, `src/services/family.py`; `src/services.py`, `src/search.py`, `src/family.py` kaldırılır, çağrı yerleri (`src/main.py:3`, `src/gui.py:5-6`) güncellenir
  - kabul: uv run python -c "from src.services.base import BaseService, QueryError; from src.services.search import SearchService; from src.services.family import FamilyService; import src.main" && test ! -f src/family.py && test ! -f src/search.py && uv run ruff check .
  - bağımlı: #3, #7, #8, #10, #15
  - kanıt: kabul exit=0; `ruff check .` → `All checks passed!`
- [x] #17 `old101.py`'yi dondur ve işaretle (yalnızca D1 → dondur ise; D1 → port ise bu madde yapılmaz, yeni madde eklenir): başa `# LEGACY / FROZEN`, `pyproject.toml` script'i korunur
  - kabul: head -3 src/old101.py | grep -q 'LEGACY' && test "$(grep -c 'basicConfig' src/old101.py)" = 0
  - bağımlı: #5, #6
  - kanıt: kabul exit=0; `data`/`old101` script'leri `pyproject.toml`'da duruyor
- [x] #18 `tests/` geri getir (stdlib `unittest`, yeni bağımlılık yok; `tests/__init__.py` dahil): `utils` (`is_valid_tc`, `clean_value`, `clean_address`, `safe_filename`, `unique_path`), `services.build_query_condition`/`build_parent_criteria`, `models.Person.from_dict`/`to_csv_row`, `database` config hataları
  - kabul: uv run python -m unittest discover -s tests -t . 2>&1 | grep -qE '^OK'
  - bağımlı: #2, #11, #12, #13
  - kanıt: kabul exit=0; `Ran 45 tests … OK` (canlı 6 vaka DB+`DP_TEST_*` ile koşar, aksi halde `OK (skipped=6)`); review turu 3 vaka ekledi (`search` yarım dosya temizliği, `iter_query` tüketici hatası ayrımı)
- [x] #19 `pyproject.toml`: `[tool.ruff] line-length = 100` + `[tool.ruff.lint] select = ["E","F","I","UP","B","SIM"]`, `description` alanını doldur
  - kabul: uv run ruff check . && uv run ruff format --check . && grep -q 'line-length = 100' pyproject.toml && ! grep -q 'Add your description here' pyproject.toml
  - bağımlı: yok
  - kanıt: kabul exit=0; `25 files already formatted`, `All checks passed!`
- [x] #20 GUI eşzamanlılığı: `src/gui.py` paylaşılan `self.family_service` yerine iş başına `FamilyService` üretsin, iş sürerken arama/mail butonları `disabled` olsun
  - kabul: ! grep -q 'self.family_service' src/gui.py && test "$(grep -c 'disabled' src/gui.py)" -ge 2 && uv run python -c "import src.gui"
  - bağımlı: #4
  - kanıt: kabul exit=0; `_set_idle` + `root.after` ile `state="normal"`
- [x] #21 Olmayan modül testleri: `src/search.py`, `src/family.py`, `src/gui.py`, `src/old101.py` için hiç test yok — `tests/test_search.py` (akış, dosya adı çakışması, hata yolu), `tests/test_family.py` (`get_relatives` tekrarı, `generate_tree` satır sayıları 13/26), `tests/test_gui.py` (buton satırı hesabı, `src.gui` importu), `tests/test_old101.py` (import yan etkisi yok) eklensin; en az 12 test vakası
  - kabul: uv run python -c "import unittest; names=['tests.test_search','tests.test_family','tests.test_gui','tests.test_old101']; s=unittest.defaultTestLoader.loadTestsFromNames(names); assert s.countTestCases()>=12, s.countTestCases()" && uv run python -m unittest tests.test_search tests.test_family tests.test_gui tests.test_old101 2>&1 | grep -qE '^OK'
  - bağımlı: #18
  - kanıt: kabul exit=0; `countTestCases()==14`, modüller tek tek de geçiyor
- [x] #22 Bağımlılıkları yeni sürümlere geçir: `mysql-connector-python>=26.10.0`, `ruff>=0.17.6`, `uv lock --upgrade`; kırılan API'leri düzelt (havuz/`connect`/`cursor` davranışı), canlı sorgu dumanı korunacak
  - kabul: grep -q 'mysql-connector-python>=26.10.0' pyproject.toml && grep -q 'ruff>=0.17.6' pyproject.toml && uv sync --frozen -q && uv run python -c "import importlib.metadata as m, tomllib; lock={p['name']:p['version'] for p in tomllib.load(open('uv.lock','rb'))['package']}; v=lambda n: tuple(map(int, lock[n].split('.')[:2])); assert v('mysql-connector-python')>=(26,10) and v('ruff')>=(0,17), lock; assert tuple(map(int, m.version('mysql-connector-python').split('.')[:2]))>=(26,10)" && uv run python -m unittest discover -s tests -t . 2>&1 | grep -qE '^OK' && uv run python -c "from src.services.search import SearchService; f,n,d=SearchService().search({'TC':'12345678901'}); assert n==0, n"
  - bağımlı: #16, #18
  - kanıt: kabul exit=0; lock `mysql-connector-python 26.10.0`, `ruff 0.17.6`; havuz+akış canlı sorguda çalıştı
- [x] #23 Python sürümünü 3.15'e çıkar: `requires-python = ">=3.15"`, `uv python pin 3.15`, `AGENTS.md` içindeki "Python 3.14" notunu güncelle, 3.15'te kaldırılan/değişen API'leri düzelt
  - kabul: grep -q 'requires-python = ">=3.15"' pyproject.toml && test "$(cat .python-version)" = "3.15" && ! grep -q 'Python 3.14' AGENTS.md && uv sync -q && uv run python -c "import sys; assert sys.version_info[:2]==(3,15), sys.version" && uv run python -m unittest discover -s tests -t . 2>&1 | grep -qE '^OK'
  - bağımlı: #18
  - kanıt: kabul exit=0; `3.15.2`, `.python-version` = 3.15, API değişikliği gerekmedi
- [x] #24 Tip denetimi ekle: `ruff` tip denetlemez (kanıt: `ruff check` iki belirgin tip hatasına "All checks passed!" dedi); dev bağımlılığına `ty>=0.0.110` (Astral, ruff/uv ile aynı aile; 0.0.x = alfa) eklensin, `[tool.ty]` ayarı ve `uv run ty check src` doğrulaması
  - kabul: grep -q '"ty>=' pyproject.toml && uv sync -q && uv run ty check src 2>&1 | grep -q 'All checks passed'
  - bağımlı: yok
  - kanıt: kabul exit=0; `ty` 0.0.110, `[tool.ty.environment] python-version = "3.15"`
- [x] #25 `src/config.ini.example`: `port = 3307` (`scripts/mariadb-local.sh` portu) ve `charset = utf8mb4` her bölüme eklensin; örnek kopyalandığında yerel MariaDB'ye doğrudan bağlanabilsin
  - kabul: test "$(grep -c 'port = 3307' src/config.ini.example)" = 4 && test "$(grep -c 'charset = utf8mb4' src/config.ini.example)" = 4
  - bağımlı: #1
  - kanıt: kabul exit=0; 4 bölüm × port/charset
- [x] #26 Arama satır sınırı: `SearchService.search(conds, limit=None)` → SQL'e `LIMIT %s`; varsayılan sınırsız, GUI 500.000 üzeri için onay sorsun (234 MB dosya / 2,86 GB RSS üreten sorgu sınırsız kalmasın)
  - kabul: uv run python -c "import csv; from src.services.search import SearchService; f,n,d=SearchService().search({'SOYAD':'YILMAZ'}, limit=10); assert n==10, n; assert len(list(csv.reader(open(f, encoding='utf-8'))))==11"
  - bağımlı: #3, #12
  - kanıt: kabul exit=0; n=10, CSV 11 satır (başlık + 10)
- [x] #27 Zaman aşımları: config'e `connect_timeout = 10`, `read_timeout = 600`; `DatabaseProvider` sayısal alanları int'e çevirip havuza geçirsin (şu an `read_timeout` yok → kaçak sorgu GUI'yi süresiz kilitler)
  - kabul: grep -q 'connect_timeout = 10' src/config.ini.example && grep -q 'read_timeout = 600' src/config.ini.example && uv run python -c "import configparser; c=configparser.ConfigParser(); c.read('src/config.ini.example'); p=dict(c['FULLDATA']); assert int(p['connect_timeout'])==10 and int(p['read_timeout'])==600, p"
  - bağımlı: #25
  - kanıt: kabul exit=0; `INT_PARAMS` üçü de int'e çevriliyor
- [x] #28 CSV formül enjeksiyonu: `=`, `+`, `-`, `@` ile başlayan hücreleri `'` ile kaçır — tek kaynak `utils.csv_cell`; hem `Person.to_csv_row` (aile dosyası) hem arama CSV'si kullanır; Excel/Sheets formül çalıştırmasın
  - kabul: uv run python -c "from src.models import Person; from src.utils import csv_cell; r=Person(TC='1', AD='=1+1', SOYAD='@x', GSM='+90').to_csv_row('K'); assert r[2].startswith(chr(39)) and r[3].startswith(chr(39)) and r[4].startswith(chr(39)), r[:5]; assert csv_cell('-2')==chr(39)+'-2'" && uv run python -m unittest tests.test_search.TestSearchCsvEscaping 2>&1 | grep -qE '^OK'
  - bağımlı: #10
  - kanıt: kabul exit=0; arama CSV'si `'=1+1` / `'-2` / `'+90` yazıyor; arama çıktısı eskiden yalnız `clean_value` kullanıyordu (kaçışsız)
- [x] #29 CI: `.github/workflows/ci.yml` — `uv sync --frozen`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run ty check src`, `uv run python -m unittest discover -s tests -t .`; push/PR'da çalışsın (remote: `pepe-god/DataProphet`)
  - kabul: test -f .github/workflows/ci.yml && grep -q 'ruff check' .github/workflows/ci.yml && grep -q 'format --check' .github/workflows/ci.yml && grep -q 'ty check' .github/workflows/ci.yml && grep -q 'unittest discover' .github/workflows/ci.yml
  - bağımlı: #21, #24
  - kanıt: kabul exit=0; CI'da DB yok → 6 canlı vaka `skip`, suite `OK`
- [x] #30 README genişletme: 4 config bölümü ve DB adları (`109m`, `140gsm`, `adresv2`), `scripts/mariadb-local.sh` (port 3307) + `db/` symlink'i, `index/` çıktıları, `ruff`/`ty`/`unittest` komutları, `src/config.ini` zorunluluğu
  - kabul: grep -q '109m' README.md && grep -q 'scripts/mariadb-local.sh' README.md && grep -q 'unittest' README.md && grep -q 'ty check' README.md
  - bağımlı: #23, #25
  - kanıt: kabul exit=0; çalıştırma, yerel DB, çıktılar ve geliştirme bölümleri eklendi
- [x] #31 Kapsam ölçümü ve eşik: dev bağımlılığına `coverage>=7.17.5`; `pyproject.toml` içinde `[tool.coverage.run]` (`branch = true`, `source = ["src"]`, dondurulmuş `old101.py`/giriş `main.py`/`__main__.py` omit) ve `[tool.coverage.report]` (`fail_under = 90`, `show_missing = true`); CI'da kapsam adımı
  - kabul: uv run python -m coverage run -m unittest discover -s tests -t . && uv run python -m coverage report --fail-under=90
  - bağımlı: #21
  - kanıt: kabul exit=0; 236 test (2 canlı skip), dal kapsamı %100 (653 stmt/158 dal, eksik satır yok); CI'da "Testler ve kapsam" adımı
- [x] #32 Mutasyon altyapısı: dev bağımlılığına `cosmic-ray>=8.9.0`; `scripts/mutation.py` geçici kopyada (kirli ağaç bırakmaz) modül başına oturum açar, hedefli `unittest` çalıştırır, anotasyon `BitOr` mutantlarını eşdeğer sayar, modül/toplam skor basar ve eşik altında `exit=1` verir (`--module`, `--threshold`)
  - kabul: uv run python scripts/mutation.py --module src/utils.py --threshold 0
  - bağımlı: #31
  - kanıt: kabul exit=0; `src/utils.py` 67 mutant (66 öldürülen / 1 eşdeğer hayatta, %98,5); anotasyon `BitOr` mutantları filtrelendi; geçici kopya silindi, çalışma ağacı değişmedi
- [x] #33 Aile servisi testleri: `FamilyService` DB'siz (sahte `execute_query`/bağlantı) test edilsin — tam kişi + cache, adres/GSM hata yolu, akraba/ata/çocuk/torun/üvey etiketleri, geniş aile, `generate_tree` satır sayısı/başlık/CSV adı; canlı DB gerekmesin
  - kabul: uv run python -m coverage run --branch -m unittest tests.test_family && uv run python -m coverage report --include='src/services/family.py' --fail-under=90
  - bağımlı: #31
  - kanıt: kabul exit=0; 217 stmt/86 dal %100 (ölü `if not all_tcs` dalı kaldırıldı); 42+ DB'siz test
- [x] #34 GUI işleyici testleri: `tk` görüntüsü olmadan `object.__new__` + sahte widget'larla `_on_search_click` (boş/`%` onayı red-kabul), `_run_search` (başarı/hata/500k uyarısı/`_set_idle`), `_run_family`, `_set_busy`/`_set_idle`, `destroy` kapsansın
  - kabul: uv run python -m coverage run --branch -m unittest tests.test_gui && uv run python -m coverage report --include='src/gui.py' --fail-under=75
  - bağımlı: #31
  - kanıt: kabul exit=0; 121 stmt/14 dal %100; 25 test gerçek Tk açmadan çalışıyor
- [x] #35 Veritabanı havuzu testleri: `MySQLConnectionPool` sahte; `INT_PARAMS` dönüşümü, yol başına config/pool cache'i, eksik bölüm, havuz kurulum hatası → `ConnectionError` + log, `get_connection`, kilit içi ikinci kontrol
  - kabul: uv run python -m coverage run --branch -m unittest tests.test_database && uv run python -m coverage report --include='src/database.py' --fail-under=95
  - bağımlı: #31
  - kanıt: kabul exit=0; 57 stmt/10 dal %100; 18 test
- [x] #36 Base/Search testleri: bağlantı yok/hata, `execute_query` hata düzeyi, `iter_query` execute hatası, `save_to_csv` metadata ve satır hatasında dosya temizliği + `0600`, `search` `LIMIT %s` ve boş koşul SQL'i
  - kabul: uv run python -m coverage run --branch -m unittest tests.test_services tests.test_search && uv run python -m coverage report --include='src/services/base.py,src/services/search.py' --fail-under=95
  - bağımlı: #31
  - kanıt: kabul exit=0; 158 stmt/32 dal %100; cursor anahtar parametreleri, varsayılan batch 5000, log düzeyi (literal + dinamik FULLDATA), yaş/yıl ayrımı, mevcut dizin, tam süre ölçümü ve boş koşul sırası dahil 80 test
- [x] #37 Mutasyon skoru: hayatta kalan gerçek mutantlar için test ekle; eşdeğer olanları (anotasyon `BitOr`, 10.000 sınırı gibi) gerekçesiyle belgele; tam tur `--threshold 85` altına düşmesin
  - kabul: uv run python scripts/mutation.py --threshold 85
  - bağımlı: #33, #34, #35, #36
  - kanıt: kabul exit=0; tam tur 495/497 öldürüldü, 2 hayatta, 0 zaman aşımı, %99,6 (eşik %85). Kalan 2 eşdeğer: `utils.is_valid_tc` `tc != "00000000000"` → `>` (11 haneli `isdigit` dizelerde sıralama aynı sonucu verir) ve `models.to_csv_row` `field == "GSM"` → `is` (alan, `FAMILY_COLUMNS` sabitindeki aynı `str` nesnesi). Anotasyon `BitOr` mutantları Python 3.15'te çalışma zamanında değerlendirilmediği için script tarafından elenir. Zayıf dilimler: base/search/family/gui %100; utils %98,5, models %95,5.
- [x] #38 CI ve dokümantasyon: CI'ya kapsam + mutasyon adımları; README'ye kapsam/mutasyon komutları; `todo.md` ölçüm tablosuna kapsam ve mutasyon skoru satırları
  - kabul: grep -q 'coverage report' .github/workflows/ci.yml && grep -q 'scripts/mutation.py' .github/workflows/ci.yml && grep -q 'mutation' README.md && grep -q 'Mutasyon skoru' todo.md
  - bağımlı: #31, #32, #37
  - kanıt: kabul exit=0. CI'da `coverage report --fail-under=90` ve `scripts/mutation.py --threshold 85` adımları var; README Geliştirme bölümü komutları ve eşdeğer mutant gerekçesini belgeliyor; ölçüm tablosuna %100 kapsam ve %99,6 mutasyon satırları eklendi.

## Sıra

1. #1 → #2 → #3 (hata görünürlüğü + akış)
2. #4, #7, #8, #9, #11, #12, #13 (davranış koruyan sadeleştirmeler)
3. #10, #14, #15, #20 (model/GUI düzeni)
4. #16 + #18 (paket bölünmesi testlerle aynı commit'te)
5. #21 → #22 → #23 (testler → bağımlılıklar → Python 3.15)
6. #5, #6 → #17 (D1 kararına bağlı)
7. #19 (en sonda, formatlamayı tek seferde uygula)
8. #24 (tip denetimi; ruff yeşilken tip hatası yakaladığı kanıtlandı)
9. #25 → #27 → #26 → #28 (yapılandırma, zaman aşımı, satır sınırı, CSV kaçışı)
10. #30 → #29 (dokümantasyon, sonra CI)
11. #31 → #32 (kapsam ölçümü, sonra mutasyon altyapısı)
12. #33, #34, #35, #36 (bağımsız test kümeleri; her biri kendi kapsam eşiğini kanıtlar)
13. #37 → #38 (mutasyon skoru, CI/dokümantasyon)

## Doğrulama

- Her görevde `kabul:` komutu birebir çalıştırılır; çıktı `- kanıt:` satırına yazılır. Son tam tur: 30/30 `exit=0` (`/tmp/gates_final.txt`).
- Ek duman: `./scripts/mariadb-local.sh start` (3307), `uv run data` ile GUI, `uv run ty check src`, değişen her sorgu için `EXPLAIN` (`type=ALL` kabul edilemez, 108M satır).
- Test kalitesi turu: `#31`–`#38` kabul komutları sırayla; son tam turda kapsam `fail_under=90`, mutasyon `--threshold 85` ve `uv run python -m unittest discover -s tests -t .` birlikte `exit=0`.
