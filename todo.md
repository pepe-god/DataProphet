# DataProphet — Refactoring Planı

Biçim: açık görev `- [ ] #<sayı> <başlık>`, biten görev `- [x] #<sayı> <başlık>`. Her görevin hemen altında `- kabul:` (çalıştırılabilir komut) ve `- bağımlı:` zorunlu. Biten göreve ayrıca `- kanıt:` eklenir. Madde silinmez; `- [ ]` → `- [x]` yapılır.

> **Eski Tk dönemi uyarısı:** Aşağıdaki `#1`–`#55` maddelerindeki `messagebox`, `executor.submit`, `executor.shutdown(wait=True)`, `root.after`, `tk`, `status_var`, `askyesno` içeren kabul komutları ve `- kanıt:` satırları **eski Tk dönemi** kayıtlarıdır; güncel davranışı anlatmaz. Tamamlandı olarak korunur; geçerli davranış için kaynak koda bakın. Güncel yığın NiceGUI: `Dialogs` / `ui.notify`, `run.io_bound`, `_busy`, `_active_jobs`, `_closed`, `destroy()` → `DatabaseProvider.closeall()`.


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
| SQL enjeksiyon yüzeyi | `_build_conditions({'TC = %s OR 1=1 --':'x'})` → `TC = %s OR 1=1 -- = %s` |
| DEBUG log PII | `_build_conditions({'TC':'12345678901'})` → `  [Kriter] TC: 12345678901` |
| CSV oluşum izni | `save_to_csv` dosyası `0o100644` açılıyor, `0600` yalnız yazım sonrası |
| Havuz önbelleği | `DATAPROPHET_CONFIG` değişince 2. havuz açılmıyor (`call_count=1`) |
| `unique_path` yarışı | 8 eşzamanlı çağrı → 1 benzersiz ad |
| Mutasyon skoru boş sonuç | `_score({}) == 100.0`; `_score({'incompetent':10,'killed':1}) == 100.0` (hedef 9,1) |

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
| D1 → old101 kaderi | **port**: #55 ile geri alındı; `src/old101/` NiceGUI, `OLD101`/`101m`, 8081. |
| D2 → DB adları | `Person` alanları `TC`, `ANNETC` olarak kalır; Türkçeleştirme yalnızca etiketlerde. |
| D3 → `./index/` | çıktı dizini proje kökünde kalır, tek `INDEX_DIR` sabitine bağlanır. |

D1 → port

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
- [x] #2 `src/services.py` ve `src/search.py`: bağlantı/sorgu hatasını `QueryError` ile yükselt, `except Exception: return []` yutmasını kaldır; `src/gui.py` hatayı `messagebox.showerror` ile gösterir (eski Tk dönemi)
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
  - kanıt: kabul exit=0; `_set_idle` + `root.after` ile `state="normal"` (eski Tk dönemi)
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
- [x] #34 GUI işleyici testleri: `tk` görüntüsü olmadan `object.__new__` + sahte widget'larla `_on_search_click` (boş/`%` onayı red-kabul), `_run_search` (başarı/hata/500k uyarısı/`_set_idle`), `_run_family`, `_set_busy`/`_set_idle`, `destroy` kapsansın (eski Tk dönemi)
  - kabul: uv run python -m coverage run --branch -m unittest tests.test_gui && uv run python -m coverage report --include='src/gui.py' --fail-under=75
  - bağımlı: #31
  - kanıt: kabul exit=0; 121 stmt/14 dal %100; 25 test gerçek Tk açmadan çalışıyor (eski Tk dönemi)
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

## Yeni iyileştirmeler (#39–#54)

- [x] #39 Arama alan adlarını whitelist'e bağla: `SearchService.search()` / `_build_conditions()` yalnız `DB_FIELDS_LIST` içindeki alanları kabul etsin, diğer anahtarlar `ValueError` fırlatsın (şu an alan adı SQL'e doğrudan giriyor: `{'TC = %s OR 1=1 --':'x'}` → `TC = %s OR 1=1 -- = %s`)
  - kabul: uv run python -c "from src.services.search import SearchService; c,p=SearchService()._build_conditions({'TC = %s OR 1=1 --':'x'}); assert not c, (c,p)"
  - bağımlı: yok
  - kanıt: kabul PASS; bilinmeyen alan atlanıyor, `search()` `ValueError` fırlatıyor; `TestSearchHardening` 2 test.
- [x] #40 DEBUG loglarından PII'yı çıkar: `src/services/search.py:22` kriter değerini ham basıyor; alan adı kalabilir, TC `mask_tc` ile maskelenmeli, GSM/ad/GÖRÜNTÜLENEN diğer değerler loglanmamalı (`todo.md:62` güvencesi yeniden doğru olsun)
  - kabul: uv run python -c "import io, logging; from src.services.search import SearchService; s=io.StringIO(); h=logging.StreamHandler(s); logging.getLogger().addHandler(h); logging.getLogger().setLevel(logging.DEBUG); SearchService()._build_conditions({'TC':'12345678901'}); logging.getLogger().removeHandler(h); assert '12345678901' not in s.getvalue(), s.getvalue()"
  - bağımlı: yok
  - kanıt: kabul PASS; DEBUG satırı yalnız alan adı + maskeli TC; `test_debug_log_has_no_raw_pii`.
