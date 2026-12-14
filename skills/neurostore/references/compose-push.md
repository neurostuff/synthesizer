# What a push to Neurosynth Compose makes

`compose.py push REVIEW` turns a finished review into an ordinary Neurosynth Compose
project in the signed-in user's account. It uses Compose's own objects, so the project
sits with the user's other projects, and Compose's own tools work on it: adding a
specification with another estimator, running it there, cloning it, making it public.

## The mapping

| In the review | On the platform | Notes |
|---|---|---|
| The review | A Compose project, type CBMA, private | Named after `name`, described by `objective`. Tagged `Synthesizer`. |
| Every record found | Curation records in the PRISMA columns | See "Curation" below. |
| The included studies | A NeuroStore studyset | Links NeuroStore's study versions; see "Studies". |
| Analysis selection | A NeuroStore annotation | One true/false column per meta-analysis, named after it. |
| Each meta-analysis | A Compose specification and meta-analysis | Estimator and corrector as fitted; the specification's `filter` is the meta-analysis's column. |
| The maps and cluster tables | A Compose result, only with `--maps` or `--public` | See "Maps". |
| The protocol, judges and counts | `provenance.origin` on the project | See "Origin". |
| Each judge's decision, with its reason and quotes | `provenance.synthesizerReview` on the project | Read by Compose's Review tab; see "Review tab". The user's own audit stays in the review folder. |

## Studies

A studyset on NeuroStore is a list of study versions. The push links the version the
review read, so nothing is copied, when three things hold: the review took the study's
analyses from NeuroStore (`extraction.neurostore`), it took them unchanged, and that
version still holds every one of them.

Otherwise the push makes a study version owned by the user, holding the analyses and
coordinates the maps were fitted on. This is what Compose does when a user edits a study
during extraction. It applies to:
- a study whose coordinates judges extracted (the PubMed route without NeuroStore's
  coordinates, `fallback: judged`, or `extraction.neurostore.reparse`);
- a study whose NeuroStore version changed after the review's snapshot, so that analyses
  the review used are gone.

The annotation needs a note for every analysis of every study in the studyset. Analyses
NeuroStore holds that the review did not select, or never read (a role other than
`result`), are false in every column.

## Curation

Every record in `search/records.jsonl` becomes a curation record, placed where its
screening stopped, as Compose places its own:

| Column | Records | Exclusion |
|---|---|---|
| Identification | not yet screened | none |
| Screening | excluded at the abstract | the first criterion that failed |
| Eligibility | no record or text; excluded at full text; eligible without usable coordinates | "Reports not retrieved"; the first criterion that failed; "Eligible, but no usable coordinates" |
| Included | the studies in the studyset | none |

Each criterion that excluded something becomes an exclusion tag of its phase
(`synthesizer_<stage>_<criterion id>`), labelled with the criterion's text, with "Not
met:" before an inclusion criterion. Compose gives a record one exclusion, so a record
that failed several criteria carries the first. Compose's PRISMA diagram then shows the
review's counts.

## Maps

Compose keeps a result's maps in a NeuroVault collection that it creates itself, and it
does not make that collection private. So while the project is private the maps are held
back: the project has its studyset, annotation and specifications, and no result, which
is what a private Compose project looks like before its owner uploads a run.

- `--maps` uploads them anyway. Say first that the collection is public.
- `--public` makes the project public and uploads the maps, unless `--no-maps`.
- A meta-analysis that was not fitted (too few studies) has no maps to upload.

## Origin

`provenance.origin` on the project, which Compose stores as it is:

```json
{
  "schema": 2,
  "source": "synthesizer",
  "agent": "claude-code",
  "package": {"commit": "75a4a0c1d2e3", "sha256": "05edc0bfd1d6f806"},
  "review": "vbm_ptsd",
  "protocol": {"version": 2, "amendments": 1, "sha256": "01504c342f86c0f4", "registered_at": "2026-12-08T22:52:58+00:00",
               "versions": [
                 {"version": 1, "kind": "registration", "registered_at": "2026-12-01T10:02:11+00:00", "reason": null,
                  "sha256": "a3c9e1f07b2d4410", "judgments": 112, "search": "ptsd AND (vbm OR voxel-based)",
                  "meta_analyses": ["gm_decrease"], "changed": null},
                 {"version": 2, "kind": "amendment", "registered_at": "2026-12-08T22:52:58+00:00",
                  "reason": "Include trauma-exposed controls", "sha256": "01504c342f86c0f4", "judgments": 40,
                  "search": "ptsd AND (vbm OR voxel-based)", "meta_analyses": ["gm_decrease"],
                  "changed": ["fulltext criteria"]}]},
  "judges": {"harness": "claude", "model": "claude-sonnet-5-5"},
  "route": {"search": "neurostore", "records": true, "combined": true},
  "counts": {"records": 80, "pending": 0, "excluded_abstract": 31, "not_retrieved": 17,
             "excluded_fulltext": 11, "no_coordinates": 0, "included": 21},
  "pushed_at": "2026-12-10T18:00:00+00:00",
  "maps": "held"
}
```

