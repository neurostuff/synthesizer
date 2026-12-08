# How it works

A Synthesizer review splits responsibilities across three roles:

- **You** set the scientific question, eligibility criteria, and meta-analyses, then audit the results.
- **The orchestrator** (the agent session you chat with) helps plan the review, launches each stage, reads summary reports, and stops to ask whenever a scientific or protocol decision comes up. It doesn't screen or extract papers itself.
- **The judges** make the actual screening, extraction, and selection calls. Each judge is a fresh, tool-free headless session of your coding agent's CLI. It receives one batch of items, the stage's skill instructions, and the full inputs, then returns a single JSON response.

Between those sessions, small deterministic Python scripts handle everything that shouldn't depend on LLM memory: running complete searches where retrieved counts match reported totals, normalizing full-text articles and tables, validating every judge's JSON against its inputs, writing accepted decisions, and exporting coordinates to NiMARE.

## The stages

| Stage | Default mode (NeuroStore records) | PubMed modes |
|---|---|---|
| 1. Search | Searches NeuroStore's index, then fetches PubMed metadata for those PMIDs | Runs a complete, de-duplicated PubMed search |
| 2. Abstract screening | Judges evaluate 25 abstracts per batch | Same |
| 3. Retrieval | Pulls NeuroStore's structured record and analyses for each study | Gathers full-text articles from PMC and any local folders you provide |
| 4. Full-text screening | Judges read each study's record and decide eligibility **and** meta-analysis selection in a single pass (combined mode), 2 studies per batch | Judges read 2 full articles per batch |
| 5. Coordinates | Imported directly from NeuroStore | Uses NeuroStore where available; judges extract the rest from article tables |
| 6. Analysis selection | Completed during stage 4 | One judge per study evaluates every analysis × meta-analysis pair |
| 7. Meta-analysis | NiMARE fits one map per meta-analysis | Same |

You pick a mode during planning—[Choosing a mode](modes.md) compares all four. You can also blend them, such as reading NeuroStore records first and falling back to PMC articles for studies NeuroStore hasn't annotated yet (see [NeuroStore](guide/neurostore.md) and [Full text](guide/full-text.md)).

## The judges

Each judge only sees the context handed to its batch: the stage skill instructions, your numbered criteria, and the batch's inputs (abstracts, NeuroStore records, normalized articles and tables, or extracted analyses). It has no tools to browse the web or open other files, and it produces one structured reply.

The judge model and reasoning effort are fixed per stage and saved in the registered protocol so a review never quietly switches models halfway through (see [Harnesses and judges](reference/harnesses.md)).

**Subscription billing.** Judges run through your CLI's normal login, so you don't need an API key and won't receive a separate bill. They do count toward your plan's rolling usage limits alongside your main chat session. If a runner hits a cap, it stops cleanly so you can resume after the reset ([Running a review](guide/running.md#usage-limits)).

## The ledger

`ledger.py` is the only script that writes accepted decisions. Before recording anything from a judge's response, it verifies that:

- every item in the batch received an answer;
- every criterion was explicitly marked `met`, `not_met`, or `unclear`;
- any `include` decision has every inclusion criterion marked `met`;
- any full-text `include` supplies supporting evidence quotes.

Items that fail validation—or time out—stay **pending** and are retried up to three times. For full-text screening, the ledger also checks each quoted excerpt against the text the judge read; if a quote doesn't match, it's flagged on the decision and surfaced at the top of the review page. When judges extract coordinates from tables, every `(x, y, z)` focus is checked against its source table row—points that don't appear there are dropped and reported in the export summary.

Four safeguards follow directly from this design:

- **Execution errors stay pending.** A timeout, malformed JSON, or rejected output is retried rather than recorded as an exclusion.
- **Unavailable papers are tracked separately.** If no text or NeuroStore record exists for a study, PRISMA counts it as "not retrieved" instead of excluded.
- **Missing selections aren't coerced to `false`.** Any analysis lacking a valid selection decision is omitted from the export rather than marked excluded.
- **Full provenance on every row.** Each decision records the exact harness, model, reasoning effort, and transport that produced it—for example, `claude-code/claude-sonnet-5-5/effort-low/single-response-v3`.

## The protocol

`review.yaml` defines your question, search query, stage criteria, sources, and meta-analyses. Nothing can be judged until you confirm the numbered criteria and the agent registers the file as `protocol/v001.json`.

- **Before the first judgment,** edits are free—the agent simply registers an updated version.
- **Once judging has begun** (including during a pilot), changing `review.yaml` requires an **amendment**. Only you can run `ledger.py amend` in your own terminal, with a written `--reason`. It prints a diff, shows exactly how many existing decisions will re-open, and asks you to type confirmation.

Every protocol version is preserved and hash-chained to the one before it, and the final results include the complete amendment history.

**Selective invalidation.** Every saved decision stores two hashes: a *criteria hash* (covering the stage's criteria, instructions, and skill file) and an *input hash* (covering the exact text or analyses the judge read). A decision stays valid as long as both hashes match, so an amendment only re-opens what it actually affects:

| What you changed | What re-opens |
|---|---|
| An abstract criterion | Abstract decisions only (criteria IDs are numbered independently per stage) |
| A full-text criterion | Full-text decisions |
| A meta-analysis's local criteria, or the global criteria | Selection decisions |
| A study's full text or NeuroStore record | That study's decisions from that stage onward |

See [How changes propagate](../skills/cbma-review/references/review-spec.md#how-changes-propagate) for the full invalidation matrix.

## The package lock

When you run `install.sh`, Synthesizer hashes every installed skill, script, and judge setting—plus your Python interpreter path—into `.synthesizer.lock`. Running `ledger.py status` reports if any of those files have changed since installation. In Claude Code, `.claude/settings.json` also blocks the agent from editing installed skills or agent files directly. Because modifying a judge skill invalidates every decision for that stage, it's best to finish active reviews before updating the package.

## What you get

Inside `REVIEW/results/`, you'll find:

- PRISMA counts (`prisma.json`), numbered criteria (`criteria.json`), and the full protocol history;
- a standard NiMADS studyset and annotation (`nimads/`);
- NiMARE statistical maps and summaries for each meta-analysis (`meta/<meta-analysis>/`);
- a self-contained interactive report (`report.html`).

All individual decisions live in `REVIEW/decisions/`, and every judge's raw input hashes and CLI outputs are archived under `REVIEW/work/`. See [The review folder](reference/review-folder.md) for the full directory map.
