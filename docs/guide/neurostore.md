# NeuroStore

[NeuroStore](https://compose.neurosynth.org) is the neuroimaging study database behind Neurosynth Compose. It indexes over 70,000 pre-processed studies whose activation coordinates have already been extracted, and for most of those papers it also stores structured metadata describing each analysis: the contrast, task, whole-brain vs. ROI scope, participants, and study design.

Synthesizer can use NeuroStore in three parts of a review—all three are enabled together in the default mode:

| Role | What it replaces | Used in default mode? |
|---|---|---|
| **Search index** | Searching all of PubMed | Yes |
| **Coordinate source** | Judges extracting coordinates from article tables | Yes |
| **Study records** | Reading full articles during full-text screening and selection | Yes |

In the default mode, one judge per study reads NeuroStore's structured record and decides both study eligibility and which analyses belong in each meta-analysis in a single pass. See [review.yaml](../reference/review-yaml.md) for the underlying config options.

## Search

During planning, the agent sets up NeuroStore search for you (matching titles and abstracts for coordinate-bearing studies by default). You can write your query in either of two formats:

- **PubMed syntax (default):** Synthesizer translates it automatically—stripping field tags like `[tiab]`, turning MeSH terms inside an `OR` into phrases, and expanding `*` truncation into common word endings. Anything NeuroStore can't represent (such as `AND Humans[mh]`, publication types, language filters, or date tags) is explicitly reported so you can see exactly what changed.
- **Native NeuroStore syntax:** Sent directly as written, supporting stemmed whole words, quoted phrases, `AND`, `OR`, `NOT`, `-`, and parentheses.

**Leave imaging terms out of a NeuroStore query.** Because NeuroStore only contains neuroimaging studies and coordinate filtering is on by default, adding an `AND (fMRI OR PET)` clause mostly drops eligible papers whose abstracts say "BOLD" or don't mention the modality by name. The agent warns you if it detects imaging terms in a NeuroStore query.

**Full-text search** matches terms inside article bodies as well as titles and abstracts. Ask the agent to compare both hit counts before turning it on so you can decide whether the extra recall justifies screening more records.

After NeuroStore returns candidate PMIDs, Synthesizer fetches their official PubMed metadata so downstream stages see the exact same structured abstracts and fields they'd get from a PubMed search.

## Coordinates

When NeuroStore supplies coordinates, Synthesizer handles extraction automatically using a prioritized list of NeuroStore pipelines:

- **One extraction version per study.** A paper in NeuroStore can have multiple extraction versions from different pipelines. Synthesizer picks the first pipeline in priority order that has coordinates, avoiding mixed or duplicated extractions within the same paper.
- **Results only.** Only actual result analyses are imported—seed regions, cited coordinates, and region definitions are excluded.
- **Frozen locally once fetched.** Because NeuroStore updates parses over time, fetched coordinates are saved inside your review folder and reused across subsequent runs for reproducibility.
- **Missing analyses stay transparent.** Any study without usable coordinates is logged with its specific reason and reported separately as unavailable rather than excluded.
- **Hybrid fallback:** When you search PubMed and use NeuroStore's coordinates, judges automatically extract tables only for the studies NeuroStore doesn't have.

## Records instead of full text

In the default mode, judges read NeuroStore's structured **record** of each study instead of the full paper. Each record contains the study's title and abstract followed by every analysis NeuroStore has coordinates for, listing extracted features line by line: contrast sides, result type, model vs. inference scope, thresholding, task, participants, clinical condition, design, and coordinate space. During a pilot, the agent prints an example record so you can see exactly what judges read.

**How judges handle missing details.** A structured record is much shorter than a full article and omits details a full paper might mention. Judges are instructed not to penalize a study when a detail simply isn't mentioned in the record and nothing in the record contradicts your criterion.

**Which studies receive a record:** any study with NeuroStore coordinates and extracted features for at least one analysis. Studies without features yet are tracked with their specific reason rather than silently excluded.

**Fallback to full articles.** If you use NeuroStore records alone (the default), studies without records are reported as "not retrieved." If you tell the agent to add PubMed Central or a local paper folder as a fallback, judges read full articles for those remaining studies while still using NeuroStore's coordinates.

**What the benchmark shows.** Across nine meta-analyses, NeuroStore records matched full-text brain maps closely (mean r² 0.52 vs. 0.51) while cutting judge calls by 37% and selecting about 12% fewer of the experts' studies—with 41% of that gap coming from papers that lacked extracted features (see [Choosing a mode](../modes.md#what-the-benchmark-says)).

## Reparsing a study from its article

If you inspect a study on the review page and spot a bad NeuroStore parse—for example, merged analyses, swapped contrast directions, or inaccurate features—flag it there (or tell the agent). You can reparse just that single paper from its full article without switching modes:

- **Requires an article source.** Tell the agent to include a fallback article source (PubMed Central or a local folder) so it can fetch the paper for reparsed studies.
- **Judges extract its tables directly.** For reparsed papers, judges read the full article and verify coordinates against its tables just like on the PubMed route.
- **Scoped amendment.** Marking a paper for reparsing is a protocol amendment you confirm in your terminal, and it only re-opens that single study's decisions.

The agent can also export a side-by-side comparison of NeuroStore's original parse against the judges' extraction if you'd like to report the issue upstream to NeuroStore.

## Snapshots

When comparing two review runs experimentally, you can freeze NeuroStore's search results, coordinates, and feature records as local snapshots so both runs receive identical upstream inputs. See [review.yaml](../reference/review-yaml.md) and the [neurostore skill](../../skills/neurostore/SKILL.md) for snapshot configuration details.
