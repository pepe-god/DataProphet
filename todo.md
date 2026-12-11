# DataProphet — Durum

Kısa durum özeti; mimari ayrıntı `AGENTS.md`'de, kullanım `README.md`'de.

## Durum

- Ana uygulama `data` (8080), 101 uygulaması `old101` (8081); ikisi de NiceGUI, şema farklarıyla ayrı kalır.
- Ortak altyapı: havuz/config (`DatabaseProvider`), GUI iskeleti (`BaseApp`), akıtmalı arama (`iter_query`), CSV (`utils.write_csv`).
- Çıktılar `index/` içinde; açılışta yalnız yetim `.meta.txt` süpürülür. CSV elle silinir.
- 348 test (2 canlı atlama), coverage %99; CI tek coverage kapısı (%90) uygular.
- Açık görev yok.

## Doğrulama

```bash
uv run ruff check . && uv run ruff format --check . && uv run ty check src
uv run python -m unittest discover -s tests -t .
uv run python -m coverage run -m unittest discover -s tests -t .
uv run python -m coverage report --fail-under=90
```

## Tuzaklar

- `configparser` satır içi `#` yorumunu ayırmaz; yorumlar ayrı satırda olmalı.
- `adresv2.TC` `text`, `109m.TC` `varchar(20)`.
- `python src/main.py` çalışmaz; `uv run data` / `uv run python -m src` kullan.
- `src/config.ini` gitignored; temiz checkout için `cp src/config.ini.example src/config.ini`. Ortak değerler `[DEFAULT]`'tan miras alınır.
- Canlı testler yalnız `DP_TEST_TC` + ulaşılabilir `FULLDATA` ister (2 test).
