# review.yaml reference

`ledger.py init` validates this file. **Unknown keys are errors** at every level.

```yaml
name: wm_schizophrenia          # short identifier, used in output names
objective: >                    # REQUIRED. What the meta-analysis is for; shown to every screener.
  Identify task-based fMRI studies of working memory in adults with schizophrenia
  that report whole-brain activation coordinates for patients versus controls.

judges:                         # optional, recommended: locked in protocol and enforced by run_stage.py
  harness: claude               # claude | codex | gemini | openai-compatible
  model: claude-sonnet-5-5      # judge model id for every stage
  # With harness openai-compatible (an open-weights model on a model server), also:
  # endpoint: http://127.0.0.1:11434/v1   # default: Ollama on this machine
  # api_key_env: OPENROUTER_API_KEY       # only if the server needs a key: the variable's name, never the key

search:
  query: '(schizophrenia[tiab]) AND ("working memory"[tiab]) AND (fMRI[tiab] OR "functional magnetic resonance"[tiab])'
  date_from: 2000/01/01         # optional, publication date, YYYY/MM/DD; leave both out for all years
  date_to: 2025/12/31           # optional (the default: no limit)
  pmids: ["12345678"]           # optional; unioned with the query results
  pmids_file: seeds.txt         # optional; one PMID per line, relative to the review folder
  email: you@example.org        # optional: a contact address for NCBI; leave out unless the user gives one
  # neurostore:                 # NeuroStore finds the candidates (neurostore skill); `query` above is
  #                             # translated for it, or give neurostore.query in NeuroStore's syntax instead
  #   search_full_text: false   # with NeuroStore, leave imaging-method terms out of `query`
  #   data_type: coordinate
  #   snapshot: null

screening:
  abstract:                     # permissive: exclude only when the abstract clearly fails
    inclusion:                  # REQUIRED, becomes I1, I2, ...
      - Human participants
      - Functional neuroimaging (fMRI or PET) of brain activation
    exclusion:                  # optional, becomes E1, E2, ...
      - Review, meta-analysis, commentary or protocol without new data
    objective: ""                # optional: this stage's own objective (default: the review's)
    instructions: >             # optional, free text appended to the screening skill
      Case reports are excluded under E1.
  fulltext:                     # strict: include only when every inclusion criterion is met
    inclusion:
      - Adults with a DSM or ICD diagnosis of schizophrenia
      - A working-memory task during fMRI
      - Whole-brain results reported as stereotaxic coordinates (MNI or Talairach)
    exclusion:
      - ROI-only analyses without whole-brain coordinates
      - Sample overlaps with a larger included study from the same group (flag, do not guess)
    instructions: ""
    text: full                  # full (default) | trimmed: see "Trimmed full text" below

fulltext:
  sources:                      # tried in order; the first complete document wins
    - type: pmc
    - type: local
      name: publisher_html
      path: /data/publisher_html
      pattern: "**/*.html"
      id_from: filename         # filename | parent_dir | regex | sidecar
      id_kind: pmid             # pmid | doi | pmcid
      format: auto              # auto | html | jats | elsevier | text
  # Instead of the articles: NeuroStore's record of each study (needs extraction.neurostore).
  # sources:
  #   - type: neurostore        # first; sources after it are read for studies without a record
  #     snapshot: null          # optional: a frozen features file

extraction:
  drop_unverified: true         # default true: export only points found in their table row
  instructions: ""              # optional, appended to the extraction skill
  records: /data/pondie/records # optional: records mode, see below
  # neurostore: {}              # instead of `records`: NeuroStore's extracted analyses (neurostore skill);
  #                             # {fallback: judged} also has judges extract the studies NeuroStore lacks;
  #                             # {reparse: ["12345678"]} has judges read and extract these studies' articles
  #                             # instead, after their NeuroStore parse was flagged wrong

selection:                      # analysis-level selection, one entry per meta-analysis (the older key `targets` is still accepted)
  global:                       # global criteria, applied to every meta-analysis; become GI1.., GE1..
    inclusion:
      - Whole-brain analysis (not restricted to a region of interest)
    exclusion:
      - Conjunction analyses
  meta_analyses:
    - name: wm_patients_vs_controls      # identifier: letters, digits, underscore
      description: Working-memory load effects contrasting patients with controls
      inclusion:                         # local criteria; become I1.., E1.. within this meta-analysis
        - Between-group contrast of patients and controls
        - The contrast isolates working-memory load or task versus baseline
      exclusion:
        - Resting-state or connectivity maps
      instructions: ""                   # optional, guidance for this meta-analysis only
  instructions: ""                       # optional, guidance for every meta-analysis
  text: focused                          # focused (default: Methods+Results+table notes) | full

meta:
  estimator: mkdadensity        # mkdadensity | ale | kda
  corrector: fdr                # fdr | montecarlo | bonferroni
  estimator_args: {}
  corrector_args: {}
  unknown_space: mni            # mni (default) | exclude
```

