# NeuroStore

[NeuroStore](https://neurostore.org) is the neuroimaging study database behind Neurosynth Compose. It indexes studies whose activation coordinates have already been extracted, and for most of those papers it also stores structured metadata describing each analysis: the contrast, task, whole-brain vs. ROI scope, participants, and study design.

Synthesizer can plug NeuroStore into three separate parts of a review:

| Setting in `review.yaml` | What it replaces | Used in default mode? |
|---|---|---|
| `search.neurostore` | Searching all of PubMed | Yes |
| `extraction.neurostore` | Judges extracting coordinates from tables | Yes |
| `fulltext.sources: [{type: neurostore}]` | Reading full articles during full-text screening and selection | Yes |

The default mode enables all three together with combined mode (`screening.fulltext.select_analyses: true`), letting one judge per study read NeuroStore's structured record and decide both study eligibility and analysis × meta-analysis selection in a single pass. See [examples/emotion-regulation](../../examples/emotion-regulation/review.yaml) for a full working config.

## Search

```yaml
search:
  query: '"emotion regulation"[tiab] OR "cognitive reappraisal"[tiab] OR reappraisal[tiab]'
  neurostore:
    search_full_text: false   # true: match article text too, not only titles and abstracts
    data_type: coordinate     # coordinate (default) | image | both | null for every study
```

You can write your query in either of two formats (use one, not both):

- **`search.query` (PubMed syntax):** Synthesizer translates it using the same rules as autonima—stripping field tags like `[tiab]`, turning MeSH terms inside an `OR` into phrases, and expanding `*` truncation into common word endings. Anything NeuroStore can't represent (such as `AND Humans[mh]`, publication types, language filters, or date tags) is explicitly reported as `dropped` or `approximated` so you can see exactly what changed.
- **`search.neurostore.query` (native NeuroStore syntax):** Sent directly as written. It supports stemmed whole words, quoted phrases, `AND`, `OR`, `NOT`, `-`, and parentheses, without PubMed field tags or `*` truncation.

**Leave imaging terms out of a NeuroStore query.** Because NeuroStore only contains neuroimaging studies and `data_type: coordinate` already requires coordinates, adding an `AND (fMRI OR PET)` clause mostly drops eligible papers whose abstracts say "BOLD" or don't mention the modality by name. `ledger.py check` warns you if it detects imaging terms in a NeuroStore query.

**Full-text search** (`search_full_text: true`) matches terms inside article bodies as well as titles and abstracts. Run `neurostore.py count` first to see both hit counts without modifying your review, so you can decide whether the extra recall justifies screening more records.

After `neurostore.py search` gathers candidate PMIDs, `pubmed_search.py` fetches their official PubMed metadata so downstream stages see the exact same structured abstracts and fields they'd get from a PubMed search. Any NeuroStore entry lacking a PMID is noted in the search log since reviews are keyed by PMID.

## Coordinates

```yaml
extraction:
  neurostore: {}              # defaults shown below:
  # sources: [study_schema, nuextract-v21, llm, neurostore, pubget, nuextract-v19, neuroquery, neurosynth]
  # roles: [result]
  # fallback: none            # set to `judged` so judges extract studies NeuroStore lacks
```

- **One extraction version per study.** A study in NeuroStore can have multiple extraction versions from different pipelines. Synthesizer picks the first source in `sources` order that contains coordinates, avoiding mixed or duplicated extractions within the same paper.
- **Results only.** Only analyses labeled `result` (or unlabeled) are imported. Seed regions (`anchor`), cited coordinates (`reference`), and region definitions (`localization`) are excluded.
- **Frozen locally once fetched.** Because NeuroStore updates parses over time, fetched coordinates are saved in `neurostore/analyses.json` and reused across subsequent runs for reproducibility.
- **Missing analyses stay transparent.** Any study without usable coordinates is logged in `neurostore/unavailable.csv` with its specific reason (`not_in_neurostore`, `no_coordinates`, etc.) and reported separately rather than excluded.
- **Hybrid fallback (`fallback: judged`).** Hands only those missing studies to extraction judges so they can parse tables from full text. This pairs well with a PubMed search (where some papers won't be in NeuroStore), though it can't be used alongside combined mode (`select_analyses: true`).

## Records instead of full text

Listing `type: neurostore` first under `fulltext.sources` tells judges to read NeuroStore's structured **record** of each study instead of the full paper. Each record contains the study's title and abstract followed by every analysis NeuroStore has coordinates for (`<pmid>-<analysis id>`), listing extracted features line by line: contrast sides, result type, model vs. inference scope, thresholding, task, participants, clinical condition, design, and coordinate space. Features shared across every analysis appear once at the top. During a pilot, the agent prints an example record so you can see exactly what judges read.

**How judges interpret missing details.** A structured record is much shorter than a full article and omits details a full paper might mention. Judges receive [reading-records.md](../../skills/neurostore/references/reading-records.md) alongside their stage skill, which instructs them to mark a criterion `met` (noting why) when the record doesn't mention it and nothing in the record contradicts it.

**Which studies receive a record:** any study with NeuroStore coordinates and extracted features for at least one analysis. Studies without one are catalogued in `neurostore/text_records.json` with the reason—typically `no_features` (coordinates exist, but feature extraction hasn't run) or `features_for_other_version` (features belong to a different extraction version than the coordinates).

**Fallback to full articles.** Any study without a NeuroStore record falls through to the next entry in `fulltext.sources`:

```yaml
fulltext:
  sources:
    - type: neurostore
    - type: pmc               # optional: read PMC articles for studies without a record
```

If you keep `neurostore` alone (the default), studies without records are reported in PRISMA as not retrieved, and `ledger.py status` breaks them down by reason. If you list `pmc` or a local paper folder after `neurostore`, judges read full articles for those remaining studies while still using NeuroStore's coordinates.

**What the benchmark shows.** Evaluated in autonima (which renders identical records) across nine meta-analyses, NeuroStore records matched full-text brain maps closely (mean r² 0.52 vs. 0.51) while cutting judge calls by 37% and selecting about 12% fewer of the experts' studies (with 41% of that gap coming from papers that lacked extracted features).

## Reparsing a study from its article

If you inspect a study on the review page and spot a bad NeuroStore parse—for example, merged analyses, swapped contrast directions, or inaccurate features—flag it there (or tell the agent). You can reparse just that study from its full article by adding its PMID to `reparse`:

```yaml
extraction:
  neurostore:
    reparse: ["22401827"]
```

- **Requires an article source.** The `neurostore` source skips any PMID in `reparse` so the next source in `fulltext.sources` (PMC open access or a local folder) can supply the paper. `ledger.py init` raises an error if you set `reparse` without listing a fallback article source after `neurostore`.
- **Judges extract its tables directly.** For reparsed PMIDs, judges read the article and verify coordinates against its tables just like on the PubMed route.
- **Scoped amendment.** Adding a PMID to `reparse` is a protocol amendment you confirm in your terminal, and it only re-opens that single study's full-text, extraction, and selection decisions.

You can also run `pilot.py parse-report` to write `results/parse_report.{json,md}`, showing NeuroStore's original parse beside the judges' extraction if you'd like to report the issue upstream to NeuroStore.

## Snapshots

When comparing two review runs experimentally, both runs need identical upstream inputs. Three snapshot options let you freeze NeuroStore API responses:

- **`search.neurostore.snapshot`:** reuses a saved `neurostore_search_log.json` (must match the current query).
- **`extraction.neurostore.snapshot`:** loads a frozen analyses file (`neurostore/analyses.json` or autonima's `outputs/neurostore_analyses.json`) instead of querying the API.
- **The `neurostore` full-text source's `snapshot`:** loads a frozen `features.json` file.

Because these settings live in `review.yaml`, your registered protocol records exactly which snapshots were used. Full implementation details are in the [neurostore skill](../../skills/neurostore/SKILL.md).
