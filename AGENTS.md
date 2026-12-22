# Repository Guidelines

## Project Overview

- NiceGUI tabanlı tarayıcı uygulaması: MariaDB/MySQL'deki kişi, adres/GSM ve aile ağacı verilerini sorgular, sonuçları CSV'ye yazar.
- Tek NiceGUI uygulaması: `data` (8080, `src/main.py`). 101m özellikleri aynı uygulamada, config'de `[data101m]` varsa görünen opsiyonel "101 Veri" sekmesidir; ayrı sunucu/giriş yoktur. Tk/konsol GUI yok.
- Veri hacimleri: `109m` ~108.57M satır, `140gsm` ~140.52M, `adresv2` ~82.32M; `101m` opsiyonel 101 sekmesi için. Yüksek hacim aramalarda `%` wildcard, indekssiz alanlar (`GSM`, `DOGUMYERI`, `MEMLEKETKOY`) ve sınırsız mod farkında olun.
- Python `>=3.15`, uv, `mysql-connector-python`, `nicegui`; GPL-3.0.

## Architecture & Data Flow

- Giriş: `src/main.py:main()` -> `DataProphetApp().run()` (`uv run data`); `python -m src` de aynı girişi kullanır. `python src/main.py` çalışmaz (relative import). `src/old101/` ayrı bir giriş sunmaz; panel olarak ana uygulamaya gömülür.
- Akış: GUI handler -> doğrulama/onay -> `_begin_job()`/`_active_jobs++` -> `await io_runner(service.method, ...)` (varsayılan `run.io_bound`) -> servis SQL'i (whitelist + `%s` parametreleri) -> havuz/kesit bağlantısı -> cursor -> CSV + `.meta.txt` -> bildirim. Arama: `index/search_<zaman>_<microsaniye>.csv` (101 sekmesinde saniye çözünürlüğü); aile: `index/<AD>_<SOYAD>.csv`.
- `BaseService`: bağlantı context'i, `execute_query`, `iter_query` (unbuffered, `fetchmany(5000)`). CSV yazımı doğrudan `utils.write_csv`. `SearchService.search`: `data109m` üzerinden `109m`, `LIMIT %s`, whitelist, maskeli log/meta. `FamilyService`: `109m` + `adresv2` + `140gsm`, kişi önbelleği, toplu adres/GSM, akraba/çocuk/uzatılmış ağaç. `GsmStore`: tekil/toplu GSM.
- `DatabaseProvider`: bölüm anahtarlı havuzlar; havuz sözlüğü/config tek küresel kilit altında, havuz kurulumu bölüm başına kilitli. Config ilk kullanımda bir kez yüklenir (yol değişikliği `closeall()` sonrası), `closeall` yoksa `_remove_connections` fallback'i. `ConfigError` config hatası için; config ayrıştırma hatalarında yalnız istisna sınıfı ve satır numarası taşınır, ham config satırı cause zinciriyle bile sızmaz.
- Çıktı: `INDEX_DIR` (`src/paths.py`) kaynak ağacında proje kökünde, kurulu pakette çalışma dizininde, derlenmiş sürümde çalıştırılabilir dosyanın yanındaki `index/`; POSIX'te `ensure_index_dir()` dizini `0700` yapar ve etkin izin bitlerini doğrular (`chmod`/doğrulama başarısızsa hata verir), CSV/meta `0600`; Windows'ta POSIX izinleri uygulanmaz. `write_csv` veriyi hedef dizinde `0600`, rastgele adlı `.part` geçici dosyaya yazar ve `os.replace` ile yayımlar; metadata da aynı biçimde atomik yazılır, var olan `.meta.txt` sembolik bağlantısı takip edilmez/değiştirilir; metadata yazılamazsa CSV korunur. `unique_path` atomik (`O_CREAT|O_EXCL`, `O_NOFOLLOW`), `csv_cell` formül enjeksiyonunu engeller, TC/log/meta maskelenir. Arama metadata'sı `utils.search_metadata` ile ortak biçimde üretilir. `BaseApp.run()` açılışta `ensure_index_dir()` + `cleanup_index()` çağırır: eşleşen CSV'si olmayan `.meta.txt` ve mtime'ı `STALE_PART_AGE_SECONDS` (24 saat) değerinden eski `.part` dosyaları silinir; yeni `.part` ve CSV'lere dokunulmaz. CSV'ler otomatik silinmez, elle temizlenir.
- GUI: `BaseApp` istemci başına durumu taşır (`_busy`, `_confirming`, `_active_jobs`, `_closed`), ortak tıklama/onay iskeletini (`_on_search_click`/`_on_family_click`, alt sınıfta `_collect_criteria`/`_search_limit_and_confirm` hook'ları) ve `_requested_limit` mantığını yönetir; `DataProphetApp` ana UI, `Old101App` ana sayfaya gömülen 101 paneli. `_config_availability()` (`data109m`, `data101m`, `GSMDATA`, `ADRESSDATA`) ile yalnız dolu `database` bölümleri etkinleşir; eksik ana sekme gizlenir, durum satırı bilgi verir. Sağ altta `ui.page_sticky` + `ui.dark_mode` koyu tema düğmesi vardır. Sonuç bildirimi `index/<dosya>` yolunu gösterir; tarayıcıda CSV bağlantısı sunulmaz. `run.io_bound` NiceGUI executor'una yatar; uygulama kendi `ThreadPoolExecutor`/`root.after` kullanmaz. İstemciler ayrı controller'lardır; havuzlar sınıf düzeyinde paylaşılır.
- 101 farkı: `Old101Service(BaseService)` sorgularını ortak havuz üzerinden çalıştırır; ana bölüm `data101m`; `GSMDATA` için `GsmStore` kullanır; arama/aile CSV çıktısı üretir. 101 araması da `.meta.txt` yazar; kriterler `format_criteria` ile maskelenir, CSV'ye kriter satırı eklenmez. Arama tek sorgulu akıtmalı cursor (`buffered=False` + `fetchmany`), sınır SQL `LIMIT` ile uygulanır; `LIMIT/OFFSET` sayfalaması yoktur (OFFSET maliyeti ve ORDER BY'siz sıra değişkenliği nedeniyle).
- Aile ağacı: `IN (%s...)` listeleri `IN_CHUNK_SIZE=500` ile parçalanır; aynı TC tekrarları tekilleştirilir. Gerçek veride ebeveyn başına çocuk sayısı çoğunlukla <30, uç değer 4586.

