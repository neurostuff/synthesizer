# `review.yaml`

`review.yaml` holds your review protocol: the research question, search query, screening criteria, text sources, meta-analyses, and NiMARE settings. Usually your agent drafts it with you during planning, though you can also start by copying one of the [examples](../../examples/).

This page gives you a quick map of the structure. For every key and default value, see the full specification in [review-spec.md](../../skills/cbma-review/references/review-spec.md).

`ledger.py init` validates the entire file and rejects any unknown keys so typos fail immediately instead of slipping through silently. YAML comments aren't hashed into the protocol, whereas every other edit counts as a protocol change.

## Top-level keys

| Key | What it configures | Notes |
|---|---|---|
| `name` | Short project identifier | Used in output titles and filenames |
| `objective` | Plain-English statement of the meta-analysis goal | **Required**; shown to every judge |
| `judges` | `harness` and `model`; with `harness: openai-compatible`, also `endpoint` and `api_key_env` | Registered in the protocol and enforced by `run_stage.py` ([open-weights models](open-weights.md)) |
| `search` | `query`, `date_from`, `date_to`, `pmids`, `pmids_file`, `email`, `neurostore` | Omit dates to search all publication years ([NeuroStore search](../guide/neurostore.md#search)) |
| `screening.abstract` | `inclusion` (required), `exclusion`, `objective`, `instructions` | Keep lenient: exclude only when the abstract clearly fails |
| `screening.fulltext` | Same fields, plus `text` and `select_analyses` | Strict: include only when every inclusion criterion is met |
| `fulltext.sources` | Ordered list of `neurostore`, `local`, and `pmc` sources | Tried in order ([Full text](../guide/full-text.md#sources), [records](../guide/neurostore.md#records-instead-of-full-text)) |
| `extraction` | `drop_unverified`, `instructions`, `records`, `neurostore` | Setting `neurostore` imports NeuroStore coordinates instead of running extraction judges |
| `selection` | `global`, `meta_analyses`, `instructions`, `text` | One meta-analysis per brain map ([Planning](../guide/planning.md#meta-analyses)) |
| `meta` | `estimator`, `corrector`, `estimator_args`, `corrector_args`, `unknown_space` | Defaults: `mkdadensity`, `fdr`, `mni` |

## Criteria IDs

`ledger.py init` assigns numbered IDs independently per stage and saves them to `results/criteria.json`:

| Section | Assigned IDs |
|---|---|
| `screening.abstract`, `screening.fulltext` | `I1, I2, ...` and `E1, E2, ...` (numbered separately for each stage) |
| `selection.global` (global criteria: every meta-analysis) | `GI1, ...` and `GE1, ...` |
| Each meta-analysis in `selection.meta_analyses` (its local criteria) | `I1, ...` and `E1, ...` within that meta-analysis |

Because numbering is independent per stage, adding an abstract criterion won't renumber your full-text rules.

**Criteria vs. instructions:** A criterion should be a yes/no statement about a study or analysis so the judge can score it `met`, `not_met`, or `unclear`. Guidance on *how* to interpret rules—like *"Either an activation or a deactivation qualifies"*—belongs in `instructions`. Putting interpretive guidance under `inclusion` can block valid includes. The reverse also holds: a rule that keeps analyses in or out (*"exclude regulation-versus-regulation contrasts"*) is a criterion, so every decision states it. A judge that leaves out an analysis whose criteria all pass must quote the instruction it applied, or the ledger rejects the decision and the study is judged again.

## The modes, in keys

| Mode | Required keys |
|---|---|
| **NeuroStore records, combined** (default) | `search.neurostore`; `fulltext.sources: [{type: neurostore}]`; `extraction.neurostore: {}`; `screening.fulltext.select_analyses: true` |
| NeuroStore records, two passes | Same as above, omitting `select_analyses` so selection runs as its own stage |
| NeuroStore records with article fallback | `fulltext.sources: [{type: neurostore}, {type: pmc}]` (plus any `local` folders) |
| NeuroStore search, full text | `search.neurostore`; `fulltext.sources: [{type: pmc}, ...]`; `extraction.neurostore: {}` |
| PubMed with NeuroStore's coordinates | No `search.neurostore`; `fulltext.sources: [{type: pmc}, ...]`; `extraction.neurostore: {fallback: judged}` |
| PubMed with judged extraction | Neither `search.neurostore` nor `extraction.neurostore` |

You can copy working versions of each setup from [examples/](../../examples/).

## The smallest records review

```yaml
name: emotion_regulation
objective: >
  Task-fMRI studies in which participants are instructed to regulate their emotions, for a
  coordinate-based meta-analysis of down-regulation by reappraisal.
judges: {harness: claude, model: claude-sonnet-5-5}
search:
  query: '"emotion regulation"[tiab] OR "cognitive reappraisal"[tiab] OR reappraisal[tiab]'
  neurostore: {}
screening:
  abstract:
    inclusion: [Human participants, An instructed emotion regulation task]
  fulltext:
    inclusion: [Task-based fMRI, Whole-brain results]
    select_analyses: true
fulltext:
  sources: [{type: neurostore}]
extraction:
  neurostore: {}
selection:
  meta_analyses:
    - name: down_regulation
      inclusion: [Reappraisal to decrease emotion, against a non-regulation baseline]
```

## Changing it

- **Before anything has been judged:** edit `review.yaml` freely, then let the agent register the updated version.
- **After the first judgment (including a pilot):** run `ledger.py amend REVIEW --reason "..."` in your own terminal. Only decisions affected by your change are re-opened; see [How changes propagate](../../skills/cbma-review/references/review-spec.md#how-changes-propagate).
