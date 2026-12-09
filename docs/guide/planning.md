# Planning a review

Planning happens upfront, before any study is judged. That's the best time to sharpen your question and eligibility rules, because revisions are completely free until the first judgment is recorded.

## Starting

Ask your coding agent to plan a review in plain language:

> Use the cbma-review skill to plan a meta-analysis of motor imagery in healthy adults.

The agent creates a subfolder for the review automatically (or you can name one yourself). If you'd rather start from a template, copy one of the [examples](../../examples/) into a folder and ask the agent to review it with you.

## The questions

The agent plans your review in up to three short rounds, skipping anything your earlier answers already settled:

| Round | What the agent asks | Default recommendation |
|---|---|---|
| 1 | Where to search for studies | NeuroStore |
| 1 | *(Gemini only)* Which model judges should use | You pick a model |
| 2 | Scope, populations, and meta-analyses to run | — |
| 2 | *(After PubMed)* Where coordinates should come from | NeuroStore where available, with judges extracting the rest |
| 2 | The settings it will use: keep them, or say what to change | See below |
| 3 | *(Only when reading full articles)* Where articles come from | PubMed Central plus any local folders of papers you have |

**Picking a mode.** **NeuroStore records** is the recommended default—judges screen concise, coordinate-ready study summaries without downloading papers, matching full-text map accuracy at much lower cost. See [Choosing a mode](../modes.md) to compare all four options.

## The settings

Choices most people can't make before seeing a review aren't asked as questions. In round 2 the agent shows them as one short list with their defaults, and you keep them or say what to change:

| Setting | Default | To change it, tell the agent |
|---|---|---|
| The judges' model | Sonnet (`claude-sonnet-5-5`) in Claude; `gpt-6-luna` in Codex | "Use Opus for the judges" |
| What the judges read *(after NeuroStore)* | NeuroStore's study records, one judge per study | "Have the judges read the full articles" |
| Studies without a NeuroStore record | Reported as unavailable, not read | "Read their articles from PMC when there's no record" |
| Publication years | All years | "Only studies from 2010 on" |
| Statistics | MKDA density, FDR-corrected | "Use ALE" |
| A pilot first | Yes | "Skip the pilot" |

You can change any of these later too, by chatting with the agent. Once judging has started, a change to what the judges read or how they're instructed is recorded as a protocol amendment.

**Picking the judges' model.** Stick with a fast mid-sized model (like Sonnet) rather than a giant frontier model—each judge only handles one small batch at a time, so larger models burn through subscription quota faster without improving accuracy.

## Writing criteria

Your protocol holds separate eligibility rules for each stage—abstract screening, full-text screening, contrast rules shared across all maps, and rules specific to each individual meta-analysis. Criteria are numbered independently per stage (`I1, I2, ...` and `E1, E2, ...`), so adding an abstract rule later won't renumber your full-text rules.

**Write criteria as clear yes/no statements.** Every inclusion criterion must be satisfied for a paper or analysis to pass. Keep four practical habits in mind:

- **Keep abstract screening lenient.** Abstracts leave out plenty of methodological details. Stick to broad filters an abstract can reasonably show (human sample, task paradigm, neuroimaging modality) and save finer rules for full text.
- **Put strict eligibility rules in full text.** That's where sample age, diagnostic rules, task design, and whole-brain stereotaxic coordinates belong.
- **Keep clarifications out of inclusion rules.** Notes like *"Either an activation or a deactivation qualifies"* explain how to interpret a rule rather than testing a yes/no property—ask the agent to put those in stage instructions instead.
- **Make every in-or-out rule a numbered criterion.** A rule like *"exclude regulation-versus-regulation contrasts"* belongs in the criteria, not in instructions, so every decision states it and the review page shows which rule removed an analysis.

## Meta-analyses

A single review can include one or more **meta-analyses**, each producing its own consensus brain map defined by a plain-language description plus analysis-level inclusion and exclusion rules. Rules that apply to every map—like *"whole-brain analysis"* or *"not a conjunction"*—only need to be stated once as shared selection criteria.

- **Test definitions on concrete contrasts.** During planning, the agent gives you one or two example contrasts each meta-analysis would include plus a near-miss it would leave out. It's much easier to spot a subtle mismatch on concrete examples than in abstract wording.
- **Settle adjacent paradigms upfront.** If a closely related task shares your design (for instance, action observation alongside motor imagery), decide during planning whether it gets its own meta-analysis, gets pooled, or stays out of scope. Changing your mind after locking the protocol takes an amendment.
- **Give each contrast direction its own meta-analysis.** "Patients > controls" and "controls > patients" should be two separate meta-analyses—pooling opposite directions into one map is almost never what you want.

Browse the [examples](../../examples/) to see complete sets of criteria and meta-analyses from real reviews.

## The search

The agent drafts your search query from your research question, checks the hit count, and helps narrow or broaden it before any papers are judged. You don't need to write search syntax yourself—though if you already have a PubMed query from a published paper, you can paste it in and Synthesizer will adapt it automatically.

Two quick notes if you tweak the query: on NeuroStore, skip imaging clauses like `AND (fMRI OR PET)` (NeuroStore already indexes neuroimaging studies with coordinates), and leave full-text search off unless you want to screen several times as many records. See [NeuroStore search](neurostore.md#search) for details.

## Known studies

Right after running the search, the agent asks if you already know 5–10 papers (PMIDs) that definitely belong in your review. This step is optional, though well worth two minutes:

- The agent checks every PMID you provide and tells you why any missed study didn't show up (for example, outside your date range, missed by the search query, or not indexed in NeuroStore), suggesting query tweaks for any fixable misses.
- Your named studies get judged first during the pilot.
- The review page pins them at the top of every tab so you can immediately see where each one landed.

If you're replicating a published meta-analysis, stick to a handful of papers you know from reading—don't paste the entire reference list of the published review, or you'll overfit your search query to the benchmark answer.

## Registering

Before anything gets judged, the agent validates your setup and displays your numbered criteria for sign-off. Once you confirm them, it locks **protocol v1**. From that point onward, any change after judging begins requires an explicit amendment approved by you—see [Amending](pilot.md#amending).
