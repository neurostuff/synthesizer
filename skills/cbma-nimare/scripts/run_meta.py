"""Coordinate-based meta-analysis of an exported NiMADS studyset, one per target.

    pip install nimare
    python run_meta.py REVIEW_DIR [--targets working_memory ...]
                                  [--estimator mkdadensity|ale|kda] [--corrector fdr|montecarlo|bonferroni]
                                  [--unknown-space mni|exclude] [--output-dir results/meta]

Reads results/nimads/studyset.json and annotation.json (written by
`ledger.py export`) and writes results/meta/<target>/ with NiMARE's maps and a
summary.json per target. Estimator and corrector default to review.yaml `meta:`.
It then rewrites results/compose/project.json, the review as a Compose project, to say
which maps were fitted.

Points whose coordinate space is unknown (null in the export) need a stated policy, recorded in
every summary.json. NiMARE itself labels them "UNKNOWN", leaves them untransformed and relabels
them as the dataset's space (MNI), so before this option every run fitted them as MNI without
saying so:
    mni      fit them as MNI (the default: the same maps as before, now stated)
    exclude  leave every analysis with an unknown-space point out of the fit
review.yaml `meta: unknown_space:` sets the default.
"""

from __future__ import annotations

import argparse
from collections import Counter
import copy
import json
import sys
from pathlib import Path

UNKNOWN_SPACE = ("mni", "exclude")


def only_analyses(studyset_data: dict, ids: list) -> dict:
    """The studyset holding exactly these analyses, built without Studyset.slice().

    slice() depends on the NiMARE version: 0.16 parses "<pmid>-<analysis>" ids as full
    "<study>-<analysis>" ids and keeps nothing, and 0.21 keeps every analysis of the named
    studies (6 ids gave 13 analyses on a real export). Filtering the dict first works on both."""
    keep = set(ids)
    data = copy.deepcopy(studyset_data)
    for study in data.get("studies", []):
        study["analyses"] = [a for a in study.get("analyses", []) if a["id"] in keep]
    data["studies"] = [s for s in data.get("studies", []) if s["analyses"]]
    return data


def apply_unknown_space(studyset_data: dict, ids: list, policy: str):
    """Resolve unknown point spaces for one target's analyses, explicitly.

    Returns (studyset copy, analysis ids to fit, report). With "mni", every unknown-space point
    is labelled MNI; with "exclude", an analysis holding any unknown-space point is dropped.
    NiMARE takes an analysis's space from its first point, so analyses whose points mix spaces
    are counted too: call normalize_mixed_spaces() before Studyset.to_dataset() so mixed-space
    TAL points are converted per point rather than inheriting the first point's space."""
    if policy not in UNKNOWN_SPACE:
        raise ValueError(f"unknown-space policy must be one of {UNKNOWN_SPACE}")
    data = copy.deepcopy(studyset_data)
    wanted = set(ids)
    keep, report = [], {"policy": policy, "analyses_with_unknown_space": 0, "points_with_unknown_space": 0,
                        "studies_with_unknown_space": 0, "analyses_excluded": 0, "analyses_mixed_space": 0,
                        "analysis_ids_with_unknown_space": []}
    studies_hit = set()
    for study in data.get("studies", []):
        for analysis in study.get("analyses", []):
            if analysis["id"] not in wanted:
                continue
            points = analysis.get("points") or []
            unknown = [p for p in points if not p.get("space")]
            if len({p.get("space") or None for p in points}) > 1:
                report["analyses_mixed_space"] += 1
            if unknown:
                report["analyses_with_unknown_space"] += 1
                report["points_with_unknown_space"] += len(unknown)
                report["analysis_ids_with_unknown_space"].append(analysis["id"])
                studies_hit.add(study["id"])
                if policy == "exclude":
                    report["analyses_excluded"] += 1
                    continue
                for point in unknown:
                    point["space"] = "MNI"
            keep.append(analysis["id"])
    report["studies_with_unknown_space"] = len(studies_hit)
    return data, keep, report


