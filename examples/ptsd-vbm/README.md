# Gray matter in PTSD (clinical structural review, default mode)

This example runs a clinical, structural neuroimaging meta-analysis: voxel-based morphometry (VBM) studies comparing gray matter volume or density between people with post-traumatic stress disorder (PTSD) and control groups, split into two directional maps:

- `ptsd_lt_controls` (PTSD < controls)
- `ptsd_gt_controls` (PTSD > controls)

Like the emotion regulation example, this is a real review planned by a first-time user and benchmarked against NeuroMetaBench's expert meta-analysis. It illustrates how the default NeuroStore records mode handles structural between-group contrasts—and because the search returns just 78 records, it's also the fastest benchmark example to try as a first run.

**Mode:** NeuroStore records (default; see [Choosing a mode](../../docs/modes.md)), with analysis selection as its own stage after full-text screening, as in the benchmarked run.

Note that `search.date_to` stops at 2020 to match the published benchmark meta-analysis—delete that line if you want an up-to-date review.

## What it found

| Stage | Studies |
|---|---|
| Found in NeuroStore | 78 |
| Passed abstract screening | 45 |
| Had a NeuroStore record | 42 (3 lacked a record and were reported as not retrieved) |
| Included | 22 |

| Meta-analysis | Studies | Analyses |
|---|---|---|
| `ptsd_lt_controls` | 17 | 20 |
| `ptsd_gt_controls` | 3 | 3 |

Three studies are too few for a reliable CBMA map (and the expert benchmark has no PTSD > controls map), so only `ptsd_lt_controls` is scored below.

## Against the benchmark

Compared with NeuroMetaBench's expert PTSD VBM meta-analysis (21 included studies) and autonima's full-text NeuroStore run:

| Metric | This review | autonima (NeuroStore + full text) |
|---|---|---|
| Experts' studies found by search | 0.95 | 0.86 |
| Experts' studies included | 0.71 | 0.81 |
| Share of included studies also in expert review | 0.68 | 0.71 |
| Map correlation (PTSD < controls) | **0.87** | 0.83 |
| Overlap of significant voxels (Dice) | **0.57** | 0.51 |

Even with slightly fewer included studies than autonima, this map tracked the expert meta-analysis more closely. Two later iterations by the same user brought in more studies (20 and 23 in the final map) and scored *r* = 0.85 and 0.80.

## Run it

```bash
mkdir ptsd_vbm && cp synthesizer/examples/ptsd-vbm/review.yaml ptsd_vbm/
```

Then ask your agent:

> Use the cbma-review skill on ./ptsd_vbm. Go through the review.yaml with me, then pilot.

## Adapting it for your question

- **Another clinical population or modality:** Swap out the search terms, population criteria, and meta-analysis descriptions while keeping the same two-direction layout (patients < controls and patients > controls).
- **Small-volume correction (SVC):** This protocol excludes ROI and SVC analyses. Because NeuroStore records report where the model was fit separately from where inference was performed, your criteria can explicitly rule out SVC.
- **Control groups:** Right now, both healthy and trauma-exposed controls are accepted together. If you want to separate them, define distinct meta-analyses for each control comparison.
