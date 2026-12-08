# Choosing a mode

During the first two planning questions, you'll choose where Synthesizer searches for studies, what the judges read, and where activation coordinates come from. Those choices boil down to four modes, with **NeuroStore records** as the recommended default.

## At a glance

| | **NeuroStore records** (default) | NeuroStore with full text | PubMed with NeuroStore's coordinates | PubMed with judged extraction |
|---|---|---|---|---|
| **Studies found in** | NeuroStore | NeuroStore | PubMed | PubMed |
| **Judges read** | NeuroStore's structured study record | full article text | full article text | full article text |
| **Coordinates from** | NeuroStore | NeuroStore | NeuroStore; judges extract missing studies from tables | judges extracting from every article's tables |
| **Articles needed?** | no | yes (PMC and/or local folders) | yes | yes |
| **Judge calls per study after abstracts** | 1 (screening and selection combined) | 2 | 2, plus extraction where NeuroStore has no coordinates | 3 (screening, extraction, selection) |
| **Records to screen** (9 NeuroMetaBench queries) | 8.3k | 8.3k | 22.6k | 22.6k |
| **Subscription usage** | lowest | moderate | higher | highest |
| **Best when** | you want a fast, practical review without gathering PDFs | your criteria rely on details only found in the full paper | you need full PubMed coverage or very recent papers | you want Synthesizer to extract and verify every table directly |
| **Example** | [emotion-regulation](../examples/emotion-regulation/), [ptsd-vbm](../examples/ptsd-vbm/) | [motor-imagery](../examples/motor-imagery/) | [heat-pain](../examples/heat-pain/) | `heat-pain`, removing `extraction.neurostore` |

