# Repository Guidelines

## Project Overview

DataProphet is a NiceGUI web app for personal-record lookup. It queries MySQL/MariaDB (`109m` population, `101m` legacy, `140gsm`, `adresv2`) and exports results to CSV. Two GUI apps share one package: `src/main.py` (active DataProphet) and `src/old101/` (101 app, both NiceGUI, port 8080/8081). GPL-3.0, Python 3.15, uv-managed.

## Architecture & Data Flow

- Entry: `src/main.py:main()` → logging setup → `DataProphetApp().run()` (`src/gui.py`) → `ui.run(root=app.build, port=8080)`.
- GUI flow: `SEARCH_FIELDS_MAP` maps Turkish labels to DB columns. Async handlers `_on_search_click` / `_on_family_click` guard `_busy`, confirm wildcard/unlimited searches via `Dialogs`, increment `_active_jobs`, and await `run.io_bound` jobs (`_run_search` / `_run_family`). No `root.after` or `ThreadPoolExecutor`: await resumes on the UI event loop. `_finish_job()` calls `_set_idle()` on the last job; `destroy()` (registered via `app.on_shutdown`) sets `_closed` and calls `DatabaseProvider.closeall()`.
- Service layer (`src/services/`): `BaseService` provides `_get_connection`, `execute_query`, `iter_query` (unbuffered cursor, `fetchmany(5000)`), `save_to_csv` (0600 create, sidecar metadata, cleanup on `BaseException`) and `_write_metadata` (`key<TAB>value` lines). `SearchService.search()` whitelists keys against `DB_FIELDS_LIST`, escapes LIKE meta, streams rows to `index/search_*.csv`, writes masked criteria + count + duration to `.meta.txt`, returns `(path, count, duration)`. `FamilyService.generate_tree()` composes `Person` records from three DB sections with `_person_cache` and batched address/GSM fetches, then writes `index/<AD>_<SOYAD>.csv`.
- DB layer (`src/database.py`): `DatabaseProvider` caches pools by `(config_path, section)` behind double-checked locks; `DATAPROPHET_CONFIG` overrides the default `src/config.ini` and closes pools for the old path. `_close_pool()` prefers `closeall()`, falls back to `_remove_connections()` (real `mysql-connector` lacks `closeall()`).
- 101 path: `src/old101/service.py` opens raw `mysql.connector` connections to `101m`/`140gsm` per operation and builds CSVs; `src/old101/ui.py` hosts the NiceGUI tabs on port 8081. It reuses `build_query_condition`, `like_param` and output utilities from the shared layer; no Tk code remains.

Data flow: GUI entry → service → pooled DB connection → batched cursor → CSV + `.meta.txt` in `index/` → browser notification shows path.

## Key Directories

- `src/` — only package; `src/services/` — DB-facing services; `src/paths.py` — `CONFIG_PATH` / `INDEX_DIR` / `ensure_index_dir()`.
- `tests/` — stdlib `unittest`, one module per source area.
- `scripts/` — local MariaDB lifecycle and mutation-test harness.
- `index/` — gitignored CSV output; `.github/workflows/ci.yml` — CI gates.

## Development Commands

```bash
uv sync                                          # install after pyproject.toml changes
uv run data                                      # main GUI: http://localhost:8080 (src.main:main)
uv run old101                                    # 101 GUI: http://localhost:8081 (src.old101:main)
uv run python -m src                             # alternative entry point
uv run ruff check .                              # lint
uv run ruff format --check .                     # format check
uv run ty check src                              # type check (src only; CI scope)
uv run python -m unittest discover -s tests -t .
uv run python -m coverage run -m unittest discover -s tests -t .
uv run python -m coverage report --fail-under=90
uv run python scripts/mutation.py --threshold 85
uv run python scripts/mutation.py --module src/services/search.py --show-survivors
./scripts/mariadb-local.sh start                 # local DB on port 3307
```

Never run `python src/main.py` (relative imports); always use `uv run`.

## Code Conventions & Common Patterns