## Key Directories

- `src/`: tek Python paketi. `gui.py` GUI/state, `database.py` config/havuz, `models.py` sütun/Person şeması, `utils.py` temizlik/maske/CSV/yardımcı, `paths.py` config/index yolları.
- `src/services/`: `base.py` ortak DB/SQL yardımcıları (CSV yazımı `utils.write_csv`), `search.py`, `family.py`, `gsm.py`.
- `src/old101/`: 101m servisi ve ana uygulamaya gömülen paneli; ayrı giriş yok, eski Tk kodunu içermez.
- `tests/`: stdlib `unittest`; canlı DB yoksa fake'ler.
- `dev/scripts/`: yalnız `mariadb-local.sh` (yerel destek); dev-only, dağıtılmaz. `dev/build_exe.py` PyInstaller derlemesi, `dev/entry_data.py` derleme girişi, `dev/package_exe.py` dağıtım arşivi (`.tar.zst`/`.7z`) üretimidir; `dist/DataProphet/config.ini` yoksa veya `config.ini.example` ile birebir aynı değilse arşiv üretmeden `SystemExit` ile durur.
- `index/`: gitignored çıktı; `config.ini` (proje kökü) gitignored; `config.ini.example` kaynak.

## Development Commands

```bash
uv sync
uv run data                       # http://localhost:8080, 101 sekmesi config'e bağlı

uv run ruff check .
uv run ruff format --check .
uv run ty check src
uv run python -m unittest discover -s tests -t .
uv run python -m coverage run -m unittest discover -s tests -t .
uv run python -m coverage report --fail-under=90
```

