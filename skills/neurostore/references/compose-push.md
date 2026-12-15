# What a push to Neurosynth Compose makes

`compose.py push REVIEW` turns a finished review into an ordinary Neurosynth Compose
project in the signed-in user's account. It uses Compose's own objects, so the project
sits with the user's other projects, and Compose's own tools work on it: running its
meta-analyses there, adding a specification with another estimator, cloning it, making it
public.

A review can be pushed with or without maps made on this machine. At the end of a review
the user chooses (`cbma-review` step 7): run the meta-analyses here, push the review
without maps and run them on Compose, or neither for now.

## The mapping

| In the review | On the platform | Notes |
|---|---|---|
| The review | A Compose project, type CBMA, private | Named after `name`, described by `objective`. Tagged `Synthesizer`. |
| Every record found | Curation records in the PRISMA columns | See "Curation" below. |
| The included studies | A NeuroStore studyset | Links NeuroStore's study versions; see "Studies". |
| Analysis selection | A NeuroStore annotation | One true/false column per meta-analysis, named after it. |
| Each meta-analysis | A Compose specification and meta-analysis | Estimator and corrector as fitted, or as `review.yaml` `meta:` sets them (MKDA density and FDR by default) when not fitted here; the specification's `filter` is the meta-analysis's column. |
| The maps and cluster tables | A Compose result, only with `--maps` or `--public` | See "Maps". |
| The protocol, judges and counts | `provenance.origin` on the project | See "Origin". |
| Each judge's decision, with its reason and quotes | `provenance.synthesizerReview` on the project | Read by Compose's Review tab; see "Review tab". The user's own audit stays in the review folder. |

## The project document

The review as a Compose project is a file of the review, `REVIEW/results/compose/project.json`,
as the NiMADS studyset and annotation are (`results/nimads/`). `ledger.py export` writes it,
`run_meta.py` brings it up to date with the maps it fitted, and each push writes it again
with the ids it made. A push sends it, so what the review holds and what Compose holds have
the same structure. An export that cannot write it (an export with no studies, say) says why
under `compose_project` and removes the earlier one, which would no longer match.

```json
{
  "schema": 1,
  "about": "...",
  "compose": {
    "project": {"name": "...", "description": "...", "type": "CBMA", "public": false, "tags": ["Synthesizer"],
                "provenance": {"type": "CBMA", "curationMetadata": {}, "extractionMetadata": {},
                               "metaAnalysisMetadata": {"canEditMetaAnalyses": true}, "origin": {},
                               "managed": {}, "synthesizerReview": {}},
                "neurostore_studyset_id": "...", "neurostore_annotation_id": "..."},
    "meta_analyses": [{"name": "...", "description": "...", "tags": ["Synthesizer"],
                       "provenance": {"origin": {"schema": 2, "source": "synthesizer"}},
                       "specification": {"type": "CBMA", "estimator": {}, "corrector": {}, "filter": "...",
                                         "conditions": [true], "weights": [1]}}]
  },
  "local": {"written_at": "...", "nimads": {}, "compose": {}, "studies": [], "meta_analyses": {}, "pending": {}}
}
```

- **`compose`** holds only what Compose accepts, in its field names and shapes.
  `compose.project` is the body a first push creates the project with; a later push sends
  its `provenance` and the two NeuroStore ids (see "Pushing again"). Each entry of
  `compose.meta_analyses` is a meta-analysis with its specification nested in it, as
  Compose returns them: the push creates the specification, then the meta-analysis with
  the specification's id and the project's.
- **`local`** is never sent: when the file was written, where the NiMADS files are, the
  ids of the linked project, studyset, annotation, specifications and meta-analyses, each
  study's NeuroStore version and analysis ids (`"a new version"` for one the next push
  will make), and each meta-analysis's run here: whether it was run, fitted or skipped,
  and its map files.
- **Before the first push** the ids NeuroStore and Compose give are null, and
  `studyStatusList` lists only versions that exist already. A push fills them in.
  `origin` has `pushed_at`, `push_id` and `agent` only in the file a push wrote; an export
  after it writes the review as it then stands, not yet pushed.
