"""The review's final report: one self-contained HTML page, with each target's map in NiiVue.

    python report.py REVIEW [--out REVIEW/results/report.html] [--map corrected|uncorrected]

Run it after `run_meta.py`. The page holds, for the user and for anyone they share it with:
- what was found and kept at each stage (PRISMA counts; in a review that reads NeuroStore's
  records, how many studies were judged from records and why the others had none);
- per target: its map (the FDR-corrected z map, and the uncorrected one for comparison) in
  NiiVue over the MNI152 template, the significant clusters (select one to go to its peak),
  and the studies and analyses that went into it;
- the method: the protocol version, the judges, every criterion, and NiMARE's boilerplate.

Everything is embedded: the maps, the template and the data. The only external resource is
NiiVue 0.46.0, the version Neurosynth Compose uses, from cdn.jsdelivr.net, so the file works
opened from disk and can be published as a Claude artifact as it is. The viewer follows
Compose's: a warm colormap thresholded at the map's lowest significant z, outlines around
suprathreshold clusters, negative values on request, a crosshair readout, and a PNG export.

Needs the workspace environment (nibabel and NiMARE, for the template).
"""

from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import gzip
import html
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "cbma-review" / "scripts"))
import ledger  # noqa: E402

TEMPLATE = HERE.parent / "assets" / "report.html"
CORRECTED = "z_corr-FDR_method-indep.nii.gz"
P_CORRECTED = "p_corr-FDR_method-indep.nii.gz"
UNCORRECTED = "z.nii.gz"
CLUSTERS = "z_corr-FDR_method-indep_tab-clust.tsv"
MAX_CLUSTERS = 25


def b64_file(path: Path) -> Optional[str]:
    return base64.b64encode(path.read_bytes()).decode("ascii") if path.exists() else None


def template_b64() -> str:
    """NiMARE's MNI152 2 mm template, the grid its maps are on, scaled to 8 bits to keep the page small."""
    import nibabel as nib
    import numpy as np
    from nimare.utils import get_template

    img = get_template("mni152_2mm", mask=None)
    data = np.asarray(img.dataobj, dtype=float)
    top = np.percentile(data[data > 0], 99.5) if (data > 0).any() else 1.0
    scaled = np.clip(data / top * 255, 0, 255).astype(np.uint8)
    out = nib.Nifti1Image(scaled, img.affine)
    out.header.set_xyzt_units("mm")
    return base64.b64encode(gzip.compress(out.to_bytes(), 9)).decode("ascii")


def map_stats(folder: Path, alpha: float = 0.05) -> dict:
    """Where the corrected map is significant (corrected p < alpha), and the z range there.

    NiMARE's FDR z map holds a value at every voxel; significance is in the corrected p map. The
    viewer starts its threshold at the lowest significant z, so the corrected view shows exactly
    the significant voxels."""
    import nibabel as nib
    import numpy as np

    z_path, p_path = folder / CORRECTED, folder / P_CORRECTED
    if not z_path.exists():
        return {}
    z = np.asarray(nib.load(str(z_path)).dataobj, dtype=float)
    if p_path.exists():
        p = np.asarray(nib.load(str(p_path)).dataobj, dtype=float)
        sig = (p > 0) & (p < alpha) & (z > 0)
    else:
        sig = z > 1.96                      # one-sided p < .025, as the benchmark's comparisons read FDR maps
    vals = z[sig]
    return {"voxels": int(sig.sum()), "alpha": alpha,
            "min_z": round(float(vals.min()), 3) if vals.size else None,
            "max_z": round(float(z.max()), 3) if z.size else None,
            "negative_voxels": int((z < 0).sum())}


def clusters(path: Path) -> List[dict]:
    """The cluster table NiMARE writes: one row per cluster, then its subpeaks (1a, 1b, ...)."""
    if not path.exists():
        return []
    out = []
    with path.open() as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            cid = (row.get("Cluster ID") or "").strip()
            label = cid.split()[-1] if cid else ""
            try:
                xyz = [float(row["X"]), float(row["Y"]), float(row["Z"])]
                peak = float(row["Peak Stat"])
            except (KeyError, ValueError):
                continue
            size = (row.get("Cluster Size (mm3)") or "").strip()
            out.append({"id": label, "tail": "negative" if "Negative" in cid else "positive", "xyz": xyz,
                        "peak": round(peak, 3), "mm3": int(float(size)) if size else None,
                        "sub": not label.isdigit()})
    return out[:MAX_CLUSTERS]


