# Harnesses and judges

In Synthesizer, a *harness* is the coding agent you run your review inside—either a desktop app (**Claude Desktop's Code tab**, **Codex desktop app**, **Antigravity**, or **Cursor**) or a terminal CLI (**Claude Code**, **Codex**, or **Gemini CLI**). Synthesizer expects a coding agent that can launch isolated subagents or headless CLI judges so large systematic reviews don't run inside a single chat context; plain single-thread Chat tabs aren't supported.

The scientific workflow is identical across harnesses; only how stages get dispatched differs slightly.

| | Claude (Desktop Code tab & CLI) | Codex (Desktop app & CLI) | Gemini CLI / Antigravity |
|---|---|---|---|
| Headless judge CLI | `claude -p` | `codex exec` | `gemini -p` |
| How login is checked | `claude auth status` | `codex login status` | Sign in via `gemini`; `ledger.py check` checks credentials |
| Native plugin manifest | `.claude-plugin/` | `.codex-plugin/` & `.agents/plugins/` | `plugin.json` (Antigravity) |
| Workspace skills folder | `.claude/skills` | `.agents/skills` | `.agents/skills` |
| How stages run | `cbma-stage-runner` subagent calling `run_stage.py` | Agent calls `run_stage.py --harness codex` | Agent calls `run_stage.py --harness gemini` (or built-in subagents) |
| Default judge model | `claude-sonnet-5-5` | You choose a model | You choose a model |

**Judges share your CLI login.** When the standalone CLI (`claude`, `codex`, or `gemini`) is installed, `run_stage.py` spawns fresh headless sessions under the account you're already signed into—no API key and no separate billing. Both `ledger.py check` and `run_stage.py` check common macOS/Linux install paths (`~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`, `~/.claude/local`, npm/nvm/volta/bun bins) in addition to `PATH`, so desktop apps with stripped GUI environments still find your CLI automatically. (If you've configured `GEMINI_API_KEY` or Vertex AI credentials for Gemini CLI, those work too.)

If you're using a desktop coding agent and haven't installed the standalone CLI, the agent offers a choice: install and sign in to the CLI for faster, lower-token batch judging, or run immediately using your desktop agent's built-in subagent fallback (see [Without a judge CLI](#without-a-judge-cli)).

## Installing

### Native plugin install *(recommended for desktop apps)*

Synthesizer includes native plugin manifests at the repository root so you can install it directly inside your coding agent without running a shell script:

- **Claude Desktop (Code tab) or Claude Code:**
  ```text
  /plugin marketplace add neurostuff/synthesizer
  /plugin install synthesizer@synthesizer
  ```
- **Codex desktop app or Codex CLI:**
  ```bash
  codex plugin marketplace add https://github.com/neurostuff/synthesizer
  codex plugin add synthesizer@synthesizer
  ```
- **Antigravity:** `agy plugin install https://github.com/neurostuff/synthesizer` (or `git clone https://github.com/neurostuff/synthesizer ~/.gemini/config/plugins/synthesizer`)
- **Cursor:** `/add-plugin neurostuff/synthesizer`

Once installed, open any folder for your reviews (for example `~/reviews`) in your desktop app. On the first review in that folder, the agent runs `bootstrap.py WORKSPACE` automatically to build a pinned `WORKSPACE/.venv` (using `uv` if installed, or Python 3.10+) and write `WORKSPACE/.synthesizer.lock`.

### Workspace script (`install.sh`, macOS / Linux / WSL)

For terminal setups, Linux servers, or pre-building a workspace upfront:

```bash
curl -fsSL https://raw.githubusercontent.com/neurostuff/synthesizer/main/install.sh | bash -s -- WORKSPACE
```

This clones Synthesizer into `WORKSPACE/synthesizer` and runs its `install.sh`. If a clone already exists there, it's left untouched so ongoing reviews stay on their original version. You can point to a fork or branch with `SYNTHESIZER_REPO` and `SYNTHESIZER_REF`. If you've already cloned the repo yourself, run the script directly:

```bash
synthesizer/install.sh WORKSPACE [--no-env]
```

