# Running a review

## End to end

Once you're happy with the pilot, tell your agent to finish the rest of the review automatically:

> Run the rest of the review end to end.

It then walks through every remaining stage in order without pausing between them: abstract screening, retrieval, full-text screening, coordinate extraction or import, and analysis selection. It stops early only if a stage audit flags a problem for you or if a script hits an error.

When selection is done, it exports the review and asks one question: run the meta-analyses on your computer now, put the review on Neurosynth Compose without maps (to check the judges' decisions there and run the meta-analyses in the cloud), or neither for now. See [Results](results.md).

## How a stage runs

For each judged stage (abstract screening, full-text screening, coordinate extraction, and analysis selection), Synthesizer dispatches batches in parallel (up to 8 at a time by default):

- Each batch runs in a fresh, isolated judge session that sees only the stage instructions, your criteria, and that batch's inputs.
- Every response is validated by the ledger before being saved; any failed or timed-out items stay pending and are retried automatically.

## Usage limits

If you're running judges under your coding agent's subscription, they share your plan's usage limits alongside your chat session (a paid subscription is usually needed for larger reviews). If you hit a rolling limit mid-run, the runner stops cleanly without losing any completed decisions or wasting retries—just reopen your agent and ask it to continue once your quota resets.

!!! tip "Stretching your subscription on large reviews"
    - Stick with a fast mid-sized model (such as Sonnet) for the judges.
    - Use the default **NeuroStore records** mode so judges read concise study summaries and combine screening with selection.
    - Run a pilot before screening the full literature so a criteria tweak doesn't invalidate thousands of decisions.
    - Leave NeuroStore full-text search turned off unless the extra records are genuinely needed.

## Resuming

Everything about a review is saved on disk inside its folder. If your terminal closes, your laptop sleeps, or your chat session ends, open your agent in the same workspace and say:

> Continue the review.

The agent checks where things stand and picks up from the next pending item. Existing valid decisions stay untouched unless their criteria or inputs changed.

## When a stage pauses

If a stage audit flags a problem, the agent pauses and asks you to decide one question at a time—most commonly when a criterion looks ambiguous (calling for a protocol amendment), a paper's analyses look misparsed (see [Reparsing](neurostore.md#reparsing-a-study-from-its-article)), or an item still fails after automatic retries. Failed items are never silently excluded; they stay pending until resolved (see [Troubleshooting](../reference/troubleshooting.md#exit-codes)).

Once the run completes, head to [Results](results.md) for what each choice gives you: your consensus brain maps, your project on Neurosynth Compose, and the review page for auditing the decisions.