- Formatting/lint: ruff, `line-length = 100`, rules `E,F,I,UP,B,SIM`. Comments and docstrings mostly Turkish; identifiers English (`snake_case` functions, `UPPER_SNAKE` constants, PascalCase classes), GUI labels Turkish. All intra-package imports relative (`from .utils import ...`).
- SQL: values always bound with `%s`; field names whitelisted (`DB_FIELDS_LIST`), never user-supplied SQL fragments. Reuse `build_query_condition()` and `like_param()`; LIKE clauses carry `ESCAPE '\'`. Unknown search keys raise `ValueError` in `SearchService.search()`.
- Errors: `QueryError` for connection/query failures, `ConfigError` for bad config, `ValueError` for invalid input. `_raise_query_error()` logs then raises with `from exc`. GUI strips `Sorgu:` from `QueryError` before showing a notification. Workers catch `Exception` and always release job state in `finally`.
- Async/state: `_busy` blocks duplicate clicks (including Enter in the TC field) and is cleared in `_set_idle()`; `_active_jobs` delays idle until the last job finishes; `_closed` blocks post-shutdown notifications. Pools use class-level locks; output names use atomic `unique_path()` (`O_CREAT|O_EXCL`, `_2`, `_3`, …). Unit tests use fakes/Mocks, never a live DB.
- Dependency injection: GUI owns services (`self.search_service`, `family_service_factory`); tests inject `Mock()`, a `Dialogs` fake and an inline `io_runner`. `DatabaseProvider` class state must be saved/restored in tests that touch it.
- PII hygiene: `mask_tc()` in logs, `csv_cell()` neutralizes `= + - @` CSV formulas, files created `0600`, `index/` `0700`, metadata sidecars mask criteria.

## Important Files

- `src/main.py`, `src/__main__.py`, `src/old101/__init__.py` — entry points.
- `src/gui.py` — `DataProphetApp`, UI state and worker bridge.
- `src/database.py` — `DatabaseProvider`, `ConfigError`, pool/cache lifecycle.
- `src/services/base.py` — `BaseService`, `QueryError`, `build_query_condition`, `like_param`.
- `src/services/search.py`, `src/services/family.py` — search and family-tree pipelines.
- `src/models.py` — `DB_FIELDS_LIST`, `SEARCH_FIELDS_MAP`, `Person`.
- `src/utils.py` — `mask_tc`, `csv_cell`, `restrict_file`, `unique_path`, `is_valid_tc`.
- `src/paths.py` — `CONFIG_PATH`, `INDEX_DIR`.
- `src/config.ini.example` — copy to `src/config.ini` (gitignored), then `chmod 600`.
- `pyproject.toml`, `uv.lock`, `.python-version`, `.github/workflows/ci.yml`, `README.md`, `todo.md` (delivery plan, 54/54 complete).

## Runtime/Tooling Preferences

- Python `>=3.15` (`.python-version` = `3.15`); uv is the only supported package manager. CI uses `uv lock --check` and `uv sync --frozen`.
- Hatchling wheel builds `packages = ["src"]`; console scripts: `data`, `old101`. No new runtime dependencies without updating `uv.lock`.
- Env overrides: `DATAPROPHET_CONFIG` (config path), `DP_TEST_TC` / `DP_TEST_MOTHER_TC` / `DP_TEST_SECOND_TC` (live tests), `MARIADB_DATADIR` / `MARIADB_PORT` (local server).
- Config sections: `DATABASE`, `FULLDATA`, `GSMDATA`, `ADRESSDATA`, `OLD101`; sample port `3307`. `OLD101` points at `101m` (falls back to `DATABASE` when absent).

## Testing & QA

- Framework: stdlib `unittest`; discovery via `uv run python -m unittest discover -s tests -t .`. No pytest.
- Isolation: `tests/test_gui.py` and `tests/test_old101.py` supply fakes for dialogs, IoRunner and services; DB tests reset `DatabaseProvider` class state and point `DATAPROPHET_CONFIG` at temp files.
- Live tests: `tests/__init__.py::_live_ready()` requires reachable DB **and** all three `DP_TEST_*` env vars; otherwise `@unittest.skipUnless(_DB_UP, ...)` skips them. Never commit real TC values.
- Coverage: branch coverage over `src`, excluding `src/main.py`, `src/__main__.py`, `src/old101/ui.py`, `src/old101/__init__.py`; CI fails below 90%.
- Mutation: `scripts/mutation.py` runs cosmic-ray in a temporary copy; `MODULE_TESTS` maps source modules to focused test modules, GUI mutates behavior handlers only. Default/CI threshold 85%; incomplete `work_results` or score below threshold exits 1.
- CI order: lock check → frozen sync → ruff check → ruff format check → `ty check src` → coverage → mutation; job timeout 20 min, same-ref runs cancelled.
