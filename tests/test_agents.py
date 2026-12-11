"""The Claude Code agent definitions: well formed, installed, and consistent with the runner."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "agents"
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
JUDGES = {"abstract": "cbma-abstract-screener", "fulltext": "cbma-fulltext-screener",
          "extraction": "cbma-extractor", "selection": "cbma-selector"}


def frontmatter(path: Path) -> dict:
    text = path.read_text()
    assert text.startswith("---\n"), path
    return yaml.safe_load(text.split("---\n", 2)[1])


def test_definitions_are_well_formed():
    names = set()
    for path in AGENTS.glob("*.md"):
        fm = frontmatter(path)
        assert fm["name"] == path.stem and fm["description"]
        assert fm["effort"] in EFFORTS
        names.add(fm["name"])
    assert names == set(JUDGES.values()) | {"cbma-stage-runner"}


def test_judges_cannot_start_subagents_and_runner_names_them():
    for judge in JUDGES.values():
        assert frontmatter(AGENTS / f"{judge}.md")["disallowedTools"] == "Agent"
    runner = (AGENTS / "cbma-stage-runner.md").read_text()
    for stage, judge in JUDGES.items():
        assert re.search(rf"\|\s*{stage}\s*\|\s*`{judge}`", runner), (stage, judge)


def test_install_copies_the_agents(tmp_path):
    subprocess.run(["bash", str(ROOT / "install.sh"), str(tmp_path), "--no-env"], check=True, capture_output=True)
    installed = {p.name for p in (tmp_path / ".claude" / "agents").glob("*.md")}
    assert installed == {p.name for p in AGENTS.glob("*.md")}
    assert not any(p.is_symlink() for p in (tmp_path / ".claude" / "agents").iterdir())


def wildcard(path: str, pattern: str) -> bool:
    """OpenCode 1.x's permission match (util/wildcard.ts): "*" is ".*", crossing "/"."""
    return re.fullmatch(re.escape(pattern).replace(r"\*", ".*").replace(r"\?", "."), path) is not None


def opencode_edit(config: dict, path: str) -> str:
    """The last matching rule wins, as in OpenCode."""
    action = None
    for pattern, rule in config["permission"]["edit"].items():
        if wildcard(path, pattern):
            action = rule
    return action


def test_install_sets_up_opencode(tmp_path):
    """OpenCode reads .claude/skills itself; install.sh gives it the stage runner as a subagent on
    the session's model, and edit-deny rules matching paths from the project root, or from the
    filesystem root outside git."""
    ws = tmp_path / "ws"
    subprocess.run(["bash", str(ROOT / "install.sh"), str(ws), "--no-env"], check=True, capture_output=True)
    runner = (ws / ".opencode" / "agents" / "cbma-stage-runner.md").read_text()
    fm = yaml.safe_load(runner.split("---\n", 2)[1])
    assert fm == {"description": frontmatter(AGENTS / "cbma-stage-runner.md")["description"], "mode": "subagent"}
    assert runner.split("---\n", 2)[2] == (AGENTS / "cbma-stage-runner.md").read_text().split("---\n", 2)[2]
    config = json.loads((ws / "opencode.json").read_text())
    rel = str(ws).lstrip("/")
    for path in (".claude/skills/cbma-review/SKILL.md", ".agents/skills/neurostore/SKILL.md",
                 ".claude/agents/cbma-selector.md", ".opencode/agents/cbma-stage-runner.md",
                 f"{rel}/.claude/skills/cbma-review/scripts/ledger.py", f"{ROOT.name}/skills/x/SKILL.md"):
        assert opencode_edit(config, path) == "deny", path
    for path in ("my_review/review.yaml", f"{rel}/my_review/review.yaml"):
        assert opencode_edit(config, path) == "allow", path
    # A second install keeps the user's own settings and adds nothing twice.
    config["model"] = "ollama/qwen3-coder:30b"
    config["permission"]["bash"] = "ask"
    (ws / "opencode.json").write_text(json.dumps(config))
    subprocess.run(["bash", str(ROOT / "install.sh"), str(ws), "--no-env"], check=True, capture_output=True)
    again = json.loads((ws / "opencode.json").read_text())
    assert again["model"] == "ollama/qwen3-coder:30b" and again["permission"]["bash"] == "ask"
    assert again["permission"]["edit"] == config["permission"]["edit"]


