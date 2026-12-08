# Pilot and review page

## Why pilot

Eligibility criteria almost always have edge cases you won't notice until real papers hit them. A pilot runs the whole pipeline on a small random sample first so you can inspect the judges' reasoning before screening hundreds or thousands of records. Amending a criterion after a pilot only re-opens those piloted items, which makes early fixes fast and cheap. The agent recommends running a pilot by default unless you tell it to skip straight to the full run.

## What it runs

- **About 40 abstracts:** selected with a seeded random sample (`run_stage.py --limit 40 --random`), rather than taking the lowest PMIDs (which are simply the oldest papers). Any known studies you named during planning are placed first, taking up to half the sample.
- **Retrieval for passing abstracts:** either NeuroStore records or full-text articles.
- **About 8 studies at full text:** if judges are reading NeuroStore records, the agent prints one example record so you can see exactly what they're working from.
- **Coordinates and selection** for the studies that pass full-text screening.

Because the sample uses a fixed seed, re-running a pilot after an amendment re-judges the exact same set of studies so you can see whether your edit fixed the problem.

## The review page

Once the pilot finishes, the agent runs `review_page.py`, which launches a local web server on your machine and opens the review page in your browser (if no local browser is available, it prints the link so you can open it yourself). The same page serves as a unified hub for both pilots and completed runs: before maps are fitted it focuses on the PRISMA funnel and audit queues, and after meta-analysis it puts **Convergence maps** right at the top with an **Export HTML** button in the header to download a standalone shareable report.

| Tab | What it shows | What to look for |
|---|---|---|
| Report | **Convergence maps** (once fitted), the interactive **Study selection** PRISMA funnel with per-stage exclusion breakdowns, your known studies, automated checks, and the **Method & protocol** accordion | Whether study losses match your expectations; click any stage or exclusion criterion to drill straight into those studies |
| Abstracts | Known studies, uncertain calls, borderline decisions, excludes, then includes | False exclusions (an abstract exclusion is final, whereas an include still gets reviewed at full text) |
| Full texts (*Full records* in records mode, or *Records & texts* in hybrid mode) | Known studies, decisions with ungrounded quotes, borderline calls, excludes, includes, then incomplete texts | Exclusions and whether the highlighted quote actually supports the judge's reasoning |
| Analyses | Known studies, borderline calls, included studies with zero selected analyses, then the rest (analysis × meta-analysis table) | Eligible studies that silently ended up contributing to no map |
| Meta-analyses | One map at a time: selected analyses, reasons others were left out, clusters, and the studies behind each cluster | Whether each map pools the contrasts you actually intended |
| Feedback | Agreement rates per group, plus all disagreements and notes grouped by criterion | Concrete criteria edits to make before the full run |

Click **Help** in the top bar on any tab for a quick walkthrough of that view (a short guided tour also opens automatically the first time you visit a view; Abstracts and Full texts share one tour). The top bar also includes **Dark mode**, **Reload**, and—once maps are fitted—**Export HTML**.

**What counts as "Borderline"?** The review page surfaces decisions that a single different reading could flip:

- a study included even though one criterion remained `unclear`;
- a study excluded on a single criterion while another was `unclear`;
- an analysis selected for a meta-analysis despite an `unclear` criterion;
- an analysis left out of a meta-analysis even though no criterion actually failed.

### Verdicts

For each decision you inspect, press **A** (**Agree**) or **D** (**Disagree**). When you disagree, select which criterion the judge misapplied and optionally jot down how the criterion should be worded.

- **Buttons state the outcome you want.** On an excluded study, clicking **Disagree: include** means you think that study should have been included (and on an included study, **Disagree: exclude** means it should be excluded).
- **Analysis × meta-analysis cells are faster.** You don't have to pick a criterion for every cell—marking it include or exclude is enough, and **Agree with all** accepts every cell for a study in one click.
- **Verdicts don't overwrite judge decisions directly.** To keep the review reproducible, only judges make decisions under registered criteria. Your disagreements feed into a protocol amendment instead (see below).

### Parse flags

Clicking **"Was this study parsed wrongly?"** logs something distinct from a verdict: a verdict says the judge misapplied your criteria to the text it saw, while a parse flag says the input itself was wrong.

Use parse flags when analyses were merged or split incorrectly, a contrast direction is backwards, a table or analysis is missing, coordinates look wrong, or NeuroStore's extracted features don't match the paper. Changing your criteria won't fix a bad parse. For NeuroStore studies, the agent can help you reparse that single paper from its full article ([Reparsing](neurostore.md#reparsing-a-study-from-its-article)) and export a report to share with NeuroStore.

### Finishing

Click **Finish review** when you're done. That stops the local server and sends your structured findings back to the agent (agreement rates per group, disagreements and notes grouped by criterion, and any parse flags), while also saving a readable copy to `REVIEW/pilot/findings.md`. If you leave the tab open, the server shuts down automatically after three hours of inactivity. If the agent runs another stage while the page is open, click **Reload**.

The review page only writes inside `REVIEW/pilot/` and leaves every other file in your review untouched.

**No browser available?** If you're working over SSH on a remote server, you can either forward the local port using `review_page.py --no-open` or let the agent fall back to `pilot.py sheet`, `record`, and `summary` right in your terminal and chat.

## Amending

Based on your review page findings, the agent proposes one edit per criterion you disagreed on or commented on, starting from your notes and showing which piloted studies each edit would affect. The agent may read a paper itself to help draft clearer wording, though it won't manually override a judge's decision.

Because the pilot has already recorded judgments, changing `review.yaml` is a formal protocol amendment. The agent updates `review.yaml` and gives you a command to run in your own terminal:

```bash
.venv/bin/python synthesizer/skills/cbma-review/scripts/ledger.py amend REVIEW --reason "Accept distancing as a reappraisal strategy"
```

The command shows a diff of your changes, lists exactly how many decisions will re-open, and asks you to type a confirmation. It requires an interactive terminal so the agent can't amend the protocol on its own. After you confirm, the agent re-runs the re-opened pilot items so you can check the updated decisions.

If you didn't need any edits, the full run simply continues under protocol v1 and keeps all of your pilot decisions.

## Auditing a complete run

When the entire review finishes, the agent offers to open the review page again. You don't have to read hundreds of papers one by one—focus on the high-signal views first:

- **Report → Convergence maps & Study selection:** check the maps right at the top (overlay multiple meta-analyses if helpful), then scan the PRISMA-style **Study selection** funnel. Every exclusion criterion shows how many papers it removed, and clicking any criterion drills straight into those studies.
- **Report → "Worth a look":** surfaces only the automated checks that actually triggered, such as studies likely lost because full text or records were missing, one paper contributing an outsized share of a meta-analysis's analyses, or brain clusters driven by three or fewer studies.
- **Meta-analyses:** lets you scan the exact contrast names pooled into each map.

Within each group, decisions are shuffled with a fixed seed so reading the first batch gives you an unbiased random sample. When reporting your audit, include the denominators—agreeing with 10 of 10 sampled excludes tells you much less about a pool of 400 than reading 50 does.
