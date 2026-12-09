"""Review a pilot's decisions with the user, and turn the disagreements into criteria edits.

    python pilot.py sheet   REVIEW --stage abstract|fulltext|selection [--excludes N] [--seed S]
    python pilot.py record  REVIEW --stage STAGE --pmid PMID [--analysis ID --target NAME]
                                   --verdict agree|disagree [--criterion ID ...] [--note "..."]
    python pilot.py summary REVIEW
    python pilot.py flag-parse   REVIEW --pmid PMID --issue merged|split|contrast|missing|coordinates|features|other
                                        [--analysis ID ...] [--note "..."]     (--issue none withdraws)
    python pilot.py parse-report REVIEW     # every flag, for NeuroStore or for the record
    python pilot.py general REVIEW --note "..."     # general feedback (an empty note clears it)

The review page (review_page.py) is the usual way to do this: the user reads and judges the
decisions there, and their verdicts land in the same feedback file. `sheet` and `record` are the
fallback when no browser can be opened.

A pilot judges a small set (`run_stage.py --limit N`) before the full run. Criteria rarely
survive first contact with real papers, and an amendment after a pilot re-opens only the
pilot's decisions, so this is where editing them is cheap.

`sheet` writes REVIEW/pilot/sheet_<stage>.md: every current decision of the stage, with its
reason, its criteria and, at full text, its quoted evidence. At the abstract stage it shows every
include and uncertain, and a random sample of excludes (10 by default): without known studies,
recall cannot be measured, so the excludes are checked for studies dropped wrongly.

`record` appends the user's verdict on one decision to REVIEW/pilot/feedback.jsonl, with the
criteria the user says were misapplied and their words. It never changes a decision: only the
judges and the ledger decide, and a disagreement becomes a protocol amendment.

`general` records the user's general feedback: what no single decision or criterion carries,
such as "the population rule feels too strict overall". It goes to
REVIEW/pilot/general_feedback.jsonl, the latest under the current protocol version counts, and
`summary` reports it. Like a verdict, it never changes a decision.

`summary` counts agreement per stage and groups the disagreements by criterion, so the agent can
propose one edit per criterion. Feedback made under an earlier protocol version is reported as
stale: the decision it judged has been re-opened since.

`flag-parse` records that a study's analyses were parsed wrongly, whoever parsed them: NeuroStore
(extraction.neurostore), a records folder, or the review's own judges. A verdict says a judge
decided wrongly from what it read; a parse flag says what it read was wrong, which no criteria
edit fixes. Flags go to REVIEW/pilot/parse_flags.jsonl, never change a decision, and record which
parse they are about, so a flag on a parse since replaced reads as `reparsed`. The review page
writes the same rows. What follows from a flag (cbma-review, After the review):
- parsed by NeuroStore: the user may have the study reparsed from its article
  (extraction.neurostore.reparse, an amendment), and `parse-report` collects the flags for
  NeuroStore;
- parsed by the judges: the agent asks the user what is wrong, for an extraction instruction.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger  # noqa: E402

STAGES = ("abstract", "fulltext", "selection")


def feedback_path(rv: "ledger.Review") -> Path:
    return rv.root / "pilot" / "feedback.jsonl"


def _states(criteria: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in (criteria or {}).items())


def _sample_excludes(rows: List[dict], n: int, seed: int) -> List[dict]:
    excludes = [r for r in rows if r["decision"] == "exclude"]
    if len(excludes) <= n:
        return excludes
    return sorted(random.Random(seed).sample(excludes, n), key=lambda r: int(r["pmid"]))


def cmd_sheet(rv: "ledger.Review", stage: str, excludes: int = 10, seed: int = 0) -> dict:
    dec = rv.valid_decisions(stage)
    out = [f"# Pilot review: {stage}", ""]
    crit = rv.criteria[stage]
    if stage == "selection":
        g = crit["payload"]["global"]
        out += ["Global criteria: " + "; ".join(f"{k}: {v}" for k, v in g.items()), ""]
        for name, t in crit["payload"]["targets"].items():
            out += [f"Target `{name}`: {t.get('description') or ''}. "
                    + "; ".join(f"{k}: {v}" for k, v in t["criteria"].items()), ""]
    else:
        out += ["Criteria: " + "; ".join(f"{k}: {v}" for k, v in crit["criteria"].items()), ""]
    shown = 0
    if stage == "selection":
        by_pmid = defaultdict(list)
        for (pmid, aid, target), r in dec.items():
            by_pmid[pmid].append(r)
        for pmid in sorted(by_pmid, key=int):
            a = rv.analyses(pmid) or {"analyses": []}
            names = {x["analysis_id"]: x.get("name") or x.get("table_label") for x in a["analyses"]}
            out += [f"## {pmid}: {rv.records.get(pmid, {}).get('title', '')}", ""]
            for r in sorted(by_pmid[pmid], key=lambda r: (r["analysis_id"], r["target"])):
                mark = "INCLUDE" if r["include"] else "exclude"
                out.append(f"- `{r['analysis_id']}` ({names.get(r['analysis_id'], '?')}) x `{r['target']}`: "
                           f"**{mark}**. {r.get('reason', '')}")
                shown += 1
            out.append("")
        counts = Counter("include" if r["include"] else "exclude" for r in dec.values())
    else:
        rows = sorted(dec.values(), key=lambda r: int(r["pmid"]))
        counts = Counter(r["decision"] for r in rows)
        if stage == "abstract":
            sampled = _sample_excludes(rows, excludes, seed)
            # The most informative first: uncertain decisions show where a criterion is ambiguous,
            # sampled excludes show wrongly dropped studies, and includes go on to full text anyway.
            rows = ([r for r in rows if r["decision"] == "uncertain"] + sampled
                    + [r for r in rows if r["decision"] == "include"])
            out += [f"Order: {counts['uncertain']} uncertain, then {len(sampled)} of {counts['exclude']} excludes "
                    f"(random sample, seed {seed}), then {counts['include']} includes. Check the excludes for "
                    "studies that belong.", ""]
        verdicts = _latest_verdicts(rv, stage)
        for r in rows:
            rec = rv.records.get(r["pmid"], {})
            crit_states = r.get("criteria") or {}
            deciding = [f"{k} {v}" for k, v in crit_states.items()
                        if (k.startswith("I") and v != "met") or (k.startswith("E") and v == "met")]
            out += [f"## {r['pmid']}: {rec.get('title', '')}", "",
                    f"**{r['decision']}**" + (f" (deciding: {', '.join(deciding)})" if deciding else "")
                    + f". {r.get('reason', '')}", "", f"Criteria: {_states(crit_states)}"]
            v = verdicts.get(r["pmid"])
            if v:
                out.append(f"Your verdict: **{v['verdict']}**" + (f" ({', '.join(v['criteria'])})" if v["criteria"] else "")
                           + (f". {v['note']}" if v.get("note") else ""))
            for e in r.get("evidence") or []:
                if isinstance(e, dict):
                    out.append(f"> {e.get('criterion')}: \"{e.get('quote')}\"")
            abstract = (rec.get("abstract") or "").strip()
            meta = ", ".join(str(x) for x in (rec.get("journal"), rec.get("year")) if x)
            out += ["", f"*{meta}*" if meta else "", "", abstract or "_No abstract._", ""]
            shown += 1
    path = rv.root / "pilot" / f"sheet_{stage}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n")
    return {"stage": stage, "decisions": sum(counts.values()), "by_decision": dict(counts), "shown": shown,
            "sheet": str(path)}


def _latest_verdicts(rv: "ledger.Review", stage: str) -> dict:
    """The user's latest verdict per study at a screening stage, under the current criteria."""
    current = rv.accepted_criteria_hashes(stage)
    out = {}
    for r in ledger.read_jsonl(feedback_path(rv)):
        if r["stage"] == stage and r["criteria_hash"] in current:
            out[r["pmid"]] = r
    return out


