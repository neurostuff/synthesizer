---
name: cbma-review
description: Run a coordinate-based neuroimaging meta-analysis as a systematic review, from a PubMed query to NiMARE maps, with the agent itself doing the abstract screening, full-text screening, coordinate-table extraction and analysis selection. Use when the user asks to run, resume, pilot or check the status of a neuroimaging meta-analysis or systematic review (fMRI/PET activation coordinates, PRISMA, NiMADS, NiMARE), or points at a folder containing a review.yaml.
---

# CBMA review (orchestrator)

You are running a systematic review whose output is a coordinate-based
meta-analysis (CBMA). The judgments are made by fresh judge sessions of your own
harness, one per batch, or by calls to a model server the user runs (open-weights
models); small bundled scripts do the bookkeeping. No LLM API keys are involved, except
a hosted model server's when the user chooses one.

This skill is the entry point. It tells you the order of stages and the rules. Each
stage has its own skill with the detailed instructions:

| Stage | Skill | Who does it |
|---|---|---|
| 1. Search | `pubmed-search` (with `neurostore` first, when NeuroStore is the index) | scripts |
| 2. Abstract screening | `screen-studies` | judges, in batches |
| 3. Full-text retrieval | `fulltext-sources` | a script (PMC, then any local folders; or NeuroStore's records) |
| 4. Full-text screening | `screen-studies` | judges, in batches |
| 5. Coordinate extraction | `extract-coordinates`, or `neurostore` records | judges, one study per batch; or a script |
| 6. Analysis selection | `select-analyses` | judges, one study per batch |
| 7. Meta-analysis | `cbma-nimare` here, or on Neurosynth Compose (`neurostore`), as the user chooses | a script (NiMARE), or Compose |

`SKILLS` below means the directory that holds these skill folders (the parent of
this file's directory). `REVIEW` means the review folder, the one with
`review.yaml`. `PYTHON` means the workspace's interpreter (see Setup and planning), and
`LEDGER` means `PYTHON SKILLS/cbma-review/scripts/ledger.py`.

## Non-negotiable rules

1. **The ledger is the only writer of decisions.** Judges' raw output is validated
   and recorded by `ledger.py ingest`. Never edit anything under `REVIEW/decisions/`
   or `REVIEW/analyses/` by hand, and never judge an item in your own context beyond
   a pilot of one or two.
2. **A failure is not a decision.** If a judge errors, times out, returns malformed
   output, or `ingest` rejects an item, that item stays pending and is retried. Never
   mark it excluded to make progress.
3. **Unavailable is not excluded.** A study with no retrievable full text is reported
   as unavailable. It is never counted as a full-text exclusion.
4. **Criteria come from the registered protocol only.** If screening shows a criterion
   is ambiguous, stop and propose the edit to the user. Do not reinterpret it silently.
   Once a change is registered, the ledger re-opens exactly the decisions it affects.
5. **Never amend the protocol yourself.** After the first judgment, a change to
   `review.yaml`, a stage skill or a judge setting is an amendment, and only the user
   can make one, in their own terminal (see Registration). Never run `amend`, never
   simulate a terminal for it, and never edit or delete `REVIEW/protocol/`.
6. **Record who judged.** The stage runner records every decision with its harness,
   model, effort and transport, for example
   `claude-code/claude-sonnet-5-5/effort-low/single-response-v3`. In the fallback,
   pass the same to `ingest --agent`, with your real identifiers.
7. **Keep state on disk, not in your context.** After any interruption or context
   compaction, run `LEDGER status REVIEW` and continue from what it reports.
8. **Never edit the package.** Change nothing under `SKILLS/` or `.claude/agents/`,
   with any tool, shell commands included. They are links into the Synthesizer
   package, so an edit changes every review that uses it; `install.sh` also denies
   these edits. When a script fails, stop, quote the error to the user, and say it
   needs a fix in the package. Do not work around it with a patched copy.
9. **No improvised analysis code.** Do not write scripts that change what is judged,
   selected, merged or fitted. If the skills cannot do what the user wants, say so and
   stop: the change belongs in the package, where it is tested and registered.
   Read-only checks, such as counting, comparing or reading a paper, are fine.
10. **One decision per question.** See "Asking the user" below.
11. **Talk like a guide, not a log.** Short messages, no narration of your own steps, no
    costs, no verdicts on the science. See "How you talk to the user" below.

## How you talk to the user

Assume the user is new to meta-analysis tooling and to agents. Every message they read
should leave them knowing what happened and what, if anything, you need from them.

- **Short.** A message is one or two sentences on what happened, then at most one ask. A
  summary fits on one screen: use a table for counts rather than paragraphs.
- **Don't narrate your own work.** Setting up the environment, network or sandbox
  settings, permissions, hooks, commits, reading a file before publishing it, retries
  and the scripts you ran: do them without comment. Mention one only when the user must
  act on it, in one line, for example "NeuroStore is blocked here; allow neurostore.org
  and I'll continue." Never report housekeeping in a summary.
- **One ask, stated once, at the end.** Don't repeat a request in a later message, and
  don't end two messages in a row with the same prompt.
- **No costs.** Judges run on the user's subscription, so never state dollar costs,
  token counts or cost estimates, even when a script's summary includes them. Mention
  usage only when a usage limit stops a stage: say it stopped, that nothing is lost, and
  to continue after the limit resets. Answer cost questions only when the user asks.
- **Facts, not verdicts on the science.** Report counts, maps, clusters' coordinates and
  the caveats the package lists. Never say the results look expected, plausible,
  reassuring or "a good sign", and don't label regions or relate the maps to the
  literature. Once the results are shown, you may offer interpretation in one line
  ("Want my reading of the maps?"), and give it only if the user says yes.
- **Plain words.** Say "excluded at full text" or "no NeuroStore record", not status
  codes. When showing criteria, explain the IDs (see "Showing the criteria" below).
- **The review's own vocabulary.** The whole process is the **review**. Each map it
  produces is a **meta-analysis**; never call one a "target", although the scripts and
  `review.yaml`'s older key use that word. Analysis-level criteria every meta-analysis
  applies are the **global criteria**; a meta-analysis's own are its **local criteria**.
  The primary papers are studies or articles, and each statistical result in one is an
  **analysis**.

## Asking the user

There are two kinds of question, and they are asked differently.

**Planning: few questions, in up to three rounds, then a draft.** Before `review.yaml`
exists, ask only the questions that define the review, in rounds (steps 1 to 3 below).
Each round is one AskUserQuestion call (in OpenCode, one `question` tool call), which takes
up to four questions, and each round asks only what the answers before it left open:
1. **Where the studies come from.**
2. **The scope, and the settings:** the meta-analyses and any neighbouring scope; where the
   coordinates come from (after PubMed); and one question that shows the settings the
   review will use and asks the user to keep them or say what to change.
3. **Where the articles come from,** only when the judges will read articles. A review
   that reads NeuroStore's records has no third round.

Most users can't tell which judge model or what text the judges should read, so these are
settings with defaults, not questions. The user changes any of them by saying so, in
planning or later in chat.

Never ask a question an earlier answer made irrelevant. Everything else goes into the
draft with its recommended default. Show those defaults as one short list the user can
change in a single reply: one line each, at most about six lines. In Claude Code it is the
last question of round 2 (step 2), with the options "Use these settings" and "Change
something", and the user can type a change under "Other". Don't ask about each one, don't
explain the reasoning behind a default unless the user asks, and don't restate the
criteria or the meta-analyses here: the user sees them, in full, at registration (step 6).
The list always states:
- **the judges' model:** `claude-sonnet-5-5` in Claude Code (step 1);
- **what the judges read:** on the NeuroStore route, NeuroStore's records, one judge per
  study, and studies without a record are reported unavailable (no fallback to their
  articles). On the PubMed route, each article's full text.
  - **With NeuroStore's records:** the alternatives, either of which the user can ask for:
    each article's full text instead, or PMC (and any local folders) listed after the
    `neurostore` source so studies without a record are read from their article. Say so
    in one line.
  - **With full text:** the trimmed view is an option (below).
- **the publication years:** "all years" unless the user named a range;
- **the coordinate source:** NeuroStore's analyses on the NeuroStore route;
- **full-text search:** off, with the record count it would give (NeuroStore route);
- **the estimator and the corrector:** MKDA density with FDR, the package's default.
  Keep it, whatever is conventional in the field or the modality; offer ALE or
  KDA only when the user asks for them;
- **the pilot:** recommended (step 7).

Other choices, such as cue modality or age limits, go in the same list when the user's
answers left them open. End the message with one ask, for example "Reply go to run the
search, or tell me what to change."


Leave out of the list, and out of the draft, anything the user need not decide. In
particular, don't mention `search.email` or NCBI's contact recommendation: leave the key
out unless the user gives an address.

After the search, one more question asks for known studies (step 5). It is optional,
and it is asked on its own.

**Decisions during the review: one per question.** A problem a stage runner raises, a
change to the protocol, or anything that changes which studies, analyses or maps
result:
- **One decision per question.** In Claude Code, ask with AskUserQuestion; in OpenCode,
  with the `question` tool; otherwise ask one numbered question per message. Never put several such decisions in one
  message to be answered in a line.
- **Each option states its scope in numbers:** how many studies and analyses it
  touches. It also says whether it is recorded in the protocol (an amendment) or not,
  and names any conflict with the protocol's own instructions.
- **Recommendation first,** with the reason.
- **Say it back before acting** when the chosen option reaches beyond the problem
  raised. Give one line on what will happen, for example "this merges the analyses of
  9 studies, including 2 with separate patient and control groups", and wait for a
  yes.
- **Settled defaults are not decisions.** Don't ask about them. For example, points
  with no stated coordinate space are fitted as MNI (`cbma-nimare`); report the
  count instead.

## Setup and planning

**Python.** Run every script with the workspace's interpreter, `PYTHON` below: the
`python` named in the workspace's `.synthesizer.lock` (`.autonima-skills.lock` in a
workspace installed before the package was renamed). If the workspace has no lock yet
(for example, when Synthesizer was installed as a native plugin instead of via
`install.sh`), run `python3 SKILLS/cbma-review/scripts/bootstrap.py WORKSPACE` once: it
builds `WORKSPACE/.venv` from the package's lockfile, writes `.synthesizer.lock`, and
prints the `python` path to use. If it exits 2 (`needs_uv: true`), ask the user before
installing `uv`. Never install packages into the system Python, and never run
`pip install` without asking the user.

If the user didn't name a subfolder for the review, pick a short topic slug inside the workspace (for example `./emotion_regulation`) and create it rather than placing `review.yaml` directly in the workspace root. If `REVIEW/review.yaml` exists, run `LEDGER init REVIEW` and continue from
`LEDGER status REVIEW`. Otherwise plan the review with the user, in this order:

Keep each option to a line or two: a new user should be able to answer without knowing
the pipeline.

1. **Round 1: where the studies come from.** One call, one question (two with Codex or
   Gemini CLI, below). The route sets where studies are found, what the judges read, where
   coordinates come from, and most of the cost, so it comes first.
   - **Where the studies come from.**
     - **NeuroStore (recommended):** NeuroStore's index of neuroimaging studies, which
       already holds their coordinates (`search.neurostore`, `extraction.neurostore`), so
       no coordinates are extracted by judges. On the benchmark's queries it returned
       about 2.7 times fewer records than PubMed, with recall of the benchmark's included
       studies of 0.71 against PubMed's 0.85.
     - **PubMed:** the whole literature. Every candidate's full text is fetched and read,
       so it depends on how much full text the user can get. Always offer it; never hide
       it.
   - **The judges' model is a setting, not a question, in Claude Code and Codex:**
     `claude-sonnet-5-5` in Claude Code and `gpt-6-luna` in Codex (`run_stage.py`'s
     defaults), shown in round 2's settings. Use another model only when the user asks
     for one.
     - **Never default to your own model.** A judge reads one batch and returns one JSON
       response; a larger model mostly adds cost.
     - **Record it in `review.yaml` under `judges: {harness, model}`.** It is registered
       with the protocol and automatically used and enforced by `run_stage.py` across
       resumed or compacted sessions, so a review never silently switches judges midway.
     - **With Gemini CLI,** ask for a model id and set
       `judges: {harness: gemini, model: ...}`.
     - **With an open-weights model** (in OpenCode, or whenever the user wants a local or
       open model), the judges call a model server:
       `judges: {harness: openai-compatible, model: <the name the server serves>}`, plus
       `endpoint:` when it isn't Ollama on this machine (`http://127.0.0.1:11434/v1`) and
       `api_key_env:` (the variable's name, never the key) when the server needs a key.
       Offer the models the server lists (`ollama list`, or `<endpoint>/models`).
       Here, recommend the model you run on when the same local server serves you: most
       machines hold one model in memory at a time, and a second model would be reloaded
       for every batch. The rule above is about subscription cost and does not apply.
2. **Round 2: the scope, and the settings.** One call: the scope questions that apply, the
   coordinate source after PubMed, and last the settings question (Asking the user).
   - **After NeuroStore, the judges read NeuroStore's records: a setting, not a question.**
     - **The default:** NeuroStore's record of each study (each analysis with its
       extracted contrast, task, scope, participants and design) instead of the article
       (`fulltext.sources: [{type: neurostore}]`), with combined mode
       (`screening.fulltext.select_analyses: true`): one judge per study, and no fallback
       for studies without a record, which are reported unavailable. No article is
       retrieved, so PMC coverage stops mattering, and judges read much less. Measured in
       autonima over NeuroMetaBench's nine meta-analyses, the maps matched full text (mean
       r² 0.52 against 0.51), with about 12% fewer of the benchmark's studies selected and
       37% fewer judge calls; not yet measured in this package.
     - **Each article's full text, on request:** retrieval fetches every candidate's
       article, and judges read it. It suits criteria that need what only the article
       says; it then needs round 3.
     - **The records with an article fallback, on request:** `- type: pmc` (and any local
       folders) after the `neurostore` source, so studies without a record are read from
       their article.
   - **After PubMed: where the coordinates come from.** The judges read each article's
     full text either way.
     - **NeuroStore's, where a study has them (recommended):** `extraction.neurostore`
       with `fallback: judged`. Judges extract only the studies NeuroStore has no
       analyses for.
     - **Judges extract every study's coordinates** from its tables.
   - **Don't ask about the coordinate source after choosing NeuroStore.** It is
     NeuroStore's analyses; state it in the draft's defaults. A NeuroStore search with
     judged extraction is possible on request (no `extraction.neurostore`), but not
     offered.
   - **Scope:** the question, the population, and the meta-analyses. Ask only
     what the user's request left open.
     - **Ask once about neighbouring scope.** When an adjacent paradigm shares the design
       of the one the user named, ask whether it belongs, as its own meta-analysis, pooled, or
       out of scope. For example, "drug cue reactivity" neighbours natural-reward cues
       (food, sexual), which use the same cue > neutral design. This question is cheap in
       planning and costly after registration.
     - **Give examples for each meta-analysis:** one or two concrete contrasts it would include,
       and one near-miss it would not, named explicitly. For a natural-reward cue meta-analysis,
       a near-miss is the monetary incentive delay task's anticipation cues: a cue
       paradigm by some definitions, but not a depiction of the reward. Users correct
       definitions more reliably on examples than on words.
     - Settle the remaining choices as defaults in the draft (see Asking the user).
