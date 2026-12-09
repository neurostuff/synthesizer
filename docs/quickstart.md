# Quick start

You can go from an empty folder to interactive brain maps with one install command, one sentence describing your topic, and a few planning questions. This walkthrough follows a real emotion regulation review replicating a published meta-analysis ([Morawetz et al., 2022](https://doi.org/10.1016/j.neuroimage.2022.119194), benchmarked in our [bioRxiv preprint](https://www.biorxiv.org/content/10.64898/2026.11.24.769029v1)) so you can see what the agent asks and produces at each step.

## Before you start

You need **one** coding agent that you're signed into. You don't need more than one, and you don't need an LLM API key or separate billing: the judges run under your agent's own subscription. We recommend Claude or ChatGPT. Pick yours, and the steps below follow your choice:

=== "Claude"

    The **Claude desktop app** (its **Code** tab) or **Claude Code** in a terminal, signed in with a Claude plan that includes Claude Code.

=== "ChatGPT (Codex)"

    **Codex**, ChatGPT's coding agent: the **Codex desktop app** or the **Codex CLI**, signed in with your ChatGPT account on a plan that includes Codex.

=== "Other agents"

    **Antigravity**, **Cursor** and **Gemini CLI** also work, though we test Synthesizer most on Claude and Codex.

!!! warning "Needs a coding agent, not plain chat"
    Because Synthesizer runs a full systematic review with isolated parallel judges, it requires a coding agent that can launch subagents or headless CLI sessions rather than a plain single-thread chat window. If using Cloud or Web, HTML review reports may not be available.

## 1. Install

=== "Claude"

    Install Synthesizer as a plugin from a terminal (on macOS, the Terminal app). Run each line separately:

    ```bash
    claude plugin marketplace add neurostuff/synthesizer
    claude plugin install synthesizer@synthesizer
    ```

    This installs it for your user account, so it works both in Claude Code in the terminal and in the Claude desktop app's **Code** tab. In the desktop app it is listed under **+ → Plugins → Manage plugins**.

    - **No `claude` command?** The desktop app doesn't include it. [Install Claude Code](https://code.claude.com/docs/en/setup) first, or use the workspace setup below, which needs neither the command nor a plugin.
    - **Already in a Claude Code session?** Type the same two steps there instead: `/plugin marketplace add neurostuff/synthesizer`, then `/plugin install synthesizer@synthesizer`.

=== "ChatGPT (Codex)"

    Install Synthesizer as a plugin from a terminal:

    ```bash
    codex plugin marketplace add https://github.com/neurostuff/synthesizer
    codex plugin add synthesizer@synthesizer
    ```

    The plugin works both in the Codex desktop app and in the Codex CLI.

=== "Other agents"

    - **Antigravity:**
      ```bash
      agy plugin install https://github.com/neurostuff/synthesizer
      # or, if agy isn't on PATH:
      git clone https://github.com/neurostuff/synthesizer ~/.gemini/config/plugins/synthesizer
      ```
    - **Cursor:** type `/add-plugin neurostuff/synthesizer` in Cursor's agent chat.
    - **Gemini CLI:** use the workspace setup below.

The first time you start a review, the agent sets up an isolated Python environment inside your folder automatically—you don't need to install Python packages upfront.

!!! tip "No plugin option, or the install is blocked? Use the workspace setup"
    Some organization plans (often university or company accounts) block plugin marketplaces, and an agent may then say a marketplace is "blocked by enterprise policy" or not show a way to add one. The one-line workspace setup needs no plugin, and it works with Claude, Codex and Gemini CLI, **in the desktop apps and in the terminal alike**. It creates a folder for your reviews (change `./reviews` to any folder you like), puts Synthesizer and its Python environment inside it, and makes Synthesizer's skills available to the agent you open on that folder:

    ```bash
    curl -fsSL https://raw.githubusercontent.com/neurostuff/synthesizer/main/install.sh | bash -s -- ./reviews
    ```

    Then open that folder in your desktop app, or start your agent's CLI inside it (step 2). On Windows, run it inside WSL.

    ??? note "Want to inspect the script before running it?"
        Clone the repository first and run `install.sh` directly:

        ```bash
        mkdir -p ./reviews && cd ./reviews
        git clone https://github.com/neurostuff/synthesizer
        synthesizer/install.sh .
        ```

## 2. Open a folder and ask for a review

Open the folder where you want to keep your reviews:

=== "Claude"

    - **Desktop app:** switch to the **Code** tab, select **New +**, and select your reviews folder.
    - **Terminal:** run `claude` from inside your reviews folder.

=== "ChatGPT (Codex)"

    - **Desktop app:** open your reviews folder as your project folder.
    - **Terminal:** run `codex` from inside your reviews folder.

=== "Other agents"

    - **Antigravity or Cursor:** open your reviews folder as your workspace.
    - **Gemini CLI:** run `gemini` from inside your reviews folder.

!!! tip "Desktop apps: having the CLI too makes judging faster"
    If you also have the `claude`, `codex`, or `gemini` CLI installed and signed in, Synthesizer uses it automatically for fast, low-token headless judge batches (even when macOS desktop apps strip `PATH`). Without it, the agent offers to help you sign in, or runs the judges with your desktop app's built-in subagents.

Then simply describe the meta-analysis you want to run in plain language:

```text
Use the cbma-review skill to plan a meta-analysis of emotion regulation
```
The agent automatically creates a subfolder for the review, such as `emotion_regulation/`.

## 3. Answer a few planning questions

The agent helps you plan the review in two or three short rounds. First it asks where to search for studies. Then it asks about the scope of your review, and shows the settings it will use—which model judges the papers, and what they read—so you can keep them or say what to change. You don't need to know these choices in advance: the defaults suit most reviews, and you can change any of them later by chatting with the agent ([The settings](guide/planning.md#the-settings)).

In this walkthrough, the user searched **NeuroStore**, kept the default settings (judges on **`claude-sonnet-5-5`**, reading **NeuroStore's study records**), and only adjusted the scope to match the published [Morawetz et al. (2022)](https://doi.org/10.1016/j.neuroimage.2022.119194) meta-analysis:

| Planning question | Default | Choice to match the published paper |
|---|---|---|
| Which meta-analyses should the review include? | Agent suggests concrete meta-analyses with examples | Three meta-analyses: down-regulation, up-regulation, maintain |
| Which populations should be included? | Healthy adults only | Pool clinical and healthy samples |
| Any extra task or analysis constraints? | None | Task fMRI only; cognitive reappraisal for both regulation meta-analyses; exclude ROI/small-volume-corrected analyses, empathy/perspective-taking tasks, and between-group contrasts |

The agent turns any plain-English constraints you give into numbered inclusion and exclusion criteria.

!!! tip "Why start with NeuroStore records?"
    Reading NeuroStore's pre-extracted study records is the fastest way to start because you don't have to download PDFs or publisher HTML. The NeuroStore team extracted key methodological details from the full-text of articles that should be sufficient for most meta-analyses. If you want a full PubMed search, [Choosing a mode](modes.md) compares all four options.

## 4. Check the search and register the protocol

Next, the agent writes `emotion_regulation/review.yaml`, lists its default settings in one block so you can override anything at once and runs the search. 

Before any paper gets judged, the agent does three sanity checks with you:

- **Review the hit count.** In the emotion regulation run, the first query returned 2,359 studies, and the agent flagged that bare `up-regulat*` and `down-regulat*` terms were pulling in irrelevant papers. Narrowing the query helped reduce the time and cost of the subsequent review.
- **Check known studies.** The agent asks if you already know 5–10 papers (PMIDs) that belong in the review. If you paste them, it verifies the search actually finds them and prioritizes them in the pilot (see below). You can also skip this step.
- **Confirm the numbered criteria.** Once you sign off, the agent registers the protocol (`protocol/v001.json`). Any future changes require an explicit amendment from you.

## 5. Run a pilot and inspect the review page

Before committing to hundreds or thousands of papers, the agent runs a random sample—roughly 40 abstracts and 8 full articles—and opens the local **review page** in your browser. Every judgment appears next to the relevant text, with borderline surfaced so you can spot ambiguous criteria.

![A decision on the review page](assets/review-page-decision.png)

- Press **A** to agree, or **D** to disagree and note which criterion was misapplied.
- Anything that isn't about one decision goes in the **General feedback** box on the **Feedback** tab.
- Click **Finish review** once you've checked enough decisions.

**Your verdicts don't change any decision.** They're feedback for the agent. When you click **Finish review**, it turns your disagreements and general feedback into proposed criteria edits, and nothing changes until you approve one. So if you notice something the judges got wrong, the fix is a criteria revision.

In this example, the user agreed with all pilot judgements, so no protocol edits were needed. If you do have disagreements, the agent will work with you to draft the exact `review.yaml` changes and amend the protocol ([Pilot and review page](guide/pilot.md)).

!!! tip "Why review?"
    Two reasons: agents can make mistakes and misinterpret your criteria, or borderline cases may highlight gaps in the specified criteria. It's up to you how many papers you want to review, depending on your goals. 

## 6. Run the rest of the review

Once the pilot looks good, tell the agent to run the remaining stages automatically:

```text
Run the rest of the review end to end
```

The agent works through screening, retrieval, analysis selection, and map generation, pausing only if a stage audit flags a problem.

!!! note "Subscription usage limits"
    Larger reviews may quickly exhaust your token quota, especially on a lower-tier subscription. All progress is saved inside the review folder—if you hit a limit mid-run or close your session, the runner stops cleanly without losing work. Just reopen your agent and ask it to continue once your quota resets (this emotion regulation review paused once and picked right back up). Note that NeuroStore record reviews require fewer tokens.

## 7. Explore your brain maps

When the run finishes, the agent creates a **results report** and opens it in your browser. It includes an interactive brain viewer where you can overlay meta-analyses in different colors, expandable tables of peak regions and contributing studies, and a visual breakdown of how many studies passed or were excluded at each stage. A standalone HTML copy, raw statistical maps (`.nii.gz`) and study tables are saved in the review folder (e.g. `emotion_regulation/results/`) for easy sharing.

![The results page](assets/results-report.png)

This emotion regulation run retrieved 1,847 NeuroStore records and included 153 studies; its down-regulation map correlated at r = 0.91 with the published expert meta-analysis ([full breakdown](../examples/emotion-regulation/)).

The final report also includes a **review page** on the completed run, bringing the brain maps and study-selection breakdown together in one place. Clicking any stage or exclusion reason jumps straight to those studies.

![The review page's Report tab for a complete run](assets/review-page-overview.png)


## 8. Review and refine

If you have any remaining concerns about the agent judgments or review criteria, you may perform a manual review of as many studies as you want. You can then work with the agent to further modify the review criteria, amend the protocol, and run it. Because every version is registered, the provenance of your review is transparent.

If not, rejoice! You just completed a semi-automated neuroimaging meta-analysis!


## Where to go next

- **[Choosing a mode](modes.md):** compare NeuroStore records against full-text and PubMed workflows.
- **[Examples](../examples/):** explore this emotion regulation review and three other starter templates.
- **[Planning a review](guide/planning.md):** practical tips on writing criteria and defining meta-analyses that judges interpret reliably.