`meta.unknown_space` covers points whose paper never states a coordinate space. The
default fits them as MNI, as NiMARE and autonima do. `exclude` leaves every analysis
with such a point out of the fit. Leave the key out to take the default. Like every
`review.yaml` key, it is part of the registered protocol, so changing it after the
first judgment is an amendment.

## Trimmed full text

With `screening.fulltext.text: trimmed`, full-text judges read a shorter view of each
paper instead of the whole normalized text. `scripts/trim.py` builds it, deterministically,
from the document's headings:
- the title and the abstract;
- every methods section, in full;
- each results heading with its first paragraph;
- every table (label, caption, footer and cells), duplicates left out.

A note at the top lists the omitted sections. About half the text survives (a median 49%
over 1,802 documents from five reviews).

- **Fallback:** when no methods heading is found, or the methods are under 3% or over 70%
  of the text, the judge reads the full text and the item records `trim_fallback`. This
  covers about 4% of documents: short reports without sections, landing pages, and
  abstract-only texts.
- **Provenance:** each full-text decision records `text_view` (`trimmed` or `full`), and
  `status` counts them. Evidence quotes are checked against the text the judge read.
- **Hashes:** the trimmed view and its version are part of the full-text input hash, so
  switching the setting, or a new trim version, reopens full-text decisions. With the
  default, `full`, hashes are unchanged.
- **Scope:** full-text screening only. Extraction uses its table + coordinate-space
  context view; standalone selection defaults to `selection.text: focused` (title,
  abstract, full Methods, full Results, and table captions/footers/headers, omitting
  Introduction and Discussion; set `selection.text: full` for full text), recording
  `text_view` and `selection_text_version` on every decision and hashing both into the
  selection input hash. In combined mode (`screening.fulltext.select_analyses: true`) the
  judge reads the full-text view instead, so `selection.text` has no effect there and is not
  part of the selection hash.
- **Preview:** `python scripts/trim.py REVIEW` reports how much each source would be cut;
  `--pmid PMID` prints one document's trimmed view.

## Records mode

Pre-extracted records (for example Pondie's, or NeuroStore's with
`extraction.neurostore`) can stand in for full text and for extraction:
- **Full text:** add the records' text files as a `local` source with `format: text`.
  Full-text screening then reads the record.
- **Extraction:** set `extraction.records` to the folder of `<pmid>.analyses.json`
  files. Extraction is then `ledger.py import-analyses REVIEW`, not a judged stage.
- **The imported analyses:** each keeps the record's points and its structured account
  of the contrast, which selection judges. A point with no space takes the one its
  analysis states.
- **Verification:** the points are marked `source`, because there is no table to check
  them against, and export accepts them.
- **Missing records:** a study without a record stays pending.

### Combined mode

With `screening.fulltext.select_analyses: true` (it needs `extraction.records`), one
judge per study decides the full-text criteria and every analysis × meta-analysis at once:
1. Run `import-analyses` right after retrieval.
2. Run the full-text stage with the `screen-and-select` skill.

