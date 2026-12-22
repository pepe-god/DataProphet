# DataProphet

Tarayıcıda çalışan kişisel kayıt uygulaması. MariaDB/MySQL'deki kişi, adres/GSM ve aile ağacı verilerini sorgular, sonuçları CSV olarak dışa aktarır. 101m özellikleri aynı uygulamada opsiyonel bir sekme olarak yer alır.

## Kurulum

Gereksinimler: Python 3.15 (`uv` ile), güncel bir tarayıcı ve MariaDB/MySQL'e erişim.

```bash
uv sync
cp config.ini.example config.ini
```

`config.ini` içindeki `user` ve `password` alanlarını veritabanı bilgilerinle doldur. Dosyayı yalnızca senin okuyabileceğine ayarla:

```bash
chmod 600 config.ini
```

Kurulu pakette `config.ini` çalışma dizininde aranır; farklı bir yol için `DATAPROPHET_CONFIG` kullan. Örnek yapılandırma beş bölümden oluşur: `[UI]` web portu (`web_port`), `data109m` `109m`, `data101m` opsiyonel `101m`, `GSMDATA` `140gsm`, `ADRESSDATA` `adresv2`. Bölüm adları yalnız takma addır; `database` değerleri gerçek veritabanı adlarıdır. Tüm bölümler aynı sunucu ve portu gösterebilir. Eski config'lerde `[FULLDATA]` → `[data109m]`, `[OLD101]`/`[DATABASE]` → `[data101m]` olarak yeniden adlandırılmalıdır; `database` değerleri aynı kalır.

Uygulama MariaDB/MySQL erişimi gerektirir; `config.ini` içindeki host, port ve veritabanı bilgilerini kendi sunucunuza göre ayarlayın.

## Çalıştırma

```bash
uv run data
```

Tarayıcı açılmazsa `http://localhost:8080` adresine git. Port `config.ini` içindeki `[UI]` bölümünden değiştirilir (`web_port`).

## 101 (opsiyonel)

101 aramaları ve soy ağacı ana uygulamanın "101 Veri" sekmesindedir. Sekme, `config.ini`
içinde `[data101m]` bölümü doluysa görünür; bölüm yoksa veya `database` değeri boşsa
gizlenir. 101m veritabanı yoksa bu bölümü kaldırmak zorunda değilsiniz; boş bırakmak da
yeterlidir. `[data109m]` yoksa ana sekmeler gizlenir ve yalnız 101m ile çalışılır; her iki
bölüm de yoksa uygulama açılır ve config uyarısı gösterir. Üstteki "Veri durumu" satırı
hangi kaynakların kullanılabilir olduğunu söyler.

`GSMDATA` ve `ADRESSDATA` opsiyoneldir; eksikse ağaç yine oluşturulur, yalnız ek GSM numaraları ve güncel adres alanı boş kalır; 101 ağacında GSM verisi alınamazsa hücreye "GSM alınamadı" yazılır.

Sağ alttaki yuvarlak düğme açık/koyu temayı değiştirir.

## Derlenmiş sürüm (Python gerekmez)

Son kullanıcıya Python kurmadan vermek için:

```bash
uv sync
uv run python dev/build_exe.py
```

Derleme artımlıdır; kaynaklar değişmediyse anında döner. Tam temiz derleme için
`uv run python dev/build_exe.py --clean`.
Kullanılmayan ağır paketler (uvloop, aiohttp, test/grafik paketleri, MySQL'in async/Django
ekleri) dışlanır ve Linux'ta sembol tablosu temizlenir; bu, çıktıyı küçültür ve derleme
süresini kısaltır.

Çıktı `dist/DataProphet/` klasörüdür: `DataProphet` çalıştırılabilir dosyası (Windows'ta
`DataProphet.exe`), yanında `config.ini` şablonu ve ilk çalıştırmada oluşan `index/`.
`config.ini` dosyasını doldurup `DataProphet`'i çalıştırın; tarayıcı `http://127.0.0.1:8080`
adresinde açılır. Bu klasörü kopyalayarak dağıtabilirsiniz; alıcıda Python veya `uv`
gerekmez, yalnızca veritabanına erişim gerekir. `config.ini` çalıştırılabilir dosyanın
yanında aranır; farklı yol için `DATAPROPHET_CONFIG` kullanın.

