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
TIMEOUT_SECONDS = 30.0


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


def _run_module(
    module: str, temp_root: Path, session: Path
) -> tuple[dict[str, int], list[tuple[str, int, str, str, str, str]]]:
    config = _write_config(temp_root, module, MODULE_TESTS[module])
    baseline = _run([str(COSMIC_RAY), "baseline", str(config)], cwd=temp_root)
    if baseline.returncode != 0:
        sys.stderr.write(baseline.stdout + baseline.stderr)
        raise SystemExit(f"{module}: baseline testleri başarısız")

    init = _run([str(COSMIC_RAY), "init", "--force", str(config), str(session)], cwd=temp_root)
    if init.returncode != 0:
        sys.stderr.write(init.stdout + init.stderr)
        raise SystemExit(f"{module}: cosmic-ray init başarısız")

    before, after = _filter_mutants(session, module)
    print(f"{module}: work_items {before} → {after} (filtrelenen {before - after})")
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
    return counts, survivors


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
        default=min(os.cpu_count() or 2, 8),
        help="aynı anda çalışacak modül sayısı (varsayılan: çekirdek sayısı, en fazla 8)",
    )
    args = parser.parse_args()

    if not COSMIC_RAY.exists():
        raise SystemExit(f"cosmic-ray bulunamadı: {COSMIC_RAY}")

    modules = args.module or list(MODULE_TESTS)
    totals: dict[str, int] = {}
    module_counts: dict[str, dict[str, int]] = {}
    all_survivors: list[tuple[str, int, str, str, str, str]] = []
    temp_roots: list[Path] = []
    max_workers = max(1, min(args.jobs, len(modules)))

    def run_one(
        module: str,
        temp_root: Path,
    ) -> tuple[str, dict[str, int], list[tuple[str, int, str, str, str, str]]]:
        _prepare_tree(temp_root)
        session = temp_root / f"{module.replace('/', '_')}.sqlite"
        counts, survivors = _run_module(module, temp_root, session)
        return module, counts, survivors

    try:
        for _ in modules:
            temp_roots.append(Path(tempfile.mkdtemp(prefix="dataprophet-mut-")))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(run_one, module, temp_root): module
                for module, temp_root in zip(modules, temp_roots, strict=True)
            }
            try:
                for future in as_completed(futures):
                    module, counts, survivors = future.result()
                    module_counts[module] = counts
                    all_survivors.extend(survivors)
                    for outcome, count in counts.items():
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