- **No eligible analysis:** a study that passes screening but has no analysis eligible
  for any meta-analysis is recorded as excluded (`no_eligible_analysis`).
- **Hashes:** the full-text and selection decisions share one hash, over both criteria
  sets and the three skill files.

### NeuroStore records instead of full text

With `fulltext.sources: [{type: neurostore}]` (it needs `extraction.neurostore`),
full-text screening and selection read NeuroStore's record of each study instead of its
article: each analysis with the features NeuroStore extracted. `neurostore.py records`
writes the records, before retrieval. Studies without one fall through to the sources
listed after it, or are unavailable when there are none. The judges also get
`neurostore/references/reading-records.md`, whose hash joins the full-text and selection
criteria hashes in these reviews only. Combined mode pairs naturally with it: one judge
per study reads the record and decides screening and selection. Details are in the
`neurostore` skill, "Records instead of full text".

## Criteria versus instructions

A criterion gets an ID and a state (`met`, `not_met` or `unclear`) for every item,
and an include needs every inclusion `met`. So a line that tells the judge how to
read the criteria, rather than stating something true or false of a study or an
analysis, belongs in `instructions`. Examples: "either an activation or a
deactivation qualifies", "judge the contrast from its own name and caption". As a
criterion, a line like that can only ever block an include.

The reverse holds too: a rule that keeps a study or analysis in or out ("exclude
regulation-versus-regulation contrasts") is a criterion, not an instruction. As an
instruction it has no ID, so no decision states it and the review page cannot show
which rule removed an analysis. The one exception is a rule that depends on other
analyses, such as overlapping samples. A judge that leaves out an analysis whose criteria
all pass must copy the instruction it applied into `instruction`; the ledger rejects
the decision otherwise.

## How changes propagate

Every decision stores two hashes, and it stays valid only while both still match:
- **Criteria hash:** the stage's objective, criteria, instructions and the text of
  the stage's skill file.
- **Input hash:** the title and abstract, or the normalized full text and tables,
  or the accepted analyses.

| You change | Re-opened |
|---|---|
| an abstract criterion | abstract decisions (full-text IDs are unaffected: IDs are per stage) |
| a full-text criterion | full-text decisions |
| a full-text source, or re-gathering yields a different text | that study's full-text decision and extraction |
| reading NeuroStore records (adding or removing the `neurostore` source), or `reading-records.md` | full-text and selection decisions |
| a study's NeuroStore record (its features, fetched again after deleting `neurostore/features.json`) | that study's full-text decision, and its selection decisions once re-imported |
| a study added to `extraction.neurostore.reparse` | that study's full-text, extraction and selection decisions |
| a meta-analysis's local criteria or instructions, or the global criteria | selection decisions |
| a skill file under `SKILLS/` | every decision of the stages that skill instructs |

Nothing else re-opens a decision. Re-running a stage after a change batches only
the re-opened items.

## Registration and amendments

`review.yaml` takes effect only once registered (`ledger.py register REVIEW`). Each
registration or amendment writes the next `protocol/vNNN.json`, holding:
- the file's text;
- every stage's criteria hash;
- the judges' effort and the workspace's `judge_*.json` settings;
- the installed package's lock;
- the hash of the version before it.

Every decision records the version it was judged under. Batching, ingesting and
exporting refuse while the live protocol differs from the latest version, and the
refusal names what differs. Comments in `review.yaml` are not part of it; every
other change is.

| When | How the change is registered |
|---|---|
| nothing has been judged yet | `ledger.py register REVIEW [--reason ...]`, run by the agent once the user confirms |
| anything has been judged, a pilot included | `ledger.py amend REVIEW --reason "..."`, run by the user in a terminal: it shows the difference and the decisions it re-opens, and asks for typed confirmation |

An amendment re-opens decisions as the table above describes; decisions it does not
re-open stay valid, under the version that made them. `status` and the NiMADS export
list every version with its kind, reason, time and the number of judgments it made.

This is a guardrail and an audit trail. A local file cannot prove when it was
written; a protocol registered on Neurosynth Compose can.
