---
name: neurostore
description: Use NeuroStore (neurostore.org, the index behind Neurosynth Compose) as a review's search index, as the source of each study's activation coordinates, and as what the judges read, instead of searching all of PubMed, extracting coordinates from tables with judges, and screening each article's full text. Use when review.yaml sets search.neurostore, extraction.neurostore or a fulltext source of type neurostore, when the user wants to search NeuroStore, use its extracted coordinates or have judges read its extracted records, to run the search or records step of such a review, or to push a finished review to the user's Neurosynth Compose account.
---

# NeuroStore: search index, coordinates and records

NeuroStore indexes neuroimaging studies with the coordinates already extracted from
them, and, for most, what its extraction pipeline found about each analysis: the
contrast, task, whole brain or region of interest, participants and design. A review
can use it in three places:

| Setting in `review.yaml` | Replaces | Script |
|---|---|---|
| `search.neurostore` | the PubMed query | `neurostore.py search REVIEW` |
| `extraction.neurostore` | judged coordinate extraction | `neurostore.py records REVIEW` |
| `fulltext.sources: [{type: neurostore}]` | the article, for full-text screening and selection | `neurostore.py records REVIEW` |

Without the third, full-text screening and selection read each article, which NeuroStore
does not share: retrieval is unchanged (`fulltext-sources`, including local folders).
With it, they read NeuroStore's record of the study instead (see "Records instead of full
text" below).

```bash
PYTHON SKILLS/neurostore/scripts/neurostore.py search  REVIEW
PYTHON SKILLS/neurostore/scripts/neurostore.py records REVIEW
PYTHON SKILLS/neurostore/scripts/neurostore.py count   REVIEW   # planning: records found, both ways
```

Both scripts need network access to `neurostore.org`, unless the setting names a
snapshot.

## Search

```yaml
search:
  query: '"emotion regulation"[tiab] OR reappraisal*[tiab]'   # PubMed, translated; topic terms only
  # date_from: 2000/01/01        # only if the user asked for a range; NeuroStore filters by year
  # date_to: 2019/12/31
  neurostore:
    # query: '...'               # instead of search.query: a query in NeuroStore's own syntax
    search_full_text: false      # true: match the article text too, not only title and abstract
    data_type: coordinate        # coordinate (default) | image | both | null for every study
    snapshot: null               # an earlier search log to reuse instead of searching
```

**Topic terms only: no imaging-method clause.** NeuroStore indexes neuroimaging studies
only, and `data_type: coordinate` already requires coordinates, so a clause such as
`AND (fMRI OR PET OR "functional magnetic resonance")` mostly drops studies whose abstract
names the method differently ("BOLD", "magnetic resonance imaging") or not at all. In the
cue-reactivity pilot it cost 15 of the 38 benchmark studies the search missed. `search`,
`count` and `ledger.py check` warn about imaging terms (`imaging_terms` in their output).

**Titles and abstracts, or full text.** `count` reports how many studies the query finds
both ways, without writing anything. Full-text search finds more, at a cost in records to
screen: in the cue-reactivity pilot, 4 times the records for 3% more of the benchmark's
studies than a query without the imaging clause. Offer it as an option, with the numbers
from `count`; the default is titles and abstracts.

Give one query, not both:

