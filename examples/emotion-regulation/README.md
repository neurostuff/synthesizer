# Emotion regulation (the default mode)

This example produces three maps of instructed emotion regulation:

- **down-regulation:** actively decreasing an emotional response via cognitive reappraisal;
- **up-regulation:** actively increasing an emotional response via cognitive reappraisal;
- **maintain:** passively experiencing emotional stimuli without regulating.

It's a real review planned in a few minutes by a user new to Synthesizer, and it's the source of the screenshots throughout these docs. The `review.yaml` here is the exact protocol that ran, scored against NeuroMetaBench's expert meta-analysis of emotion regulation.

**Mode:** NeuroStore records with combined screening and selection (the default; see [Choosing a mode](../../docs/modes.md)).

## How it was planned

Here is a condensed transcript of the planning dialogue between the agent and the user:

| Step | Agent asked | User answered |
|---|---|---|
| Opening | *"I want to run a meta-analysis on emotional regulation"* | — |
| Round 1 | Where should the studies come from? | NeuroStore (recommended) |
| | Which model should the judges use? | `claude-sonnet-5-5` (recommended) |
| Round 2 | What should the judges read? | NeuroStore's records (recommended) |
| | Which contrasts should the meta-analysis target? | Three: down-regulation, up-regulation, maintain |
| | Should adjacent paradigms be in scope? | Pool clinical and healthy samples |
| | *Extra constraints from the user:* | Only fMRI; drop ROI and small-volume-corrected analyses at selection; exclude empathy and perspective-taking tasks; no between-group contrasts; require reappraisal for both regulation meta-analyses |
| Search | 2,359 hits—many looked unrelated due to bare "up-/down-regulation" terms. Narrow the query? | Narrow it (free, since nothing was judged yet) |
| | Do you know studies that belong? | Provided two PMIDs |

After registering the protocol:

- The **pilot** judged 40 abstracts and 8 NeuroStore records.
- On the **review page**, the user checked 74 piloted decisions (7 abstracts, 4 records, and 63 analysis × meta-analysis cells) and agreed with every one, so no amendment was needed.
- The **full run** paused once when the user hit a subscription usage limit and picked back up cleanly once the quota reset.

## What it found

| Stage | Studies |
|---|---|
| Found in NeuroStore | 1,847 |
| Passed abstract screening | 628 |
| Had a NeuroStore record | 580 (48 had no record and were reported as not retrieved) |
| Included | 153 |

| Meta-analysis | Studies | Analyses |
|---|---|---|
| `down_regulation` | 131 | 189 |
| `up_regulation` | 23 | 27 |
| `maintain` | 57 | 83 |

![The results page of this review](../../docs/assets/results-report.png)

## Against the benchmark

Scored against the expert emotion-regulation meta-analysis in NeuroMetaBench (88 included studies) alongside autonima's full-text NeuroStore run:

| Metric | This review | autonima (NeuroStore + full text) |
|---|---|---|
| Experts' studies found by search | 0.90 | 0.75 |
| Experts' studies included | 0.53 | 0.74 |
| Map correlation: down-regulation | **0.91** | 0.82 |
| Map correlation: up-regulation | 0.66 | 0.66 |
| Map correlation: maintain | 0.71 | 0.76 |

The resulting maps matched the experts as closely as—or more closely than—autonima's full-text run; for down-regulation, significant voxels overlapped the expert map with a Dice coefficient of 0.73 (vs. autonima's 0.67).

It did include fewer of the 88 expert papers: 9 weren't matched by the search, 5 lacked a NeuroStore feature record, and 27 were screened out at full text. You can inspect every excluded paper and its deciding criterion on the review page, and adding `- type: pmc` after `neurostore` under `fulltext.sources` would have pulled PMC articles for studies missing a NeuroStore record.

## Run it

```bash
mkdir emotion_regulation && cp synthesizer/examples/emotion-regulation/review.yaml emotion_regulation/
```

Then ask your agent:

> Use the cbma-review skill on ./emotion_regulation. Go through the review.yaml with me, then pilot.

You can also start with an empty folder as shown in the [quick start](../../docs/quickstart.md) and let the agent build a fresh protocol with you.

## Adapting it for your question

- **Regulation strategies:** Both regulation meta-analyses currently require cognitive reappraisal. Edit the local criteria if you want to pool multiple strategies or carve out expressive suppression as its own map.
- **Clinical comparisons:** This setup pools clinical and healthy samples while excluding between-group contrasts at selection. To compare patients vs. controls directly, drop the between-group exclusion and define separate directional meta-analyses.
- **Unannotated studies:** Add `- type: pmc` under `fulltext.sources` right below `neurostore` if you want judges to fall back to PMC articles when a NeuroStore record isn't available.
