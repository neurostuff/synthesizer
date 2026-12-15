# Commands

Your coding agent runs almost all of these scripts for you. This reference is here if you want to check progress manually, script a batch run, or debug an error. There are only two commands you'll commonly run yourself:

- `ledger.py amend`, which requires your terminal to amend a protocol once judging has begun;
- `review_page.py`, if you want to browse decisions without starting an agent session.

Always run scripts from your workspace root using the workspace's isolated Python environment:

```bash
.venv/bin/python synthesizer/skills/cbma-review/scripts/ledger.py status REVIEW
```

`REVIEW` is the path to your review folder (containing `review.yaml`). Every script supports `-h` for full CLI help, and paths below are relative to `synthesizer/skills/`.

## The order of a review

| Step | Script(s) |
|---|---|
| Validate config and number criteria | `ledger.py init`, `ledger.py check` |
| Search (NeuroStore modes) | `neurostore.py search`, then `pubmed_search.py` |
| Search (PubMed modes) | `pubmed_search.py` |
| Check recall on known PMIDs | `check_known.py` |
| Register protocol v1 | `ledger.py register` |
| Abstract screening | `run_stage.py --stage abstract` |
| Fetch NeuroStore coordinates & records | `neurostore.py records` |
| Gather full text / records | `ledger.py needs-fulltext`, then `gather_fulltext.py` |
| Records + combined mode | `ledger.py import-analyses`, then `run_stage.py --stage fulltext` |
| Separate stages (full-text modes) | `run_stage.py --stage fulltext`, then `ledger.py import-analyses` or `run_stage.py --stage extraction`, then `run_stage.py --stage selection` |
| Inspect decisions in browser | `review_page.py` |
| Export | `ledger.py export` |
| Fit maps & build report on your computer | `run_meta.py`, `report.py` |
| Put the review in your Neurosynth Compose account | `compose.py login`, `compose.py push` |

## cbma-review/scripts/bootstrap.py

`bootstrap.py WORKSPACE [--no-env] [--groups "meta elsevier"]` prepares a workspace when Synthesizer was installed as a native plugin rather than via `install.sh`. It builds `WORKSPACE/.venv` from `uv.lock` (via `uv` if available, else `python3 -m venv` + `requirements.lock.txt`), writes `WORKSPACE/.synthesizer.lock`, and prints JSON with the Python interpreter path and detected judge CLIs. Uses Python's standard library only so it can run before `.venv` exists.

## cbma-review/scripts/ledger.py

The single script permitted to validate and write decisions.

### ledger.py init

`init REVIEW` checks `review.yaml` (failing on any unknown key), initializes the directory layout, assigns per-stage criteria IDs, and writes `results/criteria.json`.

### ledger.py check

`check REVIEW [--harness claude|codex|gemini]` verifies your workspace before a run starts: the `.venv` interpreter, NiMARE (plus the Elsevier parser if any source needs it), the judge CLI login, and—for NeuroStore queries—whether the query translates cleanly and avoids imaging-method terms. `--harness` defaults to `judges.harness`.

### ledger.py register

`register REVIEW [--reason TEXT]` locks `review.yaml` as the next protocol version. It only runs if no judgments have been recorded under the current version yet.

### ledger.py amend

