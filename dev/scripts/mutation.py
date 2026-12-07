#!/usr/bin/env python3
"""Hedefli mutasyon testi: cosmic-ray'i geçici bir kopyada çalıştırır.

Gerçek ağaç hiç değişmez; her modül kendi oturumunda yalnız ilgili test
modülleriyle koşar. Anotasyonlardaki `|` (PEP 604) mutantları davranış
değiştirmediği için eşdeğer sayılır ve skordan çıkarılır.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
COSMIC_RAY = Path(sys.executable).with_name("cosmic-ray")

MODULE_TESTS: dict[str, list[str]] = {
    "src/utils.py": ["tests.test_utils"],
    "src/models.py": ["tests.test_models"],
    "src/paths.py": ["tests.test_paths"],
    "src/database.py": ["tests.test_database"],
    "src/services/base.py": ["tests.test_services", "tests.test_search"],
    "src/services/search.py": ["tests.test_search"],
    "src/services/family.py": ["tests.test_family"],
    "src/services/gsm.py": ["tests.test_gsm"],
    "src/gui.py": ["tests.test_gui"],
    "src/old101/ui.py": ["tests.test_old101"],
}

# GUI'de yalnız davranış taşıyan işleyiciler mutate edilir; yerleşim kodu
# (stilller, widget kurulumu) mutasyon skoruna katılmaz.
MODULE_FUNCTIONS: dict[str, set[str]] = {
    "src/gui.py": {
        "_set_busy",
        "_set_idle",
        "_begin_confirm",
        "_release_confirm",
        "_begin_job",
        "_finish_job",
        "_notify",
        "_on_search_click",
        "_on_family_click",
        "_requested_limit",
        "_hide_csv_link",
        "_offer_csv",
        "_run_search",
        "_run_family",
        "run",
        "destroy",
    },
    "src/old101/ui.py": {
        "_requested_limit",
        "_on_family_click",
        "_on_search_click",
        "_run_family",
        "_run_search",
        "_new_client_app",
        "main",
    },
}

ANNOTATION_OPERATOR_PREFIX = "core/ReplaceBinaryOperator_BitOr_"
# En yavaş test modülü ~1.5s; 8s gerçek zaman aşımını ayırt eder, 30s gibi uzun
# bir bekleme yalnızca sonsuz döngüye giren mutantları dakikalarca sürükler.
TIMEOUT_SECONDS = 8.0
# Her cosmic-ray oturumu tek işçiyle sırayla çalışır; oturumları work_item
# şartlarına bölüp paralel koşmak toplam süreyi cpu sayısıyla ölçekler.
SHARD_SIZE = 10


def _run(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )


def _prepare_tree(temp_root: Path) -> None:
    """Yalnız kaynak ve testleri kopyala; db/index/venv taşınmaz."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")
    for name in ("src", "tests"):
        shutil.copytree(PROJECT_ROOT / name, temp_root / name, ignore=ignore)


def _write_config(temp_root: Path, module: str, tests: list[str]) -> Path:
    test_command = " ".join([sys.executable, "-m", "unittest", *tests])
    config = (
        "[cosmic-ray]\n"
        f'module-path = "{module}"\n'
        f"timeout = {TIMEOUT_SECONDS}\n"
        f"test-command = {json.dumps(test_command)}\n"
        "\n"
        "[cosmic-ray.distributor]\n"
        'name = "local"\n'
    )
    path = temp_root / "cosmic-ray.toml"
    path.write_text(config, encoding="utf-8")
    return path


def _filter_mutants(session: Path, module: str) -> tuple[int, int]:
    con = sqlite3.connect(session)
    try:
        before = int(con.execute("SELECT COUNT(*) FROM work_items").fetchone()[0])
        allowed = MODULE_FUNCTIONS.get(module)
        if allowed:
            placeholders = ", ".join("?" for _ in allowed)
            con.execute(
                "DELETE FROM work_items WHERE job_id IN ("
                "SELECT job_id FROM mutation_specs "
                f"WHERE module_path = ? AND definition_name NOT IN ({placeholders}))",
                (module, *sorted(allowed)),
            )
        con.execute(
            "DELETE FROM work_items WHERE job_id IN ("
            "SELECT job_id FROM mutation_specs WHERE operator_name LIKE ?)",
            (f"{ANNOTATION_OPERATOR_PREFIX}%",),
        )
        con.commit()
        after = int(con.execute("SELECT COUNT(*) FROM work_items").fetchone()[0])
        return before, after
    finally:
        con.close()


def _job_ids(session: Path) -> list[str]:
    con = sqlite3.connect(session)
    try:
        return [str(row[0]) for row in con.execute("SELECT job_id FROM work_items ORDER BY job_id")]
    finally:
        con.close()