Either way, `install.sh` performs five setup steps and prints which agent CLIs it detected (on Windows, run it inside WSL):

- **Skills:** symlinks all skills into `WORKSPACE/.claude/skills` and `WORKSPACE/.agents/skills`.
- **Agents:** copies the stage runner and four judge definitions into `WORKSPACE/.claude/agents`.
- **Python environment:** builds an isolated `WORKSPACE/.venv` from `uv.lock` (or falls back to `python3 -m venv` + `requirements.lock.txt` if `uv` isn't installed), pinning PyYAML, NiMARE 0.21.0, and the Elsevier XML parser. Pass `--no-env` to skip creating `.venv`, or set `SYNTHESIZER_GROUPS="meta"` to omit the Elsevier parser.
- **Edit guard:** writes deny rules into `WORKSPACE/.claude/settings.json` so Claude Code can't modify installed skills or agent files.
- **Lock file:** records checksums for every installed file and the Python interpreter path in `WORKSPACE/.synthesizer.lock`.

You can open a workspace created by `install.sh` in either a terminal CLI or a desktop coding app (Claude Desktop's Code tab, Codex desktop app, Antigravity, or Cursor). Keep each review in its own subfolder inside `WORKSPACE`.

**Updating Synthesizer later:** Running `git pull` inside `WORKSPACE/synthesizer` (or updating the plugin) changes the skills for every review in that workspace, and `ledger.py status` will flag the drift against `.synthesizer.lock`. Updating a helper script doesn't invalidate existing decisions, whereas changing a judge skill file re-opens every decision for that stage in unfinished reviews. Finish active reviews before pulling updates, then run `ledger.py lock WORKSPACE` to record the new version.

## The judges' model

Your judge model is selected during planning and saved in `review.yaml`:

```yaml
judges:
  harness: claude            # claude | codex | gemini
  model: claude-sonnet-5-5
```

Because `judges` is locked into the registered protocol, `run_stage.py` refuses any mismatched `--model` flag. That guarantees a review never silently switches models partway through, even across resumed sessions or context compactions. Changing the judge model later requires a formal protocol amendment.

**Choose a mid-sized model.** Judges process a single batch and emit one structured JSON response, so heavier frontier models mainly burn through your subscription quota faster without clear gains. On the NeuroMetaBench evaluations, Haiku judges and two mid-sized Codex setups matched autonima's performance.

## Efforts and batch sizes

Each judge's reasoning effort comes from the `effort:` header in its agent definition (`WORKSPACE/.claude/agents/<judge>.md` if present, otherwise the package's `agents/` directory):

| Stage | Judge agent | Effort | Batch size |
|---|---|---|---|
| `abstract` | `cbma-abstract-screener` | low | 25 abstracts |
| `fulltext` | `cbma-fulltext-screener` | medium | 2 studies |
| `extraction` | `cbma-extractor` | low | 1 study |
| `selection` | `cbma-selector` | medium | 1 study |

Efforts are hashed into the protocol, so modifying one requires an amendment.

Three optional JSON config files inside `WORKSPACE/.claude/agents/` are also tracked by the protocol (most users won't ever need them):

- `judge_thinking_budgets.json` — fixed per-stage thinking token budgets for a specific Claude model;
- `judge_input_views.json` — custom input view for extraction judges;
- `judge_output_formats.json` — selection output format (`compact` by default, or one full object per analysis × meta-analysis pair).

## What each decision records

Every saved decision carries its exact harness, model, reasoning effort, and transport string, such as:

```text
claude-code/claude-sonnet-5-5/effort-low/single-response-v3
```

Every individual attempt also saves its input hashes, raw CLI output, and parsed response under `REVIEW/work/<stage>/judge_responses/`. `run_stage.py` aggregates stage token totals from those logs, marking any unreported CLI usage as unknown rather than zero.

## Without a judge CLI

If you're using an agent environment that can't invoke a headless CLI subprocess, the orchestrator skill includes a manual fallback using `ledger.py batches` and `ledger.py ingest` (passing your identifiers via `--agent`). It's slower and uses more tokens since judges read inputs from disk; see the appendix of the [orchestrator skill](../../skills/cbma-review/SKILL.md).