def _current(rv: "ledger.Review", stage: str, pmid: str, analysis: Optional[str], target: Optional[str]):
    key = (pmid, analysis, target) if stage == "selection" else (pmid,)
    return rv.valid_decisions(stage).get(key)


def verdict_row(rec: Optional[dict], stage: str, pmid: str, verdict: str, criteria: List[str],
                note: Optional[str], analysis: Optional[str] = None, target: Optional[str] = None,
                via: str = "agent") -> dict:
    """The feedback row for one verdict on one current decision, validated. `via` says who typed it:
    "agent" (pilot.py record, the agent transcribing the user's words) or "page" (the user, in the
    review page)."""
    if verdict not in ("agree", "disagree"):
        raise ledger.LedgerError("a verdict is agree or disagree")
    if stage == "selection" and not (analysis and target):
        raise ledger.LedgerError("a selection verdict names the --analysis and the --target")
    if rec is None:
        raise ledger.LedgerError(f"no current {stage} decision for {pmid}"
                                 + (f" {analysis} x {target}" if stage == "selection" else ""))
    known = set(rec.get("criteria") or {})
    unknown = [c for c in criteria if c not in known]
    if unknown:
        raise ledger.LedgerError(f"unknown criteria {unknown}; this decision has {sorted(known)}")
    # An analysis x target verdict says what the user wants by itself: the other side of in or out.
    # A screening disagreement names what the judge got wrong, so the findings can group it.
    if verdict == "disagree" and stage != "selection" and not (criteria or note):
        raise ledger.LedgerError("a disagreement needs --criterion or --note: what the judge got wrong")
    # A combined-mode study excluded only for having no analysis selected was screened in by the
    # judge: the user's verdict on its screening is about that decision.
    judged = (("include" if rec["include"] else "exclude") if stage == "selection"
              else rec.get("judged_decision", "include") if rec.get("no_eligible_analysis") else rec["decision"])
    return {"stage": stage, "pmid": pmid, "analysis_id": analysis, "target": target, "verdict": verdict,
            "criteria": criteria, "note": note, "judged": judged,
            "criteria_hash": rec["criteria_hash"], "protocol_version": rec.get("protocol_version"),
            "recorded_at": ledger.now(), "via": via}


