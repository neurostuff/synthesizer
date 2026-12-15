# Results

Once analysis selection wraps up, the agent exports your coordinates and asks what you'd like next:

- **Run the meta-analyses here now:** it fits one statistical brain map per meta-analysis on your computer and opens the interactive results page in your browser. You can still put the review on Neurosynth Compose afterwards.
- **Put the review on Neurosynth Compose, without maps:** your review becomes a private project in your Compose account, where you can go through the judges' decisions, override any of them, and run the meta-analyses in the cloud (see [Your project on Neurosynth Compose](#your-project-on-neurosynth-compose)). This is the recommended choice in a review that reads NeuroStore's records.
- **Neither for now:** the review stays on your computer, and you can do either later ("run the meta-analyses", "put this on Neurosynth Compose").

You can also re-run any step manually from your terminal (see [Commands](../reference/commands.md)).

## How maps are fitted

This section and the next apply when you run the meta-analyses on your computer.

- **One fit per meta-analysis:** uses the default coordinate-based meta-analysis method (MKDA density with FDR correction), or ALE / KDA if you asked for another method during planning.
- **Small meta-analyses are skipped by default:** any meta-analysis with fewer than 10 included studies is skipped with a note in the summary, since coordinate-based convergence maps are generally unstable below roughly 10–17 studies. If you still want to see the map, just tell the agent to run it anyway.
- **Unstated coordinate spaces:** points from papers that never stated MNI vs. Talairach are treated as MNI by default, and each meta-analysis summary notes how many points fell into that group. Ask the agent to exclude them if you want a sensitivity check.

## The results page

When fitting finishes, the agent opens the interactive **results page** in your browser. It's also saved as a self-contained HTML file (`results/report.html`) you can email or share directly—and in Claude, the agent can publish it as a private, shareable Claude Artifact.

![The results page](../assets/results-report.png)

- **Convergence maps:** an interactive multi-map brain viewer overlaid on a standard MNI152 template. Use the checkboxes in the right-hand **Maps** panel to overlay multiple meta-analyses in distinct colors, adjust threshold and opacity, toggle cluster outlines and crosshairs, or save a PNG.
- **Cluster report & Contributing studies:** expandable tables right below the viewer for the active meta-analysis—click any peak cluster row to snap the crosshair straight to its MNI coordinates, or browse every study and analysis contributing to the map.
- **Study selection:** an interactive funnel showing records identified, abstract screening, retrieval (including reasons for missing NeuroStore records), full-text inclusion, and stage-by-stage exclusion breakdowns by criterion.
- **Method & protocol:** an expandable section holding your search query, protocol version, judge model, numbered criteria, and methods summary for reporting.

Open the saved HTML file in your regular browser (rather than a built-in IDE or agent preview pane, which often disables the interactive brain viewer) with an internet connection so the viewer loads. If the viewer can't load, the page explains why.

## Your project on Neurosynth Compose

Any finished review can be put in your [Neurosynth Compose](https://compose.neurosynth.org) account as a project. In a review that reads NeuroStore's records, it is the agent's recommendation at the end of the review, and it offers it again after maps made on your computer; in other reviews, choose it at the end or ask for it ("push this to Neurosynth Compose").

The usual way to use it:

1. Run a full review.
2. Put it on Compose.
3. On Compose, go through the judges' decisions in the project's Review tab, and agree or disagree with any of them.
4. Run the meta-analyses on Compose. Most of the time that's the end. If you later re-run the review (after amending a criterion, say) and push again, your overrides are kept.

**Signing in.** The agent gives you a link. Open it, sign in to Neurosynth Compose as you usually do, and approve. You never type a password or a key into the agent. The sign-in lets the agent read and change your own records only, and you can end it at any time ("sign out of Neurosynth Compose").

**What you get.** An ordinary project, listed with your others and private:

- **Curation:** every record the review found, in the PRISMA columns, each excluded record with the criterion that excluded it. Compose's PRISMA diagram shows the review's counts.
- **Extraction:** a studyset of the included studies, linked to NeuroStore's own copies, and an annotation with one column per meta-analysis saying which analyses it includes.
- **Meta-analyses:** one per meta-analysis of the review, with the estimator and corrector that were used (or the review's settings, MKDA density with FDR by default, when the maps were not made on your computer), ready to run on Compose.
- **Review:** every judge's decision, with its reason and quotes, in the project's Review tab.

From there you can do what you can with any Compose project: run its meta-analyses, add a specification with another estimator, or make the project public.

**What stays on your computer.**

- **The maps,** if you made them on your computer, while the project is private. Compose stores maps on NeuroVault in a collection that anyone can see, so they are uploaded only if you ask ("upload the maps too") or make the project public. A review pushed without maps has none to upload: you run its meta-analyses on Compose.
- **Your audit on the review page.** Your verdicts and notes stay in the review folder.

**A study that is not in NeuroStore as the review used it** (its coordinates were extracted by judges, or NeuroStore's copy changed after the review read it) is added to NeuroStore as your own version of that study, as Compose does when you edit a study yourself. The agent tells you how many before it pushes.

**Fixing a study or analysis on Compose.** Move a record to another column, tick or untick an analysis, or swap in your own version of a study: the next push keeps your fix and says so. Fixes that disagree with the judges count as your feedback on them, so you can ask the agent to tune the criteria from what you fixed ("pull my Compose fixes and suggest criteria changes"). Set a decision back to what the review decided, and the review's decision applies again. Before pushing again to a project you have been fixing, the agent shows you what the push would keep and what it would change, and asks. If you only want the criteria tuned from your fixes, it can read them without pushing.

**After an amendment,** push again: the same project is updated, with your fixes on Compose still in place. Nothing is ever deleted from your account by a push.

**The same project on your computer.** The review folder holds the project as Compose models it, in `results/compose/project.json`, written whenever the review is exported. A push sends that file (with your fixes on Compose laid over it), and reading your fixes back writes Compose's current project beside it, in `compose/remote.json`, so the two can be compared field by field. See [The review folder](../reference/review-folder.md).

## Exported files

Everything lives under `results/` inside your review folder:

- **Shareable report (`results/report.html`):** the standalone interactive report described above, when the meta-analyses ran on your computer.
- **Statistical brain maps (`results/meta/<name>/`):** NIfTI maps (`*.nii.gz`) and a summary of study and analysis counts for each meta-analysis, when they ran on your computer.
- **Standard neuroimaging dataset (`results/nimads/`):** your included studies, coordinates, and per-meta-analysis annotations in standard NiMADS format (ready for NiMARE or Neurosynth Compose).
- **Neurosynth Compose project (`results/compose/project.json`):** the review as a Compose project: its curation, studyset and annotation references, and meta-analyses. A push sends it.

## Auditing and re-running

At the end, the agent offers to reopen the **[review page](pilot.md#auditing-a-complete-run)** on the completed run, where you can inspect every screening and selection decision, alongside the brain maps when they were made on your computer. (A review on Compose can be checked in the project's Review tab instead.) If you spot a misparsed paper or an ambiguous criterion, you can flag it for reparsing or amend the protocol and re-run—Synthesizer only re-judges the decisions affected by your change, then exports again and updates the maps or the Compose project, as you choose.
