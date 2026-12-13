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

Kurulu pakette `config.ini` çalışma dizininde aranır; farklı bir yol için `DATAPROPHET_CONFIG` kullan. Örnek yapılandırma beş bölümden oluşur: `DATABASE` ve `FULLDATA` `109m`, `GSMDATA` `140gsm`, `ADRESSDATA` `adresv2`, `OLD101` `101m` veritabanlarını kullanır. Tüm bölümler aynı sunucu ve portu gösterebilir.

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
3. Bildirimdeki `Dosya:` satırından sonucu bul (`search_<zaman>_<mikrosaniye>.csv`; 101 uygulamasında saniye çözünürlüğü vardır); kayıt sayısı ve süre de bildirimde yer alır.

`%` içeren kriter, indekssiz bir alan (GSM, Doğum Yeri, Memleket Köyü) veya sınırsız arama tüm tabloyu tarayabilir (108M satır). Sınırsız arama için "Satır sınırı" alanını boş bırak veya `sınırsız` yaz; onay istenir. Sonuç çok büyük olabilir ve yüzlerce MB CSV üretebilir; bildirimdeki onayı oku.

## Çıktılar

Sonuçlar kaynak ağacında proje kökündeki, kurulu pakette çalışma dizinindeki `index/` klasörüne yazılır:

- `search_<zaman>_<mikrosaniye>.csv` — arama sonuçları
- `<AD>_<SOYAD>.csv` — aile ağacı
- `*.meta.txt` — arama sonuçlarının yanına yazılan bilgi dosyaları (tarih, maskeli kriter, kayıt sayısı ve süre)

101 uygulamasının arama çıktısı da aynı biçimde `.meta.txt` alır; arama kriterleri TC dahil maskelenerek yazılır. 101 arama CSV'sinde ayrı kriter/sayı satırları bulunmaz; bu bilgiler `.meta.txt` içindedir.

## Çıktıların temizlenmesi

Uygulama her açılışta `index/` klasöründe eşleşen CSV'si olmayan `.meta.txt` dosyalarını siler. CSV'ler kendiliğinden silinmez; artık çıktıları, yarım kalmış `.part` dosyalarını ve 0 baytlık `.csv` dosyalarını elle kaldırın:

```bash
rm index/*.csv index/*.meta.txt index/*.part
```

## Dikkat

- Uygulama varsayılan olarak yalnızca kendi bilgisayarında çalışır (`127.0.0.1`); başkalarının erişebilmesi için ağa açma. Uygulama kimlik doğrulaması içermez.
- CSV'de `=`, `+`, `-`, `@` ile başlayan hücreler `'` önekiyle yazılır; başka bir sisteme aktarırken bu karakteri kırp.
- CSV ve `.meta.txt` dosyaları `0600`, `index/` klasörü `0700` izinle oluşturulur.