- **`search.query`, a PubMed query.** The script translates it exactly as autonima does
  (`scripts/translate.py` is autonima's translator, unchanged), so both send NeuroStore
  the same query for the same review. What PubMed expresses and NeuroStore cannot is
  reported, never dropped silently:
  - **text tags** (`[tiab]`) are removed;
  - **MeSH** inside an `OR` becomes the heading as a phrase; MeSH `AND`-ed on
    (`AND Humans[mh]`) is dropped;
  - **publication type, language and date tags** are dropped (dates come from
    `date_from` and `date_to`);
  - **truncation** (`reactiv*`) becomes the prefix with common endings.

  `search` prints the query it sent, and what was `dropped` and `approximated`. Show
  them to the user.
- **`search.neurostore.query`, NeuroStore's own syntax.** It is sent as written:
  - whole words after stemming (`regulation` also finds `regulating`);
  - quoted phrases, `AND`, `OR`, `NOT`, `-` and parentheses;
  - no field tags, no MeSH and no truncation: list the word forms you need.

**`NOT` in a full-text search.** NeuroStore applies `NOT` to every field it searches,
so `NOT review` would drop every paper whose text mentions a review. For a translated
PubMed query, the script keeps the top-level `NOT` clauses to titles and abstracts, as
PubMed scoped them: it searches the rest in full text and removes what a
title-and-abstract search of each `NOT` clause finds. A native query is sent as
written, so keep `NOT` out of a native full-text query.

`search.pmids` and `pmids_file` still add seed studies.

**Then** run `pubmed-search` as usual. It reads `search/neurostore_pmids.txt` instead
of running a PubMed query, and fetches each candidate's PubMed record, so the later
stages see the same records a PubMed search would give them. Its log tags these
records `found_by: neurostore`.

**What `search` guarantees:**
- **No partial result sets:** the total NeuroStore reports must hold while paging, and
  the count retrieved must equal it, or the script fails.
- **A full log:** `search/neurostore_search_log.json` records the query and filters, the
  total, and the base studies without a PMID, which the review cannot carry because it
  is keyed on PMIDs.

## Coordinates (records)

```yaml
extraction:
  neurostore:                    # {} for the defaults below
    sources: [study_schema, nuextract-v21, llm, neurostore, pubget, nuextract-v19, neuroquery, neurosynth]
    roles: [result]
    snapshot: null               # a frozen analyses snapshot to read instead of the API
    fallback: none               # none (default) | judged: judges extract the studies NeuroStore has nothing for
```

Run `records` after abstract screening; it covers every study that passed it. Then run
`ledger.py import-analyses REVIEW` in place of the extraction stage. In combined mode,
do both after retrieval and before full-text screening.

**Which analyses each study gets:**
- **One version per study:** a NeuroStore study has one version per extraction source.
  It uses the first source, in `sources` order, that has coordinates, so a study never
  mixes two extractions.
- **Results only:** it keeps the analyses whose role is in `roles`. NeuroStore marks a
  paper's own findings `result`; seed regions (`anchor`), coordinates cited from other
  work (`reference`) and region definitions (`localization`) are left out. An analysis
  with no role counts as a result.
- **Studies with no usable analyses** are listed in `neurostore/unavailable.csv`, with
  the reason:
  - `not_in_neurostore`;
  - `no_coordinates`;
  - `no_coordinates_from_configured_sources`;
  - `no_kept_analyses`: the configured sources had coordinates, but not in a kept role;
  - `not_in_snapshot`.

  They stay pending at extraction, and are reported.
- **The hybrid fallback:** with `fallback: judged`, the extraction stage hands exactly those
  studies to judges, who extract from the paper's tables as on the PubMed route. A study is
  judged only after `records` has looked it up and found nothing usable (a `fetch_failed`
  is retried by `records`, never judged), so NeuroStore's coordinates always come first.
  It suits a PubMed search, whose candidates NeuroStore may not index. It cannot be used
  with combined mode (`screening.fulltext.select_analyses`).

**Frozen once fetched.** NeuroStore updates its parses in place, so what each study used
is kept in `neurostore/analyses.json` and reused on later runs. Changing `sources` or
`roles` fetches again. The imported analyses keep NeuroStore's analysis IDs
(`<pmid>-<NeuroStore analysis id>`), and their points are marked `source`, since there
is no table to verify them against.

## Records instead of full text

```yaml
fulltext:
  sources:
    - type: neurostore           # NeuroStore's record of each study; needs extraction.neurostore
      # snapshot: null           # a frozen features file to read instead of the API
    # - type: pmc                # optional fallback: the article, for studies without a record
extraction:
  neurostore: {}
```

Full-text judges, and selection judges, then read each study's **NeuroStore record**
instead of its article:
- **What a record is:** the title and abstract, then each analysis NeuroStore has
  coordinates for, named by the id selection uses (`<pmid>-<NeuroStore analysis id>`),
  with one line per feature NeuroStore's extraction stated: the contrast and its sides,
  the result kind, where the model was fit and where inference was done, thresholding,
  regions, task, participants, medical condition, measure, design and coordinate space.
  Lines every analysis shares are printed once. The rendering is autonima's
  (`scripts/features.py`), so autonima and a review read the same record.
- **Each analysis's own block** becomes its description at `import-analyses`, so
  selection judges an analysis from its features.
- **How judges read it:** `references/reading-records.md`, which the judges get beside
  their stage skill. The main rule: a criterion the record says nothing about, and
  nothing in it contradicts, is `met` with the reason saying so, because a record states
  less than an article. It is part of the full-text and selection criteria hashes in
  these reviews only.

**Order:** run `records` after abstract screening and **before** retrieval, since the
`neurostore` source serves the records it writes:
1. `neurostore.py records REVIEW`
2. `ledger.py needs-fulltext REVIEW`, then `gather_fulltext.py` (`fulltext-sources`)
3. combined mode: `ledger.py import-analyses REVIEW`, then the full-text stage;
   otherwise the full-text stage, `import-analyses`, then selection.

**Which studies get a record:** those with NeuroStore analyses and features for at least
one of them. `neurostore/text_records.json` lists the others, with the reason:
- `no_features`: NeuroStore has the coordinates but no extracted features;
- `features_for_other_version`: the features describe another version of the study than
  the one the coordinates came from;
- the extraction reasons above (`not_in_neurostore`, `no_coordinates`, ...), for studies
  without analyses;
- `features_fetch_failed`: the analysis query failed, so `records` fetches it again next
  run;
- `not_in_features_snapshot`: with a features snapshot, the study is not in it.

**Studies without a record** fall through to the next source in `fulltext.sources`:
- **With `type: neurostore` alone, the default,** they are unavailable at retrieval,
  reported in PRISMA as not retrieved, never excluded. `status` counts them by reason
  (`fulltext_retrieval.without_neurostore_record`).
- **With PMC or local folders after it,** they are read from their articles instead, and
  judged by the stage skill's rules for articles. Their coordinates still come from
  NeuroStore, or, for a study without NeuroStore analyses, from judged extraction when
  `extraction.neurostore.fallback: judged` is set.

**What it costs and gives.** Measured in autonima, which renders the same records, over
NeuroMetaBench's nine meta-analyses (combined mode, studies with features only): the maps
matched those from full text (mean r² 0.52 against 0.51), with about 12% fewer of the
benchmark's studies selected, 41% of that loss from studies without features, and 37%
fewer judge calls. It has not been measured in this package.

**Frozen once fetched.** The features are kept in `neurostore/features.json`, in
autonima's snapshot format, and reused on later runs. The source's `snapshot` reads a
frozen file instead: this script's, or autonima's `outputs/neurostore_features.json`, for
a comparison with an autonima run. Each record is part of its study's full-text input
hash, so a study's decisions re-open only when its record changes.

## Reparsing a study from its article

When the user flags NeuroStore's parse of a study as wrong (the review page, or
`pilot.py flag-parse`), it can be reparsed from the article:

