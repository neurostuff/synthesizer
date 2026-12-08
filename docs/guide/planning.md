# Planning a review

Planning happens upfront, before any study is judged. That's the best time to sharpen your question and eligibility rules, because revisions are completely free until the first judgment is recorded.

## Starting

Ask your coding agent to plan a review and tell it which subfolder to use:

> Use the cbma-review skill to plan a meta-analysis of motor imagery in healthy adults in ./motor_imagery.

If that folder already contains a `review.yaml`, the agent won't restart planning—it validates the file with `ledger.py init` and picks up from `ledger.py status`. If you'd rather start from a template, copy one of the [examples](../../examples/) into the folder first and let the agent know.

## The questions

The agent plans your review in up to three short rounds, skipping anything your earlier answers already settled:

| Round | What the agent asks | Default recommendation |
|---|---|---|
| 1 | Where to search for studies | NeuroStore |
| 1 | Which model judges should use | Sonnet (`claude-sonnet-5-5`) in Claude Code; in Codex or Gemini CLI, you pick a model |
| 2 | *(After NeuroStore)* What judges should read | NeuroStore's structured study records |
| 2 | *(After PubMed)* Where coordinates should come from | NeuroStore where available, with judges extracting the rest |
| 2 | Scope, populations, and meta-analyses | — |
| 3 | *(Only when reading full articles)* Where articles come from | PubMed Central plus any local folders of papers you have |

**Picking a mode.** [Choosing a mode](../modes.md) compares all four options with benchmark numbers. In brief:

- **NeuroStore** returns far fewer irrelevant records than PubMed and already has coordinates extracted, though it only covers studies in NeuroStore's index (on the benchmark queries, it recalled 0.71 of the experts' studies vs. PubMed's 0.85).
- **NeuroStore records** go one step further by letting judges read concise study summaries instead of full papers. Studies without extracted features are reported as unavailable unless you add PMC or a local folder as a fallback.
- **PubMed with full text** gives you the widest search coverage, though your final yield depends on how many full articles you can actually access—PMC open access alone often covers less than half of candidates.

See [NeuroStore](neurostore.md) and [Full text](full-text.md) for the details.

**Picking the judges' model.** You usually shouldn't use a giant frontier model for judging. Each judge reads a single batch and outputs one JSON object, so a larger model mostly burns through your subscription quota faster without improving accuracy. Once you pick a model, it's saved in `review.yaml` (`judges: {harness, model}`) and locked into the protocol so every stage—and any resumed session—sticks to the same judge model.

## The defaults list

Everything you didn't specify gets filled into the draft `review.yaml` with sensible defaults, presented in one short list so you can adjust anything in a single reply:

- **Publication years:** all years, unless you requested a date range (usually only needed when replicating or updating a published meta-analysis).
- **Coordinate source:** NeuroStore's analyses when you're on the NeuroStore route.
- **What judges read:** your round-2 choice (and for records mode, a reminder that unannotated studies are marked unavailable unless you add `pmc` as a fallback).
- **NeuroStore full-text search:** off by default, along with how many extra records turning it on would add.
- **Meta-analysis settings:** MKDA density with FDR correction (ALE and KDA are available if you ask for them).
- **Pilot run:** recommended before screening the entire literature.

## Writing criteria

Your `review.yaml` holds separate eligibility rules for each stage:

- `screening.abstract` and `screening.fulltext`, each with `inclusion` and `exclusion` lists;
- `selection.global`: the **global criteria**, analysis-level rules every meta-analysis applies;
- `selection.meta_analyses`: one block per meta-analysis, each with its own **local criteria**.

`ledger.py init` numbers each stage independently (`I1, I2, ...` and `E1, E2, ...`), so adding an abstract criterion later won't shift your full-text criterion numbers.

**Write criteria as clear yes/no statements.** For every paper or analysis, a judge scores each criterion as `met`, `not_met`, or `unclear`. To pass, every inclusion criterion has to be `met`. Keep four practical habits in mind:

