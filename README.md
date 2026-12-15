# Synthesizer

**Evidence synthesis for neuroimaging, run by your own coding agent.**

Synthesizer runs a systematic neuroimaging **review** inside your coding agent—Claude, Codex, or Gemini, in the desktop app or terminal. It requires a coding agent that can launch isolated subagents or headless CLI sessions (not plain single-thread Chat), so every batch is judged cleanly without filling up your conversation. You describe your research question in plain English, plan the review with the agent, and get statistical brain maps for each meta-analysis (made on your computer, or on Neurosynth Compose) along with a local web page to check every decision.

![The results page of an emotion regulation review](docs/assets/results-report.png)

*Interactive results report from an emotion regulation meta-analysis ([see the example](examples/emotion-regulation/)).*

- **Runs on your existing subscription.** You don't need an API key or a separate LLM client. Each judge is a fresh headless session of the CLI you're already signed into (`claude -p`, `codex exec`, or `gemini -p`). Because those sessions share your subscription's usage limits, a large review can hit a cap partway through; when that happens, the runner stops cleanly and picks back up once your quota resets.
- **Uses NeuroStore records by default.** Studies come from [NeuroStore](https://neurostore.org) (the neuroimaging database behind Neurosynth Compose), where peak coordinates are already extracted. By default, judges read NeuroStore's structured summary of each study's analyses instead of downloading and reading full articles.
- **Keeps a verifiable audit trail.** Your eligibility criteria are registered before any paper gets judged, and every decision is validated by Python scripts and saved with the supporting evidence. Once judging starts, the agent can't change the protocol—only you can amend it from your terminal.

## Quick start

### Option A: Install as a plugin *(recommended for desktop apps)*

Synthesizer ships native plugin manifests for Claude, Codex, Antigravity, and Cursor:

- **Claude desktop app (Code tab) or Claude Code**, from a terminal:
  ```bash
  claude plugin marketplace add neurostuff/synthesizer
  claude plugin install synthesizer@synthesizer
  ```
  (In a Claude Code session, the same steps are `/plugin marketplace add neurostuff/synthesizer` and `/plugin install synthesizer@synthesizer`.)
- **Codex desktop app or Codex CLI:**
  ```bash
  codex plugin marketplace add https://github.com/neurostuff/synthesizer
  codex plugin add synthesizer@synthesizer
  ```
- **Antigravity:** `agy plugin install https://github.com/neurostuff/synthesizer` (or `git clone https://github.com/neurostuff/synthesizer ~/.gemini/config/plugins/synthesizer`)
- **Cursor:** `/add-plugin neurostuff/synthesizer`

Then open an empty folder for your reviews (e.g. `~/reviews`) in your desktop app or terminal and ask:

> Use the cbma-review skill to plan a meta-analysis of emotion regulation in ./emotion_regulation

On the first run, the agent bootstraps the pinned Python environment (`bootstrap.py`) automatically.

### Option B: One-line workspace setup *(no plugin needed; desktop apps and terminal)*

If plugins are blocked on your account (common on organization plans), or you prefer a self-contained workspace with skills, agent files, and `.venv` pre-built upfront:

```bash
curl -fsSL https://raw.githubusercontent.com/neurostuff/synthesizer/main/install.sh | bash -s -- ~/reviews
```

Then start your agent there (`cd ~/reviews && claude`, `codex`, or `gemini`)—or open `~/reviews` in Claude Desktop's **Code** tab or the Codex desktop app.

The agent walks through two short rounds of planning questions, drafts `review.yaml`, runs a small pilot, and opens a review page in your browser so you can audit its judgments before running the full literature. See the **[quick start](docs/quickstart.md)** for a full step-by-step walk-through.

## Choosing a mode

| | **NeuroStore records** (default) | NeuroStore with full text | PubMed with NeuroStore's coordinates | PubMed with judged extraction |
|---|---|---|---|---|
| Studies found in | NeuroStore | NeuroStore | PubMed | PubMed |
| Judges read | NeuroStore's structured study record | full article text | full article text | full article text |
| Coordinates from | NeuroStore | NeuroStore | NeuroStore, with judges extracting any missing studies | judges extracting from tables |
| Articles needed? | no | yes | yes | yes |
| Subscription usage | lowest | moderate | higher | highest |

All four modes produce brain maps that match expert meta-analyses about equally well. Where they differ is how many studies they retrieve and how much of your subscription quota they use—[Choosing a mode](docs/modes.md) breaks down the benchmark numbers.

## Documentation

The docs are published at **[neurostuff.github.io/synthesizer](https://neurostuff.github.io/synthesizer/)** and can also be read directly in [`docs/`](docs/README.md):

| | |
|---|---|
| [Quick start](docs/quickstart.md) | installing, running your first review, and what each step looks like |
| [Choosing a mode](docs/modes.md) | comparing the four modes on the NeuroMetaBench benchmark |
| [How it works](docs/how-it-works.md) | overview of the stages, judges, ledger, and protocol locking |
| [User guide](docs/guide/planning.md) | planning, piloting, running, NeuroStore, full text, and results |
| [Reference](docs/reference/review-yaml.md) | `review.yaml`, scripts, folder layout, agent harnesses, and troubleshooting |
| [Examples](examples/) | two benchmarked reviews (emotion regulation; gray matter in PTSD) plus two showing full-text and PubMed modes |

## Benchmark

Synthesizer has been evaluated against expert meta-analyses in NeuroMetaBench (comparing against [autonima](https://github.com/neurostuff/autonima), the standalone Python pipeline this package adapts into agent skills).

**PubMed with judged extraction:** Three agent setups (two on Codex, one on Claude Code) ran the same criteria as autonima's best runs across eight meta-analyses:

| | autonima | the three skills setups |
|---|---|---|
| Screening F1 against the experts' included studies | 0.42 | 0.42 to 0.45 |
| Mean correlation of each map with the expert map | 0.73 | 0.71 to 0.73 |

None of the differences were statistically significant (Wilcoxon: screening F1 P ≥ 0.25, map r² P ≥ 0.16), though map r² and final recall were slightly lower across all three setups.

**NeuroStore records (default mode):** Two reviews planned from scratch by users new to Synthesizer, compared with autonima's NeuroStore full-text run on the same benchmarks:

| | Experts' studies included | Map correlation with the experts' map |
|---|---|---|
| [Emotion regulation](examples/emotion-regulation/), down-regulation | 0.53 (autonima 0.74) | **0.91** (autonima 0.82) |
| [Gray matter in PTSD](examples/ptsd-vbm/), PTSD < controls | 0.71 (autonima 0.81) | **0.87** (autonima 0.83) |

In autonima's evaluation across nine meta-analyses, reading NeuroStore records produced maps on par with reading full text (mean r² 0.52 vs. 0.51), while including about 12% fewer of the experts' studies. Full runs and scoring scripts live in [autonima-results](https://github.com/neurostuff/autonima-results).

## What the scripts enforce

The agent handles scientific judgments, while small Python scripts take care of mechanical bookkeeping that shouldn't rely on an LLM's memory. Most of these safeguards come directly from bugs caught in [autonima's issue tracker](https://github.com/neurostuff/autonima/issues):

| Rule | Autonima failure it prevents |
|---|---|
| PubMed esearch windows split past 9,999 hits; retrieved count must equal reported count | silent truncation at 10k (#53) |
| Keeps all structured abstract sections, full titles, the article's own DOI, and string PMIDs | truncated abstracts/titles, citation DOIs, integer PMIDs yielding 0 studies (#56) |
| Failures stay pending and are retried rather than saved as decisions | failed screenings cached permanently |
| Unavailable full text is tracked separately from exclusions in PRISMA | retrieval failures counted as eligibility exclusions |
| Missing selection decisions are omitted from export instead of becoming `false` | missing annotations exported as excluded |
| Every judge-extracted xyz coordinate is verified against its table row (or dropped) | sign errors and invented foci reaching NiMARE |
| Duplicate tables are flagged during normalization | double-weighted studies (#60) |
| Reference lists are stripped from full text before judging | bibliographies confusing the model (#67) |
| Unknown `review.yaml` keys raise errors immediately | typos silently ignored (#58) |
| Criteria IDs are numbered per stage; decisions hash criteria, skill text, and inputs | renumbered IDs reusing stale decisions; manual prompt versioning |
| Full-text evidence quotes are checked against the text the judge read | ungrounded exclusion reasons (#38) |
| Installed skills and settings are locked; `status` flags later edits | skills or judge settings drifting mid-review without a record |
| Nothing is judged without a registered protocol; after the first judgment, only you can amend it in a terminal with a reason | criteria silently revised after seeing results |

Synthesizer doesn't import `autonima`—it implements the same systematic-review workflow natively as agent skills.

## Tests

```bash
uv run --group test --group meta pytest tests
```

The test suite runs offline using local fixtures and mock judge CLIs. It checks PubMed parsing and date-window splitting, NeuroStore search and records, JATS/HTML normalization and coordinate verification, the stage runner across every judge harness (including a fake model server for open-weights judges), the package lock, an end-to-end review, and the documentation itself (confirming every example passes `ledger.py init`, every documented CLI flag exists, and every link resolves).

To preview the docs site locally while editing:

```bash
uv run --group docs python docs_build.py serve
```

Pull requests build the site with Zensical in strict mode so broken links or anchors fail CI, and pushes to `main` publish to GitHub Pages (`.github/workflows/docs.yml`).

## Status

Synthesizer is under active development. Current priorities are tighter **Neurosynth Compose integration** (opening a Compose project directly in your agent via "Start Review with your Agent" and pushing results back) and reducing token usage per stage.

Until December 2026 this package was named `autonima-skills`. Existing workspaces installed under that name continue to work—both the old clone folder and lock file are still recognized.