def implied_decision(stage: str, judged: str) -> str:
    """What the user's disagreement says the decision should have been."""
    if stage == "selection":
        return "exclude" if judged == "include" else "include"
    return {"include": "exclude", "exclude": "include", "uncertain": "exclude",
            "incomplete": "the text is complete; judge it"}.get(judged, f"not {judged}")


def cmd_record(rv: "ledger.Review", stage: str, pmid: str, verdict: str, criteria: List[str],
               note: Optional[str], analysis: Optional[str] = None, target: Optional[str] = None) -> dict:
    row = verdict_row(_current(rv, stage, pmid, analysis, target), stage, pmid, verdict, criteria, note,
                      analysis, target)
    ledger.append_jsonl(feedback_path(rv), [row])
    return row


def _criteria_text(rv: "ledger.Review", stage: str) -> dict:
    if stage != "selection":
        return rv.criteria[stage]["criteria"]
    payload = rv.criteria["selection"]["payload"]
    return {"global": payload["global"], "targets": {n: t["criteria"] for n, t in payload["targets"].items()}}


def general_path(rv: "ledger.Review") -> Path:
    return rv.root / "pilot" / "general_feedback.jsonl"


def current_protocol_version(rv: "ledger.Review") -> Optional[int]:
    return len(list((rv.root / "protocol").glob("v*.json"))) or None


def general_feedback(rv: "ledger.Review") -> Optional[str]:
    """The user's latest general feedback under the current protocol version. Feedback written
    before an amendment is about the criteria that amendment replaced, so it is left out."""
    version, note = current_protocol_version(rv), None
    for r in ledger.read_jsonl(general_path(rv)):
        if r.get("protocol_version") == version:
            note = r.get("note")
    return note


def cmd_general(rv: "ledger.Review", note: Optional[str], via: str = "cli") -> dict:
    row = {"note": (note or "").strip() or None, "protocol_version": current_protocol_version(rv),
           "recorded_at": ledger.now(), "via": via}
    ledger.append_jsonl(general_path(rv), [row])
    return row


def notes_path(rv: "ledger.Review") -> Path:
    return rv.root / "pilot" / "criterion_notes.jsonl"