```yaml
extraction:
  neurostore:
    reparse: ["22401827"]
```

- **The article replaces the record:** the `neurostore` full-text source skips these
  studies, so the next source supplies the article. It needs one: PMC open access, or a
  local folder with the paper. In a records review, `ledger.py init` refuses a `reparse`
  with nothing listed after `neurostore`.
- **Judges extract the coordinates** from the article's tables, as on the PubMed route;
  `import-analyses` skips these studies. In combined mode the extraction stage runs for
  them before full-text screening.
- **Only these studies re-open:** `reparse` enters each listed study's full-text and
  extraction input hashes, not any stage's criteria, so every other decision stands.
- **NeuroStore's parse is kept** in `neurostore/`, and `pilot.py parse-report` shows both
  parses side by side for the report to NeuroStore.

## Snapshots, for comparisons

A comparison must use exactly the inputs of the run it is compared with.
- **`search.neurostore.snapshot`:** an earlier `neurostore_search_log.json` (this
  script's). It must record the same query and filters, or the script refuses.
- **`extraction.neurostore.snapshot`:** an earlier `neurostore/analyses.json`, or
  autonima's `outputs/neurostore_analyses.json`. Nothing is fetched; a study missing
  from it is `not_in_snapshot`.

Either way the settings are part of `review.yaml`, so the registered protocol records
which snapshot a review used.

## Pushing a finished review to Neurosynth Compose

`compose.py` puts a finished review in the user's Neurosynth Compose account as an
ordinary, private project: a studyset linking the NeuroStore studies the review read, an
annotation with a column per meta-analysis, every screened record in the project's PRISMA
curation, and a specification and meta-analysis per meta-analysis, ready to run on
Compose. `references/compose-push.md` says exactly what goes where.

What it sends is the review's project document, `REVIEW/results/compose/project.json`:
the review as Compose models a project, which `ledger.py export` writes beside the NiMADS
files and each push writes again with the ids it made. Its `compose` part is what Compose
receives; its `local` part stays on this machine.

```bash
PYTHON SKILLS/neurostore/scripts/compose.py status REVIEW            # ready? signed in? pushed already?
PYTHON SKILLS/neurostore/scripts/compose.py login --start            # prints the sign-in link
PYTHON SKILLS/neurostore/scripts/compose.py login --finish           # waits for the user's approval
PYTHON SKILLS/neurostore/scripts/compose.py push REVIEW --dry-run    # what would be sent; sends nothing
PYTHON SKILLS/neurostore/scripts/compose.py push REVIEW
PYTHON SKILLS/neurostore/scripts/compose.py pull REVIEW              # reads the fixes made on Compose; sends nothing
```

**When.** At the end of a review, once it is exported: `cbma-review` step 7 asks the user
whether to run the meta-analyses here, put the review on Compose without maps (the
recommended choice in a review that reads NeuroStore's records, where `status` reports
`default: true`), or neither for now. After maps made here, offer it once in such a
review, without being asked (`cbma-review`, "Finishing"). For other reviews, push when the
user chooses it or asks. A review whose meta-analyses were not run here pushes without
maps: the push reports `maps: "not run"`, and the meta-analyses are on Compose for the
user to run there.

**Steps:**
1. **`status REVIEW`.** If `declined` is true, don't offer again unless the user asks. If
   `ready` is false, say why (`why`) and stop.
2. **Say what will be sent, then ask once.** From `status`'s `plan`: the project's name,
   that it is private, the number of records and studies, the meta-analyses, and what
   happens to the maps: they stay on this machine (`plan.maps` is `held`), or none were
   made here and the meta-analyses can be run on Compose (`not run`). If
   `as_your_own_version` is above zero, say that those studies are added to NeuroStore as
   the user's own versions, and why. Offer: push, not now, or never for this review
   (`compose.py decline REVIEW`). When the user has just chosen Compose at the end of the
   review (`cbma-review` step 7), say this in one line and go on: don't ask again.
3. **Sign in, if `signed_in` is false.** Run `login --start`, give the user the link from
   `open` and the code from `code`, and tell them to sign in to Neurosynth Compose there
   and approve. Then run `login --finish`. Exit 3 with `waiting` means they have not
   approved yet: ask, and run it again. Never ask for a password, a token or a key, and
   never type one: the user signs in on Auth0's page. Then tell the user the `name` and
   `email` it reports: the project will belong to that account, and only that account
   can open it on Compose while it is private. A user with several Google accounts may
   have approved with another one; `logout` and sign in again if so.
4. **Pushing again to a project (`status` says `pushed`): preview first.** Run
   `push REVIEW --dry-run` (it reads Compose, writes nothing) and look at `compose_edits`.
   If it keeps any edits (`standing`), or lists `recorded_but_not_in_effect` or
   `board_and_studyset_differ`, show the user what the push would keep, which of the
   review's changed decisions (`the_reviews_changes`) land and which a person's edit holds,
   and ask before pushing. A user who fixed things on Compose and wants only the criteria
   they applied needs no push: `pull REVIEW`, then propose criteria edits (below).
5. **`push REVIEW`.** Give the user `url`, and, when `maps` is `not run`, that the
   meta-analyses are on the project's page, ready to run on Compose. Report
   `studies.own_version` if it is above zero and `no_longer_in_the_protocol` if it is not
   empty. If `compose_edits` kept any edits or specifications, say how many, of what kind,
   and that they stand over the review's decisions; name any `board_and_studyset_differ`,
   which the user syncs on Compose ("Fix this issue").

**Maps and visibility are the user's decision.**
- The project is private and the maps are held back unless the user says otherwise.
- `--maps` uploads the maps. Compose stores them in a NeuroVault collection that is
  public, whatever the project's visibility. Say so before using it.
- `--public` makes the project public and uploads the maps. Use it only when the user
  asks for a public project in so many words.

**Failures.** Exit 4 is the platform refusing or failing: show `error`, then run the same
push again, which continues from the last record it made. An `error` saying the project,
studyset or annotation was changed on Compose during the push means someone saved it
meanwhile: say what it says was and wasn't written, and push again. Exit 3 is a sign-in that
expired: sign in again. Don't delete `REVIEW/compose/link.json` to "start clean": the
next push would make a second project.

**After an amendment,** export (and fit the maps again, if they were made here), then
push: the same project is updated.

**Fixes made on Compose.** A person can move a record, tick or untick an analysis, or
swap a study's version on Compose. Every push keeps those fixes (`references/compose-push.md`,
"A person's fixes on Compose"), and a person's fixes that disagree with the judges become
verdicts in `REVIEW/pilot/feedback.jsonl` (`via: compose`); edits an agent recorded there
are kept but never learned from. When the user wants the
criteria tuned from what they fixed on Compose, run `pull REVIEW`, then `pilot.py summary
REVIEW`, and propose criteria edits from the disagreements as after a pilot
(cbma-review, steps 4 and 5). `pull` also writes the project as Compose holds it to
`REVIEW/compose/remote.json`, in the shape of `results/compose/project.json`, so the two
can be compared field by field.

**Another deployment.** `--env staging` (before the subcommand) or
`SYNTHESIZER_COMPOSE_ENV=staging` targets the staging platform; it has its own sign-in.
