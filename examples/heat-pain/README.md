# Experimental heat pain (PubMed with NeuroStore's coordinates)

This example produces a single map of brain activation to painful heat stimuli in healthy adults compared against rest or non-painful warmth.

**Mode:** Full PubMed search with full-text screening and hybrid coordinates.

- **Search:** Queries all of PubMed, keeping an explicit imaging clause and standard PubMed syntax including MeSH (`humans[mh]`).
- **Full text:** Judges read each candidate's full article from PubMed Central (plus any local folders you add).
- **Coordinates:** Imports NeuroStore's coordinates for every study NeuroStore holds, while `extraction.neurostore.fallback: judged` dispatches extraction judges only for the remaining papers. Every judge-extracted coordinate is checked against its source table row and dropped if it doesn't match.

This mode works well when you need PubMed's broader coverage—for instance, to include recent studies NeuroStore hasn't indexed yet—without paying extraction tokens on papers NeuroStore already parsed.

## Start it

```bash
mkdir heat_pain && cp synthesizer/examples/heat-pain/review.yaml heat_pain/
```

Then ask your agent:

> Use the cbma-review skill on ./heat_pain. Go through the review.yaml with me, then pilot.

## What to expect

- **Larger screening volume:** PubMed returns papers NeuroStore doesn't index along with studies that don't report activation coordinates.
- **Full-text coverage depends on PMC** unless you add institutional downloads as `local` sources ([Local folders](../../docs/guide/full-text.md#local-folders)).
- **Targeted extraction:** Only studies listed in `neurostore/unavailable.csv` go to extraction judges. If you later flag a bad parse on the review page, Synthesizer tracks whether NeuroStore or your own judges parsed that paper.

## Adapting it for your question

- **Extract every paper with judges:** Remove `extraction.neurostore` altogether so judges parse every included study's tables directly.
- **Restrict publication dates:** Add `search.date_from` and `search.date_to` (`YYYY/MM/DD`) if you're replicating or updating a dated meta-analysis.
- **Add pain-modulation meta-analyses (placebo, expectation):** Add one directional meta-analysis per modulation contrast and drop the global exclusion that currently keeps contrasts between two painful conditions out of scope.
