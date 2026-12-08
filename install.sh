#!/usr/bin/env bash
# Install synthesizer into a workspace (the folder where you keep your reviews).
#   ./install.sh [WORKSPACE] [--no-env]      (default: the current directory)
#
# Or in one line, without cloning first; it clones the package into WORKSPACE/synthesizer:
#   curl -fsSL https://raw.githubusercontent.com/neurostuff/synthesizer/main/install.sh | bash -s -- ~/reviews
#   (SYNTHESIZER_REPO and SYNTHESIZER_REF choose another repository or branch.)
#
# 1. Links the skills into .claude/skills (Claude Code, OpenCode) and .agents/skills (Codex,
#    Gemini CLI).
# 2. Copies the agent definitions into .claude/agents, and the stage runner into .opencode/agents.
# 3. Builds WORKSPACE/.venv from the package's uv.lock (uv if installed, else python3 -m venv
#    and the pinned requirements.lock.txt), so every review runs on the tested versions and
#    nothing is installed into the system Python. --no-env skips this and uses python3.
#    SYNTHESIZER_GROUPS chooses the optional groups (default: "meta elsevier").
# 4. Writes .claude/settings.json and opencode.json rules that stop Claude Code and OpenCode
#    from editing the installed skills and agent definitions (they are links into this package).
# 5. Records every installed file, and the interpreter, in .synthesizer.lock.
#
# The package was called autonima-skills; the AUTONIMA_SKILLS_* variables still work, and an
# existing WORKSPACE/autonima-skills clone is used as it is.
set -euo pipefail
src="${BASH_SOURCE[0]:-}"
here="$( { [ -n "$src" ] && [ -f "$src" ] && cd "$(dirname "$src")" && pwd; } || true)"
ws="." make_env=1
for arg in "$@"; do
  case "$arg" in
    --no-env) make_env=0 ;;
    *) ws="$arg" ;;
  esac
done
mkdir -p "$ws"
ws="$(cd "$ws" && pwd)"

# Run from a pipe (curl ... | bash) or copied out of the package: fetch the package into the
# workspace first, then run its own install.sh. An existing clone is used as it is, never
# updated behind a running review's back.
if [ -z "$here" ] || [ ! -f "$here/skills/cbma-review/scripts/ledger.py" ]; then
  repo="${SYNTHESIZER_REPO:-${AUTONIMA_SKILLS_REPO:-https://github.com/neurostuff/synthesizer}}"
  clone="$ws/synthesizer"
  # A clone made before the rename is reused rather than cloned again beside it.
  if [ ! -f "$clone/install.sh" ] && [ -f "$ws/autonima-skills/skills/cbma-review/scripts/ledger.py" ]; then
    clone="$ws/autonima-skills"
  fi
  if [ -f "$clone/install.sh" ] && [ -f "$clone/skills/cbma-review/scripts/ledger.py" ]; then
    echo "using the existing package in $clone (to update it: git -C \"$clone\" pull)"
  else
    command -v git >/dev/null 2>&1 || { echo "install.sh: git is needed to fetch the package" >&2; exit 1; }
    git clone --quiet --depth 1 --branch "${SYNTHESIZER_REF:-${AUTONIMA_SKILLS_REF:-main}}" "$repo" "$clone"
    echo "fetched the package into $clone"
  fi
  exec bash "$clone/install.sh" "$@"
fi

if [ "$make_env" = 1 ] && ! command -v uv >/dev/null 2>&1; then
  if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo "install.sh: the scripts need Python 3.10 or later, and neither uv nor such a python3 was" >&2
    echo "found. Install uv (https://docs.astral.sh/uv/), which fetches a suitable Python, and" >&2
    echo "run this again." >&2
    exit 1
  fi
fi