- CI sırası: `uv lock --check` -> `uv sync --frozen` -> ruff check -> ruff format --check -> `ty check src` -> coverage tek kapı (%90) -> `skipped <= 2`.
- `uv run pytest` yok; stdlib unittest. `python src/main.py` yerine `uv run data` veya `uv run python -m src`.

## Code Conventions & Common Patterns

- Biçim/lint: ruff, line-length 100, `E,F,I,UP,B,SIM`; `ty` ayrı tip kontrolü. Yorum/docstringler çoğunlukla Türkçe, identifierlar İngilizce, arayüz etiketleri Türkçe. İç paket importları relative.
- SQL: değerler hep `%s` ile bind; alan adları `DB_FIELDS_LIST` whitelist'i; kullanıcıdan SQL parçasına asla geçme. `build_conditions`/`parent_criteria`/`like_param` + `ESCAPE '\'` kullan; bilinmeyen alan `ValueError`.
- Hata: `QueryError` (bağlantı/sorgu, 101 dahil), `ConfigError` (config), `ValueError` (geçersiz girdi). `_raise_query_error` loglayıp bağlamlı fırlatır; GUI `Sorgu:` metnini kullanıcıya göstermez. Aile ağacı dışa aktarma hataları `FamilyExportError` ile yalnız özgün tür adını taşır; GUI `log_family_error` AD_SOYAD/yol içermeyen tür ve kare özetini loglar. Workerlar `Exception`'ı yakalayıp `finally`'de durumu serbest bırakır.
- Async/state: `_busy` aynı istemcinin tekrarlı tıklamasını engeller; `_confirming` onay yarışını keser; `_active_jobs` son işte `_set_idle()` çağırır; `_closed` kapanış sonrası bildirimleri engeller. İşler `await` ile akışın üzerinde çalışır.
- DI: uygulama servisleri enjekte eder (`search_service`, `family_service_factory`, `io_runner`, `dialogs`); testler `Mock`/fake/inline `io_runner` kullanır. `DatabaseProvider` sınıf düzeyinde tekil durumdur; testlerde kaydet/yedekle.
- CSV/güvenlik: `write_csv` veriyi `0600`/rastgele `.part` geçici dosyaya yazıp `os.replace` ile yayımlar; metadata da geçici dosyayla atomik yazılır (sembolik bağlantı takip edilmez); `unique_path` atomik (`O_CREAT|O_EXCL|O_NOFOLLOW`); `csv_cell` `= + - @` önekini kırpar; `mask_tc`/`format_criteria` PII'yi maskeler.
- Config: 5 bölüm (`UI` web portu; `data109m` 109m, `data101m` opsiyonel 101m, `GSMDATA`, `ADRESSDATA`); `data101m` yoksa 101 sekmesi gizlenir; `GSMDATA`/`ADRESSDATA` opsiyoneldir, ana aile ağacı ek GSM/güncel adres olmadan devam eder, 101'de GSM verisi yoksa hücre "GSM alınamadı" olur; boş `database` değeri bölümü etkin saymaz; `DATAPROPHET_CONFIG` yolu geçersiz kılar; `port`, `connect_timeout`, `read_timeout` int'e çevrilir; `pool_*` anahtarları havuza girmez.

## Important Files