def normalize_mixed_spaces(studyset_data: dict, ids: list, tal2mni_fn):
    """Convert TAL points inside mixed MNI+TAL analyses to MNI per point.

    NiMARE's Studyset.to_dataset() sets an analysis's space from its first point only, which
    would either leave later TAL points unconverted or convert MNI points as if they were TAL.
    Normalizing mixed analyses to homogeneous MNI before to_dataset() prevents silent coordinate
    corruption while leaving pure-TAL analyses for NiMARE's standard conversion."""
    data = copy.deepcopy(studyset_data)
    wanted = set(ids)
    converted_points = 0
    for study in data.get("studies", []):
        for analysis in study.get("analyses", []):
            if analysis["id"] not in wanted:
                continue
            points = analysis.get("points") or []
            spaces = {p.get("space") for p in points if p.get("space")}
            if not ({"TAL", "MNI"} <= spaces):
                continue
            tal_points = [p for p in points if p.get("space") == "TAL"]
            coords = [p["coordinates"] for p in tal_points]
            mni_coords = tal2mni_fn(coords)
            for point, xyz in zip(tal_points, mni_coords):
                point["coordinates"] = [round(float(v), 4) for v in xyz]
                point["space"] = "MNI"
                converted_points += 1
    return data, converted_points


def target_stats(studyset_data: dict, ids: list) -> dict:
    """Compute per-target study count, maximum analyses per study, and analysis space counts."""
    wanted = set(ids)
    study_of = {}
    spaces = Counter()
    for study in studyset_data.get("studies", []):
        for analysis in study.get("analyses", []):
            aid = analysis["id"]
            study_of[aid] = study["id"]
            if aid not in wanted:
                continue
            pts = {p.get("space") for p in (analysis.get("points") or []) if p.get("space")}
            if len(pts) > 1:
                spaces["mixed"] += 1
            elif len(pts) == 1:
                spaces[next(iter(pts))] += 1
            else:
                spaces["unknown"] += 1
    per_study = Counter(study_of.get(i, i.split("-", 1)[0]) for i in ids)
    return {
        "studies": len(per_study),
        "max_analyses_per_study": max(per_study.values(), default=0),
        "spaces": dict(spaces),
    }