for target in "$ws/.claude/skills" "$ws/.agents/skills"; do
  mkdir -p "$target"
  for skill in "$here"/skills/*/; do
    name="$(basename "$skill")"
    ln -sfn "${skill%/}" "$target/$name"
  done
  echo "linked $(ls "$here/skills" | wc -l) skills into $target"
done

# Claude Code agent definitions: the stage runner and the per-stage judges, with their
# reasoning effort. Copied, not linked: a session reads them at start, and a copy keeps a
# running review on the definitions it started with. Re-run install.sh to update them.
mkdir -p "$ws/.claude/agents"
cp "$here"/agents/*.md "$ws/.claude/agents/"
echo "copied $(ls "$here"/agents/*.md | wc -l) agent definitions into $ws/.claude/agents"

# OpenCode's copy of the stage runner: the same instructions as a subagent that runs on the
# session's own model. OpenCode reads .claude/skills itself, but not Claude's agent format.
mkdir -p "$ws/.opencode/agents"
awk 'BEGIN { fm = 0 }
     /^---$/ && fm < 2 { fm++; if (fm == 2) { print "mode: subagent"; print "---" } else print; next }
     fm == 1 { if ($0 ~ /^description:/) print; next }
     { print }' "$here/agents/cbma-stage-runner.md" > "$ws/.opencode/agents/cbma-stage-runner.md"
echo "wrote the stage runner for OpenCode into $ws/.opencode/agents"

py="$(command -v python3)"
if [ "$make_env" = 1 ]; then
  env="$ws/.venv"
  if command -v uv >/dev/null 2>&1; then
    groups=()
    for g in ${SYNTHESIZER_GROUPS-${AUTONIMA_SKILLS_GROUPS-meta elsevier}}; do groups+=(--group "$g"); done
    UV_PROJECT_ENVIRONMENT="$env" uv sync --frozen --quiet --project "$here" "${groups[@]}"
  else
    python3 -m venv "$env"
    "$env/bin/python" -m pip install --quiet --upgrade pip
    # --no-deps: the lockfile pins every package, transitive ones included; pip's resolver would
    # reject it over pubget, pinned by commit here and by branch in a dependency (issue #19).
    "$env/bin/python" -m pip install --quiet --no-deps -r "$here/requirements.lock.txt"
  fi
  py="$env/bin/python"
  echo "built the workspace environment $env ($("$py" --version))"
fi

# Guard: Claude Code refuses to edit the installed skills, the package they link to, or the
# agent definitions. A failing script is reported to the user, never patched in place.
"$py" - "$ws" "$here" <<'PY'
import json, sys
from pathlib import Path
ws, pkg = Path(sys.argv[1]), Path(sys.argv[2])
path = ws / ".claude" / "settings.json"
settings = json.loads(path.read_text()) if path.exists() else {}
deny = settings.setdefault("permissions", {}).setdefault("deny", [])
dirs = (ws / ".claude" / "skills", ws / ".claude" / "agents",
        ws / ".agents" / "skills", pkg / "skills", pkg / "agents")
rules = [f"{tool}(/{d}/**)" for tool in ("Edit", "Write") for d in dirs]
rules += [f"{tool}({rel})" for tool in ("Edit", "Write")
          for rel in (".claude/skills/**", ".claude/agents/**", ".agents/skills/**")]
deny += [r for r in rules if r not in deny]
path.write_text(json.dumps(settings, indent=2) + "\n")
print(f"wrote {len(rules)} edit/write-deny rules into {path}")

# OpenCode matches an edit's path relative to the project root (the git root, or the
# filesystem root outside git), and "*" crosses "/", so each rule is a suffix glob.
if (ws / "opencode.jsonc").exists() or (ws / ".opencode" / "opencode.json").exists():
    print("an OpenCode config other than opencode.json exists; add the edit-deny rules to it by hand")
    sys.exit(0)
path = ws / "opencode.json"
try:
    config = json.loads(path.read_text()) if path.exists() else {"$schema": "https://opencode.ai/config.json"}
except ValueError:
    print(f"{path} is not plain JSON; add the edit-deny rules to it by hand")
    sys.exit(0)
edit = config.setdefault("permission", {}).setdefault("edit", {})
if isinstance(edit, str):
    edit = config["permission"]["edit"] = {"*": edit}
edit.setdefault("*", "allow")                      # last match wins: the general rule first
globs = [".claude/skills", ".claude/agents", ".agents/skills", ".opencode/agents",
         f"{pkg.name}/skills", f"{pkg.name}/agents"]
for g in globs:
    edit[f"*{g}/*"] = "deny"
path.write_text(json.dumps(config, indent=2) + "\n")
print(f"wrote {len(globs)} edit-deny rules into {path}")
PY

# Record what was installed, with the interpreter. `ledger.py status` compares against it and
# reports any later edit to the skills, scripts or judge settings.
"$py" "$here/skills/cbma-review/scripts/ledger.py" lock "$ws" >/dev/null
echo "recorded the installed files in $ws/.synthesizer.lock"
echo "run the scripts with: $py"

# What to do next: start a coding agent in the workspace. Judges run as sessions of the same
# CLI, under its login, so name the ones found and how to check each one's login.
found=()
for cli in claude codex gemini opencode; do
  if command -v "$cli" >/dev/null 2>&1; then found+=("$cli"); fi
done
echo
echo "Installed. Next:"
if [ ${#found[@]} -eq 0 ]; then
  echo "  No coding agent found. Install Claude Code, Codex, Gemini CLI or OpenCode, then:"
  found=(claude)
fi
echo "  cd \"$ws\" && ${found[0]}"
echo "  and ask: Use the cbma-review skill to plan a meta-analysis of <your question> in ./my_review"
for cli in "${found[@]}"; do
  case "$cli" in
    claude) echo "  (check the judges' login with: claude auth status)" ;;
    codex) echo "  (check the judges' login with: codex login status)" ;;
    gemini) echo "  (Gemini CLI: run gemini once to sign in)" ;;
    opencode) echo "  (OpenCode with an open-weights model: start the model server first, e.g." \
                   "OLLAMA_CONTEXT_LENGTH=65536 ollama serve)" ;;
  esac
done
