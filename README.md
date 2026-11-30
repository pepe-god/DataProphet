# DataProphet

NiceGUI tabanlı, tarayıcıda çalışan kişisel veri yönetim sistemi. MySQL/MariaDB veritabanından kişi, adres/GSM ve aile ağacı bilgilerini sorgular, sonuçları CSV'ye aktarır.

## Gereksinimler

- Python 3.15 (uv yönetir; `uv sync`)
- Modern tarayıcı — NiceGUI arayüzü yerel HTTP sunucusunda açılır
- MariaDB/MySQL erişimi — veritabanları: `109m` (nüfus kayıtları), `101m` (101 uygulaması), `140gsm`, `adresv2`

## İlk kullanım

```bash
uv sync
cp src/config.ini.example src/config.ini   # zorunlu: bağlantı bilgilerini doldur
chmod 600 src/config.ini                  # şifre/PII dosyası yalnız sahibine açık
uv run data                               # ana uygulama
```

Tarayıcı otomatik açılmazsa `http://localhost:8080` adresine gidin.

1. "Gelişmiş Arama" sekmesinde en az bir kriter girin; "Satır sınırı" varsayılan `500.000`.
2. "ARAMAYI BAŞLAT"a basın; `%` veya sınırsız arama için gelen onayı okuyun.
3. Sonucu bildirimdeki `Dosya:` satırından okuyun; yalnızca dosya adı gösterilir (`search_<zaman>.csv`), tam yol sunucu log'undadır. Kayıt sayısı ve süre de bildirimde.

`uv run old101` 101 uygulamasını `http://localhost:8081` portunda başlatır. Her iki uygulama varsayılan olarak `127.0.0.1`'e bağlanır; uzak erişim için `run(host=...)` açıkça verilmeli ve `DATAPROPHET_ALLOW_REMOTE=1` tanımlanmalıdır (uygulama kimlik doğrulaması içermez). Port değiştirmek için `DataProphetApp().run(port=...)` / `Old101App().run(port=...)` kullanın.

`src/config.ini` git'e girmez; beş bölüm (`DATABASE`, `FULLDATA`, `GSMDATA`, `ADRESSDATA`, `OLD101`) aynı sunucuyu farklı veritabanlarıyla gösterir. `OLD101` bölümü `101m`'ye işaret eder (yoksa `DATABASE` kullanılır); örnek dosya `port = 3307`, `charset = utf8mb4`, `connect_timeout = 10` ve `read_timeout = 600` ile gelir. Dosya izni `0600` olmalı (`chmod 600 src/config.ini`). `DATAPROPHET_CONFIG` ortam değişkeni yapılandırma dosyası yolunu geçersiz kılar; her iki uygulama aynı yolu kullanır.

## Yerel veritabanı

Sistem MariaDB servisi yerine kullanıcı seviyesinde bir sunucu:

```bash
./scripts/mariadb-local.sh start   # port 3307, soket $HOME/mariadb-data/mariadb.sock
./scripts/mariadb-local.sh status
./scripts/mariadb-local.sh stop
```

`db/` altındaki veri dizinleri `$HOME/mariadb-data`'ya symlink'tir; `db/` git'e girmez. `MARIADB_DATADIR` veri dizinini, `MARIADB_PORT` portu geçersiz kılar. Bağlantı için `src/config.ini` içindeki `port = 3307` kullanılır. `db/` dizini yoksa `start` anlamlı bir hata verir.

## Çıktılar

Aramalar ve aile ağaçları proje kökündeki `index/` dizinine yazılır (`src/paths.py` → `INDEX_DIR`):

- `index/search_<zaman>.csv` — arama sonuçları; satır sınırı `SearchService.search(conds, limit=...)`
- `index/<AD>_<SOYAD>.csv` — aile ağacı; çakışmada `_2`, `_3` soneki
- `index/*.meta.txt` — CSV'ye karışmayan metadata

## Sınırlar / sık yapılan hatalar

- **Yerel MariaDB:** örnek config `port = 3307` kullanır; `scripts/mariadb-local.sh start` aynı portu açar. Sistem servisi yerine bu betiği kullanın; `MARIADB_PORT` / `MARIADB_DATADIR` geçersiz kılar.
- **`%` wildcard:** kriterde `%` varsa `LIKE` ile tam tablo taranır (`EXPLAIN type=ALL`, ~108M satır). GUI "Geniş Tarama" onayı gösterir; onaylanmadan iş başlamaz.
- **"Satır sınırı":** varsayılan `500.000`; boş, `0`/negatif, `sınırsız` veya `unlimited` değeri `LIMIT` kullanmamasına yol açar. GUI "Sınırsız Arama" onayı sorar; 100M+ kayıt ve yüzlerce MB CSV üretilebilir. 500.000 ve üzeri sonuçta bildirimde büyük sonuç uyarısı görünür.
- **CSV formül öneki:** `=`, `+`, `-`, `@` ile başlayan hücreler `'` önekiyle yazılır. Başka bir sisteme aktarırken bu öneki kırpın.
- **Dosya izinleri:** CSV, `.meta.txt` ve `src/config.ini` `0600`; `index/` dizini `0700`.

## Geliştirme

```bash
uv run ruff check .            # lint (E,F,I,UP,B,SIM)
uv run ruff format --check .   # biçim
uv run ty check src            # tip denetimi
uv run python scripts/docs_check.py   # README/todo sapma kontrolü
uv run python -m unittest discover -s tests -t .

# Kapsam (UI/giriş modülleri hariç, dal kapsamı, eşik %90)
uv run python -m coverage run -m unittest discover -s tests -t .
uv run python -m coverage report --fail-under=90

# Mutasyon testi (geçici kopyada; ağaç kirletilmez, eşik %85)
uv run python scripts/mutation.py --threshold 85
uv run python scripts/mutation.py --module src/services/search.py --show-survivors
```

Testler stdlib `unittest` kullanır; GUI testleri tarayıcı gerektirmez: `Dialogs` taklidi ve satır içinde çalışan `io_runner` enjekte edilir. Canlı veritabanına ihtiyaç duyan vakalar DB yoksa atlanır. Canlı vakalar gerçek TC taşımaz: `DP_TEST_TC`, `DP_TEST_MOTHER_TC`, `DP_TEST_SECOND_TC` ortam değişkenleri verilmedikçe `skip` olur (aile satır sayıları bu üç kayda göre beklenir).

Mutasyon testi `cosmic-ray` kullanır. `src/utils.py`, `models.py`, `paths.py`, `database.py`, `services/*.py` ve GUI'nin davranış işleyicileri mutate edilir; anotasyonlardaki `str | None` gibi `BitOr` mutantları Python 3.15'te çalışma zamanında değerlendirilmediği için eşdeğer sayılıp elenir. Skor hedefi `%85`; altında komut `exit=1` verir.