- **What the push sends** is `compose`, with a person's edits that stand laid over it:
  their moves on the curation board, and the studies they put in or took out of the
  studyset (`studyStatusList` lists the studyset as written). The file keeps the review's
  own decisions; the edits are in `REVIEW/compose/edits.json`.
- **`compose.py pull REVIEW`** writes the project as Compose holds it in the same shape, to
  `REVIEW/compose/remote.json`: the project's fields, and its meta-analyses with their
  specifications as Compose holds them now. Comparing the two files shows what changed on
  Compose since the push.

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
is what a private Compose project looks like before its owner runs it or uploads a run.

- `--maps` uploads them anyway. Say first that the collection is public.
- `--public` makes the project public and uploads the maps, unless `--no-maps`.
- A meta-analysis that was not fitted here (not run, or skipped for too few studies) has
  no maps to upload.
- **A review whose meta-analyses were not run here** pushes the same project, without
  results: `maps` is `"not run"` in the push's output and in `origin`, and the user runs
  the meta-analyses on Compose with the studies and analyses as they leave them.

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
  "push_id": "3f1c9a52-6d0e-4b8e-9a51-0c7e2d4b8f10",
  "maps": "held"
}
```

`protocol.versions` is the protocol's history: each version's kind, reason and time, the
judgments made under it, the search it ran, its meta-analyses, and what it changed from the
version before (`search`, a stage's criteria, `meta-analyses`). The project shows the newest
version; this says how it got there.

`maps` is `"held"` (maps were fitted here and stayed here), `"uploaded"`, or `"not run"`
(no map was fitted here). Each meta-analysis carries `provenance.origin` with `schema` and
`source` only. The
judges' model is written without any gateway route in front of it. `agent` is the harness
that ran the push (below), or null. `push_id` is the push's id, as in its `Neurostore-Push`
header: the next push trusts its folder's `pushed.json` only when it names this push.

The project's provenance also carries
`"managed": {"by": "synthesizer", "parts": ["curation", "studyset", "annotation"], "keeps": "edits"}`.
A push writes those parts and keeps what a person changed in them (see "A person's fixes
on Compose"). So Compose leaves them editable: instead of a lock, it shows a notice that
Synthesizer made them, that edits are kept on its next push, and that Synthesizer can
learn from them.

## Review tab

`provenance.synthesizerReview` holds what Compose's Review tab shows: the objective, the
search, every criterion, the funnel, and every judge's decision with its reason and quotes.
Screening decisions are keyed by stage and PMID. Each analysis selection carries the PMID,
the meta-analysis, the analysis's name, the review's own id for it (`local_analysis_id`) and
NeuroStore's (`analysis_id`), which is how the annotation and Compose know it. These keys
are what a person's review of a decision on Compose would attach to. `studyset_versions`
names the version of each study the review chose (`"a new version"` where it would have
replaced one a person kept). A push whose folder has no record of the last push rebuilds
that push's decisions from this document.

## A person's fixes on Compose

The review is where the criteria are tuned; Compose is where a person fixes a single
study or analysis after a push. A push keeps those fixes.

Compose records each edit a person makes to one of these decisions, as it is made: who
(their NeuroStore username), when, how (`channel`: the browser, or an agent), from what and
to what (`GET /projects/{id}/decision-edits`). Before it writes anything, a push reads the
project, studyset and annotation as Compose holds them, and those records. It compares what
Compose holds with what the review decided and wrote at the last push. What Compose holds is
the truth for values; the records only say who changed it, when and how.

The project is read with every record on its board (`include_stubs=true`, which Compose
with curation in tables, neurostuff/neurostore#1977, accepts; a Compose without it refuses
the parameter, and the read goes without it). A board whose columns come back without their
records stops the push before it writes anything: read as empty, it would look like a person
removed every record. Every NUL character is taken out of what a push sends, since Compose
with curation in tables refuses a project that holds one.

**What the last push decided** comes from one of three places, named in the report as
`last_push_known_from`:
- **`pushed`:** `REVIEW/compose/pushed.json`, this folder's record of exactly what its last
  push wrote and what the review decided, item by item. It is used only when it is the
  push the project holds: its `project_push_id` equals the project's `origin.push_id`.
- **`rebuilt`:** otherwise (the folder was moved, restored or cloned elsewhere, or lost the
  file), from what that push wrote into the project: the judges' decisions and selections
  in `provenance.synthesizerReview`, and the version of each study it chose
  (`studyset_versions`). The board is placed by the same code that places the review's own.
- **`none`:** a project pushed before the review document existed. Its first push keeps
  every difference between Compose and the review's new decisions as a standing edit,
  `recorded: false`, and learns from none of them: such a difference may be the review's
  own change since that push.

| Compose now, compared with the last push | The push writes | In `REVIEW/compose/edits.json` |
|---|---|---|
| Not in the last push (a study or record new to the review) | the review's new decision | — |
| Unchanged | the review's new decision, or the standing edit | — |
| Set back to the review's decision at the last push | the review's new decision | the edit is withdrawn |
| Changed to anything else | what Compose holds | a standing edit, with who, when and how from Compose's record, or `recorded: false` if none matches |
| Not something the review made | left as it is | — |

**The decisions it keeps:**
- **A record's place on the curation board** (its column and exclusion tag), by PMID.
- **An analysis's tick** in a meta-analysis's column, by the review's own analysis id
  (or NeuroStore's id, for an analysis the review never read). When a person edits a
  study NeuroStore owns, the website puts a copy of their own in the studyset and renames
  its analyses: the review's analysis is then the one of the same name in that study, so
  the person's ticks stand and the review's other decisions still apply to it.
- **Which version of a study the studyset holds.** A version a person swapped in, a study
  they removed or added, and a version of the user's own that they edited on Compose
  (when the review would replace it) are kept, each with its annotation as it stands.
- **An edit to an analysis that is gone** (its study left the studyset, or no analysis of
  its name is left) is dropped and named under `gone`.

**Left as they are:**
- Records, tags, imports and sources a person added to the board, and the info tags they
  put on the review's records.
- Annotation columns a person added; each analysis keeps its value in them.
- Analyses only a person's version of a study has.
- Studies in the studyset without a PMID, or a second version of the same study.
- A specification changed on Compose (its estimator, corrector or filter): a push
  updates a specification only while it still holds what the push last sent. The ones
  kept are named under `specifications_kept`.

**The board and the studyset.** On Compose a person can exclude an included record on the
board without syncing the studyset ("Fix this issue"), or the other way round. Compose
keeps the two apart until the person syncs them, and so does a push. Standing board edits
the studyset does not follow are named under `board_and_studyset_differ`. Each study a push
puts in the studyset carries its curation record's id (`curation_stub_uuid`), so that
Compose's sync finds the entry the push made. NeuroStore stores that id when a study first
joins the studyset; studies already there from an earlier push keep none.

**What a push reports.** `compose_edits` in its output:
- per kind (`study`, `studyset`, `analysis`), the edits `kept`, those
  `new_since_last_push` and those `withdrawn`; and the analysis edits `gone`;
- how many are `not_recorded`, and how many an agent recorded (`recorded_by_agents`);
- whether Compose keeps a record at all (`compose_keeps_a_record`), and
  `last_push_known_from`;
- `recorded_but_not_in_effect`: edits Compose recorded since the last push began that
  what it holds does not show (a save that failed after its record was made, or one a
  push wrote over);
- `board_and_studyset_differ`, what was `left_alone`, and the `feedback` rows added.

**Learning from them.** Each standing study or analysis edit that disagrees with the
judges' current decision becomes a verdict in `REVIEW/pilot/feedback.jsonl`, marked
`via: compose`, once per decision, value and criteria version:
- **A record a person included** that the judges excluded is a disagreement at the stage
  that excluded it, naming the criterion its exclusion tag named.
- **A record a person excluded** is a disagreement at the column's stage (Screening is
  the abstract, Eligibility the full text), naming the criterion if they chose one of
  the review's criterion tags (`synthesizer_<stage>_<criterion id>`).
- **An analysis ticked or unticked** is a disagreement on that analysis and meta-analysis.
- **The note** says what changed, by whom and when, and carries the person's own note.
  Who is their NeuroStore username; their sign-in id never reaches the review folder.
- **An edit set back** to the judges' decision adds an agreement.
- **Only a person's edits are learned from:** those recorded from the browser (or by a
  Compose that did not say how), and unrecorded ones found against a record of the last
  push. Edits an agent recorded are kept and reported, never learned from; so are
  unrecorded ones on a push with no record of the last push (`none` above).
- **Study versions** a person swapped or edited are kept and reported, not learned from.

`pilot.py summary` reads these verdicts with the review page's, and the agent proposes
criteria edits from them as it does after a pilot. As on the review page, a verdict
changes no decision; a criteria edit, registered as an amendment, changes the next push,
and the person's fixes still stand over it.

**`compose.py pull REVIEW`** does the reading, recording and learning alone, and writes
nothing to Compose. It is how to learn from the fixes made on Compose without pushing.

**`compose.py push REVIEW --dry-run`** on a review already pushed also reads Compose, with
GETs only, and writes nothing on Compose or in the review folder. Under `compose_edits` it
previews the edits the push would keep (`standing`), the review's own decisions that
changed since the last push (`the_reviews_changes`, each saying whether a person's edit
holds it), what is recorded but not in effect, where the board and the studyset differ,
and the feedback a push would add. Without a sign-in it says Compose was not read.

**Before pushing to a project a person has been fixing**, the agent runs the dry run,
shows that preview and asks. Someone who fixed everything on Compose and wants only a
description of the criteria they applied needs no push: `pull`, then `pilot.py summary`,
and the criteria edits proposed from it.

**A save on Compose during a push.** A push re-reads what it is about to write right before
writing it, and stops with exit 4 if someone saved it since the push read it: the studyset
(nothing written), the annotation (the studyset written, the annotation and project not),
and the project's `updated_at` (the studyset and annotation written, the project not).
Pushing again reads that save too.

## Who pushed

Every request of a push carries three headers. NeuroStore and Compose record them beside
each write as what the client declared; they never verify them (neurostore ADR 0025):

- `Neurostore-Tool: synthesizer/<version>; commit=<the commit that registered the protocol>`
- `Neurostore-Agent: <harness>`, from a variable the harness sets: `CLAUDECODE` (Claude
  Code), `CODEX_SANDBOX` or `CODEX_MANAGED_BY_NPM` (Codex), `OPENCODE`, `GEMINI_CLI`.
  `SYNTHESIZER_AGENT` overrides them (`name` or `name/version`). Left out when unknown.
- `Neurostore-Push: <uuid>`, one per push, also kept in `link.json` under `pushes`.

What the platform verifies is the user the device sign-in was approved by, and that the
request came through the agents' sign-in.

## Pushing again

`REVIEW/compose/link.json` holds the id of everything a push made. It is not part of the
protocol, and `review.yaml` is never changed by a push. `REVIEW/compose/` is this folder's
link to one project (`link.json`, `pushed.json`, `edits.json`, `remote.json`); the project
document in `results/compose/` is the review's own, and a copied folder may push it as a
project of its own.

- **A push that stopped half-way** continues from the last record it made.
- **Fixes a person made on Compose** are kept and reported; see "A person's fixes on
  Compose".
- **After an amendment**, export (and fit again, if the maps are made here), then push:
  the same studyset, annotation and project are updated, and with maps each meta-analysis
  gets a new result. Compose shows the newest.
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
  one curation board, studyset and annotation: the latest push, with a person's fixes
  laid over it. A search changed by an amendment replaces the records the review made on
  the board, except those a person moved, which stay where they put them. Each upload of maps adds a result to each meta-analysis, with a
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
