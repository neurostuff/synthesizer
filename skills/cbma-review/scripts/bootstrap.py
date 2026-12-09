#!/usr/bin/env python3
"""Prepare a Synthesizer workspace when installed as a native agent plugin (without install.sh).

Builds WORKSPACE/.venv from the package's uv.lock (via uv if installed, otherwise python3 -m venv
and requirements.lock.txt) and records WORKSPACE/.synthesizer.lock via `ledger.py lock`.
Standard library only so it can run on any Python 3 interpreter before .venv exists.

    python3 bootstrap.py WORKSPACE [--no-env] [--groups "meta elsevier"]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[3]
LEDGER_SCRIPT = Path(__file__).resolve().with_name("ledger.py")


def _find_bin(name: str) -> str | None:
    hit = shutil.which(name)
    if hit:
        return hit
    home = Path.home()
    dirs = [
        home / ".local" / "bin",
        home / ".claude" / "local",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".npm-global" / "bin",
        home / ".volta" / "bin",
        home / ".bun" / "bin",
        home / ".cargo" / "bin",
    ]
    nvm = home / ".nvm" / "versions" / "node"
    if nvm.is_dir():
        for ver in sorted(nvm.iterdir(), reverse=True):
            dirs.append(ver / "bin")
    search_path = os.pathsep.join(str(d) for d in dirs if d.is_dir())
    if not search_path:
        return None
    try:
        return shutil.which(name, path=search_path)
    except TypeError:
        return None


def _venv_python(env_dir: Path) -> Path:
    unix = env_dir / "bin" / "python"
    if unix.exists():
        return unix
    win = env_dir / "Scripts" / "python.exe"
    if win.exists():
        return win
    return win if os.name == "nt" else unix


def _env_healthy(py: Path) -> bool:
    if not py.is_file():
        return False
    probe = subprocess.run([str(py), "-c", "import yaml"], capture_output=True)
    return probe.returncode == 0


def bootstrap(workspace: Path, make_env: bool = True, groups: str | None = None) -> tuple[int, dict]:
    ws = workspace.expanduser().resolve()
    ws.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable)
    created_env = False

    if make_env:
        env_dir = ws / ".venv"
        venv_py = _venv_python(env_dir)
        if _env_healthy(venv_py):
            py = venv_py
        else:
            uv_bin = _find_bin("uv")
            if uv_bin:
                raw_groups = groups if groups is not None else os.environ.get(
                    "SYNTHESIZER_GROUPS", os.environ.get("AUTONIMA_SKILLS_GROUPS", "meta elsevier")
                )
                cmd = [uv_bin, "sync", "--frozen", "--quiet", "--project", str(PACKAGE_ROOT)]
                for g in raw_groups.split():
                    cmd += ["--group", g]
                env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(env_dir)}
                res = subprocess.run(cmd, env=env, capture_output=True, text=True)
                if res.returncode != 0:
                    return 1, {"ok": False, "workspace": str(ws), "error": (res.stderr or res.stdout).strip()}
                py = _venv_python(env_dir)
                created_env = True
            elif sys.version_info >= (3, 10):
                res = subprocess.run([sys.executable, "-m", "venv", str(env_dir)], capture_output=True, text=True)
                if res.returncode != 0:
                    return 1, {"ok": False, "workspace": str(ws), "error": (res.stderr or res.stdout).strip()}
                py = _venv_python(env_dir)
                subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--upgrade", "pip"], check=False)
                req = PACKAGE_ROOT / "requirements.lock.txt"
                # --no-deps: the lockfile pins every package, transitive ones included. pip's resolver
                # would otherwise reject it, because a dependency names pubget by a git branch while
                # the lockfile pins the same package by commit (issue #19).
                res = subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--no-deps", "-r", str(req)],
                                     capture_output=True, text=True)
                if res.returncode != 0:
                    return 1, {"ok": False, "workspace": str(ws), "error": (res.stderr or res.stdout).strip()}
                created_env = True
            else:
                return 2, {
                    "ok": False,
                    "needs_uv": True,
                    "workspace": str(ws),
                    "install_uv": "curl -LsSf https://astral.sh/uv/install.sh | sh",
                    "error": (
                        "Synthesizer needs Python 3.10+ or uv, and neither was found. "
                        "Install uv (which downloads Python 3.12 automatically) and run bootstrap.py again."
                    ),
                }

    lock_res = subprocess.run([str(py), str(LEDGER_SCRIPT), "lock", str(ws)], capture_output=True, text=True)
    if lock_res.returncode != 0:
        return 1, {"ok": False, "workspace": str(ws), "python": str(py),
                   "error": (lock_res.stderr or lock_res.stdout).strip()}

    return 0, {
        "ok": True,
        "workspace": str(ws),
        "package": str(PACKAGE_ROOT),
        "python": str(py),
        "lock": str(ws / ".synthesizer.lock"),
        "created_env": created_env,
        "detected_clis": {cli: _find_bin(cli) for cli in ("claude", "codex", "gemini")},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("workspace", type=Path, help="workspace folder where reviews live")
    ap.add_argument("--no-env", action="store_true", help="skip building .venv and lock the current interpreter")
    ap.add_argument("--groups", default=None, help='optional uv dependency groups (default: "meta elsevier")')
    args = ap.parse_args(argv)
    rc, payload = bootstrap(args.workspace, make_env=not args.no_env, groups=args.groups)
    print(json.dumps(payload, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