Komut Linux, macOS ve Windows'ta aynıdır. PyInstaller çapraz derleme yapmaz; her hedef
işletim sistemi için o işletim sisteminde çalıştırın. Çıktı, derlendiği makinenin
mimarisiyle aynıdır (arm64 ve x86_64 için ayrı derleme gerekir). Linux paketi hedef
makinenin glibc sürümüne bağlıdır; eski dağıtımlar için eski bir Linux'ta derleyin. macOS'ta
dağıtılan ikili dosyalar imzasızsa Gatekeeper uyarı verebilir (imzalama/notarization
ayrıca gerekir); çıktı `.app` değil, terminalden çalıştırılan bir ikilidir. 101 sekmesi,
config'de `[data101m]` tanımlıysa derlenmiş sürümde de bulunur.

GitHub Actions ile üç platformu birlikte üretmek için `.github/workflows/build.yml`
manuel (`workflow_dispatch`) veya `v*` etiketiyle çalıştırılabilir. `v*` etiketinde
Linux/macOS `.tar.zst`, Windows `.7z` dosyaları doğrudan GitHub Release'e eklenir.
Manuel çalıştırmada paketler iş akışı artifact'ı olarak 3 gün saklanır; GitHub artifact
indirmesi dışta yine ZIP olduğu için iki aşamalı açılır.

Yerel arşiv `dev/package_exe.py` ile üretilir; arşivleme yalnızca `dist/DataProphet/config.ini`
dosyası `config.ini.example` ile birebir aynıysa çalışır, böylece canlı veritabanı bilgileri
pakete girmez.

## Arama

1. "Gelişmiş Arama" sekmesinde en az bir kriter gir. "Satır sınırı" varsayılan olarak `500.000`'dir.
2. "ARAMAYI BAŞLAT"a bas.
3. Bildirimde gösterilen `index/<dosya>` yolundan sonucu bul (`search_<zaman>_<mikrosaniye>.csv`; 101 sekmesinde saniye çözünürlüğü vardır); kayıt sayısı ve süre de bildirimde yer alır.

`%` içeren kriter, indekssiz bir alan (GSM, Doğum Yeri, Memleket Köyü) veya sınırsız arama tüm tabloyu tarayabilir (108M satır). Sınırsız arama için "Satır sınırı" alanını boş bırak veya `sınırsız` yaz; onay istenir. Sonuç çok büyük olabilir ve yüzlerce MB CSV üretebilir; bildirimdeki onayı oku.

## Çıktılar

Sonuçlar kaynak ağacında proje kökündeki, kurulu pakette çalışma dizinindeki, derlenmiş sürümde çalıştırılabilir dosyanın yanındaki `index/` klasörüne yazılır:

- `search_<zaman>_<mikrosaniye>.csv` — arama sonuçları
- `<AD>_<SOYAD>.csv` — aile ağacı
- `*.meta.txt` — arama sonuçlarının yanına yazılan bilgi dosyaları (tarih, maskeli kriter, kayıt sayısı ve süre)

101 sekmesinin arama çıktısı da aynı biçimde `.meta.txt` alır; arama kriterleri TC dahil maskelenerek yazılır. 101 arama CSV'sinde ayrı kriter/sayı satırları bulunmaz; bu bilgiler `.meta.txt` içindedir.

## Çıktıların temizlenmesi

Uygulama her açılışta `index/` klasöründe eşleşen CSV'si olmayan `.meta.txt` dosyalarını ve değiştirilme zamanı 24 saatten eski `.part` geçici dosyalarını siler. Son 24 saat içindeki `.part` dosyalarına (çalışan bir işin çıktısı olabilir) ve CSV'lere dokunulmaz. CSV'ler kendiliğinden silinmez; artık çıktıları, yeni kalmış `.part` dosyalarını ve 0 baytlık `.csv` dosyalarını elle kaldırın:

```bash
rm index/*.csv index/*.meta.txt index/*.part
```

## Dikkat

- Uygulama varsayılan olarak yalnızca kendi bilgisayarında çalışır (`127.0.0.1`); başkalarının erişebilmesi için ağa açma. Uygulama kimlik doğrulaması içermez.
- CSV'de `=`, `+`, `-`, `@` ile başlayan hücreler `'` önekiyle yazılır; başka bir sisteme aktarırken bu karakteri kırp.
- POSIX'te CSV ve `.meta.txt` dosyaları `0600` izinle oluşturulur; `index/` klasörü `0700` yapılır ve izin bitleri doğrulanır, doğrulanamazsa uygulama hata verir. Windows'ta POSIX izinleri uygulanmaz.