def included(review: Path) -> Dict[str, List[dict]]:
    """Per target: the studies whose analyses went into its map, from the NiMADS export."""
    nimads = review / "results" / "nimads"
    if not (nimads / "studyset.json").exists():
        return {}
    studyset = json.loads((nimads / "studyset.json").read_text())
    notes = json.loads((nimads / "annotation.json").read_text()).get("notes", [])
    name = {}
    for study in studyset.get("studies", []):
        for a in study.get("analyses", []):
            name[a["id"]] = (study, a.get("name") or a["id"])
    out: Dict[str, Dict[str, dict]] = defaultdict(dict)
    for note in notes:
        if note["analysis_id"] not in name:
            continue
        study, analysis = name[note["analysis_id"]]
        for target, keep in (note.get("note") or {}).items():
            if keep is True:
                row = out[target].setdefault(study["id"], {
                    "pmid": study.get("pmid") or study["id"], "title": study.get("name"), "year": study.get("year"),
                    "authors": study.get("authors"), "journal": study.get("publication"),
                    "source": (study.get("metadata") or {}).get("fulltext_source"), "analyses": []})
                row["analyses"].append(analysis)
    return {t: sorted(rows.values(), key=lambda r: (r.get("year") or 0, r["title"] or "")) for t, rows in out.items()}


def exclusion_reasons(rv: ledger.Review, stage: str) -> List[dict]:
    """Why studies were excluded at a screening stage: failed criteria counts, most common first.

    A study can fail more than one criterion. In combined mode (select_analyses: true), a study can
    meet every full-text criterion yet be excluded because none of its analyses matched a target.
    """
    crit_texts = rv.criteria[stage]["criteria"]
    counts: Counter = Counter()
    no_criterion = 0
    for rec in rv.valid_decisions(stage).values():
        if rec.get("decision") != "exclude":
            continue
        failed = [k for k, v in (rec.get("criteria") or {}).items()
                  if (k.lstrip("G")[:1] == "I" and v == "not_met") or (k.lstrip("G")[:1] == "E" and v == "met")]
        if failed:
            counts.update(failed)
        else:
            no_criterion += 1
    rows = [{"id": k, "text": crit_texts.get(k, k), "n": n} for k, n in counts.most_common()]
    if no_criterion:
        label = "No eligible analysis matched a meta-analysis" if stage == "fulltext" else "Excluded without a specific criterion"
        rows.append({"id": None, "text": label, "n": no_criterion})
    rows.sort(key=lambda r: -r["n"])
    return rows


def judge_model(agent: str) -> str:
    """The judge's model, from the agent string <harness>/<model>/effort-<level>/<transport>.
    Model names may contain "/" (vLLM serves Qwen/Qwen3-Coder-30B-A3B-Instruct; hosted routers
    use qwen/qwen3-coder), so the model is everything between the harness and the effort."""
    parts = agent.split("/")
    if len(parts) < 2:
        return agent
    end = next((i for i, p in enumerate(parts) if i > 1 and p.startswith("effort-")), 2)
    return "/".join(parts[1:end])