- **Keep abstract screening lenient.** Abstracts leave out plenty of methodological details. Stick to broad filters an abstract can reasonably show (human sample, task paradigm, neuroimaging modality) and save finer rules for full text.
- **Put strict eligibility rules in full text.** That's where sample age, diagnostic rules, task design, and whole-brain stereotaxic coordinates belong.
- **Keep interpretive guidance in `instructions`, not `inclusion`.** A sentence like *"Either an activation or a deactivation qualifies"* tells the judge how to interpret a criterion—it isn't a true/false property of a paper. If you put it in `inclusion`, judges won't know how to mark it `met`, and it can accidentally block valid studies.
- **Separate eligibility from missing data.** If a paper meets your scientific criteria and describes whole-brain results, it's eligible even if its coordinate table wasn't extracted. Missing coordinates get tracked as unavailable rather than turning into an exclusion.

## Meta-analyses

Each meta-analysis in `selection.meta_analyses` produces one brain map. A meta-analysis specifies a `name`, a `description` of what the map represents, and analysis-level `inclusion` and `exclusion` rules. Rules that apply to all maps—like *"whole-brain analysis"* or *"not a conjunction"*—go once in `selection.global`.

- **Test definitions on concrete contrasts.** During planning, the agent gives you one or two example contrasts each meta-analysis would include plus a near-miss it would leave out. It's much easier to spot a subtle mismatch on concrete examples than in abstract wording.
- **Settle adjacent paradigms upfront.** If a closely related task shares your design (for instance, action observation alongside motor imagery), decide during planning whether it gets its own meta-analysis, gets pooled, or stays out of scope. Changing your mind after registration takes an amendment.
- **Give each contrast direction its own meta-analysis.** "Patients > controls" and "controls > patients" should be two separate meta-analyses—pooling opposite directions into one map is almost never what you want.

Browse the [examples](../../examples/) to see complete sets of criteria and meta-analyses from real reviews.

## The search

**On the NeuroStore route, leave imaging terms out of your query.** Don't add `AND (fMRI OR PET OR MRI)`. Because NeuroStore only indexes neuroimaging papers and `data_type: coordinate` already filters for peak coordinates, an imaging clause mostly drops relevant papers whose abstracts say "BOLD" or omit the modality word. `ledger.py check` will warn you if it sees imaging terms in a NeuroStore query.

**On the PubMed route, keep your imaging clause** and use standard PubMed syntax (`[tiab]`, `[mh]`, and `*` truncation). If you give a PubMed-style query to NeuroStore, Synthesizer translates it automatically and explicitly lists anything NeuroStore can't represent (like MeSH filters or publication types) so nothing disappears silently. See [NeuroStore search](neurostore.md#search).

**NeuroStore full-text search** (`search.neurostore.search_full_text: true`) searches article bodies in addition to titles and abstracts. It can catch a few extra papers, though usually at a steep cost in screening volume—in one pilot, it returned 4× as many records to gain 3% more of the experts' studies. The agent runs `neurostore.py count` so you can see both counts before deciding.

## Known studies

Right after running the search, the agent asks if you already know 5–10 papers (PMIDs) that definitely belong in your review. This step is optional, though well worth two minutes:

- `check_known.py` checks every PMID you provide and diagnoses why any missed study didn't show up (`not_in_pubmed`, `outside_dates`, `query_does_not_match`, `not_in_neurostore`, or `neurostore_no_coordinates`). The agent suggests query tweaks for any fixable misses and re-runs the search.
- Your named studies get judged first during the pilot.
- The review page pins them at the top of every tab so you can immediately see where each one landed.

If you're replicating a published meta-analysis, stick to a handful of papers you know from reading—don't paste the entire reference list of the published review, or you'll overfit your search query to the benchmark answer.

## Registering

Before anything gets judged, the agent runs `ledger.py init` (which rejects any unknown keys so typos fail right away) and `ledger.py check` to verify your Python packages, judge CLI login, and search query.

It then displays your numbered criteria. Once you confirm them, the agent runs `ledger.py register` to lock **protocol v1**. From that point onward, any change after judging begins requires a terminal amendment from you—see [Amending](pilot.md#amending).
