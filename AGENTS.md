# Repository Guidelines

## Project Overview

- NiceGUI tabanlı tarayıcı uygulaması: MariaDB/MySQL'deki kişi, adres/GSM ve aile ağacı verilerini sorgular, sonuçları CSV'ye yazar.
- İki GUI aynı paketi paylaşır: `data` (8080, `src/main.py`) ana uygulama; `old101` (8081, `src/old101/`) ayrı bir NiceGUI uygulaması. Tk/konsol GUI yok.
- Veri hacimleri: `109m` ~108.57M satır, `140gsm` ~140.52M, `adresv2` ~82.32M; `101m` eski/101 uygulaması için. Yüksek hacim aramalarda `%` wildcard ve sınırsız mod farkında olun.
- Python `>=3.15`, uv, `mysql-connector-python`, `nicegui`; GPL-3.0.

## Architecture & Data Flow

- Giriş: `src/main.py:main()` -> `DataProphetApp().run()` (`uv run data`); `src/old101/__init__.py` `ui.main` yeniden dışa aktarır -> `Old101App().run()` (`uv run old101`); `python -m src` de ana girişi kullanır. `python src/main.py` çalışmaz (relative import).
- Akış: GUI handler -> doğrulama/onay -> `_begin_job()`/`_active_jobs++` -> `await io_runner(service.method, ...)` (varsayılan `run.io_bound`) -> servis SQL'i (whitelist + `%s` parametreleri) -> havuz/kesit bağlantısı -> cursor -> CSV + `.meta.txt` -> bildirim. Arama: `index/search_<zaman>_<microsaniye>.csv`; aile: `index/<AD>_<SOYAD>.csv`.
- `BaseService`: bağlantı context'i, `execute_query`, `iter_query` (unbuffered, `fetchmany(5000)`), `save_to_csv` -> `utils.write_csv`. `SearchService.search`: `FULLDATA` üzerinden `109m`, `LIMIT %s`, whitelist, maskeli log/meta. `FamilyService`: `109m` + `adresv2` + `140gsm`, kişi önbelleği, toplu adres/GSM, akraba/çocuk/uzatılmış ağaç. `GsmStore`: tekil/toplu GSM + cache.
- `DatabaseProvider`: `(config_path, section)` anahtarlı havuzlar, double-checked lock, `closeall` yoksa `_remove_connections` fallback'i. `ConfigError` config hatası için.
- Çıktı: `INDEX_DIR` (`src/paths.py`) proje kökündeki `index/`, `0700`; CSV/meta `0600`; hata durumunda temizlik yapılır. `unique_path` atomik (`O_CREAT|O_EXCL`), `csv_cell` formül enjeksiyonunu engeller, TC/log/meta maskelenir. `BaseApp.run()` açılışta `cleanup_index()` çağırır: eşleşen CSV'si olmayan `.meta.txt` her zaman silinir; `DATAPROPHET_INDEX_TTL_DAYS` (gün, varsayılan kapalı) ayarlanırsa süresi dolmuş CSV+meta birlikte silinir.
- GUI: `BaseApp` istemci başına durumu taşır (`_busy`, `_confirming`, `_active_jobs`, `_closed`), CSV bağlantı rotalarını (`result_link`, `_csv_urls`, `_offer_csv`) ve `_requested_limit` mantığını yönetir; `DataProphetApp` ana UI, `Old101App` 101 UI; ikisi de arama ve soy ağacı sonucu için CSV linki sunar. `run.io_bound` NiceGUI executor'una yatar; uygulama kendi `ThreadPoolExecutor`/`root.after` kullanmaz. İstemciler ayrı controller'lardır; havuzlar sınıf düzeyinde paylaşılır.
- 101 farkı: `Old101Service` işlem başına raw `mysql.connector` bağlantısı açar/kapar; `OLD101` yoksa `DATABASE`'a düşer; `GSMDATA` için `GsmStore` kullanır; arama/aile CSV çıktısı üretir. 101 araması da `.meta.txt` yazar; kriterler `format_criteria` ile maskelenir, CSV'ye kriter satırı eklenmez. Arama tek sorgulu akıtmalı cursor (`buffered=False` + `fetchmany`), sınır SQL `LIMIT` ile uygulanır; `LIMIT/OFFSET` sayfalaması yoktur (OFFSET maliyeti ve ORDER BY'siz sıra değişkenliği nedeniyle).
- Aile ağacı: `IN (%s...)` listeleri `IN_CHUNK_SIZE=500` ile parçalanır; aynı TC tekrarları tekilleştirilir. Gerçek veride ebeveyn başına çocuk sayısı çoğunlukla <30, uç değer 4586.

## Key Directories

- `src/`: tek Python paketi. `gui.py` GUI/state, `database.py` config/havuz, `models.py` sütun/Person şeması, `utils.py` temizlik/maske/CSV/yardımcı, `paths.py` config/index yolları.
- `src/services/`: `base.py` ortak DB/CSV, `search.py`, `family.py`, `gsm.py`.
- `src/old101/`: 101 servis/UI/giriş; eski Tk kodunu içermez.
- `tests/`: stdlib `unittest`; canlı DB yoksa fake'ler.
- `dev/scripts/`: `docs_check.py` (README/CI kapısı), `mutation.py` (cosmic-ray), `mariadb-local.sh` (yerel destek); dev-only, dağıtılmaz.
- `index/`: gitignored çıktı; `src/config.ini` gitignored; `src/config.ini.example` kaynak.

## Development Commands

```bash
uv sync
uv run data                       # http://localhost:8080
uv run old101                     # http://localhost:8081

uv run ruff check .
uv run ruff format --check .
uv run ty check src
uv run python dev/scripts/docs_check.py
uv run python -m unittest discover -s tests -t .
uv run python -m coverage run -m unittest discover -s tests -t .
uv run python -m coverage report --fail-under=90
uv run python -m coverage report --fail-under=90 --include='src/services/*,src/gui.py,src/old101/*'
uv run python dev/scripts/mutation.py --threshold 85
```

- CI sırası: `uv lock --check` -> `uv sync --frozen` -> ruff check -> ruff format --check -> `ty check src` -> `docs_check.py` -> coverage (toplam ve `services/*,gui,old101` alt kümesi %90) -> `skipped <= 2` -> mutation %85.
- `uv run pytest` yok; stdlib unittest. `python src/main.py` yerine `uv run data` veya `uv run python -m src`.

## Code Conventions & Common Patterns

- Biçim/lint: ruff, line-length 100, `E,F,I,UP,B,SIM`; `ty` ayrı tip kontrolü. Yorum/docstringler çoğunlukla Türkçe, identifierlar İngilizce, arayüz etiketleri Türkçe. İç paket importları relative.
- SQL: değerler hep `%s` ile bind; alan adları `DB_FIELDS_LIST` whitelist'i; kullanıcıdan SQL parçasına asla geçme. `build_conditions`/`build_parent_criteria`/`like_param` + `ESCAPE '\'` kullan; bilinmeyen alan `ValueError`.
- Hata: `QueryError` (bağlantı/sorgu), `ConfigError` (config), `ValueError` (geçersiz girdi), `Old101Error` (101). `_raise_query_error` loglayıp bağlamlı fırlatır; GUI `Sorgu:` metnini kullanıcıya göstermez; workerlar `Exception`'ı yakalayıp `finally`'de durumu serbest bırakır.
- Async/state: `_busy` aynı istemcinin tekrarlı tıklamasını engeller; `_confirming` onay yarışını keser; `_active_jobs` son işte `_set_idle()` çağırır; `_closed` kapanış sonrası bildirimleri engeller. İşler `await` ile akışın üzerinde çalışır.
- DI: uygulama servisleri enjekte eder (`search_service`, `family_service_factory`, `io_runner`, `dialogs`); testler `Mock`/fake/inline `io_runner` kullanır. `DatabaseProvider` sınıf düzeyinde tekil durumdur; testlerde kaydet/yedekle.
- CSV/güvenlik: `write_csv` 0600 açar, metadata sidecar yazar, hata temizler; `unique_path` atomik; `restrict_file` son güvenlik ağı; `csv_cell` `= + - @` önekini kırpar; `mask_tc`/`format_criteria` PII'yi maskeler.
- Config: 5 bölüm (`DATABASE`, `FULLDATA`, `GSMDATA`, `ADRESSDATA`, `OLD101`); `DATAPROPHET_CONFIG` yolu geçersiz kılar; `port`, `connect_timeout`, `read_timeout` int'e çevrilir; `pool_*` anahtarları havuza girmez.

## Important Files

- `src/main.py`, `src/__main__.py`, `src/old101/__init__.py` — giriş noktaları.
- `src/gui.py` — `BaseApp`/`DataProphetApp`, durum, worker bridge, statik CSV rotası.
- `src/database.py` — `DatabaseProvider`, `ConfigError`, config yolu/havuz.
- `src/services/base.py` — `BaseService`, `QueryError`, SQL builder'ları, `iter_query`.
- `src/services/search.py`, `family.py`, `gsm.py` — arama, aile ağacı, GSM.
- `src/models.py` — `DB_FIELDS_LIST`, `SEARCH_FIELDS_MAP`, `FAMILY_COLUMNS`, `Person`.
- `src/utils.py` — `write_csv`, `csv_cell`, `mask_tc`, `unique_path`, `coerce_ints`, `batched`, `cleanup_index`.
- `src/paths.py` — `CONFIG_PATH`, `INDEX_DIR`, env adları (`INDEX_TTL_ENV`, `index_ttl_days`).
- `src/old101/service.py`, `ui.py` — 101 servisi/UI.
- `tests/` — 11 test modülü; `tests/__init__.py` canlı-test kapısı.
- `dev/scripts/docs_check.py`, `dev/scripts/mutation.py`, `dev/scripts/mariadb-local.sh` (dev-only).
- `pyproject.toml` — bağımlılıklar, console scripts, coverage/ty; `src/config.ini.example`; `.github/workflows/ci.yml`; `README.md` (son kullanıcı için kısa); `todo.md` (özet, #77).

## Runtime/Tooling Preferences

- Python 3.15.2 (`.python-version` 3.15.2), uv yalnızca paket yöneticisi; `requires-python >=3.15`.
- Hatchling, wheel `packages = ["src"]` ve `exclude = ["dev/"]`; dağıtım `dataprophet` 0.1.0; console scriptler `data` ve `old101`.
- Runtime: `mysql-connector-python>=26.10.0`, `nicegui>=4.1.0`. Dev: `coverage`, `cosmic-ray`, `ruff`, `ty`. Yeni bağımlılık ekleyince `uv.lock` güncellenmeli.
- `ty` 1.2.0; `ruff` tipli değil, tip kontrolü ayrı.
- `run()` varsayılanı `127.0.0.1`, `reload=False`; dış erişim için `DATAPROPHET_ALLOW_REMOTE=1` ve açık host; kimlik doğrulama yok.
- Uygulama harici bir MariaDB/MySQL sunucusuna bağlanır; `dev/scripts/mariadb-local.sh start` yerel geliştirme/destek amaçlıdır, zorunlu değil.

## Testing & QA

- Framework: stdlib `unittest`; komut `uv run python -m unittest discover -s tests -t .` (`-t .` gerekli, `tests` paketi import ediliyor). Mevcut: 401 test, 2 canlı DB atlama, ~1.4 s.
- Testler tarayıcı/Playwright/Docker yok; GUI testleri `nicegui.ui.Client(page("/"))` + fake dialog/`inline_io`; servisler fake cursor/connection; old101 fake DB.
- Coverage: branch, `source = src`, omit yalnız `src/main.py` ve `src/__main__.py`; `fail_under = 90`. CI ayrıca `src/services/*,src/gui.py,src/old101/*` için %90 ikinci kapı. Mevcut yerel: %98 (1314 stmt, 358 branch). `src/old101/ui.py` kapsamda.
- Canlı testler: `DP_TEST_TC`, `DP_TEST_MOTHER_TC`, `DP_TEST_SECOND_TC` ve ulaşılabilir `FULLDATA` gerekir; `_live_ready()` import zamanında hesaplanır. Sadece `TestSearchLive` (2 test) canlıdır; `DP_TEST_TC` gerçekten kullanılan tek değişken, diğerleri kapı için okunur. Bogus TC atlamaz, `count == 1` beklentisini bozar.
- Mutation: 10 modül; `MODULE_TESTS` eşlemesi `utils->test_utils`, `models->test_models`, `paths->test_paths`, `database->test_database`, `base->test_services+test_search`, `search->test_search`, `family->test_family`, `gsm->test_gsm`, `gui->test_gui`, `old101/ui->test_old101`. GUI/old101 UI yalnız davranış fonksiyonları; `BitOr` anotasyon mutantları filtrelenir; geçici kopyada çalışır; oturumlar `SHARD_SIZE=10` work_item'lık parçalara bölünüp `--jobs` (varsayılan çekirdek sayısı, en fazla 16) ile paralel koşar; test zaman aşımı 8s. Toplam skor %85 eşiği; eksik `work_results`/baseline başarısızlığında exit 1. Sadece toplam skor kapatılır, modül bazlı zorlanmaz. Yerel tam koşu ~85s (6 işçiyle ~110s).
- Docs gate: `dev/scripts/docs_check.py` README'deki `uv run` komutlarını/portlarını pyproject ve kaynaklarla karşılaştırır, Tk kalıntılarını "eski Tk dönemi" etiketi olmadan reddeder; CI'da çalışır. AGENTS.md'i kontrol etmez.
- Uyarılar: (1) `src/config.ini` gitignored; uygulamayı çalıştırmak için temiz checkout'ta `cp src/config.ini.example src/config.ini` gerekir, testler dosyanın varlığını zorunlu kılmaz. (2) `tests/test_search.py` import sırasında DB'ye bakar; DB yoksa skip öncesi traceback loglayabilir. (3) GUI testleri NiceGUI özel API'lerine yakın; old101 testleri alt süreçler çalıştırır. (4) `todo.md` özetidir; eski geçiş kaydı yok.