- [x] #41 CSV dosyaları yazılmadan önce 0600 olsun: `SearchService.search` ve `BaseService.save_to_csv` dosyayı `os.open(..., 0o600)` ile açsın, `restrict_file` yazım sonrası güvenlik ağı olarak kalsın (şu an `open(...,"w")` 0644 → ~18 sn okunabilir pencere)
  - kabul: uv run python -c "import os, tempfile; from unittest import mock; from src.services.base import BaseService; p=mock.patch('src.services.base.restrict_file').start(); f=tempfile.mkdtemp()+'/x.csv'; BaseService().save_to_csv(f,['a'],[['1']]); assert os.stat(f).st_mode & 0o077 == 0, oct(os.stat(f).st_mode)" && uv run python -c "import os; from unittest import mock; from src.services.search import SearchService; s=SearchService(); s.iter_query=lambda *a,**k: iter([[{'TC':'1'}]]); mock.patch('src.services.search.restrict_file').start(); f,_,_=s.search({}); assert os.stat(f).st_mode & 0o077 == 0, oct(os.stat(f).st_mode); os.unlink(f)"
  - bağımlı: yok
  - kanıt: iki kabul PASS; `restrict_file` mock'lu iken mod `0600`; `test_output_is_owner_only_even_with_restrict_file_mocked`.
- [x] #42 Havuz önbelleği config yoluna göre anahtarlansın: `_pools[section]` yerine `(config_path, section)`; `DATAPROPHET_CONFIG` değişince yeni havuz açılsın, eskisi kapatılsın (şu aynı süreçte eski DB'ye bağlanılıyor)
  - kabul: uv run python -c "import os, tempfile, pathlib; from unittest import mock; from src.database import DatabaseProvider as D; d=pathlib.Path(tempfile.mkdtemp()); [(d/n).write_text('[FULLDATA]\ndatabase='+v+'\n') for n,v in [('a.ini','dbA'),('b.ini','dbB')]]; m=mock.patch('mysql.connector.pooling.MySQLConnectionPool').start(); D._pools.clear(); D._config=None; D._config_path=None; os.environ['DATAPROPHET_CONFIG']=str(d/'a.ini'); D.get_pool('FULLDATA'); os.environ['DATAPROPHET_CONFIG']=str(d/'b.ini'); D.get_pool('FULLDATA'); assert m.call_count==2, m.call_count"
  - bağımlı: #1
  - kanıt: kabul PASS; `_pools[(config_path, section)]`, yol değişince eski havuz `closeall()`; 5 yeni havuz testi.
- [x] #43 Config doğrulama ve izin: `_load_config` dizin/okunamayan dosyada `ConfigError`; `INT_PARAMS` dönüşümü `ConfigError`; `pool_size`/`pool_name` gibi havuza ait anahtarlar config'ten geçmesin; README'ye `chmod 600 src/config.ini` notu (şu an `port = abc` → ham `ValueError`)
  - kabul: uv run python -c "import os,tempfile,pathlib; from src.database import DatabaseProvider as D, _load_config, ConfigError; d=pathlib.Path(tempfile.mkdtemp()); (d/'bad.ini').write_text('[FULLDATA]\nport = abc\n'); os.environ['DATAPROPHET_CONFIG']=str(d/'bad.ini'); ok=[]; exec('try: _load_config(str(d))\nexcept ConfigError: ok.append(1)'); exec('try: D.get_pool(\"FULLDATA\")\nexcept ConfigError: ok.append(2)'); assert ok==[1,2], ok" && grep -q 'chmod 600' README.md
  - bağımlı: #1, #27
  - kanıt: kabul PASS; dizin/bozuk port `ConfigError`, havuz anahtarları filtrelendi, README `chmod 600`.
- [x] #44 GUI meşgul koruması: `_on_search_click` / `_on_family_click` meşgulken hemen dönmeli, TC alanındaki `<Return>` (`src/gui.py:148`) de aynı korumaya girmeli, `_set_idle` yalnız son iş bitince çağrılmalı (şu an Enter ile ikinci iş kuyruğa giriyor, ilk iş bitince butonlar erken açılıyor)
  - kabul: uv run python -c "from unittest import mock; from src.gui import DataProphetApp; b=mock.patch('src.gui.messagebox').start(); a=object.__new__(DataProphetApp); a.executor=mock.Mock(); a.status_var=mock.Mock(); a.search_button=mock.Mock(); a.family_button=mock.Mock(); a.family_entry=mock.Mock(); a.family_entry.get.return_value='12345678901'; a._set_busy(); a._on_family_click(); assert not a.executor.submit.called"  # (eski Tk dönemi: Tk executor/messagebox)
  - bağımlı: #20
  - kanıt: kabul PASS; `_busy` kapısı + iş sayacı; `_set_idle()` `_busy` sıfırlıyor; `<Return>` aynı yolu kullanıyor; 3 yeni GUI testi.