Across all four modes, the resulting brain maps agree with expert meta-analyses at roughly the same level. The practical trade-off is between study recall and how much text you have to gather and feed to the judges (see the [benchmark data below](#what-the-benchmark-says)).

You can also mix modes. The most common hybrid is reading NeuroStore records first while listing `pmc` (or a local paper folder) right after `neurostore` in `fulltext.sources`, so studies lacking a NeuroStore record automatically fall back to their full articles.

## NeuroStore records (the default)

[NeuroStore](https://neurostore.org) indexes neuroimaging studies with their peak coordinates already extracted and—for most papers—structured metadata for each analysis: contrast name, task, whole-brain vs. ROI scope, participants, and study design. In this default mode, judges read that concise study record instead of the full paper, and in a single combined pass decide both study eligibility and which analyses belong in each meta-analysis map.

```yaml
search:
  query: '"emotion regulation"[tiab] OR reappraisal[tiab]'   # topic terms only
  neurostore: {}
screening:
  fulltext:
    select_analyses: true      # screening and selection in one pass
fulltext:
  sources:
    - type: neurostore
    # - type: pmc              # optional fallback: read PMC articles for studies without a record
extraction:
  neurostore: {}
```

- **No articles to download, and much smaller prompts.** A study record is a fraction of the length of a full article, which stretches your subscription quota much further.
- **Unannotated studies stay visible.** Some NeuroStore studies have coordinates but no extracted feature records yet. By default they're reported as "not retrieved" rather than excluded. Across the benchmark queries, 87% of candidate studies had a record (and 81% of the experts' included studies found by the search). Adding `pmc` after `neurostore` lets judges read articles for the remaining studies.
- **Selective reparsing if NeuroStore gets a study wrong.** If you spot a misparsed paper on the review page, you can reparse just that study from its full article without switching modes ([Reparsing](guide/neurostore.md#reparsing-a-study-from-its-article)).

## NeuroStore with full text

This mode keeps NeuroStore's search and pre-extracted coordinates, but has judges read full articles during screening and selection. Pick it when eligibility depends on methodological details that NeuroStore records don't reliably capture—such as medication status, specific diagnostic instruments, or overlapping participant cohorts across papers.

```yaml
search:
  query: '"emotion regulation"[tiab] OR reappraisal[tiab]'
  neurostore: {}
fulltext:
  sources:
    - type: local              # put your downloaded papers first if you have them
      name: library_html
      path: papers
      pattern: "**/*.html"
      id_from: filename
      id_kind: pmid
    - type: pmc
extraction:
  neurostore: {}
```

Coverage here depends on how many articles you can access, since PubMed Central open access alone often covers less than half of the literature (see [Full text](guide/full-text.md)).

## PubMed with NeuroStore's coordinates

Here you search all of PubMed (including imaging terms in your query) and have judges read each article. NeuroStore supplies coordinates for every study it already holds, and `fallback: judged` asks extraction judges to parse tables only for the remaining papers—verifying every extracted coordinate against its table row.

```yaml
search:
  query: '("emotion regulation"[tiab] OR reappraisal[tiab]) AND (fMRI[tiab] OR "functional magnetic resonance"[tiab])'
fulltext:
  sources:
    - type: pmc
extraction:
  neurostore:
    fallback: judged
```

This is a good fit when your review requires a formal PubMed search, or when you're covering very recent studies that NeuroStore hasn't indexed yet.

## PubMed with judged extraction

Drop `extraction.neurostore` from the config above and judges will extract coordinates directly from every included paper's tables. It uses the most tokens and time, making it best suited for comprehensive systematic reviews where you want every coordinate table parsed and verified within the review itself.

## What the benchmark says

The tables below compare these modes against expert meta-analyses in NeuroMetaBench. Within each comparison, every mode used the exact same eligibility criteria so the mode itself was the only variable.

**Search and coordinate source** (evaluated in autonima across 9 meta-analyses, 35 maps):

| autonima run | Mode | Experts' studies found by search | Experts' studies included (mean) | Mean map r² with expert maps |
|---|---|---|---|---|
| `best` | PubMed with judged extraction | 0.85 | 0.53 | 0.51 |
| `coords` | PubMed with NeuroStore's coordinates | 0.85 | 0.58 | 0.49 |
| `search` | NeuroStore with full text | 0.71 | 0.56 | 0.48 |

NeuroStore's search finds fewer of the experts' papers than PubMed, yet it cuts screening volume to 37% of PubMed's record count. Meanwhile, NeuroStore's pre-extracted coordinates recover studies whose messy HTML tables an LLM couldn't parse cleanly, which actually raises the share of expert studies included.

**Full text vs. NeuroStore records** (evaluated in autonima across 9 meta-analyses starting from the `search` run):

| autonima run | Mode | Experts' studies included | Mean map r² (across 9) | Judge calls |
|---|---|---|---|---|
| `search` | NeuroStore with full text | 676 of 1,135 | 0.51 | 6,734 |
| `rec-comb` | NeuroStore records | 593 of 1,135 (−12%) | 0.52 | 4,250 (63%) |

- **Brain maps match closely.** Across the 35 individual maps, records landed within 0.02 *r* of full text on 19 maps, scored higher on 9, and scored lower on 7.
- **Where the 12% gap came from.** Out of 125 missed studies, 51 simply lacked a NeuroStore feature record. On the three projects with the largest gaps, adding an article fallback recovered all of those studies, narrowing the difference to 5%.

**Benchmarks in Synthesizer itself:**

- **PubMed with judged extraction:** Across eight meta-analyses, three agent setups (two on Codex, one on Claude Code) matched autonima closely—achieving screening F1 of 0.42 to 0.45 (vs. autonima's 0.42) and mean map *r* of 0.71 to 0.73 (vs. 0.73).
- **NeuroStore records:** In two end-to-end reviews planned by first-time users, the maps matched or exceeded autonima's full-text maps despite including fewer of the experts' papers:
  - [emotion regulation](../examples/emotion-regulation/): down-regulation *r* = 0.91 (vs. autonima's 0.82);
  - [gray matter in PTSD](../examples/ptsd-vbm/): *r* = 0.87 (vs. autonima's 0.83).

All benchmark runs and scoring scripts are archived in [autonima-results](https://github.com/neurostuff/autonima-results).