def criterion_notes(rv: "ledger.Review") -> dict:
    """The user's latest note on each criterion, per stage: what the criterion should say. Notes
    made under earlier criteria are left out, as stale verdicts are."""
    out: dict = {}
    for r in ledger.read_jsonl(notes_path(rv)):
        if r["criteria_hash"] not in rv.accepted_criteria_hashes(r["stage"]):
            continue
        if r.get("note"):
            out.setdefault(r["stage"], {})[r["criterion"]] = r["note"]
        else:
            out.get(r["stage"], {}).pop(r["criterion"], None)
    return {k: v for k, v in out.items() if v}


# --------------------------------------------------------------------------- #
# Parse flags
# --------------------------------------------------------------------------- #

PARSE_ISSUES = {
    "merged": "analyses merged that the paper reports separately",
    "split": "one analysis split into several",
    "contrast": "an analysis's contrast, direction or group is wrong",
    "missing": "an analysis the paper reports is missing",
    "coordinates": "coordinates are wrong, missing or extra",
    "features": "NeuroStore's extracted features are wrong",
    "other": "something else",
}


def parse_flags_path(rv: "ledger.Review") -> Path:
    return rv.root / "pilot" / "parse_flags.jsonl"


def parse_origin(rv: "ledger.Review", pmid: str) -> Optional[dict]:
    """Who parsed a study's analyses, and which parse this is: NeuroStore, a records folder, or judges."""
    a = rv.analyses(pmid)
    if a is None:
        return None
    src = (a.get("source") or {}).get("path") or ""
    if a.get("batch_id") == "import":
        by = "neurostore" if "neurostore" in (rv.spec.get("extraction") or {}) else "records"
    else:
        by = "judges"
    origin = {"parsed_by": by, "agent": a.get("agent"), "batch_id": a.get("batch_id"),
              "parse_sha": ledger.sha([x.get("analysis_id") for x in a["analyses"]]
                                      + [[p["xyz"] for p in x["points"]] for x in a["analyses"]])}
    if by == "neurostore":
        snap = rv.root / "neurostore" / "analyses.json"
        rec = (json.loads(snap.read_text()).get("studies") or {}).get(pmid, {}) if snap.exists() else {}
        origin["neurostore"] = {k: rec.get(k) for k in ("base_study_id", "version_id", "source")}
    elif src:
        origin["records_file"] = src
    return origin


def flag_row(rv: "ledger.Review", pmid: str, issue: Optional[str], analyses: List[str], note: Optional[str],
             via: str = "agent") -> dict:
    pmid = str(pmid)
    origin = parse_origin(rv, pmid)
    if origin is None:
        raise ledger.LedgerError(f"{pmid} has no parsed analyses to flag")
    if issue is not None and issue not in PARSE_ISSUES:
        raise ledger.LedgerError(f"issue must be one of {sorted(PARSE_ISSUES)}, or none to withdraw")
    ids = {x["analysis_id"] for x in rv.analyses(pmid)["analyses"]}
    unknown = sorted(set(analyses) - ids)
    if unknown:
        raise ledger.LedgerError(f"{pmid} has no analysis {unknown}")
    return {"pmid": pmid, "issue": issue, "analysis_ids": sorted(set(analyses)), "note": note, **origin,
            "recorded_at": ledger.now(), "via": via}


def cmd_flag_parse(rv: "ledger.Review", pmid: str, issue: Optional[str], analyses: List[str],
                   note: Optional[str], via: str = "agent") -> dict:
    row = flag_row(rv, pmid, None if issue == "none" else issue, analyses, note, via)
    ledger.append_jsonl(parse_flags_path(rv), [row])
    return row


def parse_flags(rv: "ledger.Review") -> dict:
    """The latest flag per study, withdrawn ones left out. `current` is false once the study has
    been parsed again: the flag is about a parse the review no longer uses."""
    latest = {}
    for r in ledger.read_jsonl(parse_flags_path(rv)):
        latest[r["pmid"]] = r
    out = {}
    for pmid, r in latest.items():
        if r.get("issue") is None:
            continue
        now = parse_origin(rv, pmid)
        out[pmid] = dict(r, current=bool(now) and now.get("parse_sha") == r.get("parse_sha"),
                         now_parsed_by=(now or {}).get("parsed_by"))
    return out


