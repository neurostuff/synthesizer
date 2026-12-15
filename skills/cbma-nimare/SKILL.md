---
name: cbma-nimare
description: Export a review's verified, selected coordinates as a NiMADS studyset and annotation, and run coordinate-based meta-analyses (MKDA density, ALE, KDA) with NiMARE, one per meta-analysis. Use when a cbma-review has finished analysis selection and the user chose to run its meta-analyses on this machine, or when asked to meta-analyse a NiMADS studyset.
---

# CBMA with NiMARE

1. **Export** (the ledger refuses while any study is pending):
   ```bash
   PYTHON SKILLS/cbma-review/scripts/ledger.py export REVIEW
   ```
   This writes `REVIEW/results/nimads/studyset.json` and `annotation.json`, and the
   review as a Neurosynth Compose project, `REVIEW/results/compose/project.json`
   (`neurostore` skill, "Pushing a finished review to Neurosynth Compose").
   - **What is exported:** only full-text-included studies, and only points
     verified against a row of their table.
   - **Annotation:** one boolean column per meta-analysis.
   - **Missing decisions:** an analysis without a selection decision is left out
     entirely, never exported as `false`.
   - **The export report:** check `dropped`. Unverified points and analyses that
     are left with no points are listed there, so you can see what the checks
     removed.
   - **Pending studies:** `--allow-pending` exports only the finished studies.
     Use it only for pilots, and say so in the results.

2. **Run the meta-analyses** with the workspace's interpreter, which has the pinned NiMARE.
   In a `cbma-review`, only when the user chose to run them here (its step 7); a review put
   on Neurosynth Compose instead has its meta-analyses run there.
   ```bash
   PYTHON SKILLS/cbma-nimare/scripts/run_meta.py REVIEW
   ```
   - **Settings:** the estimator and corrector come from `review.yaml` `meta:`
     (defaults: `mkdadensity`, `fdr`). Override them with `--estimator` and
     `--corrector`.
   - **Small meta-analyses:** meta-analyses with fewer than `--min-studies` studies (default
     10) are skipped, and the reason is recorded.
   - **Unknown coordinate space:** points with no stated space are fitted as MNI.
     This is the default; do not ask the user about it, and do not add it to
     `review.yaml`. Each `summary.json` records how many analyses and points it
     covered; report those counts with the results. A review that sets
     `meta: unknown_space: exclude` leaves those analyses out instead, and
     `--unknown-space exclude` does the same for one run, for a sensitivity check
     the user asks for. (NiMARE on its own also fits them as MNI, with only a log
     warning; the script states it.)
   - **Outputs:** maps go to `REVIEW/results/meta/<meta-analysis>/`, with a
     `summary.json` per meta-analysis and one overall. The script then brings
     `results/compose/project.json` up to date with which maps were fitted.

3. **Report per meta-analysis:** the study and analysis counts, the estimator and
   corrector, and where the maps are. Mention any meta-analysis that was skipped for too
   few studies.

4. **Write the report page:**
   ```bash
   PYTHON SKILLS/cbma-nimare/scripts/report.py REVIEW
   ```
   It writes `REVIEW/results/report.html`, one self-contained page:
   - **The flow of studies,** stage by stage, with what was excluded and what was
     unavailable (and, in a records review, how many studies were judged from
     NeuroStore's records and why the others had none).
   - **Each meta-analysis's map** in NiiVue over the MNI152 template, as Neurosynth Compose
     shows maps: the FDR-corrected z map, thresholded at its lowest significant z
     (corrected p < .05), with the uncorrected z map one click away, a threshold
     slider, cluster outlines and a crosshair readout.
   - **The significant clusters,** each a link to its peak, and **the studies and
     analyses** in each map.
   - **The method:** the search, the protocol version, the judges' model, every
     criterion, and NiMARE's description of the analysis.

   Everything is embedded (about 1 MB plus the maps); the only external file is
   NiiVue 0.46.0 from cdn.jsdelivr.net, so the page needs a connection the first time
   it opens and a browser with WebGL 2.

5. **Show it to the user.**
   - **On the user's own machine, open `results/report.html` in their default browser**
     (`xdg-open`, `open` or `start`, or Python's `webbrowser`). Prefer it to any browser
     pane or viewer built into the agent: the brain viewer needs WebGL 2, which embedded
     viewers often turn off, and then the viewer box stays dark. If you can't open a
     browser from here, give the user the file's full path to open.
   - **With an artifact tool** (in Claude, the Artifact tool), also publish it as an
     artifact, so the user gets a private link they can share when they choose. In a
     cloud session it is the only way to see the page. Tell the user, in one line, that
     if the viewer stays dark they should open the page in their own browser: the page
     says which of NiiVue or WebGL 2 is missing. Write the artifact form, then publish
     that file:
     ```bash
     PYTHON SKILLS/cbma-nimare/scripts/report.py REVIEW --artifact
     ```
     It writes `REVIEW/results/report_artifact.html`: the same page without the
     document wrapper, which the Artifact tool adds. Give it a one-sentence
     description, such as the review's question and its maps.
   - **Don't patch the published page.** If the viewer fails, the fix belongs in the
     package's `assets/report.html`: tell the user, and leave the page as `report.py`
     wrote it.

## Checks before interpreting results

- **Mixed spaces:** if a meta-analysis mixes MNI and Talairach, confirm NiMARE's space
  handling suits the analysis. NiMARE transforms Talairach to MNI when it builds the
  dataset.
- **Repeated samples:** a study contributing many analyses to one meta-analysis
  over-weights it in some estimators. Report the maximum number of analyses per
  study for each meta-analysis.
- **Empty maps:** if a meta-analysis's map has no significant voxels, say so, and check the
  analyses behind it for a selection problem before reporting it. Report what the maps
  show as counts and coordinates; don't judge whether the results are plausible or
  expected unless the user asks for your interpretation.
