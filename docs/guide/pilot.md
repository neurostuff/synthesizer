# Pilot and review page

## Why pilot

Eligibility criteria almost always have edge cases you won't notice until real papers hit them. A pilot runs the whole pipeline on a small random sample first so you can inspect the judges' reasoning before screening hundreds or thousands of records. Amending a criterion after a pilot only re-opens those piloted items, which makes early fixes fast and cheap. The agent recommends running a pilot by default unless you tell it to skip straight to the full run.

## What it runs

- **About 40 abstracts:** chosen with a seeded random sample rather than taking the oldest papers. Any known studies you named during planning are placed first, taking up to half the sample.
- **Retrieval for passing abstracts:** either NeuroStore study records or full-text articles.
- **About 8 studies at full text:** if judges are reading NeuroStore records, the agent prints one example record so you can see exactly what they're working from.
- **Coordinates and selection** for the studies that pass full-text screening.

Because the sample uses a fixed seed, re-running a pilot after an amendment re-judges the exact same set of studies so you can see whether your edit fixed the problem.

## The review page

Once the pilot finishes, the agent opens the local **review page** in your browser (if no local browser is available, it prints a link you can open yourself). The same page serves both pilots and completed runs: before maps are fitted it focuses on study counts and audit queues, and after meta-analysis it puts **Convergence maps** right at the top with an **Export HTML** button to download a standalone shareable report.

![The review page showing a decision alongside highlighted evidence quotes](../assets/review-page-decision.png)

| Tab | What it's for |
|---|---|
| **Report** | Overview of maps (once fitted), study-selection counts, known studies, and automated checks—click any exclusion to inspect those studies |
| **Abstracts** | Checking abstract screening calls, sorted with known studies, borderline cases, and exclusions first |
| **Full texts** *(or Full records)* | Auditing full-text or record decisions right beside the highlighted quotes the judge relied on |
| **Analyses** | Reviewing which analyses were assigned to each meta-analysis, surfacing eligible studies with zero selected analyses |
| **Feedback** | Viewing your agreement rates and disagreements grouped by criterion, adding general feedback, and finishing the review |

Click **Help** in the top bar on any tab for a quick walkthrough of that view. To look at one meta-analysis at a time (the analyses it collected and, after a full run, its clusters), select it in the Report's meta-analysis table or its map.

**What counts as "Borderline"?** The review page surfaces decisions that a single different reading could flip—such as a study included while one criterion stayed unclear, a study excluded on a single criterion alongside an unclear one, or an analysis left out of a meta-analysis even though no criterion actually failed.

### Verdicts

For each decision you inspect, press **A** (**Agree**) or **D** (**Disagree**). When you disagree, select which criterion the judge misapplied and optionally jot down how it should be worded. **Verdicts don't change any decision.** They're feedback: to keep the review reproducible, your disagreements feed into a protocol amendment instead (see below), and nothing changes until you approve it. If you notice something the judges got wrong, the fix is a criteria revision.

### Parse flags

If a study's underlying input looks wrong—for example, merged analyses, a swapped contrast direction, missing tables, or inaccurate NeuroStore features—click **"Was this study parsed wrongly?"**. Changing your criteria won't fix a bad parse; instead, the agent will try to fall back to the paper's full text and reparse that single study ([Reparsing](neurostore.md#reparsing-a-study-from-its-article)).

!!! tip "Chat with the agent for custom checks anytime"
    You aren't limited to the buttons on the review page. You can chat with your agent at any point to trigger custom checks—for example, asking it to verify a NeuroStore record against available full text (such as PubMed Central) or inspect why a specific paper was excluded.

### Finishing

Anything that isn't about a single decision or criterion—say, "the population rule feels too strict overall"—goes in the **General feedback** box on the **Feedback** tab. Click **Finish review** when you're done. That sends your structured findings back to the agent (agreement rates, disagreements grouped by criterion, your general feedback, and any parse flags) without altering any existing decisions in your review. If the agent runs another stage while the page is open, click **Reload**.

## Amending

Based on your review page feedback, the agent proposes wording edits for any criteria you disagreed on and shows which piloted studies each edit would affect. Because judgments have already been recorded, the agent can't change the protocol on its own—it gives you a one-line confirmation command to run in your terminal, then re-runs only the re-opened pilot items so you can check the updated decisions. If no edits are needed, the full run continues under protocol v1 and keeps all of your pilot decisions.

## Auditing a complete run

When the entire review finishes, the agent offers to open the review page again. You don't have to read hundreds of papers one by one—focus on the high-signal views first:

- **Report → Convergence maps & Study selection:** inspect the maps right at the top (overlay multiple meta-analyses if helpful), then scan the **Study selection** funnel. Every exclusion criterion shows how many papers it removed, and clicking any criterion drills straight into those studies.
- **Report → "Worth a look":** surfaces only the automated checks that actually triggered, such as studies likely lost because full text or records were missing, one paper contributing an outsized share of a meta-analysis's analyses, or brain clusters driven by three or fewer studies.
- **One meta-analysis at a time** (from the Report's maps): lets you scan the exact contrast names pooled into each meta-analysis.