def _keep_jobs(session: Path, job_ids: list[str]) -> None:
    """Kopyalanan oturumu yalnızca bu shard'a ait work_item'larla sınırlar."""
    placeholders = ", ".join("?" for _ in job_ids)
    con = sqlite3.connect(session)
    try:
        con.execute(f"DELETE FROM work_items WHERE job_id NOT IN ({placeholders})", job_ids)
        con.commit()
    finally:
        con.close()


def _shards(job_ids: list[str]) -> list[list[str]]:
    """Yuvarlak dağıtımla shard'lar oluşturur; timeout mutantları bir yere yığılmaz."""
    count = max(1, (len(job_ids) + SHARD_SIZE - 1) // SHARD_SIZE)
    result: list[list[str]] = [[] for _ in range(count)]
    for index, job_id in enumerate(job_ids):
        result[index % count].append(job_id)
    return result


def _collect(
    session: Path,
) -> tuple[list[tuple[str, str, str]], list[tuple[str, int, str, str, str, str]]]:
    con = sqlite3.connect(session)
    try:
        rows = con.execute(
            "SELECT r.job_id, m.module_path, lower(r.test_outcome), lower(r.worker_outcome), "
            "m.start_pos_row, m.operator_name, m.definition_name, r.diff, r.output "
            "FROM work_results r JOIN mutation_specs m ON m.job_id = r.job_id"
        ).fetchall()
    finally:
        con.close()
    outcomes: list[tuple[str, str, str]] = []
    survivors: list[tuple[str, int, str, str, str, str]] = []
    for (
        job_id,
        module,
        test_outcome,
        worker_outcome,
        row,
        operator,
        definition,
        diff,
        output,
    ) in rows:
        output_text = str(output or "").strip()
        test_outcome = str(test_outcome or "")
        first_line = output_text.splitlines()[0].strip().lower() if output_text else ""
        outcome = (
            "timeout" if test_outcome == "killed" and first_line == "timeout" else test_outcome
        )
        if not outcome:
            outcome = str(worker_outcome or "unknown")
        reason = f"{outcome}: {output_text[:300]}" if output_text else outcome
        outcomes.append((str(job_id), str(module), outcome))
        if outcome != "killed":
            survivors.append(
                (str(module), int(row), str(operator), str(definition), str(diff or ""), reason)
            )
    return outcomes, survivors


def _score(counts: dict[str, int]) -> float:
    """Yalnız öldürülen mutantlar geçer; boş/eksik sonuç sıfır skordur."""
    relevant = sum(counts.values())
    return 100.0 * counts.get("killed", 0) / relevant if relevant else 0.0


def _prepare_module(module: str, temp_root: Path) -> tuple[Path, Path, list[str]]:
    """Modülün oturumunu kurar, mutantları filtreler ve job_id'leri döndürür."""
    _prepare_tree(temp_root)
    config = _write_config(temp_root, module, MODULE_TESTS[module])
    baseline = _run([str(COSMIC_RAY), "baseline", str(config)], cwd=temp_root)
    if baseline.returncode != 0:
        sys.stderr.write(baseline.stdout + baseline.stderr)
        raise SystemExit(f"{module}: baseline testleri başarısız")

    session = temp_root / f"{module.replace('/', '_')}.sqlite"
    init = _run([str(COSMIC_RAY), "init", "--force", str(config), str(session)], cwd=temp_root)
    if init.returncode != 0:
        sys.stderr.write(init.stdout + init.stderr)
        raise SystemExit(f"{module}: cosmic-ray init başarısız")

    before, after = _filter_mutants(session, module)
    print(f"{module}: work_items {before} → {after} (filtrelenen {before - after})")
    return config, session, _job_ids(session)


def _run_task(
    module: str, temp_root: Path, config: Path, session: Path
) -> tuple[str, dict[str, int], list[tuple[str, int, str, str, str, str]]]:
    """Tek bir shard'ı koşar ve sonuç kümesini doğrular."""
    result = _run([str(COSMIC_RAY), "exec", str(config), str(session)], cwd=temp_root)
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"{module}: cosmic-ray exec başarısız")

    outcomes, survivors = _collect(session)
    con = sqlite3.connect(session)
    try:
        expected = {row[0] for row in con.execute("SELECT job_id FROM work_items")}
    finally:
        con.close()
    actual = {job_id for job_id, _, _ in outcomes}
    if actual != expected:
        raise SystemExit(
            f"{module}: work_results/work_items job_id kümesi uyuşmuyor "
            f"({len(actual)}/{len(expected)}; eksik {len(expected - actual)}, "
            f"fazla {len(actual - expected)}) — eksik sonuç"
        )
    counts: dict[str, int] = {}
    for _, _, outcome in outcomes:
        counts[outcome] = counts.get(outcome, 0) + 1
    return module, counts, survivors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--module",
        action="append",
        choices=sorted(MODULE_TESTS),
        help="yalnız bu modülü çalıştır (birden fazla verilebilir)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=85.0,
        help="asgari mutasyon skoru (yüzde); altında exit=1",
    )
    parser.add_argument("--keep", action="store_true", help="geçici kopyayı silme")
    parser.add_argument(
        "--show-survivors",
        action="store_true",
        help="öldürülmeyen mutantların (survived/timeout/incompetent) konum, diff ve nedeni",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=min(os.cpu_count() or 2, 16),
        help="aynı anda çalışacak shard sayısı (varsayılan: çekirdek sayısı, en fazla 16)",
    )
    args = parser.parse_args()

    if not COSMIC_RAY.exists():
        raise SystemExit(f"cosmic-ray bulunamadı: {COSMIC_RAY}")

    modules = args.module or list(MODULE_TESTS)
    totals: dict[str, int] = {}
    module_counts: dict[str, dict[str, int]] = {}
    all_survivors: list[tuple[str, int, str, str, str, str]] = []
    temp_roots: list[Path] = []
    max_workers = max(1, args.jobs)

    try:
        prepared: list[tuple[str, Path, Path, Path, list[str]]] = []
        for module in modules:
            temp_root = Path(tempfile.mkdtemp(prefix="dataprophet-mut-"))
            temp_roots.append(temp_root)
            config, session, job_ids = _prepare_module(module, temp_root)
            if job_ids:
                prepared.append((module, temp_root, config, session, job_ids))

        tasks: list[tuple[str, Path, Path, Path]] = []
        for module, temp_root, config, session, job_ids in prepared:
            shards = _shards(job_ids)
            for index, shard_ids in enumerate(shards):
                if index == 0 and len(shards) == 1:
                    tasks.append((module, temp_root, config, session))
                    continue
                shard_root = Path(tempfile.mkdtemp(prefix="dataprophet-mut-"))
                temp_roots.append(shard_root)
                _prepare_tree(shard_root)
                shard_session = shard_root / f"shard_{index}.sqlite"
                shutil.copy2(session, shard_session)
                _keep_jobs(shard_session, shard_ids)
                shard_config = _write_config(shard_root, module, MODULE_TESTS[module])
                tasks.append((module, shard_root, shard_config, shard_session))

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(_run_task, module, root, config, session): module
                for module, root, config, session in tasks
            }
            try:
                for future in as_completed(futures):
                    module, counts, survivors = future.result()
                    per_module = module_counts.setdefault(module, {})
                    all_survivors.extend(survivors)
                    for outcome, count in counts.items():
                        per_module[outcome] = per_module.get(outcome, 0) + count
                        totals[outcome] = totals.get(outcome, 0) + count
            except BaseException:
                for future in futures:
                    future.cancel()
                pool.shutdown(wait=False, cancel_futures=True)
                raise
    finally:
        if args.keep:
            for temp_root in temp_roots:
                print(f"geçici kopya: {temp_root}")
        else:
            for temp_root in temp_roots:
                shutil.rmtree(temp_root, ignore_errors=True)
    print()
    print(
        f"{'modül':<28} {'öldürülen':>9} {'hayatta':>8} "
        f"{'zaman aşımı':>11} {'geçersiz':>8} {'skor':>7}"
    )
    for module in modules:
        counts = module_counts.get(module, {})
        print(
            f"{module:<28} {counts.get('killed', 0):>9} "
            f"{counts.get('survived', 0):>8} {counts.get('timeout', 0):>11} "
            f"{counts.get('incompetent', 0):>8} {_score(counts):>6.1f}%"
        )
    total_score = _score(totals)
    print(
        f"{'TOPLAM':<28} {totals.get('killed', 0):>9} "
        f"{totals.get('survived', 0):>8} {totals.get('timeout', 0):>11} "
        f"{totals.get('incompetent', 0):>8} {total_score:>6.1f}%"
    )
    if args.show_survivors and all_survivors:
        print("\nÖldürülmeyen mutantlar (survived/timeout/incompetent):")
        for module, row, operator, definition, diff, reason in all_survivors:
            print(f"  {module}:{row} {definition} [{operator}] — {reason.splitlines()[0]}")
            for line in diff.splitlines():
                if line.startswith(("+++", "---")):
                    continue
                if line.startswith(("+", "-")):
                    print(f"    {line}")
    print(f"eşik: {args.threshold:.1f}% — {'GEÇTİ' if total_score >= args.threshold else 'KALDI'}")
    return 0 if total_score >= args.threshold else 1


if __name__ == "__main__":
    raise SystemExit(main())