- [x] #45 #26'nın GUI kısmı: arama formuna satır sınırı (varsayılan 500.000) eklensin, `_run_search` `limit=` geçirsin; sınırsız seçilirse işten önce onay alınsın, red edilirse iş başlamasın (şu an 1.521.365 satır / 234 MB yazıldıktan sonra uyarı çıkıyor ve GUI hiç `limit` geçmiyor)
  - kabul: uv run python -c "from unittest import mock; from src.gui import DataProphetApp; a=object.__new__(DataProphetApp); a.root=mock.Mock(); a.search_service=mock.Mock(); a.search_service.search.return_value=('f',1,0.0); a.status_var=mock.Mock(); a.search_button=mock.Mock(); a.family_button=mock.Mock(); a._run_search({}); assert a.search_service.search.call_args.kwargs.get('limit')==500_000, a.search_service.search.call_args" && uv run python -c "from unittest import mock; from src.gui import DataProphetApp; b=mock.patch('src.gui.messagebox').start(); b.askyesno.return_value=False; a=object.__new__(DataProphetApp); a.executor=mock.Mock(); a.status_var=mock.Mock(); a.search_button=mock.Mock(); a.family_button=mock.Mock(); a.search_entries={'SOYAD':mock.Mock()}; a.search_entries['SOYAD'].get.return_value='YILMAZ'; a._on_search_click(); assert not a.executor.submit.called"  # (eski Tk dönemi: Tk executor/messagebox)
  - bağımlı: #26
  - kanıt: iki kabul PASS (tam metin `todo.md`'deki komutlar); alan `500.000`, `askyesno=False` ise submit yok; negatif/0 sınırsız sayılır. (eski Tk dönemi)
- [x] #46 GUI geri bildirimi: başarı modalında üretilen CSV yolunu göster (`index/search_<ts>.csv`), hata modalında `QueryError` içindeki `Sorgu:` metnini gizle ve kısa kullanıcı mesajı ver (şu an yol hiç görünmüyor, ham `SELECT ... FROM 109m` modalda basılıyor)
  - kabul: uv run python -c "from unittest import mock; from src.services.base import QueryError; from src.gui import DataProphetApp; b=mock.patch('src.gui.messagebox').start(); a=object.__new__(DataProphetApp); a.root=mock.Mock(); a.search_service=mock.Mock(); a.search_service.search.return_value=('index/arama.csv',1,0.5); a.status_var=mock.Mock(); a.search_button=mock.Mock(); a.family_button=mock.Mock(); a._run_search({}); a.root.after.call_args_list[0].args[1](); assert 'index/arama.csv' in b.showinfo.call_args.args[1]; n=len(a.root.after.call_args_list); b.showerror.reset_mock(); a.search_service.search.side_effect=QueryError('x\nSorgu: SELECT TC FROM 109m'); a._run_search({}); a.root.after.call_args_list[n].args[1](); assert 'Sorgu:' not in b.showerror.call_args.args[1], b.showerror.call_args"  # (eski Tk dönemi: Tk messagebox/root.after)
  - bağımlı: #2
  - kanıt: kabul PASS; modalda CSV yolu, `QueryError` mesajında `Sorgu:` yok; `TestGuiHardening.test_query_text_is_hidden_from_error_modal`.
- [x] #47 GUI kapatma güvenliği: worker `destroy()` sonrası `after()` çağırmasın, `destroy()` executor'ı `wait=True` ile kapatsın, `DatabaseProvider.closeall()` havuzları kapatsın (şu an 4 bölüm × 10 bağlantı açık kalıyor, `read_timeout=600` süreci 10 dakika yaşatıyor) (eski Tk dönemi; güncel karşılığı `_closed` + `app.on_shutdown`, executor yok)
  - kabul: uv run python -c "from unittest import mock; from src.gui import DataProphetApp; a=object.__new__(DataProphetApp); a.root=mock.Mock(); a._closed=True; a.search_service=mock.Mock(); a.search_service.search.return_value=('f',1,0.0); a._run_search({}); assert a.root.after.call_count==0, a.root.after.call_count; a.executor=mock.Mock(); a.destroy(); assert a.executor.shutdown.call_args.kwargs.get('wait') is True"  # (eski Tk dönemi: Tk executor/root.after)
  - bağımlı: #20, #27
  - kanıt: kabul PASS; `_closed` kapalıyken `after()` yok, `shutdown(wait=True)`, `DatabaseProvider.closeall()`.
- [x] #48 `unique_path` TOCTOU: boş ad ayırma `os.open(O_CREAT|O_EXCL)` ile atomik olsun; 8 eşzamanlı çağrı 8 farklı ad almalı (şu an hepsi `x.csv` dönüyor, eşzamanlı aile ağacı işleri aynı dosyayı ezıyor)
  - kabul: uv run python -c "import threading,tempfile,pathlib; from src.utils import unique_path; d=pathlib.Path(tempfile.mkdtemp()); b=threading.Barrier(8); out=[]; ts=[threading.Thread(target=lambda:(b.wait(),out.append(unique_path(d/'x.csv')))) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]; assert len({p.name for p in out})==8, out"
  - bağımlı: #13
  - kanıt: kabul PASS; `O_CREAT|O_EXCL` ayırma, 8 iş parçacığı → 8 farklı ad.
- [x] #49 LIKE meta karakterleri: `%` içeren değerde `_` ve `\` kaçırılıp SQL'e `ESCAPE` yan tümcesi eklenmeli (`%ali_` bugün fazla eşleşme döndürüyor)
  - kabul: uv run python -c "from src.services.search import SearchService; c,p=SearchService()._build_conditions({'AD':'%ali_'}); assert 'ESCAPE' in c[0] and p==('%ali'+chr(92)+'_',), (c,p)"
  - bağımlı: yok
  - kanıt: kabul PASS; `ESCAPE '\'` + `\_`; #7 kabul komutu yeni SQL ile güncellendi.
- [x] #50 Arama CSV'si için `.meta.txt`: `README.md:39` yan dosyayı vaat ediyor ama `SearchService.search` metadata yazmıyor; maskelenmiş kriterler, satır sayısı, süre ve tarih yazılsın
  - kabul: uv run python -c "from pathlib import Path; from unittest import mock; from src.services.search import SearchService; s=SearchService(); s.iter_query=lambda *a,**k: iter([[{'TC':'1'}]]); f,_,_=s.search({}); assert Path(f+'.meta.txt').exists(), f"
  - bağımlı: #12
  - kanıt: kabul PASS; `.meta.txt` tarih/satir/sure/maskeli kriter, ham TC yok.
- [x] #51 Mutasyon kapısı yanlış yeşil: `_score({})` 100 dönüyor, `incompetent` yok sayılıyor, `timeout` öldürülen sayılıyor, `--threshold` varsayılan 0; `work_results` sayısı `work_items` ile doğrulansın, boş sonuç/geçersiz mutantta `exit=1`, CI eşiği %85 kalsın
  - kabul: uv run python -c "import scripts.mutation as m; assert m._score({})==0.0 and m._score({'incompetent':10,'killed':1})<100 and m._score({'timeout':10})==0.0" && grep -q 'COUNT(\*) FROM work_items' scripts/mutation.py
  - bağımlı: #32, #38
  - kanıt: kabul PASS; `_score` öldürülen/kalanı doğru sayıyor, varsayılan eşik 85, `COUNT(*) FROM work_items` doğrulaması.
- [x] #52 CI sertleştirme: `uv lock --check` adımı, `concurrency` (aynı branch'te eski koşuyu iptal), `timeout-minutes`, `python-version-file: .python-version` (3.15'i iki yere yazmayı bırak)
  - kabul: grep -q 'uv lock --check' .github/workflows/ci.yml && grep -q 'concurrency:' .github/workflows/ci.yml && grep -q 'timeout-minutes:' .github/workflows/ci.yml && grep -q 'python-version-file:' .github/workflows/ci.yml
  - bağımlı: #29
  - kanıt: kabul PASS; `uv lock --check`, `concurrency`, `timeout-minutes`, `python-version-file`.
- [x] #53 Temiz klon DB kurulumu: `scripts/mariadb-local.sh:25` `db/` yokken `db/*/` glob'unu açıp `*adi` symlink'i üretiyor; guard + anlamlı hata, `status` hardcoded `109m` yerine `SHOW DATABASES`; README `~/.mariadb-data` → `$HOME/mariadb-data`, `MARIADB_DATADIR`/`MARIADB_PORT` ve örnek config'deki `101m`'in dondurulduğunu belgele
  - kabul: grep -qE 'nullglob|\[ -d "\$ROOT/db"' scripts/mariadb-local.sh && grep -q 'MARIADB_DATADIR' README.md && grep -q 'MARIADB_PORT' README.md && ! grep -q '~/\.mariadb-data' README.md && ! grep -q '^database = 101m' src/config.ini.example
  - bağımlı: #30
  - kanıt: kabul PASS; `db/` guard, `SHOW DATABASES`, `$HOME`, env belgeleri, örnek config `109m`.
- [x] #54 Dağıtım hijyenı: `pyproject.toml` `license = "GPL-3.0-only"` (LICENSE GPLv3), `.gitignore` global `*.csv` yerine `index/*.csv` + `htmlcov/`, `coverage.xml`, `dist/`, `build/`
  - kabul: uv run python -c "import tomllib; assert tomllib.load(open('pyproject.toml','rb'))['project'].get('license')" && git check-ignore -q htmlcov/index.html && git check-ignore -q dist/x.whl && ! git check-ignore -q tests/fixtures/sample.csv
  - bağımlı: yok
  - kanıt: kabul PASS (tomllib); `license = "GPL-3.0-only"` geçerli TOML, `index/*.csv` + `htmlcov/` + `dist/` + `build/` ignore.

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
14. #39, #40, #41 (güvenlik: SQL whitelist, PII log, dosya izni)
15. #42 → #43 → #47 (config/havuz yaşam döngüsü)
16. #44 → #45 → #46 (GUI koruma, limit, geri bildirim)
17. #48 → #49 → #50 (çıktı bütünlüğü: atomik ad, LIKE kaçışı, metadata)
18. #51 → #52 → #53 → #54 (mutasyon kapısı, CI, kurulum, dağıtım)

## Doğrulama

- Her görevde `kabul:` komutu birebir çalıştırılır; çıktı `- kanıt:` satırına yazılır. Son tam tur: 30/30 `exit=0` (`/tmp/gates_final.txt`).
- Ek duman: `./scripts/mariadb-local.sh start` (3307), `uv run data` ile GUI, `uv run ty check src`, değişen her sorgu için `EXPLAIN` (`type=ALL` kabul edilemez, 108M satır).
- Test kalitesi turu: `#31`–`#38` kabul komutları sırayla; son tam turda kapsam `fail_under=90`, mutasyon `--threshold 85` ve `uv run python -m unittest discover -s tests -t .` birlikte `exit=0`.
- #39–#54 tamamlandı; 16 `kabul:` komutu PASS, `- kanıt:` satırları güncel. #45/#46, #26'nın eksik GUI kısımlarını tamamladı.

## #55 — 101 uygulaması NiceGUI'ye geçirildi (D1 geri alındı)

- [x] #55 `src/old101.py` (578 satırlık Tk kodu) kaldırıldı; yerine `src/old101/service.py`, `src/old101/ui.py`, `src/old101/__init__.py` eklendi. İki uygulama da NiceGUI: 8080 / 8081. (eski Tk dönemi)
- kabul: `test ! -e src/old101.py && test -f src/old101/ui.py && grep -q 'old101 = "src.old101:main"' pyproject.toml`
- kanıt: kabul PASS; console script korundu, `tkinter` hiç import edilmiyor (subprocess testi) (eski Tk dönemi terimi; güncel durum: NiceGUI, tkinter import edilmez)
- [x] #55b `OLD101` yapılandırma bölümü eklendi (`database = 101m`), `DATABASE` fallback olarak kaldı; README/AGENTS/coverage kapsamı güncellendi.
- kabul: `grep -q '^\[OLD101\]' src/config.ini.example && grep -q 'src/old101/ui.py' pyproject.toml`
- kanıt: kabul PASS.
- [x] #55c Servis sadeleştirildi: iş başına bağlantı, sayfalı arama, soy ağacı CSV'si, 0600 dosya izni, LIKE kaçışı, CSV formül temizliği.
- kabul: `uv run python -m coverage report --fail-under=90`
- kanıt: `src/old101/service.py` 205 stmt / 52 branch, %99; toplam %99.
- [x] #55d Uçtan uca doğrulama.
- kabul: `uv run ruff check . && uv run ruff format --check . && uv run ty check src && uv run python -m unittest discover -s tests -t . && uv run python scripts/mutation.py --threshold 85`
- kanıt: tüm komutlar `exit=0`; 271 test (2 canlı DB atlandı); mutasyon toplam %92.5 (eşik %85). Tarayıcıda `http://localhost:8081`: iki sekme açıldı; geçersiz TC ve boş arama uyarıları görüldü.


## #56 — NiceGUI sonrası review bulguları
- [x] İstemci başına durum: `ui.run(root=...)` her tarayıcı istemcisi için yeni `DataProphetApp` / `Old101App` üretiyor; `_busy`, `_active_jobs`, `_confirming`, giriş değerleri ve butonlar artık ortak değil.
- [x] Ağ paylaşımı: her iki `run()` varsayılanı `host="127.0.0.1"`, `reload=False`; uzak erişim açıkça `host=` istenirse mümkün.
- [x] Confirm yarışı: `_confirming` latch'i, onay bekleyen ikinci arama tıklamasını engelliyor; kabul edilen istek tek sefer çalışıyor (`TestSearchClick.test_confirmation_latch_blocks_second_click`).
- [x] old101 kaynak sızıntısı: GSM bağlantısı kurulamazsa ana bağlantı kapanıyor; cursors her yolda kapanıyor.
- [x] old101 CSV güvenliği: metadata kriterleri değer başına `csv_cell()` ile temizleniyor; formül enjeksiyonu engelleniyor.
- [x] old101 TC doğrulama: geçersiz çocuk/ebeveyn TC'leri sorgulanmıyor, GSM sorgusuna girilmiyor; kardeş sorgusu yalnızca geçerli ebeveyn kolonlarıyla kuruluyor.
- [x] old101 yapılandırma: `port`, `connect_timeout`, `read_timeout` sayıya çevriliyor; bozuk değer `Old101Error` oluyor.
- [x] Hatalı iş sonrası GUI kilitleri: worker hata verse de her iki buton ve durum etiketi "Hazır" dönüyor.
- [x] Belgeler: `README.md` 101m/loopback/port bilgisi; `todo.md` D1 kararı port olarak güncellendi.
- kanıt: `uv run ruff format --check .` 29 dosya temiz; `uv run ruff check .` All checks passed; `uv run ty check src` All checks passed; `uv run python -m coverage run -m unittest discover -s tests -t .` 279 test OK (2 canlı DB atlandı); `coverage report --fail-under=90` TOPLAM %99 (1006 stmt, 270 dal); `uv run python scripts/mutation.py --threshold 85` TOPLAM %92.4 (571/618), `exit=0`.
- kanıt (tarayıcı): `http://127.0.0.1:8080` ve `http://127.0.0.1:8081` açıldı; her iki uygulamada geçersiz TC uyarısı görünür, sekmeler ve kontroller render edildi.

## #57–#66 — DRY refactoring turu (2026-11-26 araştırması)

- [x] #57 CSV yazımı tek kaynak: `src/utils.py` içinde `write_csv` / `write_metadata`; dosya `os.open(..., 0o600)` ile açılsın, hata halinde CSV + `.meta.txt` silinsin; `BaseService.save_to_csv`, `SearchService.search`, `Old101Service._write` ve `Old101Service.search` aynı yolu kullansın
  - kabul: `uv run python -c "import tempfile,pathlib; from src.utils import write_csv; p=pathlib.Path(tempfile.mkdtemp())/'a.csv'; write_csv(p,['h'],[['x']],metadata={'k':'v'}); assert (p.stat().st_mode & 0o077)==0 and pathlib.Path(str(p)+'.meta.txt').read_text()=='k\tv\n'"`
  - bağımlı: yok
  - kanıt: kabul exit=0; 0600 + yan dosya + hata temizliği tek yerde; `tests/test_utils.py::TestWriteCsv`
- [x] #58 GUI state machine'i tek sınıf: `src/gui.py` içinde `BaseApp` (durum, buton kilitleri, `_notify`, `_finish_job`, `destroy`, `run`, `_new_client_app`); `DataProphetApp` ve `Old101App` türetsin; 101 tarafı da `_active_jobs` kazansın
  - kabul: `uv run python -c "from src.gui import BaseApp, DataProphetApp; from src.old101.ui import Old101App; assert issubclass(DataProphetApp, BaseApp) and issubclass(Old101App, BaseApp) and hasattr(Old101App, '_finish_job')"`
  - bağımlı: yok
  - kanıt: kabul exit=0; `src/old101/ui.py` 73 satır Küçüldü, `tc_entry` takma adı korundu; `tests/test_old101.py` / `tests/test_gui.py` geçti
- [x] #59 Config int dönüşümü tek kaynak: `INT_PARAMS` ve `coerce_ints` `src/utils.py`'de; `database._db_params` ve `old101.read_config.params` aynı fonksiyonu kullansın, hata sınıfı çağıran belirlesin
  - kabul: `uv run python -c "from src.utils import coerce_ints; from src.database import INT_PARAMS as A; from src.old101.service import INT_PARAMS as B; assert A==B==('port','connect_timeout','read_timeout'); assert coerce_ints({'port':'3307'},'D',ValueError)=={'port':3307}"`
  - bağımlı: yok
  - kanıt: kabul exit=0; iki config yolu da `coerce_ints` kullanıyor, hata sınıfı (`ConfigError` / `Old101Error`) çağrıda
- [x] #60 Arama koşulu üretimi tek kaynak: `src/services/base.py` içinde `build_conditions`; `SearchService._build_conditions` ve `Old101Service.search` aynı fonksiyonu kullansın (LIKE kaçışı + whitelist korunsun)
  - kabul: `uv run python -c "from src.services.base import build_conditions; c,p=build_conditions({'AD':'%ali_'}); assert 'ESCAPE' in c[0] and p==['%ali'+chr(92)+'_'], (c,p)"`
  - bağımlı: yok
  - kanıt: kabul exit=0; whitelist + LIKE kaçışı korundu; `tests/test_services.py::TestBuildConditions`
- [x] #61 Ebeveyn koşulu tek kaynak: `parent_criteria(anne_tc, baba_tc, self_tc)` yeni ortak fonksiyon; `build_parent_criteria(person)` sarmalayıcı kalsın; `Old101Service._siblings` / `_children` aynı mantığı kullansın
  - kabul: `uv run python -c "from src.services.base import build_parent_criteria, parent_criteria; p=type('P',(),{'ANNETC':'11111111111','BABATC':'','TC':'12345678901'})(); assert parent_criteria(p.ANNETC,p.BABATC,p.TC)==build_parent_criteria(p)"`
  - bağımlı: yok
  - kanıt: kabul exit=0; sarmalayıcı uyumluluğu `tests/test_services.py::TestBuildConditions` ile
- [x] #62 Kişi satırı seçimi + cache doldurma tek kaynak: `family.PERSON_SELECT`, `utils.in_clause`, `FamilyService._materialize`; `get_relatives` / `_fetch_ancestors` / `_get_children_by_parents` aynı yolu kullansın
  - kabul: `uv run python -c "from src.services.family import PERSON_SELECT; from src.utils import in_clause; assert '109m' in PERSON_SELECT and in_clause(['1','2'])==('%s,%s',('1','2'))"`
  - bağımlı: yok
  - kanıt: kabul exit=0; `tests/test_family.py` satır sayıları (13 / 26) korundu
- [x] #63 Sorgu hata düzeyi tek yerde: `_raise_query_error` `section == 'FULLDATA'` ise `logging.ERROR`, aksi halde `logging.WARNING` seçsin; üç çağrıdaki ternary kalkar
  - kabul: `uv run python -c "from unittest import mock; from src.services.base import _raise_query_error; m=mock.patch('src.services.base.logging.log').start(); exec('try:\n _raise_query_error(\"S\",RuntimeError(\"x\"),section=\"FULLDATA\")\nexcept Exception:\n pass'); assert m.call_args.args[0]==40, m.call_args"`
  - bağımlı: yok
  - kanıt: kabul exit=0; `tests/test_services.py` log düzeyi vakaları geçti
- [x] #64 `BrowserDialogs` bildirimleri tek özel yardımcıya indir: üç kopya `ui.notify(...)` yerine `_notify(title, message, type)`; dış davranış (type/position/multi_line/close_button) aynı
  - kabul: `uv run python -c "from unittest import mock; from src.gui import BrowserDialogs; d=BrowserDialogs(); m=mock.patch('src.gui.ui.notify').start(); d.info('T','M'); d.warn('T','M'); d.error('T','M'); assert [c.kwargs['type'] for c in m.call_args_list]==['positive','warning','negative']"`
  - bağımlı: yok
  - kanıt: kabul exit=0; bildirim tipi/pos/multi_line/close_button korundu
- [x] #65 Kriter maskeleme tek kaynak: `utils.format_criteria`; arama DEBUG log'u ve `.meta.txt` aynı biçimi kullansın (TC maskeli, diğer alan `***`)
  - kabul: `uv run python -c "from src.utils import format_criteria; assert format_criteria({'TC':'12345678901','AD':'Ali'})=='TC=123*****01, AD=***'"`
  - bağımlı: yok
  - kanıt: kabul exit=0; `mask_value` hem DEBUG log hem metadata için kullanılıyor
- [x] #66 GSM çekimi tek kaynak: `src/services/gsm.py` içinde `GsmStore` (tekil + toplu sorgu, cache); `FamilyService` ve `Old101Service` aynı store'u kullansın, 101 tarafının `'Yok'` dönüşümü sunum katmanında kalsın
  - kabul: `uv run python -c "from src.services.gsm import GsmStore; s=GsmStore(lambda q,p: [{'TC':'12345678901','GSM':'555'},{'TC':'12345678901','GSM':''}]); assert s.for_tc('12345678901')==['555'] and s.for_tcs(['12345678901'])=={'12345678901':['555']}"`
  - bağımlı: yok
  - kanıt: kabul exit=0; `tests/test_gsm.py` 3 vaka; cache hem `FamilyService` hem `Old101Service` içinde

- kanıt (check'ler): `uv run ruff check .` All checks passed; `uv run ruff format --check .` 31 dosya temiz; `uv run ty check src` All checks passed; `uv run python -m unittest discover -s tests -t .` 292 test OK (2 canlı DB atlandı); `coverage report --fail-under=90` TOPLAM %99 (1009 stmt, 266 dal); `uv run python scripts/mutation.py` TOPLAM %92.9 (573/617), `eşik: 85.0% — GEÇTİ`.
  - kanıt (review): `DryRefactorReview` üç bulgu + iki stil notu düzeltildi: `family.py` mutasyon eşlemesi geri eklendi; `.meta.txt` `sure` ve dönen `duration` tek ölçümden geliyor (`TestSearchOutput.test_duration_is_end_minus_start` meta değerini de doğruluyor); 101 boş-GSM testi imzasız store yerine cursor destekli `GsmStore` kullanıyor; `limit_entry.classes("w-48")` korundu; gereksiz `if str(path.parent)` kaldırıldı.

## Round 55+ — doğruluk/kullanılabilirlik

#55–#66 tamamlandı; yeni maddeler #67'den devam eder (#55b/#55c/#55d dâhil). Tamamlanan maddeler `- kanıt:` alır; açık maddeler işaretlenmez.

- [x] #67 Dokümantasyon sapması CI kapısı: README'deki giriş noktaları/portlar `pyproject.toml` ile, Tk dönemi kalıntılarının her biri "eski Tk dönemi" etiketiyle doğrulansın
  - kabul: test -f scripts/docs_check.py && grep -q 'docs_check' .github/workflows/ci.yml && uv run python scripts/docs_check.py
  - bağımlı: #54, #55d
  - kanıt: kabul exit=0; `uv run python scripts/docs_check.py` → `docs_check: OK (giriş noktaları/portlar, eski Tk dönemi etiketleri)`; `.github/workflows/ci.yml` içinde `Dokümantasyon sapması` adımı var; `uv run python -m unittest tests.test_docs_check` → 13 test OK.
- [x] #68 Klavye ipucu ve Enter ile arama: arama formundaki input'lardan Enter ile arama başlatılır, arama ve aile sekmelerinde görünür klavye ipucu gösterilir
  - kabul: uv run python -c "from pathlib import Path; s=Path('src/gui.py').read_text(); assert s.count('keydown.enter')>=2 and 'Enter' in s"
  - bağımlı: #55d, #58
  - kanıt: kabul exit=0. Birleşik doğrulama: `uv run python -m unittest discover -s tests -t .` → 331 test OK (2 canlı DB atlandı); `coverage report --fail-under=90` TOPLAM %99 (1059 stmt, 280 dal); `uv run python scripts/mutation.py --threshold 85` TOPLAM %93.0 (574 öldürülen / 43 hayatta, eşik 85 — GEÇTİ); `uv run ruff check .`, `uv run ruff format --check .` (33 dosya), `uv run ty check src`, `uv run python scripts/docs_check.py` hepsi exit=0.
- [x] #69 old101 aramasında geniş tarama/sınırsız koruması: kriterde `%` veya satır sınırı yoksa `Geniş Tarama` onayı sorulur; servis isteğe bağlı satır sınırı uygular
  - kabul: uv run python -c "from pathlib import Path; s=Path('src/old101/ui.py').read_text(); assert 'Geniş Tarama' in s and 'Satır sınırı' in s"
  - bağımlı: #55c, #64
  - kanıt: kabul exit=0. Aynı birleşik tur: 331 test OK (2 skip), kapsam TOPLAM %99 (1059 stmt, 280 dal), mutasyon TOPLAM %93.0 (574/617, eşik 85 — GEÇTİ); `uv run ruff check .`, `uv run ruff format --check .` (33 dosya), `uv run ty check src`, `uv run python scripts/docs_check.py` exit=0.

## #70–#77 — test kalitesi bulgularının uygulanması (2026-11-29)

- [x] #70 GUI yaşam döngüsü tek kaynak: `BaseApp` içinde `_confirming`, `_begin_confirm()`, `_release_confirm()`, `_begin_job()`; `_finish_job()` son işte idle yapsın; `DataProphetApp` / `Old101App` kopya guard ve idle bloklarını kaldırsın. Confirm sonrası latch temizliği, confirm sırasında `_busy` uyarısı, aynı CSV yolu cache'i ve üst üste 2 iş testleri eklensin.
  - kabul: `uv run python -c "from src.gui import BaseApp, DataProphetApp; from src.old101.ui import Old101App; assert all(hasattr(BaseApp,n) for n in ('_begin_confirm','_release_confirm','_begin_job','_finish_job')) and '_confirming' not in DataProphetApp.__dict__ and '_confirming' not in Old101App.__dict__" && uv run python -m unittest tests.test_gui`
  - bağımlı: #58
  - kanıt: kabul exit=0; `tests.test_gui` 51 test OK; latch/busy/CSV-cache/çakışan iş testleri eklendi; iki uygulama da aynı BaseApp sözleşmesini kullanıyor.
- [x] #71 SQL alan adı ve satır sınırı sertleştirme: `build_query_condition` alan adını doğrulasın, `build_conditions(allowed=None)` güvenli olsun; `SearchService.search` `limit <= 0` değerini `None` say-sın; ölü `BaseService._write_metadata` ve kullanılmayan import silinsin; PII log testi tüm `search()` yolunu koşsun; `GsmStore` SQL sabitleri ve boş sonuç cache'i test edilsin.
  - kabul: `uv run python -c "from src.services.base import build_conditions; import unittest; t=unittest.TestCase(); t.assertRaises(ValueError, build_conditions, {'AD OR 1=1 --':'x'})" && uv run python -m unittest tests.test_services tests.test_search tests.test_gsm`
  - bağımlı: #66
  - kanıt: kabul exit=0; `tests.test_services tests.test_search tests.test_gsm` 91 test OK (2 canlı skip); `build_conditions({'AD OR 1=1 --':'x'})` artık ValueError; limit 0/negatif None; PII testi tüm `search()` yolunda.
- [x] #72 Havuz yaşam döngüsü: `_get_config` `(config, path)` çifti döndürsün, `get_pool` anahtarını aynı path'ten türetsin; `_close_pool` callable kontrolü yapsın; `closeall` config alanlarını `_config_lock` altında temizlesin; bozuk INI, closeall fallback, gerçek 2 thread race ve path değişimi testleri eklensin.
  - kabul: `uv run python -m unittest tests.test_database`
  - bağımlı: #42
  - kanıt: kabul exit=0; `tests.test_database` 30 test OK; bozuk INI, `_remove_connections` fallback', non-callable closeall, barrier'lı 2 thread ve b.ini→a.ini testleri eklendi.
- [x] #73 Dosya izni tek kaynak: `src/utils.py` içinde `_open_owner_only` yardımcısı; `_reserve` / `write_metadata` / `write_csv` aynı yolu kullansın; `write_csv` metadata-factory hatası ve eski `.meta.txt` temizliği test edilsin.
  - kabul: `uv run python -m unittest tests.test_utils`
  - bağımlı: #57
  - kanıt: kabul exit=0; `tests.test_utils` 50 test OK; 0600 açma tek yardımcıda; metadata-factory hatası ve eski yan dosya temizliği doğrulandı.
- [x] #74 Aile servisi: `get_full_person` ile `_resolve_person` materializasyonu tek `_materialize_one` içinde; GSM/address hatalarında geniş `except Exception` yalnız `QueryError` yakalasın; `generate_tree` hata yayılımı, kısmi CSV temizliği, `_add_extended` argümanları ve `get_relatives` SQL/param testleri eklensin.
  - kabul: `uv run python -m unittest tests.test_family`
  - bağımlı: #62
  - kanıt: kabul exit=0; `tests.test_family` 56 test OK; `_materialize_one` tek kaynak; `generate_tree` hata yayılımı + CSV temizliği ve ebeveyn bazlı `_add_extended` argümanları test edildi.
- [x] #75 old101 servis/UI: iki cursor oluşturumu try/finally içine, anne/baba TC doğrulaması, `family_tree` traversal `_relatives()` üreticisine; yeni `BaseApp` sözleşmesine uyum; UI için kilit/latch/destroy testleri, cursor sızıntısı ve ebeveyn TC testleri.
  - kabul: `uv run python -m unittest tests.test_old101`
  - bağımlı: #70
  - kanıt: kabul exit=0; `tests.test_old101` 50 test OK; cursor sızıntısı, ebeveyn TC doğrulaması, `_relatives()` ve UI latch/busy/destroy testleri eklendi; 17 satır korundu.
- [x] #76 QA kapıları: `src/old101/ui.py` coverage omit'inden çıkarılsın; `MODULE_TESTS` / `MODULE_FUNCTIONS` old101 UI + GUI davranış metotlarını kapsasın; hayatta kalan tüm non-killed sonuçlar raporlansın ve job_id küresi doğrulansın; CI modül bazlı coverage eşiği ve skip sayısı doğrulaması; `docs_check.main()` çıkış kodu ve eski Tk dönemi muafiyeti testleri.
  - kabul: `uv run python -c "import tomllib; o=tomllib.load(open('pyproject.toml','rb'))['tool']['coverage']['run']['omit']; assert 'src/old101/ui.py' not in o" && grep -q 'src/old101/ui.py' scripts/mutation.py && uv run python -m unittest tests.test_docs_check && uv run python scripts/docs_check.py`
  - bağımlı: #70, #75
  - kanıt: kabul exit=0; `tests.test_docs_check` 18 test OK, `scripts/docs_check.py` OK; coverage kapsamı 10 modüle çıktı; mutasyon 10 modül, TOPLAM %89.0 (657 öldürülen / 51 hayatta / 30 timeout, eşik 85 — GEÇTİ); yeni ölçülen `src/gui.py` %74 ve `src/old101/ui.py` %61 — skor düşüşü gerçek kapsam boşluklarını gösteriyor.
- [x] #77 Test helper tek kaynak: `_runtime` üç kopyası `tests/__init__.py`'ye, search patch context dört kopya tek contextmanager'a, family patch bloğu `_patch_tree_parts`'a, old101 pagination üç kopya `_pages`'e, DB pool patch yedi kopya `_patch_pool`'a indirgensin; tautoloji ve assertion'sız testler davranış testiyle değiştirilsin.
  - kabul: `uv run python -m unittest tests.test_utils tests.test_models tests.test_paths tests.test_family tests.test_services tests.test_search tests.test_database tests.test_gui tests.test_old101`
  - bağımlı: #70, #71, #72, #73, #74, #75, #76
  - kanıt: kabul exit=0; ilgili 9 test modülü toplu turda 376 test OK (2 skip); `_runtime`, `patched_search`, `_patch_tree_parts`, `_pages`, `_patch_pool` tek kaynak; tautolojik sabit/path/header testleri davranış testlerine çevrildi.
