# DataProphet

Tarayıcıda çalışan kişisel kayıt uygulaması. MariaDB/MySQL'deki kişi, adres/GSM ve aile ağacı verilerini sorgular, sonuçları CSV olarak dışa aktarır.

## Kurulum

Gereksinimler: Python 3.15 (`uv` ile), güncel bir tarayıcı ve MariaDB/MySQL'e erişim.

```bash
uv sync
cp src/config.ini.example src/config.ini
```

`src/config.ini` içindeki `user` ve `password` alanlarını veritabanı bilgilerinle doldur. Dosyayı yalnızca senin okuyabileceğine ayarla:

```bash
chmod 600 src/config.ini
```

Örnek yapılandırma beş bölümden oluşur: `DATABASE` ve `FULLDATA` `109m`, `GSMDATA` `140gsm`, `ADRESSDATA` `adresv2`, `OLD101` `101m` veritabanlarını kullanır. Tüm bölümler aynı sunucu ve portu gösterebilir.

Uygulama MariaDB/MySQL erişimi gerektirir; `src/config.ini` içindeki host, port ve veritabanı bilgilerini kendi sunucunuza göre ayarlayın.

## Çalıştırma

```bash
uv run data
```

Tarayıcı açılmazsa `http://localhost:8080` adresine git.

101 uygulaması ayrı bir programdır:

```bash
uv run old101
```

Tarayıcı: `http://localhost:8081`.

## Arama

1. "Gelişmiş Arama" sekmesinde en az bir kriter gir. "Satır sınırı" varsayılan olarak `500.000`'dir.
2. "ARAMAYI BAŞLAT"a bas.
3. Bildirimdeki `Dosya:` satırından sonucu bul (`search_<zaman>_<mikrosaniye>.csv`); kayıt sayısı ve süre de bildirimde yer alır.

`%` içeren kriter tüm tabloyu tarayabilir (108M satır). "Sınırsız Arama" satır sınırını kaldırır; sonuç çok büyük olabilir ve yüzlerce MB CSV üretebilir. Her iki durumda da bildirimde çıkan onayı oku.

## Çıktılar

Sonuçlar proje kökündeki `index/` klasörüne yazılır:

- `search_<zaman>_<mikrosaniye>.csv` — arama sonuçları
- `<AD>_<SOYAD>.csv` — aile ağacı
- `*.meta.txt` — sonuçlarla birlikte yazılan bilgi dosyaları (tarih, maskeli kriter, kayıt sayısı ve süre)

101 uygulamasının arama çıktısı da aynı biçimde `.meta.txt` alır; arama kriterleri TC dahil maskelenerek yazılır. 101 arama CSV'sinde ayrı kriter/sayı satırları bulunmaz; bu bilgiler `.meta.txt` içindedir.

## Çıktıların temizlenmesi

Uygulama her açılışta `index/` klasöründe eşleşen CSV'si olmayan `.meta.txt` dosyalarını siler. CSV'ler varsayılan olarak korunur; otomatik silme için `DATAPROPHET_INDEX_TTL_DAYS` ortam değişkenine gün sayısı verin (örneğin 7):

```bash
DATAPROPHET_INDEX_TTL_DAYS=7 uv run data
# http://localhost:8080
DATAPROPHET_INDEX_TTL_DAYS=7 uv run old101
# http://localhost:8081
```

Temizlik açılışta yapılır; süre dolmuş CSV ve `.meta.txt` dosyaları birlikte silinir. Değişken ayarlanmazsa yalnızca yetim `.meta.txt` dosyaları kaldırılır.

## Dikkat

- Uygulama varsayılan olarak yalnızca kendi bilgisayarında çalışır (`127.0.0.1`); başkalarının erişebilmesi için ağa açma. Uygulama kimlik doğrulaması içermez.
- CSV'de `=`, `+`, `-`, `@` ile başlayan hücreler `'` önekiyle yazılır; başka bir sisteme aktarırken bu karakteri kırp.
- CSV ve `.meta.txt` dosyaları `0600`, `index/` klasörü `0700` izinle oluşturulur.
