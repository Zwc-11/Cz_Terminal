from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[2]


def _check_exists(path: Path, errors: list[str]) -> None:
    if not path.exists():
        errors.append(f"missing_required_path: {path.as_posix()}")


def _check_readme(path: Path, warnings: list[str]) -> None:
    if not (path / "README.md").exists():
        warnings.append(f"missing_readme: {path.as_posix()}/README.md")


def _count_dirs(paths: Iterable[Path]) -> int:
    return sum(1 for p in paths if p.is_dir())


def _git_status_summary(root: Path) -> dict[str, int]:
    cmd = ["git", "status", "--short"]
    proc = subprocess.run(cmd, cwd=root, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        return {"error": 1, "modified": 0, "untracked": 0}
    modified = 0
    untracked = 0
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("??"):
            untracked += 1
        else:
            modified += 1
    return {"error": 0, "modified": modified, "untracked": untracked}


def main() -> int:
    errors: list[str] = []
    warnings: list[str] = []

    required_roots = [
        ROOT / "backend",
        ROOT / "frontend",
        ROOT / "Backtesting",
        ROOT / "MLtraining",
        ROOT / "tools",
        ROOT / "docs",
    ]
    for path in required_roots:
        _check_exists(path, errors)

    _check_readme(ROOT / "Backtesting", warnings)
    _check_readme(ROOT / "MLtraining" / "ms_sop21_logit_binance", warnings)

    generated_dirs = [
        ROOT / "Backtesting" / "results",
        ROOT / "MLtraining" / "ms_sop21_logit_binance" / "runs",
        ROOT / "Backtesting" / "strategies" / "explainable_microstructure" / "artifacts",
        ROOT / "Backtesting" / "strategies" / "nn_trading" / "artifacts",
        ROOT / "Backtesting" / "strategies" / "lasso_factor" / "artifacts",
    ]
    for path in generated_dirs:
        if not path.exists():
            warnings.append(f"missing_generated_dir: {path.as_posix()}")
            continue
        if not (path / ".gitignore").exists():
            warnings.append(f"missing_generated_gitignore: {path.as_posix()}/.gitignore")

    stray_venvs = [
        p
        for p in ROOT.rglob(".venv")
        if p.is_dir() and p.parent != ROOT
    ]
    if stray_venvs:
        warnings.append(f"nested_venvs_detected: {len(stray_venvs)}")

    backtesting_result_runs = _count_dirs((ROOT / "Backtesting" / "results").glob("*")) if (ROOT / "Backtesting" / "results").exists() else 0
    ml_run_dirs = _count_dirs((ROOT / "MLtraining" / "ms_sop21_logit_binance" / "runs").glob("*")) if (ROOT / "MLtraining" / "ms_sop21_logit_binance" / "runs").exists() else 0

    git_summary = _git_status_summary(ROOT)

    report = {
        "root": str(ROOT),
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "backtesting_result_run_dirs": backtesting_result_runs,
            "ml_run_dirs": ml_run_dirs,
            "nested_venv_dirs": len(stray_venvs),
            "git_modified_files": git_summary["modified"],
            "git_untracked_paths": git_summary["untracked"],
        },
    }

    print(json.dumps(report, indent=2))
    if errors:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