def build(review: Path, map_kind: str = "corrected", template: Optional[str] = None) -> dict:
    rv = ledger.Review(review)
    status = ledger.cmd_status(rv)
    meta_root = review / "results" / "meta"
    studies_by_target = included(review)
    spec_targets = {t["name"]: t for t in (rv.spec.get("selection") or {}).get("targets") or []}
    targets = []
    boilerplate = None
    for name in rv.criteria["selection"]["payload"]["targets"]:
        folder = meta_root / name
        summary = json.loads((folder / "summary.json").read_text()) if (folder / "summary.json").exists() else {}
        # Only clusters whose peak is significant: NiMARE's table also lists ones below it.
        stats = map_stats(folder)
        if boilerplate is None and (folder / "boilerplate.txt").exists():
            boilerplate = (folder / "boilerplate.txt").read_text().strip()
        targets.append({
            "name": name, "description": (spec_targets.get(name) or {}).get("description"),
            "studies": summary.get("studies"), "analyses": summary.get("analyses"),
            "estimator": summary.get("estimator"), "corrector": summary.get("corrector"),
            "unknown_space": (summary.get("unknown_space") or {}),
            "map": stats, "clusters": [c for c in clusters(folder / CLUSTERS)
                                       if stats.get("min_z") is not None and abs(c["peak"]) >= stats["min_z"]],
            "included": studies_by_target.get(name, []),
            "corrected": b64_file(folder / CORRECTED), "uncorrected": b64_file(folder / UNCORRECTED),
        })
    decisions = {s: Counter(r.get("agent") or "?" for r in rv.valid_decisions(s).values()) for s in ledger.STAGES}
    records = ledger.text_records(rv.spec)
    judged_from = Counter(rv.fulltext_index.get(k[0], {}).get("source") == "neurostore"
                          for k in rv.valid_decisions("fulltext")) if records else Counter()
    protocol = status.get("protocol") or {}
    return {
        "name": rv.spec.get("name") or review.name, "objective": rv.spec.get("objective"),
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "protocol": {k: protocol.get(k) for k in ("version", "amendments", "registered", "matches_live")},
        "judges": {s: sorted({judge_model(a) for a in c}) for s, c in decisions.items() if c},
        "status": {k: status.get(k) for k in ("identification", "abstract_screening", "fulltext_retrieval",
                                               "fulltext_screening", "extraction", "selection")},
        "exclusions": {s: exclusion_reasons(rv, s) for s in ("abstract", "fulltext")},
        "records_mode": records,
        "judged_from_record": judged_from.get(True, 0), "judged_from_article": judged_from.get(False, 0),
        "search": {k: (rv.spec.get("search") or {}).get(k) for k in ("query", "date_from", "date_to")},
        "neurostore_search": "neurostore" in (rv.spec.get("search") or {}),
        "criteria": {s: rv.criteria[s]["criteria"] for s in ("abstract", "fulltext")},
        "selection": {"global": rv.criteria["selection"]["criteria"],
                      "targets": {t: v["criteria"] for t, v in rv.criteria["selection"]["payload"]["targets"].items()}},
        "map_kind": map_kind, "targets": targets, "boilerplate": boilerplate,
        "template": template if template is not None else template_b64(),
    }


LOCAL_HEAD = ('<!doctype html>\n<html lang="en">\n<meta charset="utf-8">\n'
              '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n')


def render(data: dict, artifact: bool = False) -> str:
    """The page. As an artifact it is the fragment the Artifact tool wraps in its own document;
    as a file it carries the doctype, charset and viewport itself."""
    page = TEMPLATE.read_text()
    # The data sit in a JSON script block; "</" is escaped so no value can close it.
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    title = html.escape(f"{data['name']} results")
    page = page.replace("__TITLE__", title).replace("__REPORT_DATA__", blob)
    return page if artifact else LOCAL_HEAD + page


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("review_dir", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--map", choices=("corrected", "uncorrected"), default="corrected",
                    help="the map shown first (both are in the page)")
    ap.add_argument("--artifact", action="store_true",
                    help="write the page as a Claude artifact fragment (results/report_artifact.html), "
                         "for the Artifact tool, which adds the document around it")
    args = ap.parse_args(argv)
    review = args.review_dir.resolve()
    try:
        data = build(review, args.map)
    except ledger.LedgerError as exc:
        print(f"REPORT ERROR: {exc}", file=sys.stderr)
        return 1
    out = args.out or review / "results" / ("report_artifact.html" if args.artifact else "report.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(data, artifact=args.artifact), encoding="utf-8")
    missing = [t["name"] for t in data["targets"] if not t["corrected"]]
    print(json.dumps({"written": str(out), "bytes": out.stat().st_size, "targets": len(data["targets"]),
                      "targets_without_maps": missing}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