- `src/main.py`, `src/__main__.py` — giriş noktaları.
- `src/gui.py` — `BaseApp`/`DataProphetApp`, 101 panelinin gömülmesi, durum, worker bridge.
- `src/database.py` — `DatabaseProvider`, `ConfigError`, config yolu/havuz.
- `src/services/base.py` — `BaseService`, `QueryError`, SQL builder'ları, `iter_query`.
- `src/services/search.py`, `family.py`, `gsm.py` — arama, aile ağacı (`FamilyExportError` dahil), GSM.
- `src/models.py` — `DB_FIELDS_LIST`, `SEARCH_FIELDS_MAP`, `FAMILY_FIELDS`, `Person`.
- `src/utils.py` — `write_csv`, `csv_cell`, `mask_tc`, `unique_path`, `coerce_ints`, `cleanup_index`, `search_metadata`.
- `src/paths.py` — `CONFIG_PATH`, `INDEX_DIR`, env adları (`CONFIG_ENV`, `ALLOW_REMOTE_ENV`).
- `src/old101/service.py`, `ui.py` — 101 servisi ve ana uygulamaya gömülen paneli.
- `tests/` — 11 test modülü; `tests/__init__.py` canlı-test kapısı.
- `dev/scripts/mariadb-local.sh` (dev-only), `dev/build_exe.py` + `dev/entry_data.py` (PyInstaller), `dev/package_exe.py` (dağıtım arşivi; canlı `config.ini`'yi reddeder).
- `pyproject.toml` — bağımlılıklar, console scripts, coverage/ty; `config.ini.example`; `.github/workflows/ci.yml`; `.github/workflows/build.yml` (Linux/Windows/macOS PyInstaller matrisi; Linux/macOS `.tar.zst`, Windows `.7z`); `README.md` (son kullanıcı için kısa).

## Runtime/Tooling Preferences

- Python 3.15.2 (`.python-version` 3.15.2), uv yalnızca paket yöneticisi; `requires-python >=3.15`.
- Hatchling, wheel `packages = ["src"]` ve `exclude = ["dev/"]`; dağıtım `dataprophet` 0.1.0; console script yalnız `data`.
- Runtime: `mysql-connector-python>=26.10.0`, `nicegui>=4.1.0`. Dev: `coverage`, `pyinstaller`, `ruff`, `ty`. Yeni bağımlılık ekleyince `uv.lock` güncellenmeli.
- Derleme: `uv run python dev/build_exe.py` (artımlı; `--clean` tam derleme); PyInstaller çapraz derleme yapmaz, hedef OS'te çalışır (CI matrisi üç platformu ayrı runner'da üretir; çıktı runner mimarisiyle aynıdır).
- `ty` 1.2.0; `ruff` tipli değil, tip kontrolü ayrı.
- `run()` varsayılanı `127.0.0.1`, `reload=False`; dış erişim için `DATAPROPHET_ALLOW_REMOTE=1` ve açık host; kimlik doğrulama yok.
- Uygulama harici bir MariaDB/MySQL sunucusuna bağlanır; `dev/scripts/mariadb-local.sh start` yerel geliştirme/destek amaçlıdır, zorunlu değil.

## Testing & QA

- Framework: stdlib `unittest`; komut `uv run python -m unittest discover -s tests -t .` (`-t .` gerekli, `tests` paketi import ediliyor). Mevcut: 438 test, 2 canlı DB atlama, ~1 s.
- Testler tarayıcı/Playwright/Docker yok; GUI testleri `nicegui.ui.Client(page("/"))` + fake dialog/`inline_io`; servisler fake cursor/connection; old101 fake DB.
- Coverage: branch, `source = src`, omit yalnız `src/main.py` ve `src/__main__.py`; `fail_under = 90` tek kapı. Mevcut yerel: %99 (1400 stmt, 392 branch).
- Canlı testler: `DP_TEST_TC` ve ulaşılabilir `data109m` gerekir; `TestSearchLive.setUp` içinde `_live_ready()` kontrol edilir, `DP_TEST_TC` yoksa DB'ye bağlanılmaz. Sadece `TestSearchLive` (2 test) canlıdır. Bogus TC atlamaz, `count == 1` beklentisini bozar.
- Uyarılar: (1) `config.ini` gitignored; uygulamayı çalıştırmak için temiz checkout'ta `cp config.ini.example config.ini` gerekir, testler dosyanın varlığını zorunlu kılmaz. (2) GUI testleri NiceGUI özel API'lerine yakın; old101 testleri alt süreçler çalıştırır.
