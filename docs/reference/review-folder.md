# The review folder

Everything a review produces lives on disk inside its own folder—nothing critical stays trapped in your chat history, which is why you can close a session and pick up cleanly later.

```text
REVIEW/
  review.yaml                 your protocol: question, search, criteria, sources, meta-analyses
  protocol/v001.json ...      registered protocol versions, hash-chained (append-only)
  search/
    records.jsonl             one PubMed metadata record per candidate PMID
    search_log.json           query, date windows, reported vs. retrieved counts
    neurostore_pmids.txt      NeuroStore candidate PMIDs (NeuroStore modes)
    neurostore_search_log.json
    known_check.json          known-study recall results (check_known.py)
  neurostore/
    analyses.json             NeuroStore analyses, frozen when first fetched
    features.json             NeuroStore extracted features, frozen (records mode)
    records/<pmid>.md         each study's formatted NeuroStore record
    records/<pmid>.analyses.json
    text_records.json         which studies got a record and why others didn't
    unavailable.csv           studies without usable analyses and the reason
  fulltext/
    needed.txt                studies that passed abstract screening
    index.jsonl               per-study retrieval outcome across each source
    raw/                      cached PMC downloads
  docs/<pmid>/                normalized text.md, tables/<id>.json, and meta.json
  work/<stage>/
    batch_*.json              pending batches queued for judges
    judge_responses/          raw CLI outputs, input hashes, and parsed responses per attempt
  decisions/<stage>.jsonl     accepted decisions (append-only, written by ledger.py)
  analyses/<pmid>.json        accepted analyses and verified coordinates
  pilot/
    feedback.jsonl            your agree/disagree verdicts from the review page, pilot.py or your fixes on Compose
    criterion_notes.jsonl     notes you left on individual criteria
    parse_flags.jsonl         studies you flagged as misparsed
    findings.md               readable summary generated when clicking Finish review
  results/
    criteria.json             all numbered criteria
    prisma.json               PRISMA counts and full protocol history
    nimads/                   studyset.json and annotation.json
    compose/project.json      the review as a Neurosynth Compose project; what a push sends
    meta/<meta-analysis>/            NiMARE NIfTI maps and summary.json (when run on your computer)
    report.html               self-contained interactive NiiVue results page (when run on your computer)
    parse_report.{json,md}    side-by-side NeuroStore parse report (optional)
  compose/
    link.json                 the Neurosynth Compose project this review was pushed to (optional)
    pushed.json               what the last push wrote, and the review's own decision for each item
    edits.json                the fixes made on Compose that stand, with who and when
    remote.json               the project as Compose held it at the last pull, in the shape of results/compose/project.json
```

`results/compose/project.json` is a standard export, like `results/nimads/`: rebuilt from the review whenever it is exported, and it travels with a copied folder. It has two parts. `compose` holds the project in the fields Compose accepts: its curation, the studyset and annotation (with their NeuroStore ids once pushed), and each meta-analysis with its specification. `local` holds what stays on your computer: ids, each study's NeuroStore version, and which maps were made here. `compose/` is different: it ties this folder to one particular project on Compose.

## What you may touch

| Path | Safe to edit? |
|---|---|
| `review.yaml` | Yes—freely before registration, and via `ledger.py amend` after judging begins. |
| `pilot/` | Update through the review page or `pilot.py` rather than editing JSONL by hand. |
| `results/` | Regenerate via `export`, `run_meta.py`, or `report.py`; hand edits get overwritten. |
| `decisions/`, `analyses/`, `protocol/` | **Don't edit.** `ledger.py` is the only valid writer, and manual edits break the audit trail. |
| `compose/link.json` | **Don't edit or delete.** It ties the review to its Neurosynth Compose project; without it the next push makes a second project. |
| `work/` | Leave intact—it holds the complete raw record of every judge call. |
| `neurostore/features.json` | Deleting this file forces a fresh fetch of NeuroStore features; any changed study record will re-open only that study's decisions. |
| `fulltext/raw/` | Safe to delete to free disk space, though re-running retrieval will download PMC files again. |

## Copying and sharing

Aside from any local full-text folders stored outside it, a review folder is completely self-contained. When archiving a finished project for a paper or repository, keep both the full `REVIEW/` directory and your workspace's `.synthesizer.lock` file (so anyone can see the exact package commit and environment used). If `work/` grows large, compress it into a tarball rather than deleting it so you keep the raw judge responses for auditing.