`protocol.versions` is the protocol's history: each version's kind, reason and time, the
judgments made under it, the search it ran, its meta-analyses, and what it changed from the
version before (`search`, a stage's criteria, `meta-analyses`). The project shows the newest
version; this says how it got there.

Each meta-analysis carries `provenance.origin` with `schema` and `source` only. The
judges' model is written without any gateway route in front of it. `agent` is the harness
that ran the push (below), or null.

The project's provenance also carries
`"managed": {"by": "synthesizer", "parts": ["curation", "studyset", "annotation"]}`.
The next push replaces those parts, so Compose keeps them read-only until the owner
chooses to edit anyway.

## Review tab

`provenance.synthesizerReview` holds what Compose's Review tab shows: the objective, the
search, every criterion, the funnel, and every judge's decision with its reason and quotes.
Screening decisions are keyed by stage and PMID. Each analysis selection carries the PMID,
the meta-analysis, the analysis's name, the review's own id for it (`local_analysis_id`) and
NeuroStore's (`analysis_id`), which is how the annotation and Compose know it. These keys
are what a person's review of a decision on Compose would attach to.

## Who pushed

Every request of a push carries three headers. NeuroStore and Compose record them beside
each write as what the client declared; they never verify them (neurostore ADR 0024):

- `Neurostore-Tool: synthesizer/<version>; commit=<the commit that registered the protocol>`
- `Neurostore-Agent: <harness>`, from a variable the harness sets: `CLAUDECODE` (Claude
  Code), `CODEX_SANDBOX` or `CODEX_MANAGED_BY_NPM` (Codex), `OPENCODE`, `GEMINI_CLI`.
  `SYNTHESIZER_AGENT` overrides them (`name` or `name/version`). Left out when unknown.
- `Neurostore-Push: <uuid>`, one per push, also kept in `link.json` under `pushes`.

What the platform verifies is the user the device sign-in was approved by, and that the
request came through the agents' sign-in.

## Pushing again

`REVIEW/compose/link.json` holds the id of everything a push made. It is not part of the
protocol, and `review.yaml` is never changed by a push.

- **A push that stopped half-way** continues from the last record it made.
- **After an amendment**, export and fit again, then push: the same studyset, annotation
  and project are updated, and with maps each meta-analysis gets a new result. Compose
  shows the newest.
- **The project's name, description and visibility** are set on the first push only.
  After that they are the user's to change on Compose.
- **A meta-analysis removed by an amendment** stays on Compose; the push names it under
  `no_longer_in_the_protocol`. Nothing is ever deleted on the platform.
- **A different review folder** is a different project. `link.json` names the folder that
  pushed. A copied folder carries the original's `link.json`, so its push refuses while
  the original still links to the same project: remove `compose/link.json` in the copy to
  push it as a project of its own. A folder that was moved, or cloned on another machine,
  keeps its project.
- **Earlier versions on Compose.** Like any Compose project, it holds the newest state:
  one curation board, studyset and annotation. A search changed by an amendment replaces
  the board's records. Each upload of maps adds a result to each meta-analysis, with a
  snapshot of the studyset and annotation it was fitted on, so earlier versions survive
  through their results; a private project with held maps keeps only the newest.
  `protocol.versions` in the origin says what each version changed.

## Sign-in

Auth0's device flow, on the platform's audience for agents: the user opens a link, signs
in to Neurosynth Compose and approves. The token can read and write the user's own
records and nothing more: no admin rights and no API keys. It lasts an hour and is
renewed without the user for up to 30 days of inactivity. It is kept in
`~/.config/synthesizer/compose-<environment>.json`, readable by the user only, never in a
review folder. `compose.py logout` revokes it.
