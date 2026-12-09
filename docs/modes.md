# Choosing a mode

During planning you choose where Synthesizer searches for studies. What the judges read and where activation coordinates come from are then settings with defaults, which the agent shows you in one list (see [The settings](guide/planning.md#the-settings)); you can change them then, or later by chatting with the agent. Together these choices make four modes, with **NeuroStore records** as the default.

## At a glance

| | **NeuroStore records** (default) | NeuroStore with full text | PubMed with NeuroStore's coordinates | PubMed with judged extraction |
|---|---|---|---|---|
| **Studies found in** | NeuroStore | NeuroStore | PubMed | PubMed |
| **Judges read** | NeuroStore's structured study record | full article text | full article text | full article text |
| **Coordinates from** | NeuroStore | NeuroStore | NeuroStore; judges extract missing studies from tables | judges extracting from every article's tables |
| **Articles needed?** | no | yes* | yes* | yes* |
| **Subscription usage** | lowest | moderate | higher | highest |
| **Best when** | you want a fast, practical review without gathering PDFs | your criteria rely on details only found in the full paper | you need full PubMed coverage or very recent papers | you want Synthesizer to extract and verify every table directly |
| **Example** | [emotion-regulation](../examples/emotion-regulation/), [ptsd-vbm](../examples/ptsd-vbm/) | [motor-imagery](../examples/motor-imagery/) | [heat-pain](../examples/heat-pain/) | same as [heat-pain](../examples/heat-pain/), without NeuroStore coordinates |

\* *About 1/3 of articles can be automatically downloaded using PubMed Central (PMC).*

Across all four modes, the resulting brain maps agree with expert meta-analyses at roughly the same level. The practical trade-off is between study recall and how much text you have to gather and feed to the judges (see the [benchmark data below](#what-the-benchmark-says)).

You can also mix modes. The most common hybrid is reading NeuroStore records first with PMC or a local article source as a fallback, ensuring complete coverage while keeping costs low for studies already in NeuroStore.

## NeuroStore records (the default)

[NeuroStore](https://compose.neurosynth.org) (Neurosynth's database) indexes over 70,000 pre-processed neuroimaging studies with peak coordinates already extracted and structured metadata for each analysis: contrast name, task, whole-brain vs. ROI scope, participants, and study design. Judges read that concise study record instead of the full paper, and in a single combined pass decide both study eligibility and which analyses belong in each meta-analysis.

- **No articles to download, and much smaller prompts.** A study record is a fraction of the length of a full article, which stretches your subscription quota much further.
- **Unannotated studies stay visible.** Some NeuroStore studies have coordinates but no extracted feature records yet. By default they're reported as "not retrieved" rather than excluded. Across the benchmark queries, 87% of candidate studies had a record (and 81% of the experts' included studies found by the search). Adding PMC or a local paper folder as a fallback lets judges read articles for the remaining studies.
- **Selective reparsing if NeuroStore gets a study wrong.** If you spot a misparsed paper on the review page, you can reparse just that study from its full article without switching modes ([Reparsing](guide/neurostore.md#reparsing-a-study-from-its-article)).

## NeuroStore with full text

This mode keeps NeuroStore's search and pre-extracted coordinates, but has judges read full articles during screening and selection. Pick it when eligibility depends on methodological details that NeuroStore records don't reliably capture—such as medication status, specific diagnostic instruments, or overlapping participant cohorts across papers.

Coverage here depends on how many articles you can access, since PubMed Central open access covers roughly a third of the literature (see [Full text](guide/full-text.md)).

## PubMed with NeuroStore's coordinates

Here you search all of PubMed (including imaging terms in your query) and have judges read each article. NeuroStore supplies coordinates for every study it already holds, and extraction judges parse tables only for the remaining papers—verifying every extracted coordinate against its table row.

This is a good fit when your review requires a formal PubMed search, or when you're covering very recent studies that NeuroStore hasn't indexed yet.

## PubMed with judged extraction

Judges will extract coordinates directly from every included paper's tables. It uses the most tokens and time, making it best suited for comprehensive systematic reviews where you want every coordinate table parsed and verified within the review itself.

## What the benchmark says

We tested all four modes on 9 published meta-analyses (35 brain maps) from NeuroMetaBench using the exact same eligibility criteria, so only the mode changed.

<div class="syn-bench" aria-label="Benchmark comparison of PubMed and NeuroStore search and coordinates">
  <div class="syn-bench-title">Search and coordinate source</div>
  <div class="syn-bench-sub">9 meta-analyses (35 maps) — all reading full articles</div>
  <div class="syn-bench-grid">
    <div class="syn-bench-colhead">Mode</div>
    <div class="syn-bench-colhead">Map agreement (r²)</div>
    <div class="syn-bench-colhead">Expert studies included</div>
    <div class="syn-bench-colhead">Records to screen</div>

    <div class="syn-bench-mode">PubMed with judged extraction</div>
    <div class="syn-bar-cell" data-label="Map agreement (r²)">
      <div class="syn-bar-val">0.51</div>
      <div class="syn-bar-track"><div class="syn-bar-fill" style="width: 51%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Expert studies included">
      <div class="syn-bar-val">53%</div>
      <div class="syn-bar-track"><div class="syn-bar-fill" style="width: 53%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Records to screen">
      <div class="syn-bar-val">22.6k</div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-muted" style="width: 100%"></div></div>
    </div>

    <div class="syn-bench-mode">PubMed with NeuroStore's coordinates</div>
    <div class="syn-bar-cell" data-label="Map agreement (r²)">
      <div class="syn-bar-val">0.49</div>
      <div class="syn-bar-track"><div class="syn-bar-fill" style="width: 49%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Expert studies included">
      <div class="syn-bar-val">58%</div>
      <div class="syn-bar-track"><div class="syn-bar-fill" style="width: 58%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Records to screen">
      <div class="syn-bar-val">22.6k</div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-muted" style="width: 100%"></div></div>
    </div>

    <div class="syn-bench-mode is-highlight">NeuroStore with full text</div>
    <div class="syn-bar-cell" data-label="Map agreement (r²)">
      <div class="syn-bar-val">0.48</div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-accent" style="width: 48%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Expert studies included">
      <div class="syn-bar-val">56%</div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-accent" style="width: 56%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Records to screen">
      <div class="syn-bar-val">8.3k <span class="syn-bar-note">−63%</span></div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-accent" style="width: 37%"></div></div>
    </div>
  </div>
  <div class="syn-bench-caption">
    Searching NeuroStore cuts screening volume by 63% while keeping map agreement and study inclusion nearly level—pre-extracted coordinates also avoid losing papers whose messy HTML tables are hard to parse.
  </div>
</div>

<div class="syn-bench" aria-label="Benchmark comparison of full articles vs NeuroStore study records">
  <div class="syn-bench-title">Full articles vs. NeuroStore records</div>
  <div class="syn-bench-sub">Same 9 NeuroStore-indexed meta-analyses — reading full papers vs. pre-extracted study records</div>
  <div class="syn-bench-grid">
    <div class="syn-bench-colhead">Mode</div>
    <div class="syn-bench-colhead">Map agreement (r²)</div>
    <div class="syn-bench-colhead">Expert studies included</div>
    <div class="syn-bench-colhead">Judge calls</div>

    <div class="syn-bench-mode">NeuroStore with full text</div>
    <div class="syn-bar-cell" data-label="Map agreement (r²)">
      <div class="syn-bar-val">0.51</div>
      <div class="syn-bar-track"><div class="syn-bar-fill" style="width: 51%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Expert studies included">
      <div class="syn-bar-val">60% <span class="syn-bar-note">676 / 1,135</span></div>
      <div class="syn-bar-track"><div class="syn-bar-fill" style="width: 60%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Judge calls">
      <div class="syn-bar-val">6,734</div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-muted" style="width: 100%"></div></div>
    </div>

    <div class="syn-bench-mode is-highlight">NeuroStore records <span class="syn-bench-tag">default</span></div>
    <div class="syn-bar-cell" data-label="Map agreement (r²)">
      <div class="syn-bar-val">0.52</div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-accent" style="width: 52%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Expert studies included">
      <div class="syn-bar-val">52% <span class="syn-bar-note">593 / 1,135</span></div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-accent" style="width: 52%"></div></div>
    </div>
    <div class="syn-bar-cell" data-label="Judge calls">
      <div class="syn-bar-val">4,250 <span class="syn-bar-note">−37%</span></div>
      <div class="syn-bar-track"><div class="syn-bar-fill is-accent" style="width: 63%"></div></div>
    </div>
  </div>

  <div class="syn-seg-block">
    <div class="syn-seg-label">Across 35 individual brain maps (NeuroStore records vs. full text)</div>
    <div class="syn-seg-bar" role="img" aria-label="9 maps higher, 19 equivalent within 0.02 r, 7 lower">
      <div class="syn-seg is-higher" style="width: 25.7%">9 higher</div>
      <div class="syn-seg is-same" style="width: 54.3%">19 equivalent (±0.02 r)</div>
      <div class="syn-seg is-lower" style="width: 20%">7 lower</div>
    </div>
    <div class="syn-seg-legend">
      <span class="syn-seg-key"><span class="syn-seg-dot is-higher"></span>Records scored higher</span>
      <span class="syn-seg-key"><span class="syn-seg-dot is-same"></span>Within ±0.02 r of full text</span>
      <span class="syn-seg-key"><span class="syn-seg-dot is-lower"></span>Full text scored higher</span>
    </div>
  </div>

  <div class="syn-bench-caption">
    NeuroStore records match full-text brain maps with 37% fewer judge calls and zero paper downloads. Adding PMC or a local article folder as a fallback recovers studies that lack a NeuroStore record, cutting the study-count gap from 12% to 5%.
  </div>
</div>

In two end-to-end Synthesizer reviews using **NeuroStore records**, the resulting maps matched or beat full-text benchmarks—[emotion regulation](../examples/emotion-regulation/) (*r* = 0.91 vs. 0.82) and [gray matter in PTSD](../examples/ptsd-vbm/) (*r* = 0.87 vs. 0.83). Full benchmark data and scoring scripts are archived [on GitHub](https://github.com/neurostuff/autonima-results).
