# DataProphet — Durum

Biçim: açık görev `- [ ] #<n> <konu>`, biten görev `- [x] ...`. Her görevde `- kabul:` ve `- bağımlı:`, biteninde `- kanıt:`. Madde silinmez, işaretlenir. Bu dosya özet amaçlıdır; ayrıntılı geçiş kaydı temizlendi.

## Durum

- Tüm görevler #1–#81 (#55b–#55d dâhil) tamamlandı. Açık görev yok.
- Ana uygulama `data` (8080), 101 uygulaması `old101` (8081); ikisi de NiceGUI.
- 401 test, 2 canlı DB atlama; coverage %98 (1314 stmt / 358 branch). CI: %90 kapsam + %85 mutasyon; yerel mutasyon %89.5.
- `README.md` son kullanıcı için kısa; `AGENTS.md` mimari/developer rehberi.

## Tamamlanan katmanlar

| Aralık | Kapsam |
|---|---|
| #1–#31 | config doğrulama, akıtmalı arama, havuz yarışı, testler, Python 3.15, CI, coverage, mutasyon altyapısı |
| #32–#54 | mutasyon kapısı, CI sertleştirme, yerel MariaDB, dağıtım/.gitignore hijyeni |
| #55–#66 | 101'in NiceGUI'ye geçişi, istemci başına durum, DRY, PII/CSV güvenliği, GSM tek kaynağı |
| #67–#77 | docs gate, Enter/arama, 101 korumaları, QA kapıları, test helper sadeleştirmesi |
| #78–#81 | 101 akıtmalı arama, çıktı ömrü, `IN` parçalama, QA doğrulaması |

## Geliştirme turu (#78–#81)

- [x] #78 101 aramasında `LIMIT/OFFSET` sayfalamasını kaldır, tek sorgulu akıtmaya geç.
  - kabul:tek `execute`, `OFFSET` yok, sınır SQL `LIMIT` ile, sonuç EOF'a kadar tüketilir; Yinelenen TC'ler kaybolmaz.
  - bağımlı: yok.
  - kanıt: `EXPLAIN` OFFSET tam tarama (4.6→6.1 sn), `id` keyset 54.9 sn (veri ADI'ye sıralı); canlı DB'de 5 kayıt 0.00 sn; `tests/test_old101.py` 53 test.
- [x] #79 `index/` çıktı ömrü: yetim `.meta.txt` temizliği ve isteğe bağlı TTL.
  - kabul: açılışta yetim meta silinir; `DATAPROPHET_INDEX_TTL_DAYS` kapalıyken CSV korunur, açıkken CSV+meta birlikte silinir.
  - bağımlı: yok.
  - kanıt: `tests/test_paths.py`, `tests/test_utils.py`, `tests/test_gui.py`; README bölümü; 6 yetim dosya temizlendi.
- [x] #80 Aile ağacı `IN(...)` listelerini 500'lik parçalara böl, TC'leri tekilleştir.
  - kabul: 503 TC → 500+3 parametre; sonuç gruplaması ve GSM/adres eşlemesi korunur.
  - bağımlı: yok.
  - kanıt: `tests/test_family.py`; gerçek veride ebeveyn başına çocuk ~30 (uç değerler 560/4586), 500 güvenli parça boyutu.
- [x] #81 Tüm QA kapılarını yeni kodla yeniden çalıştır; inceleme bulgularını temizle.
  - kabul: ruff/format/ty/docs_check temiz, unittest 401 (2 skip), coverage %98 (iki kapı), mutasyon ≥%85.
  - bağımlı: #78, #79, #80.
  - kanıt: yerel mutasyon %89.5; `uv lock --check` ve tam CI sırası. İnceleme düzeltmeleri: `tests/test_old101.py` içindeki `app.run()` artık `cleanup_index`'i taklit ediyor (testler gerçek `index/` dosyalarını silemiyor); `cleanup_index()` boş CSV adlı `.meta.txt` için `with_name()` hatası vermiyor; 101 akıtmasında `cursor.close()` hatası asıl CSV/sorgu hatasını maskelemiyor (canlı repro: `OSError` yerine `InternalError` geliyordu).

## Mevcut mimari

- `BaseApp` istemci başına durum taşır (`_busy`, `_confirming`, `_active_jobs`, `_closed`); `DataProphetApp` ana UI, `Old101App` 101 UI.
- `BaseService` -> `SearchService` (`109m`, `LIMIT %s`, akıtmalı CSV/meta), `FamilyService` (`109m` + `adresv2` + `140gsm`, cache/toplu detaylar), `GsmStore`.
- `DatabaseProvider` `(config_path, section)` havuzları; `src/utils.py` CSV/meta/0600/maskeleme/yardımcılar.
- `Old101Service` işlem başına raw bağlantı; `OLD101` yoksa `DATABASE`'a düşer.
- Ayrıntı ve komutlar `AGENTS.md`'de.

## Tuzaklar

- `configparser` satır içi `#` yorumunu ayırmaz; örnekte yorumlar ayrı satırda.
- `adresv2.TC` `text`, `109m.TC` `varchar(20)`.
- `python src/main.py` çalışmaz; `uv run data` / `uv run python -m src` kullan.
- TC uzunluk dağılımı ölçülmedi (108M satırda uzun sorgu).
- `grep -q` + `set -o pipefail` hata maskesi olabilir; kabul komutlarını temiz kabukta çalıştır.
- `src/config.ini` gitignored; temiz checkout için `cp src/config.ini.example src/config.ini`. Testler dosyanın varlığını zorunlu kılmaz, yalnızca uygulama açılışında gerekir.
- Canlı testler `DP_TEST_TC` + `DP_TEST_MOTHER_TC` + `DP_TEST_SECOND_TC` ve ulaşılabilir `FULLDATA` ister; yalnız `TestSearchLive` canlıdır, `DP_TEST_TC` gerçekten kullanılan tek değişken.

## Açık kararlar

| Karar | Durum |
|---|---|
| D1 | `src/old101/` NiceGUI, `OLD101`/`101m`, 8081. |
| D2 | `Person` alanları `TC`, `ANNETC`; etiketler Türkçe. |
| D3 | Çıktılar proje kökünde `index/`, tek `INDEX_DIR`. |

## Doğrulama

```bash
uv run ruff check . && uv run ruff format --check . && uv run ty check src
uv run python dev/scripts/docs_check.py
uv run python -m unittest discover -s tests -t .
uv run python -m coverage run -m unittest discover -s tests -t .
uv run python -m coverage report --fail-under=90
uv run python -m coverage report --fail-under=90 --include='src/services/*,src/gui.py,src/old101/*'
uv run python dev/scripts/mutation.py --threshold 85
```

- Mevcut: 382 test OK (2 skip), ruff/format/ty/docs_check temiz.
- `todo.md` bu özet; eski detaylı geçiş kaydı kaldırıldı.