`amend REVIEW --reason TEXT` amends a registered protocol after judging has started. It displays a diff, counts how many existing decisions will re-open, and requires typed confirmation from an interactive terminal (so an agent can't execute it).

### ledger.py status

`status REVIEW [--json]` prints per-stage PRISMA counts, active protocol versions and amendments, retrieval outcomes by source (including reasons for missing records), and any drift from `.synthesizer.lock`. It also writes `results/prisma.json`.

### ledger.py needs-fulltext

`needs-fulltext REVIEW` writes `fulltext/needed.txt` listing every study that passed abstract screening and still needs a full text or record.

### ledger.py import-analyses

`import-analyses REVIEW [--agent AGENT]` imports pre-extracted analyses (from NeuroStore or a local `extraction.records` folder) instead of running judged coordinate extraction.

### ledger.py export

`export REVIEW [--allow-pending] [--include-table-only]` writes `results/nimads/studyset.json` and `annotation.json`, and the review as a Neurosynth Compose project, `results/compose/project.json` (reported under `compose_project`; no network). It refuses to run while any study is pending unless you pass `--allow-pending` (intended for pilots). Passing `--include-table-only` also keeps judge-extracted points found somewhere in the table outside a single verified row.

### ledger.py batches and ingest

`batches REVIEW --stage STAGE [--size N] [--limit N] [--discard]` and `ingest REVIEW --stage STAGE [--agent AGENT]` generate batch files and ingest judge outputs manually (`--discard` clears uningested batch outputs).

`run_stage.py` wraps both automatically, so you only need these in the rare fallback where no headless judge CLI is available (see the appendix in the [orchestrator skill](../../skills/cbma-review/SKILL.md)).

### ledger.py lock

`lock WORKSPACE` hashes the installed skills, scripts, judge settings, and Python interpreter into `.synthesizer.lock`. `install.sh` runs this for you; only run it manually when you intentionally update the package and want to accept the new files.

## cbma-review/scripts/run_stage.py

Drives one judged stage: builds pending batches, dispatches headless judges in parallel, ingests validated outputs, and retries failures within a resumable time budget.

```bash
.venv/bin/python synthesizer/skills/cbma-review/scripts/run_stage.py REVIEW --stage fulltext --limit 8 --random
```

| Option | Default | What it does |
|---|---|---|
| `--stage` | *(required)* | `abstract`, `fulltext`, `extraction`, or `selection` |
| `--model` | `judges.model` | Model ID for judges; must match the registered protocol |
| `--harness` | `judges.harness` (or `claude`) | `claude`, `codex`, or `gemini` |
| `--size` | 25, 2, 1, 1 by stage | Items per batch |
| `--limit` | none | Cap items batched in a pilot; retries stay inside that same subset |
| `--random` | off | With `--limit`, draws a seeded random sample (putting known studies first, up to half) |
| `--seed` | 0 | Random seed for `--random` |
| `--parallel` | 8 | Maximum concurrent judge sessions |
| `--rounds` | 3 | Dispatch rounds per call (initial pass plus retries) |
| `--max-attempts` | 3 | Persistent attempts per unchanged item across calls |
| `--time-budget` | 540 | Seconds before returning cleanly (exit code `3` if work remains) |
| `--judge-timeout` | 900 | Per-judge timeout in seconds |
| `--cli` | harness default | Custom CLI binary or wrapper script |

See [Exit codes](troubleshooting.md#exit-codes) for return-code meanings. Each call prints a JSON summary covering accepted, rejected, and pending counts, judge errors, and cumulative token usage (recording unreported CLI usage as unknown rather than zero).

## cbma-review/scripts/review_page.py

`review_page.py REVIEW [--port N] [--no-open] [--idle-minutes 180] [--seed 0]` serves the local review and results hub on `127.0.0.1` and opens it in your browser. Once maps are fitted, the **Report** tab shows interactive multi-map **Convergence maps** above the PRISMA **Study selection** funnel and adds an **Export HTML** button to download the standalone results report. It prints one JSON startup line, then outputs your feedback as JSON when you click **Finish review** (or after `--idle-minutes` of inactivity). Pass `--no-open` to print the full tokenized URL without launching a browser—handy for SSH port forwarding. Writes only to `REVIEW/pilot/`.

## cbma-review/scripts/pilot.py

Terminal and chat fallback when you can't open a browser, and also how the agent records verdicts or parse flags you give it in chat.

| Subcommand | What it does |
|---|---|
| `sheet REVIEW --stage abstract\|fulltext\|selection [--excludes 10] [--seed S]` | Generates `pilot/sheet_<stage>.md` with decisions to review |
| `record REVIEW --stage STAGE --pmid PMID [--analysis ID --target NAME] --verdict agree\|disagree [--criterion ID] [--note "..."]` | Logs one human verdict |
| `summary REVIEW` | Prints agreement rates per stage and disagreements grouped by criterion |
| `flag-parse REVIEW --pmid PMID --issue ISSUE [--analysis ID] [--note "..."]` | Flags a bad parse (`merged`, `split`, `contrast`, `missing`, `coordinates`, `features`, `other`; or `none` to clear) |
| `parse-report REVIEW` | Writes `results/parse_report.{json,md}` comparing flagged NeuroStore parses against reparsed extractions |

## cbma-review/scripts/trim.py

`trim.py REVIEW [--pmid PMID]` previews how much the trimmed full-text view cuts per source—or prints one paper's trimmed Markdown when you pass `--pmid`.

## pubmed-search/scripts/pubmed_search.py

`pubmed_search.py REVIEW [--query Q] [--pmids-file FILE] [--date-from YYYY/MM/DD] [--date-to YYYY/MM/DD] [--email ADDRESS]` reads `search:` from `review.yaml` (unless overridden by flags) and writes `search/records.jsonl` and `search/search_log.json`. In NeuroStore modes, it fetches PubMed records for NeuroStore's candidate PMIDs. Result sets over 9,999 hits are automatically split into publication-date windows, and the script exits non-zero if the retrieved count doesn't match what PubMed reported. Setting `NCBI_API_KEY` is optional and raises the rate limit from 3 to 10 requests per second.

## pubmed-search/scripts/check_known.py

`check_known.py REVIEW [--pmids PMID ...] [--file FILE]` checks whether your search caught a list of known PMIDs and explains any misses (`not_in_pubmed`, `outside_dates`, `query_does_not_match`, `not_in_neurostore`, `neurostore_no_coordinates`, or `neurostore_query_does_not_match`). Saves `search/known_check.json`, which the pilot and review page both read.

## neurostore/scripts/neurostore.py

| Command | What it does |
|---|---|
| `neurostore.py search REVIEW` | Runs `search.neurostore` and writes `search/neurostore_pmids.txt` plus the search log |
| `neurostore.py records REVIEW` | Fetches NeuroStore coordinates (`extraction.neurostore`) and structured study records for studies passing abstract screening |
| `neurostore.py count REVIEW` | Checks hit counts for title/abstract search vs. full-text search without writing files |

## fulltext-sources/scripts/gather_fulltext.py

`gather_fulltext.py REVIEW (--pmids-file FILE | --all | --index-only)` retrieves and normalizes articles from `fulltext.sources` in order, writing `docs/<pmid>/` and `fulltext/index.jsonl`. Normally called with `--pmids-file fulltext/needed.txt`; pass `--index-only` to test local folder mapping without downloading anything.

## fulltext-sources/scripts/docnorm.py

`docnorm.py FILE --pmid PMID --out DIR [--format auto|jats|html|elsevier|text] [--source NAME]` normalizes a single article file so you can inspect how a tricky coordinate table parses.

## cbma-nimare/scripts/run_meta.py

`run_meta.py REVIEW [--targets NAME ...] [--estimator mkdadensity|ale|kda] [--corrector fdr|montecarlo|bonferroni] [--min-studies 10] [--unknown-space mni|exclude] [--output-dir results/meta]` runs one NiMARE meta-analysis per target from the exported NiMADS files, reading defaults from `review.yaml` `meta:`. It then brings `results/compose/project.json` up to date with the maps it fitted. A review needs it only when its meta-analyses run on your computer.

## neurostore/scripts/compose.py

Puts a finished review in your Neurosynth Compose account as a project. See [Your project on Neurosynth Compose](../guide/results.md#your-project-on-neurosynth-compose).

| Command | What it does |
|---|---|
| `compose.py login` | Opens the Neurosynth Compose sign-in page in your browser and waits for your approval. `--start` only prints the link; `--finish` waits for a sign-in started that way; `--no-browser` prints the link instead of opening it. |
| `compose.py whoami` | Shows whether you are signed in, and as whom |
| `compose.py logout` | Revokes the sign-in and removes it from this computer |
| `compose.py status REVIEW` | Says whether the review can be pushed, whether it was, and what a push would send |
| `compose.py push REVIEW` | Creates the project, or updates it if the review was pushed before, from `results/compose/project.json` (which it writes again with the ids it made). Without maps made on your computer, the meta-analyses are set up on Compose to run there, and the output says `"maps": "not run"`. `--dry-run` sends nothing and lists what would be sent; for a review already pushed, it also reads Compose and previews the fixes made there that the push would keep, and which of the review's changed decisions would land. `--public` makes the project public. `--maps` uploads the maps, which Compose stores in a public NeuroVault collection; `--no-maps` holds them back. |
| `compose.py pull REVIEW` | Reads the fixes made to the project on Compose (records moved, analyses ticked, study versions swapped), records them in `compose/edits.json`, and adds the ones that disagree with the judges to your feedback. Writes the project as Compose holds it to `compose/remote.json`, in the shape of `results/compose/project.json`. Sends nothing. A push does this first and keeps the fixes. |
| `compose.py decline REVIEW` | Records that you don't want this review pushed, so the agent stops offering |

`compose.py --env staging ...` targets the staging platform.

## cbma-nimare/scripts/report.py

`report.py REVIEW [--out FILE] [--map corrected|uncorrected] [--artifact]` generates the interactive NiiVue report (`results/report.html`). Pass `--artifact` to write `results/report_artifact.html` formatted for Claude's Artifact tool.