def test_install_leaves_an_opencode_jsonc_alone(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "opencode.jsonc").write_text("{ // mine\n}")
    out = subprocess.run(["bash", str(ROOT / "install.sh"), str(ws), "--no-env"], check=True,
                         capture_output=True, text=True)
    assert "add the edit-deny rules to it by hand" in out.stdout
    assert (ws / "opencode.jsonc").read_text() == "{ // mine\n}" and not (ws / "opencode.json").exists()


def package_copy(tmp_path) -> Path:
    """A copy of the package, so a test can edit its files the way a stray session did."""
    pkg = tmp_path / "pkg"
    for part in ("skills", "agents"):
        shutil.copytree(ROOT / part, pkg / part, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "install.sh", pkg / "install.sh")
    return pkg


def status_package(pkg: Path, review: Path) -> dict:
    ledger = pkg / "skills" / "cbma-review" / "scripts" / "ledger.py"
    out = subprocess.run([sys.executable, str(ledger), "status", str(review)], check=True,
                         capture_output=True, text=True)
    return json.loads(out.stdout)["package"]


def test_status_reports_edits_made_after_install(tmp_path):
    """Installed skills are linked and the judge definitions are copied, and both were edited by
    other sessions mid-review without any record. install.sh now locks what it installed, and
    status names every file that differs from it."""
    pkg, ws = package_copy(tmp_path), tmp_path / "ws"
    review = ws / "review"
    review.mkdir(parents=True)
    (review / "review.yaml").write_text("objective: t\nsearch: {query: q}\nscreening:\n"
                                        "  abstract: {inclusion: [H]}\n  fulltext: {inclusion: [W]}\n")
    subprocess.run(["bash", str(pkg / "install.sh"), str(ws), "--no-env"], check=True, capture_output=True)
    lock = json.loads((ws / ".synthesizer.lock").read_text())
    assert lock["python"]
    deny = json.loads((ws / ".claude" / "settings.json").read_text())["permissions"]["deny"]
    assert f"Edit(/{pkg}/skills/**)" in deny and "Edit(.claude/skills/**)" in deny
    assert "skills/cbma-review/scripts/run_stage.py" in lock["files"]
    assert "agents/cbma-selector.md" in lock["files"] and lock["package"] == str(pkg)
    assert status_package(pkg, review)["lock"] == "ok"

    selector = ws / ".claude" / "agents" / "cbma-selector.md"
    selector.write_text(selector.read_text().replace("effort: medium", "effort: high"))
    runner = pkg / "skills" / "cbma-review" / "scripts" / "run_stage.py"
    runner.write_text(runner.read_text() + "\n# edited\n")
    (ws / ".claude" / "agents" / "judge_input_views.json").write_text('{"extraction": "full"}')
    drift = status_package(pkg, review)
    assert drift["lock"] == "drift"
    assert drift["changed"] == ["agents/cbma-selector.md", "skills/cbma-review/scripts/run_stage.py"]
    assert drift["added"] == ["agents/judge_input_views.json"] and drift["removed"] == []


def test_status_without_a_lock_says_so(tmp_path):
    review = tmp_path / "review"
    review.mkdir()
    (review / "review.yaml").write_text("objective: t\nsearch: {query: q}\nscreening:\n"
                                        "  abstract: {inclusion: [H]}\n  fulltext: {inclusion: [W]}\n")
    assert status_package(ROOT, review)["lock"] == "none"
