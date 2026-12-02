"""
Runs the whole ETL in the right order, from the raw SQL dump to the dashboards' data.

    Bronze (public, the SQL dump)
      -> Silver  : profiling, rule cleaning, AI matching / classification / enrichment, DQ checks
      -> Gold    : dbt build (models + tests)
      -> Engines : pricing, customers, treasury, forecasting, executive (+ English texts)
      -> Report  : docs/data_quality_report.html

Usage (from D:\\project4, with the venv active, Docker + Ollama running):
    python run_all.py               everything
    python run_all.py --skip-ai     reuse the saved silver AI results (matching, classification, enrichment)
    python run_all.py --from dbt    start from a given step (after fixing a failure)
    python run_all.py --list        show the steps

Stops at the first failing step and says which one. Every run is logged to docs/run_log.txt.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "docs" / "run_log.txt"

# (name, folder, command, skippable with --skip-ai)
# Skippable = AI work whose results are saved in silver and not rewritten by later steps.
# brief_english / translate_columns are NOT skippable: executive.py and customers.py rewrite
# their tables on every run, so the English texts must be produced again.
STEPS = [
    ("profiling",          "pipeline",    ["profiling.py"],               False),
    ("rule_cleaning",      "pipeline",    ["rule_cleaning.py"],           False),
    ("product_matching",   "pipeline",    ["product_matching.py"],        True),
    ("product_matching_b", "pipeline",    ["product_matching_batch.py"],  True),
    ("dq_checks",          "pipeline",    ["data_quality_checks.py"],     False),
    ("match_evaluation",   "pipeline",    ["match_evaluation.py"],        False),
    ("text_classification", "pipeline",   ["text_classification.py"],     True),
    ("customer_enrichment", "pipeline",   ["customer_enrichment.py"],     True),
    ("dbt",                "dbt_project", ["dbt", "build", "--profiles-dir", "."], False),
    ("pricing",            "analytics",   ["pricing.py"],                 False),
    ("customers",          "analytics",   ["customers.py"],               False),
    ("treasury",           "analytics",   ["treasury.py"],                False),
    ("forecasting",        "analytics",   ["forecasting.py"],             False),
    ("executive",          "analytics",   ["executive.py"],               False),
    ("anonymize_texts",    "analytics",   ["anonymize_texts.py"],         False),
    ("brief_english",      "analytics",   ["brief_english.py"],           False),
    ("translate_columns",  "analytics",   ["translate_columns.py"],       False),
    ("dq_report",          "analytics",   ["dq_report.py"],               False),
]


def command_for(cmd: list) -> list:
    if cmd[0].endswith(".py"):
        return [sys.executable, *cmd]
    exe = shutil.which(cmd[0])
    if not exe:
        raise FileNotFoundError(f"'{cmd[0]}' not found. Activate the venv first (venv\\Scripts\\activate).")
    return [exe, *cmd[1:]]


def log(line: str):
    print(line)
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    parser = argparse.ArgumentParser(description="Run the Project 4 ETL end to end.")
    parser.add_argument("--skip-ai", action="store_true", help="skip AI-only steps and reuse their saved results")
    parser.add_argument("--from", dest="start", help="start from this step name")
    parser.add_argument("--list", action="store_true", help="list the steps and exit")
    args = parser.parse_args()

    names = [s[0] for s in STEPS]
    if args.list:
        for i, (name, folder, cmd, ai) in enumerate(STEPS, 1):
            print(f"{i:>2}. {name:<20} {folder}/{' '.join(cmd)}{'   [AI]' if ai else ''}")
        return
    if args.start and args.start not in names:
        sys.exit(f"Unknown step '{args.start}'. Use --list to see the names.")

    steps = STEPS[names.index(args.start):] if args.start else STEPS
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}  # Arabic output on Windows

    log(f"\n=== Run started {datetime.now():%Y-%m-%d %H:%M:%S} "
        f"({'skip AI' if args.skip_ai else 'full'}{', from ' + args.start if args.start else ''}) ===")
    summary, started_all = [], time.time()
    for name, folder, cmd, ai in steps:
        if ai and args.skip_ai:
            summary.append((name, "skipped", 0.0))
            log(f"--- {name}: skipped (AI step, saved results reused)")
            continue
        log(f"--- {name}: {folder}/{' '.join(cmd)}")
        started = time.time()
        try:
            code = subprocess.run(command_for(cmd), cwd=ROOT / folder, env=env).returncode
        except FileNotFoundError as exc:
            log(f"!!! {name}: {exc}")
            code = 1
        seconds = time.time() - started
        summary.append((name, "ok" if code == 0 else f"FAILED ({code})", seconds))
        if code != 0:
            log(f"!!! {name} failed after {seconds:.0f}s. Fix it, then resume with:  python run_all.py --from {name}")
            break

    log("\nStep                  Status        Time")
    for name, status, seconds in summary:
        log(f"{name:<21} {status:<13} {seconds:>6.0f}s")
    log(f"Total: {(time.time() - started_all) / 60:.1f} min")
    if any(s.startswith("FAILED") for _, s, _ in summary):
        sys.exit(1)


if __name__ == "__main__":
    main()