def merge_summary(meta_root: Path, updated: dict, partial: bool) -> dict:
    """Write meta_root/summary.json, preserving untouched targets on partial --targets runs."""
    meta_root.mkdir(parents=True, exist_ok=True)
    summary_path = meta_root / "summary.json"
    merged = {}
    if partial and summary_path.exists():
        try:
            existing = json.loads(summary_path.read_text())
            if isinstance(existing, dict):
                merged.update(existing)
        except json.JSONDecodeError:
            pass
    merged.update(updated)
    summary_path.write_text(json.dumps(merged, indent=1))
    return merged


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("review_dir", type=Path)
    ap.add_argument("--targets", nargs="*")
    ap.add_argument("--estimator")
    ap.add_argument("--corrector")
    ap.add_argument("--min-studies", type=int, default=10,
                    help="skip targets with fewer included studies (CBMA is unstable below ~10-17)")
    ap.add_argument("--unknown-space", choices=UNKNOWN_SPACE,
                    help="unknown-space points: fit as MNI, or exclude their analyses (default: review.yaml "
                         "meta.unknown_space, else mni)")
    ap.add_argument("--output-dir", type=Path, default=Path("results/meta"),
                    help="where maps go, relative to REVIEW_DIR (default results/meta)")
    args = ap.parse_args(argv)

    try:
        from nimare.correct import FDRCorrector, FWECorrector
        from nimare.meta.cbma import ALE, KDA, MKDADensity
        from nimare.nimads import Studyset
        from nimare.utils import tal2mni
        from nimare.workflows import CBMAWorkflow
        import numpy as np
    except ImportError:
        print("NiMARE is required for this stage: pip install nimare", file=sys.stderr)
        return 1

    spec_meta = {}
    spec_path = args.review_dir / "review.yaml"
    if spec_path.exists():
        import yaml  # type: ignore
        spec_meta = (yaml.safe_load(spec_path.read_text()) or {}).get("meta") or {}
    estimator_name = args.estimator or spec_meta.get("estimator", "mkdadensity")
    corrector_name = args.corrector or spec_meta.get("corrector", "fdr")
    estimator_args = spec_meta.get("estimator_args") or {}
    corrector_args = spec_meta.get("corrector_args") or {}
    unknown_space = args.unknown_space or spec_meta.get("unknown_space", "mni")
    if unknown_space not in UNKNOWN_SPACE:
        print(f"review.yaml meta.unknown_space must be one of {UNKNOWN_SPACE}", file=sys.stderr)
        return 1
    meta_root = args.output_dir if args.output_dir.is_absolute() else args.review_dir / args.output_dir

    nimads = args.review_dir / "results" / "nimads"
    studyset_data = json.loads((nimads / "studyset.json").read_text())
    annotation = json.loads((nimads / "annotation.json").read_text())
    targets = args.targets or list(annotation["note_keys"])

    estimators = {"mkdadensity": MKDADensity, "ale": ALE, "kda": KDA}
    if estimator_name not in estimators:
        print(f"unknown estimator {estimator_name}", file=sys.stderr)
        return 1

    def corrector():
        if corrector_name == "fdr":
            return FDRCorrector(**corrector_args)
        if corrector_name in ("montecarlo", "bonferroni"):
            return FWECorrector(method=corrector_name, **corrector_args)
        raise SystemExit(f"unknown corrector {corrector_name}")

    def _tal2mni(coords):
        return tal2mni(np.asarray(coords, dtype=float))

    summary = {}
    for target in targets:
        selected = [n["analysis_id"] for n in annotation["notes"] if n["note"].get(target) is True]
        target_data, ids, space_report = apply_unknown_space(studyset_data, selected, unknown_space)
        stats = target_stats(target_data, ids)
        n_studies = stats["studies"]
        out_dir = meta_root / target
        out_dir.mkdir(parents=True, exist_ok=True)
        info = {"target": target, "analyses": len(ids), "studies": n_studies,
                "max_analyses_per_study": stats["max_analyses_per_study"],
                "spaces": stats["spaces"],
                "selected_analyses": len(selected),
                "estimator": estimator_name, "corrector": corrector_name, "unknown_space": space_report}
        if n_studies < args.min_studies:
            info["skipped"] = f"only {n_studies} studies (< --min-studies {args.min_studies})"
            print(json.dumps(info))
            summary[target] = info
            (out_dir / "summary.json").write_text(json.dumps(info, indent=1))
            continue
        target_data, converted_tal = normalize_mixed_spaces(target_data, ids, _tal2mni)
        if converted_tal:
            space_report["points_converted_from_mixed_tal"] = converted_tal
        dataset = Studyset(only_analyses(target_data, ids)).to_dataset()
        if len(dataset.ids) != len(ids):
            print(f"{target}: the dataset holds {len(dataset.ids)} analyses, {len(ids)} were selected; "
                  "not fitting", file=sys.stderr)
            return 1
        workflow = CBMAWorkflow(estimator=estimators[estimator_name](**estimator_args), corrector=corrector(),
                                diagnostics="focuscounter", output_dir=str(out_dir))
        workflow.fit(dataset)
        info["output_dir"] = str(out_dir)
        info["dataset_ids"] = len(dataset.ids)
        (out_dir / "summary.json").write_text(json.dumps(info, indent=1))
        summary[target] = info
        print(json.dumps(info))
    merge_summary(meta_root, summary, partial=bool(args.targets))
    if meta_root.resolve() == (args.review_dir / "results" / "meta").resolve():
        print(json.dumps({"compose_project": refresh_compose_project(args.review_dir)}))
    return 0


def refresh_compose_project(review_dir: Path) -> dict:
    """Bring results/compose/project.json up to date with the maps just fitted (ledger.py
    writes it at export). Best effort: the maps are made whatever happens here."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cbma-review" / "scripts"))
        import ledger  # type: ignore
        return ledger.write_compose_project(review_dir)
    except Exception as exc:  # noqa: BLE001
        return {"written": False, "why": f"{type(exc).__name__}: {exc}"}


if __name__ == "__main__":
    sys.exit(main())
