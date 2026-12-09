# Full text

Most users start with the default **NeuroStore records** mode and never need to gather full articles. Full-text modes are advanced usage—intended for reviews whose criteria depend on fine methodological details not captured in NeuroStore records, or reviews that require a formal PubMed search.

## Sources

In full-text modes, Synthesizer can pull open-access articles automatically from **PubMed Central (PMC)** (no API key needed). However, PMC open access covers roughly a third of the neuroimaging literature overall—so unless you're happy sticking to PMC, you'll need to manually fetch non-open-access papers (for example, through your institutional library) and make them available to the agent in a local folder.

When you provide local folders alongside PMC, Synthesizer checks your local papers first and falls back to PMC for anything missing. Any paper that still can't be retrieved is reported separately as "not retrieved" rather than excluded.

## Local folders

Local folders supply full text for studies already found during search (extra files not in your search results are ignored). Simply point the agent at your folder and it will help wire it up—the main requirement is that each file can be linked to its paper via a **PMID** (or DOI/PMCID) in the filename, folder name, or a companion metadata file.

**Supported formats:** HTML (such as publisher HTML downloads), PMC JATS XML, ScienceDirect/Elsevier XML, and plain text.

!!! tip "PDFs aren't supported yet"
    Direct PDF parsing isn't supported yet, though it's on the roadmap. For now, use HTML or XML downloads when gathering papers locally.

## What the judges read

The defaults work well for most reviews, though you can ask the agent to adjust them if you want to reduce token usage:

- **Full-text screening:** Judges read the entire normalized article by default (with the reference list stripped out). To cut article length roughly in half, you can opt into a **trimmed** view that keeps the title, abstract, Methods, the first paragraph of each Results subsection, and all tables.
- **Analysis selection:** Judges read a focused view by default (Methods, Results, and tables, omitting the Introduction and Discussion), or the full article if you prefer.
- **Coordinate extraction:** Judges receive all candidate tables alongside the Methods and coordinate-space paragraphs, and every extracted `(x, y, z)` focus is verified against its source table row.

## When a table is parsed wrongly

Publisher HTML varies widely. If a coordinate table looks garbled on the review page—shifted columns or collapsed cells—flag the study or replace the source file, because coordinate verification checks extracted numbers directly against that grid. See [review.yaml](../reference/review-yaml.md) and [Commands](../reference/commands.md) for technical configuration and inspection tools.