def article_route(rv: "ledger.Review", pmid: str) -> dict:
    """Whether a reparse could read the study's article: it needs PMC open access, or a file the
    user supplies in a local folder (fulltext.sources)."""
    pmcid = rv.records.get(pmid, {}).get("pmcid")
    local = [s.get("name") or s.get("path") for s in (rv.spec.get("fulltext") or {}).get("sources") or []
             if isinstance(s, dict) and s.get("type") == "local"]
    return {"pmcid": pmcid, "local_sources": local}


def cmd_parse_report(rv: "ledger.Review") -> dict:
    """Every current flag, written to results/parse_report.json and .md: what was flagged, NeuroStore's
    ids for it, and, once a study has been reparsed, the judges' parse beside NeuroStore's."""
    flags = parse_flags(rv)
    snap_path = rv.root / "neurostore" / "analyses.json"
    snap = (json.loads(snap_path.read_text()).get("studies") or {}) if snap_path.exists() else {}
    rows = []
    for pmid, f in sorted(flags.items(), key=lambda kv: int(kv[0])):
        r = rv.records.get(pmid, {})
        row = {"pmid": pmid, "title": r.get("title"), "doi": r.get("doi"), "pmcid": r.get("pmcid"),
               "issue": f["issue"], "issue_text": PARSE_ISSUES[f["issue"]], "note": f.get("note"),
               "parsed_by": f["parsed_by"], "flagged_at": f["recorded_at"], "flagged_analyses": f["analysis_ids"]}
        ns = snap.get(pmid)
        if f["parsed_by"] == "neurostore" and ns:
            row["neurostore"] = {"base_study_id": ns.get("base_study_id"), "version_id": ns.get("version_id"),
                                 "source": ns.get("source"),
                                 "analyses": [{"id": a.get("neurostore_id"), "name": a.get("name"),
                                               "table": a.get("table_label"), "peaks": len(a.get("points") or []),
                                               "flagged": f"{pmid}-{a.get('neurostore_id')}" in f["analysis_ids"]}
                                              for a in ns.get("analyses") or []]}
        now = rv.analyses(pmid)
        if not f["current"] and now is not None:
            row["reparsed_by"] = f["now_parsed_by"]
            row["reparse"] = [{"name": x.get("name"), "table": x.get("table_label"), "peaks": x.get("n_points"),
                               "coordinates": [p["xyz"] for p in x["points"]]} for x in now["analyses"]]
        rows.append(row)
    out = rv.root / "results"
    ledger.write_json(out / "parse_report.json", {"review": rv.spec.get("name") or rv.root.name,
                                                 "generated_at": ledger.now(), "flags": rows})
    md = [f"# Parse flags: {rv.spec.get('name') or rv.root.name}", ""]
    for row in rows:
        md += [f"## {row['pmid']}: {row['title'] or ''}", "",
               f"- Issue: {row['issue_text']}" + (f". {row['note']}" if row.get("note") else ""),
               f"- Parsed by: {row['parsed_by']}"]
        if row.get("neurostore"):
            n = row["neurostore"]
            md.append(f"- NeuroStore: base study {n['base_study_id']}, version {n['version_id']} ({n['source']})")
            md += [f"  - {'FLAGGED ' if a['flagged'] else ''}{a['id']}: {a['name']} ({a['peaks']} peaks, table {a['table']})"
                   for a in n["analyses"]]
        if row.get("reparse"):
            md.append(f"- Reparsed by {row['reparsed_by']}:")
            md += [f"  - {a['name']} ({a['peaks']} peaks, table {a['table']})" for a in row["reparse"]]
        md.append("")
    (out / "parse_report.md").write_text("\n".join(md) + "\n")
    return {"flags": len(rows), "neurostore": sum(r["parsed_by"] == "neurostore" for r in rows),
            "reparsed": sum(bool(r.get("reparse")) for r in rows),
            "written": [str(out / "parse_report.json"), str(out / "parse_report.md")]}


