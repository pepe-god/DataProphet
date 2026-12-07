# DataProphet — Durum

Biçim: açık görev `- [ ] #<n> <konu>`, biten görev `- [x] ...`. Her görevde `- kabul:` ve `- bağımlı:`, biteninde `- kanıt:`. Madde silinmez, işaretlenir. Bu dosya özet amaçlıdır; ayrıntılı geçiş kaydı temizlendi.

## Durum

- Tüm görevler #1–#77 (#55b–#55d dâhil) tamamlandı. Açık görev yok.
- Ana uygulama `data` (8080), 101 uygulaması `old101` (8081); ikisi de NiceGUI.
- 382 test, 2 canlı DB atlama; coverage %98 (1238 stmt / 326 branch). CI: %90 kapsam + %85 mutasyon.
- `README.md` son kullanıcı için kısa; `AGENTS.md` mimari/developer rehberi.

## Tamamlanan katmanlar

| Aralık | Kapsam |
|---|---|
| #1–#31 | config doğrulama, akıtmalı arama, havuz yarışı, testler, Python 3.15, CI, coverage, mutasyon altyapısı |
| #32–#54 | mutasyon kapısı, CI sertleştirme, yerel MariaDB, dağıtım/.gitignore hijyeni |
| #55–#66 | 101'in NiceGUI'ye geçişi, istemci başına durum, DRY, PII/CSV güvenliği, GSM tek kaynağı |
| #67–#77 | docs gate, Enter/arama, 101 korumaları, QA kapıları, test helper sadeleştirmesi |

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