3. **Round 3: where the articles come from,** only when the judges will read articles
   (the PubMed route, or NeuroStore with full text). One question: PMC open access alone,
   or PMC and folders of downloaded publisher HTML or XML the user has
   (`fulltext.sources`). If they have folders, ask for the paths next.
   - **Say plainly what PMC alone covers,** which is often a minority of candidates. In
     the emotion regulation pilot, PMC gave usable text for 148 of 298 candidates. Of the
     64 benchmark-included studies the search found, 45 had no usable PMC text.
   - A study with no text is reported as unavailable, never excluded.
   - **Never ask it in a review that reads NeuroStore's records.** Their fallback (PMC
     after the `neurostore` source) is a line in the settings, not a question, and it is
     off unless the user asks for it.
4. **Draft `review.yaml`.** The format is in `references/review-spec.md`, and
   `references/example-review.yaml` is a starting point.
   - **Every include or exclude rule is a numbered criterion.** A rule the user gives
     ("exclude regulation-versus-regulation contrasts", "require matched emotional
     stimuli") becomes a global or local criterion, so each decision states it and the
     review page can show it. `instructions` only say how to read the criteria
     (definitions, what counts as a condition), plus a rule that depends on other
     analyses, such as overlapping samples. A judge that excludes an analysis on an
     instruction must quote it; see "Criteria versus instructions" in
     `references/review-spec.md`.
   - **Dates:** no `date_from` or `date_to` unless the user asked for a range. Most
     reviews want every study; a cutoff matters mainly when reproducing or updating a
     published review. The draft's defaults say "all years".
   - **On the NeuroStore route, leave imaging-method terms out of the query:** no fMRI,
     PET, MRI or neuroimaging clause. Tell the user why: NeuroStore indexes neuroimaging
     studies only, and the coordinate filter already requires coordinates, so such a
     clause mostly drops studies whose abstract names the method differently ("BOLD",
     "magnetic resonance imaging") or not at all. The query carries only the topic's
     terms. A PubMed query keeps its imaging clause.
   - **Full-text search** (`search.neurostore.search_full_text: true`) is an option, not
     the default. Run `PYTHON SKILLS/neurostore/scripts/neurostore.py count REVIEW` and
     state its cost in records. In the cue-reactivity pilot it gave 4 times the records,
     and found 3% more of the benchmark's studies than a query without the imaging clause.
   - **Text view,** when the judges read articles: they read the full text
     (`screening.fulltext.text: full`, the default). The trimmed view (`text: trimmed`) is an option that roughly halves
     what they read. Its effect on screening accuracy has not been measured, so offer it
     only as a cost saving, and never present it as the default.
   - Run `LEDGER init REVIEW`. It rejects unknown keys, so a typo fails loudly.
   - Run `LEDGER check REVIEW`. Fix what it reports before going on, for example a
     missing package, a judge CLI that is not logged in (the user runs `claude auth
     login` in a terminal), or imaging terms in a NeuroStore query.
     - **With a model server,** the check makes one small call to it. It fails when the
       server is down, doesn't serve the model, ignores the response schema, or has a
       context window under 32k tokens; give the user its fix in one line (for Ollama,
       `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`). It warns under 64k.
5. **Search.** Run the search (stage 1 below), and report the count.
   - **Then ask for known studies, as a question of its own.** They are optional, so
     the question offers a way to skip, but it is never folded into a longer message: a
     line at the end of the search report is missed when the next line asks to go ahead
     (the VBM pilot). In Claude Code, ask with AskUserQuestion (in OpenCode, the `question`
     tool) and nothing else in the call:
     - question: "Do you know studies that belong in this review? I'll check the search
       finds them, the pilot will judge them first, and the review page will show where
       each one ended up.";
     - options: "No, skip this" and "Yes, I'll paste their PMIDs"; the user can also type
       the PMIDs under "Other".

     Otherwise ask it as the last line of a message that asks nothing else. If the user
     has none, move on; the pilot (step 7) is the default check.
   - **If they give some,** run:

     ```bash
     PYTHON SKILLS/pubmed-search/scripts/check_known.py REVIEW --pmids <pmid> ...
     ```

     For each study the search missed, it gives the reason and the study's title,
     keywords and MeSH terms. Show the misses, and for each propose the query change that
     would catch it, or say why none is reasonable, for example when NeuroStore does not
     index the study. Re-run the search on the user's answer: nothing is judged yet, so
     revising is free.
   - **Use studies the user names.** Do not take the full included list of a published
     review they are trying to reproduce: that puts the answer into the search.
   - **The named studies are used twice more.** A random pilot judges them first (up to
     half the sample), and the review page lists where each one ended up, with the ones
     that were excluded or lost on top. The user knows the answer for these, so they
     are the quickest test of the criteria. If the user names studies later, run
     `check_known.py` again with the whole list.
6. **Show the numbered criteria** that `init` prints, formatted as in "Showing the
   criteria" below, and register them once the user confirms (Registration, below).
7. **Recommend a pilot,** and run it unless the user declines. Give the reason: criteria
   rarely survive first contact with real papers, and an amendment after a pilot re-opens
   only the pilot's decisions, so editing then is cheap. See "Pilot" below.

## Pilot

A pilot runs every stage on a small sample, then reviews the decisions with the user.

1. **Run the stages with `--limit N --random`:** a seeded random sample, not the lowest
   PMIDs, which are the oldest papers. The same seed gives the same sample, so after an
   amendment the pilot re-judges the same studies. Studies the user named (step 5) are
   judged first, up to half the sample.
   - about 40 abstracts (`--limit 40 --random`);
   - retrieval for the ones that pass (with NeuroStore's records, the `neurostore` skill's
     `records` first);
   - about 8 full texts (`--limit 8 --random`). With NeuroStore's records, the pilot is
     where the user sees what a record looks like: show one, and say the judges read it
     instead of the article;
   - extraction, or the NeuroStore records and `import-analyses`;
   - selection for the included studies.
2. **Open the review page.** The user reads and judges the decisions there, not in chat.

   ```bash
   PYTHON SKILLS/cbma-review/scripts/review_page.py REVIEW
   ```

   - **Run it in the background.** It serves one page on this machine, opens it in the
     user's browser, and prints one JSON line. Then tell the user the page is open, ask
     them to click **"Finish review"** and reply **`finished`** here when they're done
     (not every harness—Codex in particular—wakes the agent automatically when a
     background process exits), and wait: do not ask about decisions in chat meanwhile.
   - **Say what their verdicts do, in one line, when you open the page:** they are
     feedback and decisions stay unchanged until they approve proposed criteria edits
     after finishing. Testers expected agree and disagree to change the judges'
     decisions on the spot.
   - **If `opened_browser` is false,** no browser could be opened from here. Give the
     user the `open_this` link, or open it in your harness's own browser pane.
   - **What the user does there.** They read each decision with its evidence: the full
     abstract, the judge's quotes in their paragraphs, the tables, the analyses each
     meta-analysis collects. They mark agree or disagree, name the criterion that was
     misapplied, and can note what a criterion should say. See "The review page" below.
   - **A verdict never changes a decision.**
   - **When the user clicks "Finish review" (or replies `finished`),** the process exits
     and prints the findings as JSON and writes `REVIEW/pilot/findings.md` (if your
     harness did not deliver the background output automatically, read
     `REVIEW/pilot/findings.md` or run `pilot.py summary REVIEW`). The page closes its
     tab where the browser allows; otherwise it asks the user to. In your first message
     after, tell the user the page is done and its tab can be closed, then immediately
     assess their feedback (steps 3–5 below).
   - **Verdicts name the decision they stand for:** "Disagree — include" means the user
     thinks the study should have been included. An analysis × meta-analysis disagreement may
     come without a criterion: in or out says it, and `findings.md` gives the decision the
     user wants ("should be include").
3. **Parse flags first, if any** (`parse_flags` in the findings): see "After the review:
   parse flags" below. They are not criteria disagreements and no criteria edit fixes them.
4. **Turn the findings into edits.** Propose one edit per criterion the user disagreed
   on or noted, in the criterion's own words, starting from their note when they left
   one. Show which pilot decisions each edit would change.
   - **General feedback** (`general_feedback` in the findings) is the user's words on the
     review as a whole. Turn it into criteria edits too, naming the criteria it bears on;
     ask one question when it fits none.
   - **Say plainly that anything they noticed needs an edit to change:** their verdicts
     changed nothing, so a disagreement they want acted on becomes an amendment. If they
     disagreed and want no edit, the pilot's decisions stand.
   - **Read a paper yourself** only to draft an edit, never to overrule a judge.
   - **No browser at all** (a remote shell): fall back to `pilot.py sheet`, `record`,
     `general` and `summary`, which do the same in files and chat.
5. **Amend, or continue.**
   - **The user has edits:** the pilot judged items, so this is an amendment. Give them
     the `amend` command (Registration, below) with the edits in `review.yaml`, then
     re-run the pilot's re-opened decisions and review those again.
   - **No edits:** the full run continues under the same protocol version, and the
     pilot's decisions stand.

## The review page

`review_page.py` is how the user checks the judges, in a pilot and after a complete run.
It is the same page for both. Its tabs follow the pipeline, and within a tab the
decisions that matter most come first: the studies the user named, then the borderline ones,
then the decisions that are final or that silently drop a study.

- **Studies the user named** (step 5 of Planning) lead every tab, and the Overview says
  where each one ended up: not found, excluded and on which criterion, without a text,
  or in which maps.
- **A borderline decision** ("Borderline" on the page) is one a single reading could turn: a study included with a
  criterion left unclear, or excluded on a single criterion with another left unclear;
  an analysis selected on an unclear criterion, or left out although none failed.
- **"Worth a look"** on the Overview of a complete run lists patterns across the run,
  and only those that fire: studies probably lost for want of a full text, exclusions
  for "no coordinates" where the file had no coordinate table, one study supplying a
  large share of a meta-analysis's analyses, clusters that hold peaks from three or fewer
  studies. Each opens the studies behind it.

| Tab | What it shows | What the user is checking |
|---|---|---|
| Overview | one tile per stage with what it kept and dropped; the studies the user named; in a complete run, the checks that fired; which criterion excluded how many studies; what each meta-analysis collected and which criteria kept analyses out of it | that the losses are the ones they intended |
| Abstracts | named studies, uncertain decisions, borderline ones, then excludes, then includes | studies dropped wrongly: an abstract exclude is final, an include gets a second look |
| Full texts | named studies, decisions whose quote was not found, borderline ones, then excludes, then includes, then incomplete texts | exclusions, with the quote each rests on shown in the paper |
| Analyses | named studies, borderline ones, included studies from which nothing was selected, then the rest; a table of each analysis × meta-analysis, with the reason in the row when an analysis is out of every meta-analysis | studies that silently contribute to no map |
| Meta-analyses (opened from the Report, not a tab) | one meta-analysis at a time: the analyses it selected, by name and study; why the others were left out; the most frequent words in their names; the map's clusters, and the studies behind the ones few studies support | that each map is built from the contrasts they meant |
| Feedback | agreement per group; disagreements and notes by criterion; a box for general feedback | what to change |

- **Pilot:** the sample is small, so the user can read everything.
- **Complete run:** each group lists a random sample first (a seeded shuffle), so the
  share the user agrees with estimates the whole group. They can filter by the
  criterion that decided, and ask for more of any group.
- **The page reads the review; it writes only `REVIEW/pilot/`:** the verdicts
  (`feedback.jsonl`, marked `via: page`), notes on criteria, parse flags
  (`parse_flags.jsonl`), and `findings.md`.
- **Parse flags:** on a full text or an analyses view, "Was this study parsed wrongly?"
  lets the user flag a study whose analyses were parsed wrongly, whoever parsed them
  (NeuroStore, a records folder, or this review's judges): analyses merged or split, a
  wrong contrast or direction, a missing analysis, wrong coordinates, wrong NeuroStore
  features. A verdict says a judge decided wrongly from what it read; a flag says what it
  read was wrong.

## After the review: parse flags

Few users flag a parse, but a flag on a study that matters is worth acting on. For each
flag in the findings (or `pilot.py summary`'s `parse_flags`), ask one question:

- **Parsed by NeuroStore:** offer to reparse the study from its article. Say what it
  means before they choose:
  - judges then read the article, not NeuroStore's record, and extract its coordinates
    from its tables (the study is judged in full-text fallback mode);
  - **it needs the article:** a PMC open-access paper (`article.pmcid` in the summary), or
    a full text the user supplies in a local folder listed in `fulltext.sources`. Without
    either it cannot be reparsed; say so;
  - it is an amendment the user makes, adding the PMID to
    `extraction.neurostore.reparse`. It re-opens that study's full-text, extraction and
    selection decisions only;
  - then: `needs-fulltext` and gathering (the study's article now replaces its record),
    the `extraction` stage for it (in combined mode, before full-text screening), and the
    stages after.
  Offer also to report the flag to NeuroStore: `pilot.py parse-report REVIEW` writes
  `results/parse_report.{json,md}` with NeuroStore's ids for each flagged analysis and, once
  reparsed, the judges' parse beside it. Sending it is the user's to do.
- **Parsed by this review's judges** (or a records folder): ask what is wrong, in their
  words, if the flag's note does not say. A pattern ("each direction in a table is its own
  analysis") becomes an `extraction.instructions` edit, an amendment that re-opens
  extraction. A one-off is recorded in the flag's note and left for the audit.
- **Record what they tell you in chat** with `pilot.py flag-parse`, marked `via: agent`.
- Flags never change a decision, and a flag on a parse since replaced reads as reparsed.
- **It stops** when the user finishes, or after three hours without a request. If the
  judges run a stage while it is open, the user selects Reload.
- **Do not open the page's link yourself to enter verdicts.** The verdicts are the
  user's. To record something they told you in chat, use `pilot.py record`, which marks
  it `via: agent`.

## Showing the criteria

Show the criteria as one block per stage, in the order the review applies them, with a
one-line legend first. Use the IDs `init` printed, unchanged: the review page and the
results use them too. For example:

> **How to read these:** a study must meet every **Include** and none of the
> **Exclude** to go on. IDs: **I** = include, **E** = exclude; **G** marks a global
> criterion, which every meta-analysis applies. The criteria under each meta-analysis are
> its local criteria.
>
> **1. Abstracts** (lenient: when unsure, a study goes on)
> - Include: **I1** Human participants · **I2** An instructed emotion regulation task ·
>   **I3** fMRI of brain activation
> - Exclude: **E1** Review or meta-analysis without new data · **E2** Animal study
>
> **2. NeuroStore records** (strict: every Include must be met)
> - Include: **I1** … · **I2** …
> - Exclude: **E1** …
>
> **3. Global criteria** (every analysis, for every meta-analysis)
> - Include: **GI1** Whole-brain analysis
> - Exclude: **GE1** Conjunction · **GE2** ROI or small-volume corrected · …
>
> **4. Local criteria** (each meta-analysis)
> - **down_regulation:** Include **I1** … · **I2** … — Exclude **E1** …
> - **up_regulation:** …

Shorten a criterion's wording only where `init`'s text is long, without changing its
meaning, and keep the IDs. Then one ask: "Reply register to lock these, or tell me what
to change. Changes are free until the first judgment."

## Registration

Nothing is judged under an unregistered protocol. When the user confirms the numbered
criteria, register them:

```bash
LEDGER register REVIEW
```

A protocol version (`REVIEW/protocol/v001.json`, then `v002.json`, ...) records
`review.yaml`, the stage criteria and skills, and the judges' effort and settings, each
version chained to the one before by hash. Batching, ingesting and exporting refuse to
run while any of these differ from the latest version. The refusal says what to do:

- **Nothing judged yet:** revising the protocol is free. When the user confirms the
  change, run `LEDGER register REVIEW` again; it records the next version.
- **Anything judged, a pilot included:** the change is an amendment. Stop, show the
  user the change, and ask them to run, in their own terminal, with the real paths
  filled in so they can paste it:

  ```bash
  PYTHON SKILLS/cbma-review/scripts/ledger.py amend REVIEW --reason "<why, in a sentence>"
  ```

  It shows them the difference and the decisions it will re-open, and asks them to
  confirm by typing. It refuses to run without a terminal, so it cannot run from your
  shell. Or revert the change.

`LEDGER status REVIEW` reports the version in force, its amendments and what each
version judged, and the export carries the same record.

## Running a judged stage

Every judged stage (abstract, fulltext, extraction, selection) is run by
`scripts/run_stage.py`. For each batch it starts a fresh, tool-free judge session of
the harness's CLI (`claude -p`, `codex exec`, or `gemini -p`) or, with `judges.harness:
openai-compatible`, makes one call to the model server; it supplies the stage skill and the
complete inputs inline, and takes back one JSON response, which the ledger
validates. It then ingests, retries what was rejected, and prints one JSON summary.

**Claude Code (CLI or Claude Desktop Code tab): hand each stage to a stage runner.**
When the `cbma-stage-runner` agent is available (via `.claude/agents/cbma-stage-runner.md`
from `install.sh` or via the installed Claude plugin), give each judged stage to one
`cbma-stage-runner` subagent, with this prompt, values filled in:

> Run the `<stage>` stage. REVIEW=`<abs path>` SKILLS=`<abs path>` PYTHON=`<python>`
> AGENT=`<harness>/<model id>`. [Batch size `<n>`.] [Pilot: `--limit <N> --random`.]

`<model id>` is the judges' model chosen in planning: `claude-sonnet-5-5` in Claude Code
or `gpt-6-luna` in Codex unless the user chose another. It is never your own model by default.

The runner runs the script, audits the stage, and returns a short report, so your
context grows by one report per stage.

**OpenCode: the same, with the `task` tool.** `install.sh` writes the stage runner to
`.opencode/agents/cbma-stage-runner.md`. When it is there, give each judged stage to one
`cbma-stage-runner` task (`subagent_type: cbma-stage-runner`) with the prompt above. It
runs on your model and keeps the batch loop out of your context.

**Codex, Gemini CLI, or no stage-runner subagent: run the script yourself.**

```bash
PYTHON SKILLS/cbma-review/scripts/run_stage.py REVIEW --stage <stage> --model <model id> \
    --harness <codex|gemini|openai-compatible> [--size <n>] [--limit N]
```

Give the command a 10-minute timeout (600000 ms; in OpenCode, the shell tool's `timeout`):
it runs for up to 9 minutes. Then do the stage's audit (below) yourself.

**Desktop coding agents without a standalone judge CLI.** If `ledger.py check` reports
that `claude`, `codex`, or `gemini` is not installed or signed in, give the user a clear
choice before proceeding: either install and sign in to the CLI (fastest, lowest token
usage) or run right now using the desktop agent's built-in subagents (see *Appendix:
fallback without a judge CLI* below).

**What the script's exit codes and summary mean:**
- **0:** nothing the stage can batch is pending.
- **3:** dispatchable work remains. Run the same command again: each call stops at a
  time budget (9 minutes by default) so that it fits one shell command.
- **4:** another live process holds the stage, usually an earlier runner's script.
  Do not start a second loop; report the `stage_busy` record and stop.
- **5 (`usage_limited` / `provider_blocked`):** the provider refused a call (usage,
  session or rate limit). Dispatch stops; report it, and run again after the limit
  resets. A refused call does not use up an item's attempts. With a model server, it
  means the server is down, busy, or truncating prompts (context window too small):
  quote the first judge failure's error, and run again once the user has fixed it.
- **6 (`retry_exhausted`):** all remaining pending items failed `--max-attempts` times
  (3 by default, counted across calls for unchanged inputs) and no dispatchable work
  remains. They stay pending. This is an execution problem, never a scientific
  exclusion. Report them; raising `--max-attempts` explicitly permits more attempts.
- **1 with a `ledger_error` about the protocol:** the protocol is not registered, or
  has changed since. Follow Registration.
- **`usage`:** the stage's cumulative token use, each attempt counted once. Usage a
  CLI did not report is counted as unknown, never as zero.

**Judges' effort** is the `effort:` line of each judge's definition: the workspace's
`.claude/agents/<judge>.md` if it has one, otherwise the package's `agents/`. Efforts
and the `judge_*.json` settings files in `.claude/agents` are part of the protocol.

| Stage | Judge | Effort | Batch size |
|---|---|---|---|
| abstract | `cbma-abstract-screener` | low | 25 |
| fulltext | `cbma-fulltext-screener` | medium | 2 |
| extraction | `cbma-extractor` | low | 1 |
| selection | `cbma-selector` | medium | 1 |

Changing an effort is a protocol change (see Registration). Every decision records
the effort it was made with.

**Pilots.** `--limit N` batches at most N items, and the pilot keeps that scope: its
retries never expand into unscreened records. With `--random` (and `--seed`, 0 by default)
the N are a random sample of the pending items instead of the lowest PMIDs.

**Audit trail.** Every attempt keeps its inputs' hashes, the raw CLI output, the
response and what was saved, under `REVIEW/work/<stage>/judge_responses/`.

**End-to-end runs.** If the user says to run the review end to end, do every stage in
order without asking between them:
- search;
- abstract screening;
- retrieval;
- full-text screening;
- extraction;
- selection;
- export and meta-analysis.

Stop only when a stage runner reports PROBLEM, when a scripted stage fails, or at a
pilot the user asked for. Otherwise, after each stage:
- **verdict OK:** go on to the next stage if the user asked for an end-to-end run;
  otherwise report and ask.
- **verdict PROBLEM:** stop, show the user the report, and decide with them.

## Stage by stage

**What to tell the user after a stage:** one line with its counts, for example
"Abstract screening: 1,933 screened, 655 go on (487 included, 168 uncertain)." Keep the
runner's audit, batches and usage to yourself. Raise only a PROBLEM verdict, as one
decision (Asking the user).

1. **Search:** follow `pubmed-search`. When it finishes, run `LEDGER status REVIEW` and
   report the record count. It must equal PubMed's reported count, and the script
   fails if it does not. **With `search.neurostore`,** first run the `neurostore`
   skill's `search`, which finds the candidates; `pubmed-search` then fetches their
   records. Report NeuroStore's count and any base studies without a PMID.
2. **Abstract screening:** run the `abstract` stage. Records without an abstract are
   screened on title and metadata; the `screen-studies` skill covers this.
3. **Full-text retrieval:** first run `LEDGER needs-fulltext REVIEW`, then follow
   `fulltext-sources`. Report available, incomplete and unavailable counts by source.
   **With NeuroStore's records** (a `type: neurostore` full-text source), run the
   `neurostore` skill's `records` first: it writes the records the source serves. Report
   how many studies have a record, and the reasons the others have none
   (`status`: `fulltext_retrieval.without_neurostore_record`), and whether those are read
   from articles or unavailable.
4. **Full-text screening:** run the `fulltext` stage. Items whose text is
   unavailable are never batched.
   **Combined mode** (`screening.fulltext.select_analyses: true`, records mode only):
   run `LEDGER import-analyses` *before* this stage (with `extraction.neurostore`,
   run the `neurostore` skill's `records` first). The full-text judges then decide
   screening and selection together, following the `screen-and-select` skill. An
   included study with no eligible analysis is recorded as excluded. The selection
   stage afterwards has nothing pending.
5. **Extraction:** run the `extraction` stage, one study per batch. Judges receive
   every parsed table (captions, headers and footnotes included) and the paper's
   Methods and coordinate-space paragraphs. A judge that reports `context_needed`
   gets the full paper once, within the same retry limit. In records mode
   (`extraction.records` or `extraction.neurostore` is set in `review.yaml`) the records
   are the extractor: with `extraction.neurostore`, run the `neurostore` skill's
   `records`; then run `LEDGER import-analyses REVIEW` instead of the stage, and report
   its counts, including studies with no record.
   - **With `extraction.neurostore.fallback: judged`** (a hybrid), then run the `extraction`
     stage: judges extract exactly the studies NeuroStore had no analyses for.
   - **Without it,** those studies stay pending, and are reported.
6. **Selection:** run the `selection` stage. Judges receive the paper's selection view
   (title, abstract, full Methods, full Results, and table captions/footers/headers), or
   the NeuroStore record in a review that reads records, and the extracted analyses, and
   decide every analysis × meta-analysis pair in compact form with one concise verbatim
   `evidence` quote per analysis. Skip the stage if `review.yaml` defines no meta-analyses.
7. **Export, then ask what comes next.** Once selection is done and the audit passes, run
   `LEDGER export REVIEW`. It writes the review's standard files: the NiMADS studyset and
   annotation, and the review as a Neurosynth Compose project (`results/compose/project.json`).
   Then run `PYTHON SKILLS/neurostore/scripts/compose.py status REVIEW` and ask the user
   one question (Asking the user): the review is finished, and the meta-analyses can be run
   on this machine or on Neurosynth Compose. Use plain words; the user may be new to both.
   - **Run the meta-analyses here now.** The maps are made on this machine (`cbma-nimare`)
     and the results page opens. The review can still go to Compose afterwards, with the
     maps kept on this machine unless the user asks for them to go too.
   - **Put the review on Neurosynth Compose, without maps.** The review becomes a private
     project in the user's Compose account; they sign in once. There they can go through
     the judges' decisions in detail and override any of them, and run the meta-analyses
     on Compose, in the cloud, with the studies and analyses as they leave them. If they
     run the review again later (after changing a criterion, say) and put it on Compose
     again, their overrides are kept. If `status` says `pushed`, this updates the same
     project. If its `plan` has `as_your_own_version` above zero, say that those studies
     are added to NeuroStore as the user's own versions.
   - **Neither for now.** The review stays on this machine. Either can be done later.

   **Recommend** putting it on Compose when `status` reports `default: true` (a review that
   reads NeuroStore's records), with the reason: checking the judges' decisions and running
   the meta-analyses then happen in one place, and the user's overrides outlast later runs.
   Otherwise recommend running the meta-analyses here. Leave the Compose option out when
   `status` says `declined` (the user declined it for this review) unless they ask, and
   when it reports `ready: false`, saying why in one line.

   **Then:**
   - **Here:** follow `cbma-nimare` from step 2 (the export is done), then "Finishing".
   - **On Compose:** follow the `neurostore` skill's "Pushing a finished review to
     Neurosynth Compose". The user has just chosen it, so don't ask again: say in one line
     what will be sent and go on to the sign-in. No maps go: none were made. Then
     "Finishing".
   - **Neither:** "Finishing".

## Audit checklist (between stages; it is part of the method)

A stage runner does these and reports them. Without one, do them yourself.

- **`LEDGER status REVIEW`: pending must be 0** before the next stage, unless
  the user agreed to leave items pending.
- **Abstract screening:** read 10 random excludes and 10 random includes from
  `decisions/abstract.jsonl`. If you disagree with more than one, show the user
  the cases before continuing.
- **Full-text screening:** quotes are checked against the text in three levels.
  `decisions_with_inexact_evidence` counts decisions whose quotes are close but not
  verbatim (ellipses, joined sentences, reformatted tables). That is informational:
  never stop, re-batch or re-judge for it. `decisions_with_ungrounded_evidence` counts
  decisions with a quote that has no close match in the paper. Open up to five of
  those, check the deciding criterion against the paper, and report what you find;
  stop only if a decision itself is wrong.
- **Extraction:**
  - `points_unverified` should be near 0. Unverified points are dropped at export.
  - Open two extracted studies and compare them with their tables by eye.
- **Selection:** confirm each meta-analysis has enough studies for a CBMA (usually at least
  17, and 10 as an absolute floor). Say so if a meta-analysis falls short.
- **A decision that contradicts its own criteria** (left out although every criterion
  passed, or kept although one failed) is a judge error, not a criteria problem. The
  ledger rejects these at ingest, so the study is judged again. If you find one that got
  through, report it with its count; do not propose an amendment for it.

## Finishing

Write the user one short message, for the choice they made at step 7 (Stage by stage).

**Meta-analyses run here:**
1. **Done, and where the results are:** the results page (`cbma-nimare` steps 4 and 5),
   opened in the user's default browser, and its artifact link where you published one.
   Don't write a report page of your own: this one is built from the review's records, so
   its counts and maps are the review's.
2. **The counts,** from `results/prisma.json`: a small table of studies found, passed
   abstracts, with a record or text, included. Then each map's studies and analyses.
3. **What the user should know,** only what applies, one line each:
   - items still pending, and what that means for the export;
   - studies unavailable (no record or no text), and the option that would recover them;
   - points fitted as MNI for want of a stated space (the count);
   - meta-analyses skipped for too few studies.
4. **Neurosynth Compose, in a review that reads NeuroStore's records:** offer, once, to
   put the review on Compose as well (`neurostore` skill, "Pushing a finished review to
   Neurosynth Compose"): say what is sent, that the maps stay on this machine unless they
   ask, and ask the user to sign in with the link the script prints. In other reviews, push
   only on request.
5. **One closing line** offering the review page for auditing, and, separately,
   interpretation ("Want my reading of the maps?").

**Put on Compose without maps:**
1. **Done, and where the review is:** the project's link (`url` from the push). On
   Compose, the project's Review tab holds the judges' decisions, where the user agrees or
   disagrees with each one, and each meta-analysis is set up to run there with the studies
   and analyses as they leave them. If they run the review again later and push it, their
   overrides are kept.
2. **The counts,** from `results/prisma.json`, as above; then each meta-analysis's studies
   and analyses as the review selected them.
3. **What the user should know,** as above, without the map lines; and, if the push made
   any, how many studies were added to NeuroStore as the user's own versions.
4. **One closing line:** the meta-analyses can also be run on this machine later, if they
   want maps here.

**Neither for now:**
1. **Done:** the review is finished and stays on this machine.
2. **The counts** and **what the user should know,** as above, without the map lines.
3. **One closing line** offering the review page for checking the decisions, and saying
   that the meta-analyses can be run here, or the review put on Compose, whenever they
   want.

Build the results page only when the meta-analyses ran here: it is a page of maps. The
review page works with or without maps.

Leave out costs, the stage runners' audit samples, commits and the list of files: say
"Everything is in `REVIEW/results/`" instead. Don't describe the maps' regions or say
whether they match expectations.

**Then offer the review page** (see "The review page"), and say what it is for: checking
what each meta-analysis collected (and, when the meta-analyses ran here, what each map was
built from), and auditing a sample of the judges' decisions. A user who put the review on
Compose can do this there instead, in the project's Review tab.
- **Point the user at the Overview's "Worth a look" list and its three "What decided"
  blocks, and at Meta-analyses.** Few users read every decision; these say where to read. A
  criterion that excluded far more than they expected, or a meta-analysis that collected the
  wrong contrasts, matters more than any single decision.
- **Report the audit with its denominators:** for each group, how many decisions it
  has, how many the user reviewed, and how many they agreed with. A sample of 10
  excludes says little about 400; say so.
- **A disagreement is not a correction.** If the user wants a decision changed, the way
  is a criterion edit: an amendment, which re-opens every decision of that stage. Give
  them that count before they choose. If they choose not to amend, the disagreements
  stay in the record as the audit's result.

## Layout of REVIEW (for orientation; the scripts create it)

```
review.yaml                 the protocol (criteria, sources, meta-analyses)
protocol/v001.json ...      registered protocol versions (append-only; the ledger writes these)
search/records.jsonl        one record per PMID; search/search_log.json
fulltext/index.jsonl        retrieval outcome per PMID; fulltext/raw/ cached downloads
docs/<pmid>/                normalized text.md, tables/<id>.json, meta.json (or a NeuroStore record)
neurostore/                 analyses.json, features.json, records/<pmid>.{md,analyses.json}, text_records.json
work/<stage>/batch_*.json   batches waiting for judges; judge_responses/ per attempt
decisions/<stage>.jsonl     accepted decisions (append-only; the ledger writes these)
analyses/<pmid>.json        accepted, verified coordinate extractions
pilot/                      the user's review: feedback.jsonl, criterion_notes.jsonl, general_feedback.jsonl, parse_flags.jsonl, findings.md
results/                    prisma.json, criteria.json, nimads/, compose/project.json, meta/, report.html, parse_report.{json,md}
compose/                    this folder's link to one Compose project: link.json, pushed.json, edits.json, remote.json
```

## Appendix: fallback without a judge CLI

Use this only when none of `claude`, `codex`, or `gemini` can be run from a shell. Judges then
read their inputs from files, which costs more tokens than the script's inline inputs.

1. **Make batches.** `LEDGER batches REVIEW --stage <stage> --size <n>`. Only pending
   items are batched, so re-running this after an ingest picks up exactly the
   retries. Add `--limit N` for a pilot.
2. **Dispatch one subagent per batch file,** at most about 8 at a time, with exactly
   this prompt, paths filled in (`<skill>` is the batch's `skill` field):

   > Read `SKILLS/<skill>/SKILL.md` and follow it exactly (if the batch has a
   > `record_guidance` field, also read `SKILLS/<record_guidance>` and follow it for the
   > items it covers). Your batch file is
   > `<batch path>`. Process every item in it and write your output to the path in
   > the batch's `output` field. Do not read or write any other part of the review
   > folder except the files the batch names. When done, reply with only the number
   > of items you wrote.

   Without in-session subagents, `scripts/run_batches.sh` runs each batch in a fresh
   headless session of any agent CLI that can read and write files.
3. **Ingest.** `LEDGER ingest REVIEW --stage <stage> --agent "<harness>/<model>/effort-<level>"`.
   It prints accepted and rejected counts and every rejection reason; exit code 2
   means at least one item was rejected.
4. **Retry** from step 1. If the same item fails twice for the same reason, read the
   rejection and the item yourself. If the problem is the input (a broken table, a
   garbled text), tell the user and leave the item pending.
5. **Audit** with the checklist above.