def cmd_summary(rv: "ledger.Review") -> dict:
    latest = {}
    for r in ledger.read_jsonl(feedback_path(rv)):
        latest[(r["stage"], r["pmid"], r.get("analysis_id"), r.get("target"))] = r
    report = {}
    for stage in STAGES:
        current = rv.accepted_criteria_hashes(stage)
        rows = [r for k, r in latest.items() if k[0] == stage]
        live = [r for r in rows if r["criteria_hash"] in current]
        stale = [r for r in rows if r["criteria_hash"] not in current]
        if not rows:
            continue
        agree = sum(r["verdict"] == "agree" for r in live)
        by_criterion = defaultdict(list)
        for r in live:
            if r["verdict"] == "disagree":
                for c in r["criteria"] or ["unspecified"]:
                    by_criterion[c].append({k: r.get(k) for k in ("pmid", "analysis_id", "target", "judged", "note")})
        entry = {"reviewed": len(live), "agree": agree, "disagree": len(live) - agree,
                 "agreement": round(agree / len(live), 3) if live else None,
                 "disagreements_by_criterion": dict(sorted(by_criterion.items())),
                 "criteria_text": _criteria_text(rv, stage)}
        if stage == "abstract":
            entry["excludes_checked"] = sum(r["judged"] == "exclude" for r in live)
            entry["excludes_wrongly_dropped"] = sum(r["judged"] == "exclude" and r["verdict"] == "disagree"
                                                    for r in live)
        notes = criterion_notes(rv).get(stage)
        if notes:
            entry["criterion_notes"] = notes
        if stale:
            entry["stale"] = len(stale)
            entry["stale_note"] = "made under an earlier protocol version; those decisions were re-opened"
        report[stage] = entry
    general = general_feedback(rv)
    if general:
        report["general_feedback"] = general
    flags = parse_flags(rv)
    if flags:
        # What the agent acts on after the review (cbma-review, After the review).
        reparse = rv.reparse
        report["parse_flags"] = [{"pmid": p, "issue": f["issue"], "note": f.get("note"), "parsed_by": f["parsed_by"],
                                  "analysis_ids": f["analysis_ids"], "current": f["current"],
                                  "reparse_requested": p in reparse,
                                  **({"article": article_route(rv, p)} if f["parsed_by"] == "neurostore" else {})}
                                 for p, f in sorted(flags.items(), key=lambda kv: int(kv[0]))]
    return report


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet")
    s.add_argument("review_dir", type=Path)
    s.add_argument("--stage", choices=STAGES, required=True)
    s.add_argument("--excludes", type=int, default=10, help="abstract excludes to sample (default 10)")
    s.add_argument("--seed", type=int, default=0)
    r = sub.add_parser("record")
    r.add_argument("review_dir", type=Path)
    r.add_argument("--stage", choices=STAGES, required=True)
    r.add_argument("--pmid", required=True)
    r.add_argument("--analysis")
    r.add_argument("--target")
    r.add_argument("--verdict", choices=["agree", "disagree"], required=True)
    r.add_argument("--criterion", action="append", default=[], help="a criterion ID the judge misapplied")
    r.add_argument("--note")
    m = sub.add_parser("summary")
    m.add_argument("review_dir", type=Path)
    f = sub.add_parser("flag-parse")
    f.add_argument("review_dir", type=Path)
    f.add_argument("--pmid", required=True)
    f.add_argument("--issue", choices=sorted(PARSE_ISSUES) + ["none"], required=True)
    f.add_argument("--analysis", action="append", default=[], help="an analysis id the issue concerns")
    f.add_argument("--note")
    g = sub.add_parser("parse-report")
    g.add_argument("review_dir", type=Path)
    n = sub.add_parser("general")
    n.add_argument("review_dir", type=Path)
    n.add_argument("--note", default="", help="the user's general feedback (empty clears it)")
    args = ap.parse_args(list(argv) if argv is not None else None)
    try:
        rv = ledger.Review(args.review_dir)
        if args.cmd == "sheet":
            out = cmd_sheet(rv, args.stage, args.excludes, args.seed)
        elif args.cmd == "record":
            out = cmd_record(rv, args.stage, str(args.pmid), args.verdict, args.criterion, args.note,
                             args.analysis, args.target)
        elif args.cmd == "flag-parse":
            out = cmd_flag_parse(rv, str(args.pmid), args.issue, args.analysis, args.note)
        elif args.cmd == "parse-report":
            out = cmd_parse_report(rv)
        elif args.cmd == "general":
            out = cmd_general(rv, args.note)
        else:
            out = cmd_summary(rv)
    except ledger.LedgerError as exc:
        print(f"PILOT ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
