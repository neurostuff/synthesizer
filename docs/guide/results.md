# Results

Once analysis selection wraps up, the agent exports your coordinates, fits one statistical brain map per meta-analysis, and opens the interactive results page in your browser. You can also re-run any step manually from your terminal (see [Commands](../reference/commands.md)).

## How maps are fitted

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

## Exported files

Everything lives under `results/` inside your review folder:

- **Shareable report (`results/report.html`):** the standalone interactive report described above.
- **Statistical brain maps (`results/meta/<name>/`):** NIfTI maps (`*.nii.gz`) and a summary of study and analysis counts for each meta-analysis.
- **Standard neuroimaging dataset (`results/nimads/`):** your included studies, coordinates, and per-meta-analysis annotations in standard NiMADS format (ready for NiMARE or Neurosynth Compose).

## Auditing and re-running

After showing the maps, the agent offers to reopen the **[review page](pilot.md#auditing-a-complete-run)** on the completed run, where you can inspect the brain maps alongside every screening and selection decision. If you spot a misparsed paper or an ambiguous criterion, you can flag it for reparsing or amend the protocol and re-run—Synthesizer only re-judges the decisions affected by your change and updates the maps automatically.
