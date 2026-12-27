#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""AC2 verifier for independent alternative valid implementation (solution/alt_impl.patch)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    src_env = Path(os.environ.get("HARBOR_ENV_DIR", "/workspace/environment")).resolve()
    pyproject = Path("/workspace/pyproject.toml")
    patch_path = Path("/solution/alt_impl.patch")
    tests_dir = Path("/tests")

    with tempfile.TemporaryDirectory(prefix="ch17308_alt_") as td:
        work = Path(td)
        shutil.copytree(src_env, work / "environment")
        shutil.copy2(pyproject, work / "pyproject.toml")

        apply_proc = subprocess.run(
            ["patch", "-p1", "--forward", "--batch"],
            input=patch_path.read_text(encoding="utf-8"),
            cwd=str(work),
            capture_output=True,
            text=True,
            check=False,
        )
        print(apply_proc.stdout.strip())
        if apply_proc.returncode != 0:
            sys.stderr.write(apply_proc.stderr)
            return apply_proc.returncode

        ruff_proc = subprocess.run(
            ["ruff", "check", "--config", str(work / "pyproject.toml"), str(work / "environment")],
            capture_output=True,
            text=True,
            check=False,
        )
        print("ruff check:", ruff_proc.stdout.strip() or "ok")
        if ruff_proc.returncode != 0:
            sys.stderr.write(ruff_proc.stderr)
            return ruff_proc.returncode

        env = os.environ.copy()
        env["HARBOR_ENV_DIR"] = str(work / "environment")
        env["PYTHONPATH"] = str(work / "environment")
        test_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-v",
                "-o",
                "cache_dir=/tmp/pytest_cache",
                str(tests_dir / "test_outputs.py"),
                str(tests_dir / "test_anti_cheat.py"),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        print(test_proc.stdout)
        if test_proc.stderr:
            sys.stderr.write(test_proc.stderr)
        return test_proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
