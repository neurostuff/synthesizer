# Results

Once analysis selection wraps up, the agent exports your verified coordinates, fits the NiMARE meta-analyses, and builds the interactive results page. You can also run any of these three steps directly from your workspace terminal.

## Export

```bash
.venv/bin/python synthesizer/skills/cbma-review/scripts/ledger.py export REVIEW
```

This writes `results/nimads/studyset.json` and `results/nimads/annotation.json` in NiMADS format—the standard JSON schema read by NiMARE and Neurosynth Compose. The export includes:

- **Studies:** every paper included at full text;
- **Coordinates:** all points verified against their table rows (or imported from NeuroStore);
- **Annotations:** one boolean column per meta-analysis. Any analysis missing a selection decision is left out of the annotation rather than quietly marked `false`.

Check the `dropped` field in the export output to see any unverified points (or analyses left with zero valid points) that the verification checks filtered out.

By default, `export` refuses to run while any study is still pending. During a pilot, pass `--allow-pending` to export only completed studies—just be sure to note that those maps are from an incomplete sample.

## Meta-analysis

```bash
.venv/bin/python synthesizer/skills/cbma-nimare/scripts/run_meta.py REVIEW
```

- **One fit per meta-analysis:** uses the estimator and multiple-comparisons corrector configured under `meta:` in `review.yaml` (MKDA density with FDR correction by default). Pass `--estimator` or `--corrector` to run a quick sensitivity check without changing `review.yaml`.
- **Small meta-analyses are skipped automatically:** any meta-analysis with fewer than 10 included studies is skipped with a note in `summary.json`, since CBMA convergence maps are generally unstable below roughly 10–17 studies. You can change that cutoff with `--min-studies`.
- **Unstated coordinate spaces:** points from papers that never stated MNI vs. Talairach are fitted as MNI by default (matching standard NiMARE behavior), and each meta-analysis's `summary.json` records how many analyses and points fell into that bucket. To run a sensitivity analysis excluding them, set `meta: unknown_space: exclude` in `review.yaml` or pass `--unknown-space exclude` for a single run.
- **Output files:** statistical NIfTI maps (`*.nii.gz`) and a `summary.json` with study and analysis counts are written to `results/meta/<meta-analysis>/`.

Before interpreting your maps, check two common CBMA pitfalls on the review page's **Meta-analyses** tab: whether a meta-analysis mixes MNI and Talairach coordinates (NiMARE converts Talairach to MNI automatically), and whether a single paper is contributing a disproportionate share of a meta-analysis's analyses.

## The results page

```bash
.venv/bin/python synthesizer/skills/cbma-nimare/scripts/report.py REVIEW
```

This builds `results/report.html`, a single self-contained HTML page you can open locally, print, or email to collaborators (you can also download the exact same file from the **Export HTML** button inside `review_page.py`):

- **Convergence maps:** an interactive multi-map NiiVue brain viewer overlaid on MNI152. Use the checkboxes in the right-hand **Maps** panel (or **Overlay all**) to display multiple meta-analyses at once in distinct colors with adjustable opacity, switch between **FDR corrected** and **Uncorrected** z-maps, move the **Threshold z** slider, toggle **Cluster outlines**, **Negative values**, and **Crosshair**, or click **Save PNG**.
- **Cluster report & Contributing studies:** expandable accordions right below the viewer for the active meta-analysis—select any cluster peak row to snap the NiiVue crosshair straight to its MNI coordinates, or browse every study and analysis contributing to the map.
- **Study selection:** a PRISMA-style funnel showing records identified, abstract screening, retrieval (including reasons for missing NeuroStore records), full-text inclusion, and stage-by-stage exclusion breakdowns by criterion.
- **Method & protocol:** an expandable section holding the search query, protocol version, judge model, every numbered criterion, and NiMARE's methods boilerplate.
- **Dark mode & print layout:** toggle light/dark themes or click **Print** for a clean formatted handout.

All maps, templates, and fonts are embedded directly in the HTML file; only the NiiVue viewer library loads from `cdn.jsdelivr.net`, so you'll need an internet connection on first open and a browser with WebGL 2. Pass `--map uncorrected` if you'd like the page to open on the uncorrected z-map first.

The agent opens `results/report.html` in your default browser. Use that rather than a browser pane built into your agent: the brain viewer needs WebGL 2, which built-in panes often turn off. In Claude, the agent can also run `report.py --artifact` (writing `results/report_artifact.html`) and publish it as a private Claude Artifact with a shareable link; in a cloud session that is the only way to see the page. If the viewer box stays dark, the page says why (NiiVue blocked, or no WebGL 2): open the file in your own browser.

## What to report

Running `ledger.py status` generates `results/prisma.json`, which holds your PRISMA flow counts (keeping not-retrieved papers separate from scientific exclusions) along with every protocol version, amendment reason, and judgment count. Combined with `results/criteria.json`, `review.yaml`, and `protocol/`, you have everything needed for a transparent methods section.

When publishing or sharing your maps, include:

- the judge harness, model, and effort levels (recorded on every decision and shown on the results page);
- any protocol amendments and how many decisions they re-opened;
- the number of unavailable papers (and, in records mode, how many lacked a NeuroStore record);
- how many points were fitted as MNI because their paper didn't state a coordinate space;
- your audit counts with denominators—for each group you sampled on the review page, report how many decisions you inspected and how many you agreed with ([Auditing a complete run](pilot.md#auditing-a-complete-run)).
