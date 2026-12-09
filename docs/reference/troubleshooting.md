# Troubleshooting

Most issues show up clearly in a stage runner's report, a `run_stage.py` exit code, or the upfront `ledger.py check`. The agent is instructed to stop and quote script errors instead of improvising workarounds—if it tells you something needs a fix in the package itself, please [open an issue](https://github.com/neurostuff/synthesizer/issues).

## Exit codes

Return codes from `run_stage.py`:

| Code | Meaning | What to do |
|---|---|---|
| `0` | Stage complete (nothing batchable remains pending) | Move on to the next stage. |
| `3` | Work remains; the script hit its 9-minute time budget | Run the exact same command again (your agent handles this automatically). |
| `4` | Another process holds the stage lock (`stage_busy`) | Wait for the active script (often from an earlier agent turn) to finish its time budget rather than starting a second loop. |
| `5` | Subscription usage, session, or rate limit hit (`usage_limited`) | Wait for your plan's limit to reset, then resume. Refused items keep all of their retry attempts. |
| `6` | Remaining pending items failed `--max-attempts` times (`retry_exhausted`) | Inspect their last raw responses under `work/<stage>/judge_responses/`; these items stay pending (they aren't excluded), and raising `--max-attempts` permits more retries. |
| `1` | Ledger or protocol error | Read the printed `ledger_error` message and check the protocol section below. |

## Installing

**No way to add the marketplace in the Claude desktop app, or the `/plugin` commands do nothing there:** install the plugin from a terminal instead, with `claude plugin marketplace add neurostuff/synthesizer` and then `claude plugin install synthesizer@synthesizer`. A plugin installed this way, for your user account, is also available in the desktop app's **Code** tab (**+ → Plugins → Manage plugins**). The `claude` command comes with [Claude Code](https://code.claude.com/docs/en/setup), not with the desktop app.

**"Marketplace is blocked by enterprise policy," "not in the allowed marketplace list," or no plugin option at all:** your organization's plan restricts plugins, which is common on university and company accounts. Use the [one-line workspace setup](../quickstart.md#1-install) instead: it needs no plugin and works with Claude, Codex and Gemini CLI, in the desktop apps and in the terminal. If your organization also blocks project skills, ask your administrator to allow the `neurostuff/synthesizer` marketplace.

**`bootstrap.py` fails with `ResolutionImpossible` about `pubget`:** this was a bug in versions before the fix for [issue #19](https://github.com/neurostuff/synthesizer/issues/19), when `uv` isn't installed and the environment is built with pip. Update Synthesizer (for the plugin, `claude plugin marketplace update synthesizer` and then `claude plugin update synthesizer@synthesizer`), or install [uv](https://docs.astral.sh/uv/) and run the review again.

## Judges and logins

**Using a desktop app (Claude Desktop, Codex App, Antigravity):** Make sure you're in the coding agent mode (for Claude Desktop, switch to the **Code** tab rather than the plain Chat tab) and have opened your reviews folder as a workspace. Synthesizer needs an agent that can spawn isolated subagents or headless CLI sessions.

**"the claude CLI is not logged in"** (or Codex / Gemini CLI) during `ledger.py check`: Headless judges rely on the CLI's own authentication. Sign in from a terminal (`claude auth login`, `codex login`, or run `gemini` to sign in)—the agent can't complete interactive logins for you.

**"is not on PATH":** `ledger.py check` and `run_stage.py` automatically search common macOS/Linux user install folders (`~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`, `~/.claude/local`, and npm/nvm/volta/bun bins) when desktop apps strip `PATH`. If the CLI still isn't found, either pass `--cli` to `run_stage.py` with the full binary path, install the CLI, or let your desktop coding agent use its built-in subagent fallback.

**Windows users:** `install.sh` requires a POSIX shell, so run it inside WSL—or install Synthesizer as a native plugin with `uv` / Python 3.10+ and let `bootstrap.py` create the workspace `.venv`.

**Hitting usage limits faster than expected:** Judges share your subscription quota with your chat session—see [Usage limits](../guide/running.md#usage-limits) for tips on stretching a subscription across large reviews.

## The protocol

**"the protocol is not registered" or "the live protocol differs from the latest version":** Something tracked by the protocol (`review.yaml`, a stage skill, a judge effort, or a judge setting) changed since the last registration. The error names the exact mismatch.

- If nothing has been judged yet, confirm the change with your agent and let it run `ledger.py register`.
- If any judgment already exists (including a pilot), run `ledger.py amend REVIEW --reason "..."` in your own terminal—or revert the edit if it was accidental.

**`amend` refuses to run:** `ledger.py amend` checks for an interactive terminal (TTY) because it requires typed human confirmation. Run it directly in your terminal instead of asking the agent to execute it.

**`status` reports drift from `.synthesizer.lock`:** An installed skill, script, or judge setting changed since `install.sh` ran (most commonly after a `git pull`). Note that editing a stage skill re-opens decisions for that stage. If the update was intentional, run `ledger.py lock WORKSPACE` to record the new version.

**"unknown key" from `ledger.py init`:** You have a typo or a misplaced field in `review.yaml`. Unknown keys fail loudly so settings aren't quietly ignored—check the valid keys in [`review.yaml`](review-yaml.md).

## Search

**NeuroStore returned fewer studies than expected:**

- Check that you didn't include imaging-method terms (`fMRI`, `PET`, `MRI`) in the query—`ledger.py check` flags these because they often drop valid papers.
- Pass 5–10 known PMIDs to `check_known.py` to see whether missed studies failed the query (`neurostore_query_does_not_match`) or simply aren't in NeuroStore (`not_in_neurostore`, `neurostore_no_coordinates`).
- If key papers aren't indexed in NeuroStore at all, switch to a PubMed search mode.

**`pubmed_search.py` fails because retrieved count differs from reported count:** Either PubMed's live index shifted mid-search or a batch failed after retries. Re-run the search—the script refuses to proceed with a partial result set.

## Records and full text

**Many studies show up as "without a NeuroStore record":** `ledger.py status` groups them by reason (`no_features` means NeuroStore has coordinates but hasn't extracted structured features yet). To let judges read full articles for those remaining studies, add `- type: pmc` (and any local folders) after `type: neurostore` in `fulltext.sources`. Note that changing sources after judging has started requires an amendment.

**PMC open access covers only a small fraction of candidates:** That's typical in many neuroimaging subfields. Add any papers you can download through your institutional library as `local` folders ([Local folders](../guide/full-text.md#local-folders)). Papers without text are tracked as not retrieved rather than excluded.

**A local folder mapped zero files:** Run `gather_fulltext.py REVIEW --index-only` to inspect sample unmapped paths and adjust `pattern`, `id_from`, `regex`, or `id_kind` until the counts match.

## Pages

**The review page didn't open in a browser:** When running over SSH or in a headless container, `review_page.py` prints an `open_this` URL. Run `review_page.py REVIEW --no-open --port 8765`, forward port `8765` over SSH (`ssh -L 8765:127.0.0.1:8765 user@host`), and open the printed URL (including the `#token=...` fragment) locally.

**The review page says it stopped:** The local server exits when you click **Finish review** or after three hours without activity. Just ask your agent to launch it again—all of your saved verdicts stay intact in `REVIEW/pilot/`.

**The results page shows no brain map:** Make sure your browser supports WebGL 2 and has an internet connection on first open (to load NiiVue from `cdn.jsdelivr.net`). Also check `results/meta/<meta-analysis>/summary.json`—`run_meta.py` skips meta-analyses with fewer than 10 included studies by default.

## Long runs

**My terminal closed or my laptop went to sleep mid-run:** Nothing is lost because every decision is written to disk. Re-open your coding agent inside the workspace and tell it *"continue the review in ./REVIEW"*.

**Long runs keep getting terminated unexpectedly:** Some desktop IDEs or memory managers kill long-lived child process trees. Run your coding agent directly inside a standalone terminal window instead.
