# Examples

Here are four complete starter reviews. Each folder includes a validated `review.yaml` (passing `ledger.py init`) and a short README explaining what the review covers, how to run it, and what to adapt for your own topic.

**Benchmarked reviews:** These two are actual reviews planned by users trying Synthesizer for the first time and scored against expert meta-analyses in NeuroMetaBench:

| Example | Mode | Maps | Correlation with expert maps |
|---|---|---|---|
| [emotion-regulation](emotion-regulation/) | NeuroStore records (**default**) | down-regulation, up-regulation, maintain | r = 0.91, 0.66, 0.71 |
| [ptsd-vbm](ptsd-vbm/) | NeuroStore records (**default**), clinical structural VBM | PTSD < controls, PTSD > controls | r = 0.87 |

**Other modes:** Two additional examples outside the benchmark showing full-text and PubMed workflows:

| Example | Mode | What judges read | Coordinate source |
|---|---|---|---|
| [motor-imagery](motor-imagery/) | NeuroStore with full text | Full articles (local folder first, then PMC) | NeuroStore |
| [heat-pain](heat-pain/) | PubMed with NeuroStore's coordinates | Full articles (PMC) | NeuroStore where available; judges extract the rest |

See [Choosing a mode](../docs/modes.md) to compare all four options.

## Starting from an example

From your reviews folder, copy any example `review.yaml` into a fresh subfolder (from a local clone or downloaded from GitHub):

```bash
mkdir emotion_regulation && cp synthesizer/examples/emotion-regulation/review.yaml emotion_regulation/
```

Then start your coding agent and ask:

> Use the cbma-review skill on ./emotion_regulation. I've put a starting review.yaml there: go through it with me before registering, then pilot.

The agent validates the file, walks through its criteria and defaults with you, and makes any edits you ask for before registering protocol v1. Nothing gets judged until you confirm.

If you'd rather start from scratch without copying a file, follow the [quick start](../docs/quickstart.md).
