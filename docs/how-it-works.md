# How it works

A Synthesizer review splits responsibilities across three roles:

- **You** set the scientific question, eligibility criteria, and meta-analyses to run, then audit the results.
- **The orchestrator** (the agent session you chat with) helps plan the review, launches each stage, reads summary reports, and stops to ask whenever a scientific or protocol decision comes up. It doesn't screen or extract papers itself.
- **The judges** make the actual screening, extraction, and selection calls. Each judge is a fresh, tool-free headless session of your coding agent's CLI. It receives one batch of items, the stage's skill instructions, and the full inputs, then returns a single JSON response.

Between those sessions, small deterministic Python scripts handle everything that shouldn't depend on LLM memory: running complete searches where retrieved counts match reported totals, normalizing full-text articles and tables, validating every judge's JSON against its inputs, writing accepted decisions, and exporting coordinates to NiMARE.

## The stages

Every review moves through the same seven-stage pipeline, alternating between deterministic scripts and isolated parallel judges:

<div class="syn-flow" aria-label="Seven-stage review pipeline">
  <ol class="syn-flow-list">
    <li class="syn-flow-step">
      <div class="syn-flow-num" aria-hidden="true">1</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Search</span>
          <span class="syn-flow-role">Script</span>
        </div>
        <div class="syn-flow-desc">Queries NeuroStore or PubMed and saves a complete, de-duplicated candidate list with PubMed metadata.</div>
      </div>
    </li>
    <li class="syn-flow-step is-judge">
      <div class="syn-flow-num" aria-hidden="true">2</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Abstract screening</span>
          <span class="syn-flow-role">Parallel judges</span>
        </div>
        <div class="syn-flow-desc">Fresh judges evaluate candidate abstracts in batches against your abstract criteria.</div>
      </div>
    </li>
    <li class="syn-flow-step">
      <div class="syn-flow-num" aria-hidden="true">3</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Retrieval</span>
          <span class="syn-flow-role">Script</span>
        </div>
        <div class="syn-flow-desc">Pulls each passing study's NeuroStore record or full article text from PMC and any local folders you provide.</div>
      </div>
    </li>
    <li class="syn-flow-step is-judge">
      <div class="syn-flow-num" aria-hidden="true">4</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Full-text screening</span>
          <span class="syn-flow-role">Parallel judges</span>
        </div>
        <div class="syn-flow-desc">Judges evaluate each study's full record or article against your eligibility criteria and record supporting quotes.</div>
      </div>
    </li>
    <li class="syn-flow-step">
      <div class="syn-flow-num" aria-hidden="true">5</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Coordinates</span>
          <span class="syn-flow-role">Script or judges</span>
        </div>
        <div class="syn-flow-desc">Imports pre-extracted peak coordinates from NeuroStore, or has judges extract and verify tables from articles.</div>
      </div>
    </li>
    <li class="syn-flow-step is-judge">
      <div class="syn-flow-num" aria-hidden="true">6</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Analysis selection</span>
          <span class="syn-flow-role">Parallel judges</span>
        </div>
        <div class="syn-flow-desc">Matches each eligible analysis to your meta-analyses (combined with stage 4 in the default NeuroStore records mode).</div>
      </div>
    </li>
    <li class="syn-flow-step">
      <div class="syn-flow-num" aria-hidden="true">7</div>
      <div>
        <div class="syn-flow-head">
          <span class="syn-flow-title">Meta-analysis</span>
          <span class="syn-flow-role">Your choice</span>
        </div>
        <div class="syn-flow-desc">Fits one consensus brain map per meta-analysis on your computer and builds the standalone interactive report; or puts the review on Neurosynth Compose, where you check the judges' decisions and run the meta-analyses in the cloud; or waits until you decide.</div>
      </div>
    </li>
  </ol>
</div>

Which sources and shortcuts each stage uses depends on the mode you pick during planning—see [Choosing a mode](modes.md) to compare all four options.

## The judges

Each judge only sees the context handed to its batch: the stage skill instructions, your numbered criteria, and the batch's inputs (abstracts, NeuroStore records, normalized articles and tables, or extracted analyses). It has no tools to browse the web or open other files, and it produces one structured reply.

The judge model and reasoning effort are fixed per stage and saved in the registered protocol so a review never quietly switches models halfway through.

**Subscription billing.** Judges run through your CLI's normal login, so you don't need an API key and won't receive a separate bill. They do count toward your plan's rolling usage limits alongside your main chat session. If a runner hits a cap, it stops cleanly so you can resume after the reset ([Running a review](guide/running.md#usage-limits)).

## The ledger

Judges never write decisions directly. Every batch response passes through a deterministic **ledger** that validates the output before recording it, giving four core guarantees:

- **Complete, consistent judgments.** Every item in a batch must be answered across all criteria, an `include` decision can't leave an inclusion criterion unmet, and full-text inclusions must include supporting evidence quotes.
- **Quotes and coordinates are verified against the source.** Quoted excerpts are checked against the text the judge actually read—unmatched quotes are flagged at the top of the review page. When judges extract coordinates from tables, every `(x, y, z)` focus is checked against its source table row, and unverified points are dropped and reported.
- **Errors and missing papers aren't silently excluded.** Failed or timed-out batches stay pending and are retried rather than marked excluded, and studies without retrievable text or records are tracked separately as "not retrieved."
- **Full provenance.** Every saved decision records the exact agent, model, and settings that produced it.

## The protocol

Your question, search query, eligibility criteria, sources, and meta-analyses are stored in a single protocol (`review.yaml`). Nothing is judged until you confirm the numbered criteria and lock the protocol:

- **Before the first judgment,** edits are free—you can revise criteria or narrow the search as much as you like.
- **Once judging starts** (including during a pilot), the agent can't alter your criteria on its own. Any change requires an explicit **amendment** approved by you with a written reason, after showing what changed and how many existing decisions it affects. Every version and amendment reason is preserved in the final report.
- **Only affected stages re-run.** Amending one part of the protocol doesn't discard unrelated work: editing an abstract criterion only re-opens abstract screening, editing a meta-analysis rule only re-opens analysis selection, and updating a single study's text only re-runs that study (see [How changes propagate](../skills/cbma-review/references/review-spec.md#how-changes-propagate) for the full technical rules).
- **Locked skills and scripts.** Synthesizer also locks the installed skills, scripts, and Python environment in your workspace so the agent can't alter judge instructions mid-review. Finish active reviews before updating the package.

## What you get

When a review finishes, Synthesizer exports it and asks whether to run the meta-analyses on your computer, put the review on [Neurosynth Compose](guide/results.md#your-project-on-neurosynth-compose), or neither for now. Its interactive **review page** opens in your browser either way: drill into any screening stage or exclusion criterion, inspect every individual decision alongside its evidence quotes, explore the consensus brain maps when they were made on your computer, and export a standalone report anytime.

Everything is also saved cleanly inside your review folder:

- **Shareable HTML report (`results/report.html`):** a self-contained interactive report with the multi-map brain viewer, peak cluster and study tables, study-selection breakdown, and complete protocol and amendment history.
- **Brain maps and standard data (`results/`):** statistical brain maps (`.nii.gz`) and cluster summaries for each meta-analysis (when run on your computer), a standard NiMADS studyset and annotation, the review as a Neurosynth Compose project (`results/compose/project.json`), and PRISMA counts.
- **Full audit trail:** every individual decision, protocol version, and judge output is archived on disk (see [The review folder](reference/review-folder.md) for the complete directory map).
