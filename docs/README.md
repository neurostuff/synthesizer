---
hide:
  - toc
---

# Synthesizer

**Evidence synthesis for neuroimaging, run by your own coding agent.**

Synthesizer runs a *coordinate-based meta-analysis* inside your coding agent—Claude, Codex, or Gemini. Describe your question, refine the criteria together, and let parallel judges screen studies and select analyses to produce consensus brain maps.

<div class="syn-showcase" aria-label="Preview of Synthesizer outputs">
  <div class="syn-stage">
    <figure class="syn-slide is-active" aria-hidden="false">
      <img src="assets/results-overlay.png" alt="Multi-map NiiVue overlay of down-regulation, up-regulation, and maintain meta-analyses in emotion regulation" loading="eager">
    </figure>
    <figure class="syn-slide" aria-hidden="true">
      <img src="assets/agent-chat.png" alt="Mock conversation with a coding agent planning the emotion regulation meta-analysis" loading="eager">
    </figure>
    <figure class="syn-slide" aria-hidden="true">
      <img src="assets/review-page-decision.png" alt="Decision audit view showing highlighted evidence quotes and Agree/Disagree controls" loading="eager">
    </figure>
  </div>
  <div class="syn-tabs" role="tablist" aria-label="Preview views">
    <button type="button" class="syn-tab is-active" role="tab" aria-selected="true">
      <span class="syn-tab-title">Consensus maps</span>
      <span class="syn-tab-bar" aria-hidden="true"></span>
    </button>
    <button type="button" class="syn-tab" role="tab" aria-selected="false">
      <span class="syn-tab-title">Agent chat</span>
      <span class="syn-tab-bar" aria-hidden="true"></span>
    </button>
    <button type="button" class="syn-tab" role="tab" aria-selected="false">
      <span class="syn-tab-title">Decision audit</span>
      <span class="syn-tab-bar" aria-hidden="true"></span>
    </button>
  </div>
</div>

*Views from an emotion regulation meta-analysis ([see the example](../examples/emotion-regulation/)).*

## How a review runs

<div class="syn-steps" aria-label="How a review runs">
  <div class="syn-step">
    <div class="syn-step-head">1. Plan</div>
    <p>Describe your question and iteratively define your scope and criteria.</p>
  </div>
  <div class="syn-step">
    <div class="syn-step-head">2. Register</div>
    <p>Criteria are numbered and locked before judging begins; after that, only you can amend them.</p>
  </div>
  <div class="syn-step">
    <div class="syn-step-head">3. Pilot &amp; audit</div>
    <p>Inspect a random sample, with borderline calls and evidence quotes up front.</p>
  </div>
  <div class="syn-step">
    <div class="syn-step-head">4. Synthesize</div>
    <p>Verified coordinates combine into consensus brain maps in a shareable report.</p>
  </div>
</div>

Everything runs under your existing Claude, Codex, or Gemini subscription, with no API key or separate billing. By default, judges screen [NeuroStore](guide/neurostore.md)'s pre-extracted, coordinate-ready study records without downloading papers, or [full articles](guide/full-text.md) from PubMed Central and local folders.

Read our [bioRxiv preprint](https://www.biorxiv.org/content/10.64898/2026.11.24.769029v1) validating the approach (as **AutoNIMA**) across 27 published meta-analyses.

Start with the **[Quick start](quickstart.md)** to run your first review, or browse the **[Examples](../examples/)**.
