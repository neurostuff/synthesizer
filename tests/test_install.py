"""install.sh run the one-line way: piped into bash, with no clone of the package yet."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def package_repo(tmp_path) -> Path:
    """A git repository holding the package as it is on disk, for install.sh to clone."""
    repo = tmp_path / "pkg"
    repo.mkdir()
    for part in ("skills", "agents"):
        shutil.copytree(ROOT / part, repo / part, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("install.sh", "pyproject.toml", "uv.lock", "requirements.lock.txt"):
        shutil.copy2(ROOT / name, repo / name)
    git = ["git", "-C", str(repo), "-c", "user.email=t@example.org", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "package"], check=True)
    return repo


def piped_install(repo: Path, workspace: Path, cwd: Path) -> subprocess.CompletedProcess:
    """`curl -fsSL .../install.sh | bash -s -- WORKSPACE`, with the script on stdin."""
    return subprocess.run(["bash", "-s", "--", str(workspace), "--no-env"], cwd=cwd,
                          input=(ROOT / "install.sh").read_text(), capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(cwd),
                               "SYNTHESIZER_REPO": f"file://{repo}"})


def test_a_piped_install_fetches_the_package_into_a_new_workspace(tmp_path):
    repo, ws = package_repo(tmp_path), tmp_path / "my reviews"
    out = piped_install(repo, ws, tmp_path)
    assert out.returncode == 0, out.stderr
    assert (ws / "synthesizer" / "skills" / "cbma-review" / "SKILL.md").exists()
    link = ws / ".claude" / "skills" / "cbma-review"
    assert link.is_symlink() and link.resolve() == (ws / "synthesizer" / "skills" / "cbma-review").resolve()
    assert (ws / ".claude" / "agents" / "cbma-stage-runner.md").exists()
    assert (ws / ".synthesizer.lock").exists()
    assert "fetched the package" in out.stdout and "Installed. Next:" in out.stdout
    assert "cbma-review skill" in out.stdout


def test_a_second_piped_install_reuses_the_clone(tmp_path):
    repo, ws = package_repo(tmp_path), tmp_path / "ws"
    assert piped_install(repo, ws, tmp_path).returncode == 0
    marker = ws / "synthesizer" / "LOCAL_EDIT"
    marker.write_text("kept")
    out = piped_install(repo, ws, tmp_path)
    assert out.returncode == 0, out.stderr
    assert "using the existing package" in out.stdout and marker.exists()


def test_install_from_a_clone_needs_no_network_or_git(tmp_path):
    out = subprocess.run(["bash", str(ROOT / "install.sh"), str(tmp_path / "new" / "ws"), "--no-env"],
                         capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "SYNTHESIZER_REPO": "file:///nonexistent"})
    assert out.returncode == 0, out.stderr
    assert not (tmp_path / "new" / "ws" / "synthesizer").exists()
    assert (tmp_path / "new" / "ws" / ".claude" / "skills" / "cbma-review").is_symlink()


def test_a_workspace_installed_before_the_rename_keeps_its_clone_and_lock(tmp_path):
    """Workspaces made when the package was autonima-skills: the old clone is reused, the old lock
    still read by the ledger, and replaced by the new one when install.sh runs."""
    repo, ws = package_repo(tmp_path), tmp_path / "ws"
    old = ws / "autonima-skills"
    subprocess.run(["git", "clone", "-q", f"file://{repo}", str(old)], check=True)
    out = subprocess.run(["bash", "-s", "--", str(ws), "--no-env"], cwd=tmp_path,
                         input=(ROOT / "install.sh").read_text(), capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
                              "AUTONIMA_SKILLS_REPO": "file:///nonexistent"})
    assert out.returncode == 0, out.stderr
    assert "using the existing package" in out.stdout and not (ws / "synthesizer").exists()
    assert (ws / ".synthesizer.lock").exists() and not (ws / ".autonima-skills.lock").exists()


def test_the_ledger_reads_a_lock_written_before_the_rename(tmp_path):
    import importlib.util, json, sys
    spec = importlib.util.spec_from_file_location("ledger_rename", ROOT / "skills/cbma-review/scripts/ledger.py")
    ledger = importlib.util.module_from_spec(spec)
    sys.modules["ledger_rename"] = ledger
    spec.loader.exec_module(ledger)
    ws = tmp_path / "ws"
    review = ws / "review"
    review.mkdir(parents=True)
    ledger.cmd_lock(ws)
    (ws / ".synthesizer.lock").rename(ws / ".autonima-skills.lock")
    assert ledger.find_workspace(review) == ws
    assert ledger.lock_file(ws) == ws / ".autonima-skills.lock"
    assert ledger.package_drift(ws)["lock"] in ("ok", "drift")
    assert json.loads((ws / ".autonima-skills.lock").read_text())["files"]


def test_native_plugin_manifests_are_valid_and_consistent():
    import json
    manifests = [
        "plugin.json",
        ".claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
        ".codex-plugin/plugin.json",
        ".agents/plugins/marketplace.json",
        ".cursor-plugin/plugin.json",
    ]
    for rel in manifests:
        path = ROOT / rel
        assert path.exists(), f"missing plugin manifest: {rel}"
        data = json.loads(path.read_text())
        assert data["name"] == "synthesizer", f"{rel} has unexpected name {data.get('name')!r}"
        if "skills" in data:
            assert (ROOT / data["skills"]).resolve() == (ROOT / "skills").resolve()
        if "plugins" in data:
            assert any(p.get("name") == "synthesizer" for p in data["plugins"])


def test_claude_plugin_has_no_version_so_every_push_is_an_update():
    # Claude Code compares a pinned version string, not the commit: with "version" set, `claude
    # plugin update` reports "already at the latest version" after a push and installs nothing.
    # Without it, the plugin is versioned by commit SHA.
    import json
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    assert "version" not in plugin
    assert all("version" not in p for p in market["plugins"])


def test_find_cli_falls_back_when_gui_path_is_stripped(tmp_path, monkeypatch):
    import importlib.util, os, stat, sys
    spec = importlib.util.spec_from_file_location("ledger_find_cli", ROOT / "skills/cbma-review/scripts/ledger.py")
    ledger = importlib.util.module_from_spec(spec)
    sys.modules["ledger_find_cli"] = ledger
    spec.loader.exec_module(ledger)

    fake_home = tmp_path / "home"
    bin_dir = fake_home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake_cli = bin_dir / "fake-agent-cli"
    fake_cli.write_text("#!/bin/sh\nexit 0\n")
    fake_cli.chmod(fake_cli.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert ledger.find_cli("fake-agent-cli") == str(fake_cli)
    assert ledger.find_cli("definitely-missing-cli") is None


def test_bootstrap_creates_lock_without_install_sh(tmp_path):
    import json, sys
    ws = tmp_path / "desktop_reviews"
    script = ROOT / "skills/cbma-review/scripts/bootstrap.py"
    out = subprocess.run([sys.executable, str(script), str(ws), "--no-env"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    payload = json.loads(out.stdout)
    assert payload["ok"] is True
    assert Path(payload["lock"]).exists()
    assert Path(payload["python"]) == Path(sys.executable)
    assert set(payload["detected_clis"]) == {"claude", "codex", "gemini"}


def _requirements(text):
    return [line for line in text.splitlines() if line and not line.lstrip().startswith("#")]


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_the_pip_lockfile_is_uv_lock_exported_whole():
    """The pip fallback installs requirements.lock.txt with --no-deps (issue #19), so it must pin
    every package uv.lock resolves: regenerate it with this export when uv.lock changes."""
    out = subprocess.run(["uv", "export", "--frozen", "--no-hashes", "--no-emit-project", "--quiet",
                          "--group", "meta", "--group", "elsevier"], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert _requirements((ROOT / "requirements.lock.txt").read_text()) == _requirements(out.stdout)


def test_bootstrap_without_uv_installs_the_lockfile_without_resolving(tmp_path, monkeypatch):
    """pip's resolver rejects the lockfile (pubget is pinned by commit there and by branch in a
    dependency), so the pip fallback installs the pinned set as it is (issue #19)."""
    import importlib.util, sys, types
    spec = importlib.util.spec_from_file_location("bootstrap_nodeps", ROOT / "skills/cbma-review/scripts/bootstrap.py")
    boot = importlib.util.module_from_spec(spec)
    sys.modules["bootstrap_nodeps"] = boot
    spec.loader.exec_module(boot)
    calls = []

    def fake_run(cmd, *a, **k):
        calls.append([str(c) for c in cmd])
        if cmd[1:3] == ["-m", "venv"]:
            py = boot._venv_python(Path(cmd[3]))
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(boot, "_find_bin", lambda name: None)
    monkeypatch.setattr(boot.subprocess, "run", fake_run)
    boot.bootstrap(tmp_path / "ws")
    installs = [c for c in calls if "install" in c and "-r" in c]
    assert installs and all("--no-deps" in c for c in installs)
