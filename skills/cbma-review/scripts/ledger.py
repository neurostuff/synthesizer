"""The review ledger: batches work for subagents, validates what they return, and is
the only thing that writes decisions. Standard library plus PyYAML.

    python ledger.py init     REVIEW_DIR                   # check review.yaml, assign criteria IDs
    python ledger.py batches  REVIEW_DIR --stage abstract --size 25
    python ledger.py ingest   REVIEW_DIR --stage abstract --agent "claude-code/<model id>"
    python ledger.py needs-fulltext REVIEW_DIR             # writes fulltext/needed.txt
    python ledger.py status   REVIEW_DIR [--json]          # PRISMA-style counts, writes results/prisma.json
    python ledger.py export   REVIEW_DIR                   # NiMADS studyset + annotation for NiMARE
    python ledger.py import-analyses REVIEW_DIR            # records mode: analyses from pre-extracted records
    python ledger.py register REVIEW_DIR [--reason TEXT]   # register the protocol; required before judging
    python ledger.py amend    REVIEW_DIR --reason TEXT     # a person, at a terminal: amend it after judging began
    python ledger.py lock     WORKSPACE                    # record the installed skills (install.sh runs it)

Stages, in order: abstract, fulltext, extraction, selection.

Design rules (each one closes a failure mode found in autonima):
  * Subagents never write to decisions/. They write raw output next to their batch
    file; `ingest` validates it and appends accepted records. One writer, no races.
  * A decision is valid only while both its criteria hash and its input hash match
    the current review.yaml, skill text and input documents. Change a criterion, the
    skill instructions, or the text a decision was based on, and that item is
    pending again. Nothing else invalidates it.
  * A failure is never a decision. Output that is missing, malformed or
    inconsistent is rejected and the item stays pending.
  * Criteria IDs are numbered per stage (and per target), so adding an abstract
    criterion cannot renumber the full-text criteria.
  * Missing data is never exported as "excluded".
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import sys
import textwrap
import unicodedata
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trim  # noqa: E402

STAGES = ["abstract", "fulltext", "extraction", "selection"]
SKILLS_ROOT = Path(__file__).resolve().parents[2]
STAGE_SKILL = {
    "abstract": "screen-studies",
    "fulltext": "screen-studies",
    "extraction": "extract-coordinates",
    "selection": "select-analyses",
}
COMBINED_SKILL = "screen-and-select"
CRITERION_STATES = {"met", "not_met", "unclear"}
POINT_VALUE_KINDS = {"z-statistic", "t-statistic", "f-statistic", "p-value", "beta", "correlation", "other"}


class LedgerError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Small utilities
# --------------------------------------------------------------------------- #

def sha(obj) -> str:
    data = obj if isinstance(obj, bytes) else json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()[:16]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def read_jsonl(path: Path) -> List[dict]:
    if not path.exists():
        return []
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise LedgerError(f"{path}:{n}: not valid JSON ({exc.msg})") from exc
    return out


def append_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("−", "-").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


EVIDENCE_CHECK = 3
CLOSE_MATCH = 0.6


def _word_pairs(s: str) -> set:
    w = re.findall(r"[a-z0-9]+", norm_text(s))
    return set(zip(w, w[1:]))


def evidence_text(doc_dir: Path, text_file: Optional[str] = None) -> str:
    """What a full-text quote may come from: the text the judge read, plus every parsed table's
    label, caption, footer and cells. Judges quote table captions and footers as evidence, and
    those live in docs/<pmid>/tables/*.json, not text.md (16 "ungrounded" decisions in the
    emotion regulation pilot were verbatim captions). Check 3."""
    parts = [Path(text_file or doc_dir / "text.md").read_text(encoding="utf-8")]
    for t in sorted((doc_dir / "tables").glob("*.json")) if (doc_dir / "tables").exists() else []:
        try:
            table = json.loads(t.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        parts += [str(table.get(k) or "") for k in ("label", "caption", "footer", "tsv")]
    return "\n".join(parts)


def evidence_match(quote: str, haystack: str, text_pairs: set) -> str:
    """How a full-text evidence quote matches the paper: "exact" (its first 200 normalized
    characters appear verbatim), "close" (at least 60% of its word pairs appear: ellipses,
    joined sentences, reformatted table rows, a dropped citation), or "none". In the Haiku
    social run 88% of the quotes the verbatim check missed had 90% or more of their word pairs
    in the paper; about 5% had under 60%. Only "none" suggests a quote that is not from the paper."""
    q = norm_text(quote or "")[:200]
    if q and q in haystack:
        return "exact"
    pairs = _word_pairs(quote or "")
    if len(pairs) >= 3 and len(pairs & text_pairs) / len(pairs) >= CLOSE_MATCH:
        return "close"
    return "none"


# --------------------------------------------------------------------------- #
# Review spec and criteria
# --------------------------------------------------------------------------- #

def load_spec(review: Path) -> dict:
    try:
        import yaml  # type: ignore
    except ImportError as exc:
        raise SystemExit("ledger.py needs PyYAML: pip install pyyaml") from exc
    path = review / "review.yaml"
    if not path.exists():
        raise LedgerError(f"{path} not found")
    spec = yaml.safe_load(path.read_text()) or {}
    normalize_spec(spec)
    validate_spec(spec)
    return spec


def normalize_spec(spec: dict) -> dict:
    """`selection.meta_analyses` is what reviews call each map; `selection.targets` is its older
    name, still accepted. Internally both are `targets`, so a review written either way has the same
    criteria and hashes, and no decision re-opens for a review that keeps its old key."""
    selection = spec.get("selection")
    if isinstance(selection, dict) and "meta_analyses" in selection:
        if "targets" in selection:
            raise LedgerError("selection has both meta_analyses and targets (its older name): keep one")
        selection["targets"] = selection.pop("meta_analyses")
    return spec


# Who runs the judges: an agent CLI's headless mode, or (openai-compatible) a model server's
# chat-completions endpoint called directly, for open-weights models.
JUDGE_HARNESSES = ("claude", "codex", "gemini", "openai-compatible")

# What a full-text judge reads: the whole normalized text, or the trimmed view (trim.py).
FULLTEXT_VIEWS = {"full", "trimmed"}
# What a selection judge reads: the focused selection view (Methods+Results+table notes) or full text.
SELECTION_VIEWS = {"full", "focused"}

_ALLOWED = {
    "": {"name", "objective", "search", "screening", "fulltext", "extraction", "selection", "meta", "judges", "notes"},
    "judges": {"harness", "model", "endpoint", "api_key_env"},
    "search": {"query", "date_from", "date_to", "pmids", "pmids_file", "email", "neurostore"},
    "search.neurostore": {"query", "search_full_text", "data_type", "snapshot", "base_url"},
    "screening": {"abstract", "fulltext"},
    "screening.stage": {"inclusion", "exclusion", "instructions", "select_analyses", "objective", "text"},
    "fulltext": {"sources"},
    "fulltext.neurostore": {"type", "snapshot"},
    "extraction": {"drop_unverified", "instructions", "records", "neurostore"},
    "extraction.neurostore": {"sources", "roles", "snapshot", "fallback", "reparse"},
    "selection": {"global", "targets", "instructions", "text"},
    "selection.global": {"inclusion", "exclusion"},
    "selection.target": {"name", "description", "inclusion", "exclusion", "instructions"},
    "meta": {"estimator", "corrector", "estimator_args", "corrector_args", "unknown_space"},
}


# NeuroStore versions an analysis can come from, and the roles it gives analyses (see the neurostore skill).
NEUROSTORE_SOURCES = ("study_schema", "nuextract-v21", "llm", "neurostore", "pubget", "nuextract-v19", "neuroquery",
                      "neurosynth")
NEUROSTORE_ROLES = ("result", "anchor", "localization", "reference", "other")


def records_source(spec: dict) -> Optional[str]:
    """The folder of pre-extracted records that stands in for judged extraction, or None. With
    extraction.neurostore it is the one neurostore.py writes in the review folder."""
    ext = spec.get("extraction") or {}
    if "neurostore" in ext:
        return "neurostore/records"
    return ext.get("records")


# What full-text and selection judges read for a study NeuroStore has a record of, instead of the
# article (fulltext.sources: [{type: neurostore}, ...]). Its text enters both stages' criteria hash,
# and reaches the judges, only in reviews that read records, so every other review keeps its hashes.
RECORD_GUIDANCE = "neurostore/references/reading-records.md"


def reparse_pmids(spec: dict) -> set:
    """Studies the user had reparsed from their article (extraction.neurostore.reparse): NeuroStore's
    parse of them was flagged wrong, so judges read the article and extract its tables instead."""
    ns = (spec.get("extraction") or {}).get("neurostore")
    return {str(p) for p in ((ns or {}).get("reparse") or [])} if isinstance(ns, dict) else set()


def text_records(spec: dict) -> bool:
    """Whether full-text screening and selection read NeuroStore's records (a neurostore source)."""
    return any(isinstance(s, dict) and s.get("type") == "neurostore"
               for s in (spec.get("fulltext") or {}).get("sources") or [])


def record_guidance_hash() -> str:
    path = SKILLS_ROOT / RECORD_GUIDANCE
    return sha(path.read_bytes()) if path.exists() else "no-guidance-file"


def _check_keys(obj: dict, allowed_key: str, where: str) -> None:
    if not isinstance(obj, dict):
        raise LedgerError(f"{where or 'review.yaml'} must be a mapping")
    unknown = set(obj) - _ALLOWED[allowed_key]
    if unknown:
        raise LedgerError(f"unknown key(s) in {where or 'review.yaml top level'}: {sorted(unknown)} "
                          f"(allowed: {sorted(_ALLOWED[allowed_key])})")


def validate_spec(spec: dict) -> None:
    """Reject unknown keys everywhere. A typo must fail loudly, not be ignored."""
    normalize_spec(spec)
    _check_keys(spec, "", "")
    if not spec.get("objective"):
        raise LedgerError("review.yaml needs an objective")
    if "judges" in spec and spec["judges"] is not None:
        judges = spec["judges"]
        _check_keys(judges, "judges", "judges")
        if "harness" in judges and judges["harness"] not in JUDGE_HARNESSES:
            raise LedgerError(f"judges.harness must be one of {', '.join(JUDGE_HARNESSES)}")
        if "model" in judges and (not isinstance(judges["model"], str) or not judges["model"].strip()):
            raise LedgerError("judges.model must be a non-empty string")
        if judges.get("harness") == "openai-compatible":
            if not judges.get("model"):
                raise LedgerError("judges.model is required with harness openai-compatible: the name the "
                                  "server serves the model under (e.g. qwen3-coder:30b)")
            endpoint = judges.get("endpoint")
            if endpoint is not None and (not isinstance(endpoint, str)
                                         or not re.match(r"https?://[^/\s]+", endpoint)):
                raise LedgerError("judges.endpoint must be an http(s) URL, e.g. http://127.0.0.1:11434/v1")
            key_env = judges.get("api_key_env")
            # The protocol and its exports must never hold a key: name the variable holding it.
            if key_env is not None and (not isinstance(key_env, str)
                                        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env)):
                raise LedgerError("judges.api_key_env must name an environment variable (e.g. "
                                  "OPENROUTER_API_KEY), never hold the key itself")
        elif "endpoint" in judges or "api_key_env" in judges:
            raise LedgerError("judges.endpoint and judges.api_key_env apply only to harness openai-compatible")
    _check_keys(spec.get("search") or {}, "search", "search")
    search = spec.get("search") or {}
    if not (search.get("query") or search.get("pmids") or search.get("pmids_file") or "neurostore" in search):
        raise LedgerError("search needs a query, pmids, pmids_file or neurostore")
    if "neurostore" in search:
        ns = search["neurostore"] or {}
        _check_keys(ns, "search.neurostore", "search.neurostore")
        # One query: the PubMed query, which neurostore.py translates as autonima does, or one written
        # in NeuroStore's syntax. Both would leave unclear which one ran.
        if bool(search.get("query")) == bool(ns.get("query")):
            raise LedgerError("with search.neurostore, give one query: search.query (a PubMed query, translated "
                              "for NeuroStore) or search.neurostore.query (NeuroStore's syntax), not both or neither")
        if ns.get("data_type", "coordinate") not in ("coordinate", "image", "both", None):
            raise LedgerError("search.neurostore.data_type must be coordinate, image, both or null")
    screening = spec.get("screening") or {}
    _check_keys(screening, "screening", "screening")
    for stage in ("abstract", "fulltext"):
        block = screening.get(stage)
        if not block:
            raise LedgerError(f"screening.{stage} is required")
        _check_keys(block, "screening.stage", f"screening.{stage}")
        if not block.get("inclusion"):
            raise LedgerError(f"screening.{stage}.inclusion needs at least one criterion")
    if "text" in (screening.get("abstract") or {}):
        raise LedgerError("text belongs to screening.fulltext, not screening.abstract")
    if (screening.get("fulltext") or {}).get("text", "full") not in FULLTEXT_VIEWS:
        raise LedgerError(f"screening.fulltext.text must be one of {sorted(FULLTEXT_VIEWS)}")
    if (screening.get("abstract") or {}).get("select_analyses"):
        raise LedgerError("select_analyses belongs to screening.fulltext, not screening.abstract")
    ft = screening.get("fulltext") or {}
    if ft.get("select_analyses") and not records_source(spec):
        raise LedgerError("screening.fulltext.select_analyses needs extraction.records or extraction.neurostore: "
                          "the analyses must exist before full-text screening")
    _check_keys(spec.get("fulltext") or {}, "fulltext", "fulltext")
    _check_keys(spec.get("extraction") or {}, "extraction", "extraction")
    ext = spec.get("extraction") or {}
    sources = (spec.get("fulltext") or {}).get("sources") or []
    ns_sources = [i for i, s in enumerate(sources) if isinstance(s, dict) and s.get("type") == "neurostore"]
    if ns_sources:
        # A record describes the analyses of the NeuroStore version extraction.neurostore imports, so
        # the two must come together; and a record is what the judge should read wherever there is one.
        if "neurostore" not in ext:
            raise LedgerError("fulltext.sources type neurostore needs extraction.neurostore: a NeuroStore record "
                              "describes the analyses NeuroStore supplies")
        if ns_sources != [0]:
            raise LedgerError("fulltext.sources: list type neurostore once, first; the sources after it are read "
                              "for the studies NeuroStore has no record for")
        _check_keys(sources[0], "fulltext.neurostore", "fulltext.sources[0]")
    if "neurostore" in ext:
        ns = ext["neurostore"] or {}
        _check_keys(ns, "extraction.neurostore", "extraction.neurostore")
        if ext.get("records"):
            raise LedgerError("extraction.records and extraction.neurostore both name the analyses' source; keep one")
        for key, known in (("sources", NEUROSTORE_SOURCES), ("roles", NEUROSTORE_ROLES)):
            unknown = set(ns.get(key) or []) - set(known)
            if unknown:
                raise LedgerError(f"extraction.neurostore.{key}: unknown {sorted(unknown)} (known: {list(known)})")
        reparse = ns.get("reparse") or []
        if not isinstance(reparse, list) or not all(re.fullmatch(r"\d+", str(p)) for p in reparse):
            raise LedgerError("extraction.neurostore.reparse must be a list of PMIDs")
        if reparse and ns_sources and len(sources) < 2:
            raise LedgerError("extraction.neurostore.reparse reads each study's article, but fulltext.sources lists "
                              "nothing after neurostore: add pmc, or a local folder with the articles")
        if ns.get("fallback", "none") not in ("none", "judged"):
            raise LedgerError("extraction.neurostore.fallback must be none (the default) or judged")
        if ns.get("fallback") == "judged" and ft.get("select_analyses"):
            raise LedgerError("extraction.neurostore.fallback: judged cannot be combined with "
                              "screening.fulltext.select_analyses: combined mode needs every study's analyses "
                              "before full-text screening, and judged extraction comes after it")
    selection = spec.get("selection") or {}
    _check_keys(selection, "selection", "selection")
    if (selection.get("text") or "focused") not in SELECTION_VIEWS:
        raise LedgerError(f"selection.text must be one of {sorted(SELECTION_VIEWS)}")
    _check_keys(selection.get("global") or {}, "selection.global", "selection.global")
    names = set()
    for i, t in enumerate(selection.get("targets") or []):
        _check_keys(t, "selection.target", f"selection.meta_analyses[{i}]")
        if not t.get("name") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", t["name"]):
            raise LedgerError(f"selection.meta_analyses[{i}].name must be an identifier like working_memory")
        if t["name"] in names:
            raise LedgerError(f"duplicate meta-analysis name {t['name']}")
        names.add(t["name"])
    _check_keys(spec.get("meta") or {}, "meta", "meta")
    if (spec.get("meta") or {}).get("unknown_space", "mni") not in ("mni", "exclude"):
        raise LedgerError("meta.unknown_space must be mni (the default) or exclude")


def number(inclusion: List[str], exclusion: List[str], prefix: str = "") -> Dict[str, str]:
    ids = {f"{prefix}I{i}": c for i, c in enumerate(inclusion or [], 1)}
    ids.update({f"{prefix}E{i}": c for i, c in enumerate(exclusion or [], 1)})
    return ids


def skill_hash(stage: str) -> str:
    """Hash of the skill text that instructs this stage, so editing it re-opens decisions."""
    path = SKILLS_ROOT / STAGE_SKILL[stage] / "SKILL.md"
    return sha(path.read_bytes()) if path.exists() else "no-skill-file"


def stage_criteria(spec: dict, stage: str) -> dict:
    if stage in ("abstract", "fulltext"):
        block = spec["screening"][stage]
        crit = number(block.get("inclusion"), block.get("exclusion"))
        # A stage may state its own objective (autonima configs can differ between abstract and
        # full text). Unset, it is the review's, so existing hashes do not change.
        payload = {"objective": block.get("objective") or spec["objective"], "criteria": crit,
                   "instructions": block.get("instructions")}
        if stage == "fulltext" and text_records(spec):
            payload["record_guidance"] = record_guidance_hash()
    elif stage == "extraction":
        crit = {}
        ext = spec.get("extraction") or {}
        payload = {"instructions": ext.get("instructions")}
        # Only when set, so reviews that extract with judges keep their hashes.
        if ext.get("records"):
            payload["records"] = ext["records"]
        if "neurostore" in ext:
            # reparse is per study: it enters those studies' input hashes, not every study's criteria.
            payload["neurostore"] = {k: v for k, v in (ext["neurostore"] or {}).items() if k != "reparse"}
    elif stage == "selection":
        sel = spec.get("selection") or {}
        glob = sel.get("global") or {}
        crit = number(glob.get("inclusion"), glob.get("exclusion"), prefix="G")
        targets = {}
        for t in sel.get("targets") or []:
            targets[t["name"]] = {"description": t.get("description"),
                                  "criteria": number(t.get("inclusion"), t.get("exclusion"))}
            # Only when present, so reviews without target instructions keep their hashes.
            if t.get("instructions"):
                targets[t["name"]]["instructions"] = t["instructions"]
        payload = {"objective": spec["objective"], "global": crit, "targets": targets,
                   "instructions": sel.get("instructions")}
        if text_records(spec):
            payload["record_guidance"] = record_guidance_hash()
    else:
        raise LedgerError(f"unknown stage {stage}")
    payload["skill"] = skill_hash(stage)
    return {"criteria": crit, "payload": payload, "hash": sha(payload)}


# --------------------------------------------------------------------------- #
# Review state
# --------------------------------------------------------------------------- #

class Review:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.spec = load_spec(self.root)
        self.records = {r["pmid"]: r for r in read_jsonl(self.root / "search" / "records.jsonl")}
        self.fulltext_index = {e["pmid"]: e for e in read_jsonl(self.root / "fulltext" / "index.jsonl")}
        self.criteria = {s: stage_criteria(self.spec, s) for s in STAGES}
        # Combined mode: one judge decides a study's full-text criteria and every analysis x
        # target at once. Both stages then share one hash, over both criteria sets and all
        # three skill files, so each decision records that it was made this way.
        self.combined = bool((self.spec["screening"]["fulltext"] or {}).get("select_analyses"))
        self.fulltext_view = (self.spec["screening"]["fulltext"] or {}).get("text", "full")
        self.selection_view = (self.spec.get("selection") or {}).get("text") or "focused"
        self.reparse = reparse_pmids(self.spec)
        if self.combined:
            path = SKILLS_ROOT / COMBINED_SKILL / "SKILL.md"
            payload = {"combined": True, "fulltext": self.criteria["fulltext"]["payload"],
                       "selection": self.criteria["selection"]["payload"],
                       "skill": sha(path.read_bytes()) if path.exists() else "no-skill-file"}
            for stage in ("fulltext", "selection"):
                self.criteria[stage]["hash"] = sha(payload)

    def accepted_criteria_hashes(self, stage: str) -> set:
        """Accept the documented extraction input-view migration, not criterion changes."""
        accepted = {self.criteria[stage]["hash"]}
        if stage != "extraction":
            return accepted
        registry = SKILLS_ROOT / STAGE_SKILL[stage] / "input_view_migration.json"
        if not registry.exists():
            return accepted
        migration = json.loads(registry.read_text())
        if migration.get("current_skill_hash") != skill_hash(stage):
            return accepted
        for old_skill in migration.get("legacy_skill_hashes", []):
            payload = dict(self.criteria[stage]["payload"], skill=old_skill)
            accepted.add(sha(payload))
        return accepted

    # paths
    def decisions_path(self, stage: str) -> Path:
        return self.root / "decisions" / f"{stage}.jsonl"

    def work_dir(self, stage: str) -> Path:
        return self.root / "work" / stage

    def doc_dir(self, pmid: str) -> Path:
        return self.root / "docs" / pmid

    # input hashes: what a decision was based on
    def input_hash(self, stage: str, pmid: str) -> Optional[str]:
        if stage == "abstract":
            r = self.records.get(pmid)
            return sha([r.get("title"), r.get("abstract")]) if r else None
        if stage in ("fulltext", "extraction"):
            meta_path = self.doc_dir(pmid) / "meta.json"
            if not meta_path.exists():
                return None
            meta = json.loads(meta_path.read_text())
            tables = sorted(
                json.loads(p.read_text())["content_sha256"] for p in (self.doc_dir(pmid) / "tables").glob("*.json")
            )
            # A study reparsed from its article (extraction.neurostore.reparse) is decided again at both
            # stages: its analyses change, and in combined mode one judgment covers both.
            mark = ["reparse"] if pmid in self.reparse else []
            if stage == "fulltext" and self.fulltext_view == "trimmed":
                # The judge reads a different text, so a decision made on the other view is
                # not current. A full-text review keeps the hash it always had.
                return sha([meta["text_sha256"], tables, "trimmed", trim.TRIM_VERSION] + mark)
            return sha([meta["text_sha256"], tables] + mark)
        if stage == "selection":
            path = self.root / "analyses" / f"{pmid}.json"
            if not path.exists():
                return None
            analyses_hash = sha(path.read_bytes())
            # Combined judges read the full-text view, whose hash the full-text decision already
            # carries; the focused selection view is for the standalone selection stage only.
            if self.selection_view == "focused" and not self.combined:
                doc_dir = self.doc_dir(pmid)
                meta_path = doc_dir / "meta.json"
                text_path = doc_dir / "text.md"
                if meta_path.exists():
                    meta = json.loads(meta_path.read_text())
                    return sha([analyses_hash, meta["text_sha256"], "focused", trim.SELECTION_TEXT_VERSION])
                if text_path.exists():
                    return sha([analyses_hash, sha(text_path.read_bytes()), "focused", trim.SELECTION_TEXT_VERSION])
            return analyses_hash
        raise LedgerError(stage)

    def valid_decisions(self, stage: str) -> Dict[tuple, dict]:
        """Latest record per key whose criteria and input hashes are both current."""
        current = self.accepted_criteria_hashes(stage)
        inputs: Dict[str, Optional[str]] = {}
        out: Dict[tuple, dict] = {}
        for rec in read_jsonl(self.decisions_path(stage)):
            pmid = rec["pmid"]
            if pmid not in inputs:
                inputs[pmid] = self.input_hash(stage, pmid)
            if rec.get("criteria_hash") not in current or rec.get("input_hash") != inputs[pmid]:
                continue
            key = (pmid, rec["analysis_id"], rec["target"]) if stage == "selection" else (pmid,)
            out[key] = rec
        return out

    def abstract_passed(self) -> List[str]:
        dec = self.valid_decisions("abstract")
        return sorted((k[0] for k, r in dec.items() if r["decision"] in ("include", "uncertain")), key=int)

    def with_text(self) -> List[str]:
        return [p for p in self.abstract_passed()
                if self.fulltext_index.get(p, {}).get("status") in ("available", "incomplete")]

    def fulltext_included(self) -> List[str]:
        dec = self.valid_decisions("fulltext")
        return sorted((k[0] for k, r in dec.items() if r["decision"] == "include"), key=int)

    def analyses(self, pmid: str) -> Optional[dict]:
        path = self.root / "analyses" / f"{pmid}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        # Verification is a pure function of the point and its table's grid, so it is
        # recomputed on every load: a fix to verify_point then reaches studies ingested
        # before it, instead of leaving their stale labels to drop good points at export.
        grids: Dict[str, Optional[list]] = {}
        counts: Dict[str, Counter] = {}
        for x in data.get("analyses", []):
            tid = x["table_id"]
            if tid not in grids:
                tpath = self.doc_dir(pmid) / "tables" / f"{tid}.json"
                grids[tid] = json.loads(tpath.read_text())["grid"] if tpath.exists() else None
            if grids[tid] is None:
                continue
            for p in x["points"]:
                if p.get("verification") == "source":
                    continue      # imported from a record; there is no table to check it against
                p["verification"] = verify_point(p["xyz"], grids[tid])
                counts.setdefault(tid, Counter())[p["verification"]] += 1
        for t in data.get("tables", []):
            if t["table_id"] in counts:
                c = counts[t["table_id"]]
                t["verified_row"], t["verified_table_only"], t["unverified"] = c["row"], c["table"], c["unverified"]
        return data

    def pending(self, stage: str) -> List[str]:
        if stage == "abstract":
            done = {k[0] for k in self.valid_decisions("abstract")}
            return [p for p in sorted(self.records, key=int) if p not in done]
        if stage == "fulltext":
            done = {k[0] for k in self.valid_decisions("fulltext")}
            out = [p for p in self.abstract_passed()
                   if p not in done and self.fulltext_index.get(p, {}).get("status") in ("available", "incomplete")]
            if self.combined:
                # A combined judgment needs the study's analyses: wait for import-analyses.
                waiting = set(self.pending("extraction"))
                out = [p for p in out if p not in waiting]
            return out
        if stage == "extraction":
            out = []
            # Combined mode imports analyses before full-text screening, for every study with text.
            candidates = self.with_text() if self.combined else self.fulltext_included()
            # A workspace that sets its extraction input explicitly wants every study extracted from
            # that input: a record made from another one is not current. (Three Haiku runs were
            # pinned to tables_only by mistake and are re-extracted from the full paper this way.)
            # Without an explicit setting, records of any input view stay valid, as before.
            view = configured_extraction_view(self.root)
            for p in candidates:
                a = self.analyses(p)
                if a is None or a.get("input_hash") != self.input_hash("extraction", p) \
                        or a.get("criteria_hash") not in self.accepted_criteria_hashes("extraction") \
                        or (view is not None and a.get("input_view", "full") != view):
                    out.append(p)
            return out
        if stage == "selection":
            dec = self.valid_decisions("selection")
            targets = list(self.criteria["selection"]["payload"]["targets"])
            out = []
            for p in self.fulltext_included():
                a = self.analyses(p)
                if a is None or not a["analyses"]:
                    continue
                needed = {(p, x["analysis_id"], t) for x in a["analyses"] for t in targets}
                if not needed <= set(dec):
                    out.append(p)
            return out
        raise LedgerError(stage)


# --------------------------------------------------------------------------- #
# Batch construction
# --------------------------------------------------------------------------- #

def _abstract_item(rv: Review, pmid: str) -> dict:
    r = rv.records[pmid]
    return {k: r.get(k) for k in ("pmid", "title", "abstract", "journal", "year", "publication_types", "mesh")}


def _fulltext_item(rv: Review, pmid: str) -> dict:
    d = rv.doc_dir(pmid)
    meta = json.loads((d / "meta.json").read_text())
    item = {
        "pmid": pmid,
        "title": rv.records.get(pmid, {}).get("title") or meta.get("title"),
        "text_file": str(d / "text.md"),
        "tables_dir": str(d / "tables"),
        "source": meta["source"],
        "text_flagged_incomplete": not meta["complete"],
        "incomplete_reason": meta.get("incomplete_reason"),
    }
    if rv.fulltext_view == "trimmed":
        path, info = trim.write_trimmed(d)
        item.update(text_file=str(path), full_text_file=str(d / "text.md"), text_view=info["view"])
        if info.get("fallback"):
            item["trim_fallback"] = info["fallback"]
    return item


def _extraction_item(rv: Review, pmid: str) -> dict:
    d = rv.doc_dir(pmid)
    tables = []
    for p in sorted((d / "tables").glob("*.json")):
        t = json.loads(p.read_text())
        tables.append({"table_id": t["table_id"], "file": str(p), "label": t["label"],
                       "caption": t.get("caption") or "", "footer": t.get("footer") or "",
                       "coordinate_candidate": t["coordinate_candidate"],
                       "duplicate_of": t["duplicate_of"], "has_data": t["has_data"]})
    return {"pmid": pmid, "title": rv.records.get(pmid, {}).get("title"), "text_file": str(d / "text.md"),
            "tables": tables,
            "must_report": [t["table_id"] for t in tables if t["coordinate_candidate"] and not t["duplicate_of"]]}


def _selection_item(rv: Review, pmid: str, pending_only: bool = True,
                    existing_selection: Optional[Dict[tuple, dict]] = None, with_view: bool = True) -> dict:
    a = rv.analyses(pmid)
    r = rv.records.get(pmid, {})
    d = rv.doc_dir(pmid)
    text_file = d / "text.md"
    meta_path = d / "meta.json"
    source = json.loads(meta_path.read_text()).get("source") if meta_path.exists() else None
    view_fields: Dict[str, Any] = {}
    # A NeuroStore record has no Methods or Results to focus on: the judge reads it whole.
    if with_view and rv.selection_view == "focused" and text_file.exists() and source != "neurostore":
        sel_path, info = trim.write_selection_text(d)
        text_file = sel_path
        view_fields = {"full_text_file": str(d / "text.md"), "text_view": info["view"],
                       "selection_text_version": trim.SELECTION_TEXT_VERSION}
        if info.get("fallback"):
            view_fields["selection_fallback"] = info["fallback"]
    else:
        view_fields = {"text_view": "full"}
    analyses = a["analyses"]
    if pending_only:
        targets = list(rv.criteria["selection"]["payload"]["targets"])
        dec = existing_selection if existing_selection is not None else rv.valid_decisions("selection")
        missing_a = [x for x in analyses if not all((pmid, x["analysis_id"], t) in dec for t in targets)]
        if missing_a:
            analyses = missing_a
    fields = ("analysis_id", "table_id", "table_label", "table_caption", "table_footer", "table_note",
              "name", "description", "n_points")
    return {"pmid": pmid, "title": r.get("title"), "abstract": r.get("abstract"),
            "text_file": str(text_file), "source": source, **view_fields,
            "analyses": [{k: x.get(k) for k in fields if k in x or k in ("analysis_id", "table_id", "table_label",
                                                                         "table_caption", "name", "description", "n_points")}
                         for x in analyses]}


ITEM_BUILDERS = {"abstract": _abstract_item, "fulltext": _fulltext_item,
                 "extraction": _extraction_item, "selection": _selection_item}


def batch_files(work: Path) -> List[Path]:
    """The batch files waiting in a work folder: batch_NNNN.json only. A bare batch_*.json glob
    also matches the judges' batch_NNNN.judge.json logs, which crashed ingest and run_stage.py
    when a run was interrupted between judging and ingesting (executive_function)."""
    return sorted(p for p in work.glob("batch_*.json") if re.fullmatch(r"batch_\d+\.json", p.name))


def _is_cbma_agents_dir(agents: Path, direct_parent: bool) -> bool:
    if not agents.is_dir():
        return False
    if direct_parent:
        return True
    # Above the immediate parent, require Synthesizer files so unrelated ~/.claude/agents
    # or repo .claude/agents folders are never mistaken for a Synthesizer workspace.
    return any(agents.glob("cbma-*.md")) or any(agents.glob("judge_*.json"))


def find_workspace(review_root: Path) -> Path:
    """Locate the workspace root holding the package lock or Synthesizer .claude/agents,
    walking up from the review folder (supporting nested layouts like workspace/reviews/my_review)
    without falling into the user's $HOME ~/.claude/agents."""
    resolved = review_root.resolve()
    home = Path.home().resolve()
    for idx, parent in enumerate(list(resolved.parents)[:4]):
        if any((parent / name).exists() for name in (LOCK_NAME, *OLD_LOCK_NAMES)):
            return parent
        if parent == home:
            continue
        if _is_cbma_agents_dir(parent / ".claude" / "agents", direct_parent=(idx == 0)):
            return parent
    return resolved.parent


def selection_output_format(review_root: Path) -> str:
    """Selection replies default to compact (one record per analysis, global criteria once),
    or 'pairs' when opted into via .claude/agents/judge_output_formats.json. The judging rules
    and criteria hash are unchanged; the transport expands compact replies into pairs."""
    config = find_workspace(review_root) / ".claude" / "agents" / "judge_output_formats.json"
    if not config.exists():
        return "compact"
    fmt = json.loads(config.read_text()).get("selection", "compact")
    if fmt not in ("pairs", "compact"):
        raise LedgerError(f"{config}: selection must be pairs or compact")
    return fmt


def configured_extraction_view(review_root: Path) -> Optional[str]:
    """The extraction input a workspace sets explicitly in judge_input_views.json, or None."""
    config = find_workspace(review_root) / ".claude" / "agents" / "judge_input_views.json"
    if not config.exists():
        return None
    return json.loads(config.read_text()).get("extraction")


def extraction_input_view(review_root: Path) -> str:
    """Extraction defaults to tables plus source-grounded coordinate-space context."""
    config = find_workspace(review_root) / ".claude" / "agents" / "judge_input_views.json"
    if not config.exists():
        return "tables_space_context"
    view = json.loads(config.read_text()).get("extraction", "tables_space_context")
    if view not in ("full", "tables_only", "tables_space_context"):
        raise LedgerError(f"{config}: extraction must be full, tables_only or tables_space_context")
    return view


# Why neurostore.py records found nothing for a study. A fetch failure is transient, so it is
# retried there, never handed to judges.
NO_RECORD_REASONS = {"not_in_neurostore", "no_coordinates", "no_coordinates_from_configured_sources",
                     "no_kept_analyses", "not_in_snapshot"}


def judged_fallback(spec: dict) -> bool:
    """With extraction.neurostore.fallback: judged, judges extract the studies NeuroStore has no
    analyses for (a hybrid: NeuroStore's coordinates where it has them, the paper's tables otherwise)."""
    ns = (spec.get("extraction") or {}).get("neurostore")
    return isinstance(ns, dict) and ns.get("fallback") == "judged"


def neurostore_without_record(rv: "Review") -> Dict[str, str]:
    """The studies `neurostore.py records` looked up and found nothing usable for, with the reason."""
    path = rv.root / "neurostore" / "unavailable.csv"
    if not path.exists():
        return {}
    with path.open() as fh:
        return {r["pmid"]: r["reason"] for r in csv.DictReader(fh) if r.get("reason") in NO_RECORD_REASONS}


def _record_tableless(rv: Review, pmid: str, input_view: str) -> bool:
    """A study with no parsed tables cannot yield an analysis: points are accepted only when they
    match a parsed table row. Across eight runs not one such study produced an analysis, yet each
    cost a full-paper judge call. Record it as extracted, with no tables and no analyses, without
    calling a judge. The ledger stays the only writer, and the record says why."""
    if any((rv.doc_dir(pmid) / "tables").glob("*.json")):
        return False
    record = {"pmid": pmid, "tables": [], "analyses": [], "stage": "extraction",
              "batch_id": "no-parsed-tables", "agent": "ledger/no-parsed-tables", "ingested_at": now(),
              "criteria_hash": rv.criteria["extraction"]["hash"], "input_hash": rv.input_hash("extraction", pmid),
              "input_view": input_view,
              "note": "No parsed tables in the normalized source, so no coordinates can be verified; no judge was called."}
    write_json(rv.root / "analyses" / f"{pmid}.json", record)
    return True


def known_studies(root: Path) -> Dict[str, Optional[dict]]:
    """The studies the user named as belonging in the review (check_known.py writes them), by
    PMID: None when the search found the study, or the row that says why it did not."""
    path = Path(root) / "search" / "known_check.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    out: Dict[str, Optional[dict]] = {str(p): None for p in data.get("found") or []}
    out.update({str(m["pmid"]): m for m in data.get("missed") or []})
    return out


def cmd_batches(rv: Review, stage: str, size: int, limit: Optional[int], discard: bool) -> List[Path]:
    version = require_protocol(rv)
    input_view = extraction_input_view(rv.root) if stage == "extraction" else "full"
    work = rv.work_dir(stage)
    work.mkdir(parents=True, exist_ok=True)
    unfinished = [p for p in batch_files(work) if _output_path(p, stage).exists()]
    if unfinished and not discard:
        raise LedgerError(f"{len(unfinished)} batch outputs in {work} are not ingested yet; "
                          f"run `ingest --stage {stage}` first (or pass --discard)")
    stamp = f"{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
    for p in work.glob("batch_*"):
        if p.name.endswith(".judge.json"):
            # A judge's log carries its token usage: archive it, never delete it.
            (work / "done").mkdir(exist_ok=True)
            shutil.move(str(p), str(work / "done" / f"{stamp}_{p.name}"))
        elif p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
    pending = rv.pending(stage)
    if stage == "extraction" and records_source(rv.spec):
        # Records mode: import-analyses is the extractor. Judges extract only with the hybrid
        # fallback, and only the studies NeuroStore was asked about and had nothing for, so a
        # study whose record simply has not been fetched or imported yet is never judged.
        # Studies the user had reparsed from their article are judged too, whatever the fallback.
        if not judged_fallback(rv.spec) and not rv.reparse:
            raise LedgerError("extraction comes from records here: run `ledger.py import-analyses REVIEW` "
                              "(with extraction.neurostore, `neurostore.py records REVIEW` first). To have judges "
                              "extract the studies NeuroStore has no analyses for, the protocol must set "
                              "extraction.neurostore.fallback: judged")
        missing = neurostore_without_record(rv) if judged_fallback(rv.spec) else {}
        pending = [p for p in pending if p in missing or p in rv.reparse]
    if stage == "extraction" and not rv.combined:
        pending = [p for p in pending if not _record_tableless(rv, p, input_view)]
    if limit:
        pending = pending[:limit]
    crit = rv.criteria[stage]
    existing_selection = rv.valid_decisions("selection") if stage == "selection" else None
    paths = []
    for i in range(0, len(pending), size):
        chunk = pending[i:i + size]
        n = i // size + 1
        path = work / f"batch_{n:04d}.json"
        combined = stage == "fulltext" and rv.combined
        batch = {
            "stage": stage,
            "batch_id": f"{stage}-{n:04d}",
            "skill": COMBINED_SKILL if combined else STAGE_SKILL[stage],
            "objective": crit["payload"].get("objective") or rv.spec["objective"],
            "criteria": crit["criteria"],
            "instructions": crit["payload"].get("instructions"),
            "output": str(_output_path(path, stage)),
            "items": ([_selection_item(rv, p, existing_selection=existing_selection) for p in chunk]
                      if stage == "selection" else [ITEM_BUILDERS[stage](rv, p) for p in chunk]),
            # The ledger fills these in at ingest; the subagent never copies them.
            "_criteria_hash": crit["hash"],
            "_input_hashes": {p: rv.input_hash(stage, p) for p in chunk},
            "_protocol_version": version,
        }
        if stage in ("fulltext", "selection") and text_records(rv.spec):
            # The judge reads it beside the stage skill (single_response.py appends it).
            batch["record_guidance"] = RECORD_GUIDANCE
        if stage == "selection":
            batch["targets"] = crit["payload"]["targets"]
            if selection_output_format(rv.root) == "compact":
                batch["selection_format"] = "compact"
        if stage == "extraction" and input_view in ("tables_only", "tables_space_context"):
            batch["input_view"] = input_view
            for item in batch["items"]:
                if input_view == "tables_space_context":
                    context, info = trim.write_coordinate_space_context(rv.doc_dir(item["pmid"]))
                    item["coordinate_space_context_file"] = str(context)
                    item["coordinate_space_context_info"] = dict(
                        info, context_sha256=hashlib.sha256(context.read_bytes()).hexdigest())
                item.pop("text_file", None)
        if stage in ("fulltext", "extraction", "selection"):
            bundle = path.with_suffix(".texts.md")
            _write_bundle(bundle, stage, batch["items"], input_view=input_view)
            batch["texts_file"] = str(bundle)
        if combined:
            sel = rv.criteria["selection"]
            for item, p in zip(batch["items"], chunk):
                # Only the analyses: the combined judge reads the full-text view, not the selection view.
                item["analyses"] = _selection_item(rv, p, pending_only=False, with_view=False)["analyses"]
            batch["selection_criteria"] = sel["criteria"]
            batch["selection_instructions"] = sel["payload"].get("instructions")
            batch["targets"] = sel["payload"]["targets"]
            batch["_analyses_hashes"] = {p: rv.input_hash("selection", p) for p in chunk}
        write_json(path, batch)
        paths.append(path)
    return paths


BUNDLE_WIDTH = 1000   # the Read tool truncates very long lines; wrap well below that


def _wrap(text: str) -> str:
    return "\n".join(textwrap.fill(line, BUNDLE_WIDTH, break_long_words=False, break_on_hyphens=False)
                     if len(line) > BUNDLE_WIDTH else line for line in text.splitlines())


def _write_bundle(path: Path, stage: str, items: List[dict], input_view: str = "full") -> None:
    """One file holding every item's text (and, for extraction, its tables as TSV), so a
    judge reads its whole batch in one or two reads instead of one read per file.

    Wrapping long lines changes no evidence check: the ledger compares quotes to the
    original text_file with whitespace collapsed.
    """
    parts = []
    for it in items:
        parts.append(f"\n\n======== ITEM {it['pmid']}: {it.get('title') or ''} ========\n")
        if stage != "extraction" or input_view not in ("tables_only", "tables_space_context"):
            tf = Path(it["text_file"])
            parts.append(_wrap(tf.read_text(encoding="utf-8")) if tf.exists() else "(no text file)")
        if stage == "extraction":
            if it.get("coordinate_space_context_file"):
                parts.append("\n\n-------- SOURCE COORDINATE-SPACE CONTEXT --------\n" +
                             _wrap(Path(it["coordinate_space_context_file"]).read_text(encoding="utf-8")))
            for t in it.get("tables", []):
                grid = json.loads(Path(t["file"]).read_text())
                parts.append(f"\n\n-------- TABLE {t['table_id']} (file {t['file']}) --------\n"
                             f"label: {grid.get('label', '')}\ncaption: {grid.get('caption', '')}\n"
                             f"footer: {grid.get('footer', '')}\n\n{grid.get('tsv', '')}")
    path.write_text("".join(parts).lstrip() + "\n", encoding="utf-8")


def _output_path(batch_path: Path, stage: str) -> Path:
    if stage == "extraction":
        return batch_path.with_suffix(".out")          # a directory: one <pmid>.json per study
    return batch_path.with_suffix(".out.jsonl")


# --------------------------------------------------------------------------- #
# Validation of subagent output
# --------------------------------------------------------------------------- #

def _check_criteria(obj: dict, ids: Iterable[str], where: str) -> List[str]:
    errs = []
    crit = obj.get("criteria")
    ids = list(ids)
    if not isinstance(crit, dict):
        return [f"{where}: 'criteria' must map every criterion ID to met/not_met/unclear"]
    missing = [i for i in ids if i not in crit]
    extra = [k for k in crit if k not in ids]
    bad = [k for k, v in crit.items() if v not in CRITERION_STATES]
    if missing:
        errs.append(f"{where}: criteria missing {missing}")
    if extra:
        errs.append(f"{where}: unknown criterion IDs {extra}")
    if bad:
        errs.append(f"{where}: criterion states must be met/not_met/unclear, got {[(k, crit[k]) for k in bad]}")
    return errs


def validate_screening(rec: dict, stage: str, ids: List[str], text: Optional[str]) -> Tuple[List[str], dict]:
    where = f"pmid {rec.get('pmid')}"
    allowed = {"abstract": {"include", "exclude", "uncertain"},
               "fulltext": {"include", "exclude", "incomplete"}}[stage]
    errs = []
    decision = rec.get("decision")
    if decision not in allowed:
        errs.append(f"{where}: decision must be one of {sorted(allowed)}, got {decision!r}")
    if not isinstance(rec.get("reason"), str) or not rec["reason"].strip():
        errs.append(f"{where}: reason is required")
    errs += _check_criteria(rec, ids, where)
    flags: dict = {}
    if errs:
        return errs, flags
    crit = rec["criteria"]
    any_excl = any(v == "met" for k, v in crit.items() if k.startswith("E"))
    any_incl_fail = any(v == "not_met" for k, v in crit.items() if k.startswith("I"))
    any_incl_unclear = any(v == "unclear" for k, v in crit.items() if k.startswith("I"))
    if decision == "include" and (any_excl or any_incl_fail):
        errs.append(f"{where}: decision is include but criteria show an exclusion met or an inclusion not met")
    elif decision == "include" and any_incl_unclear:
        fix = "use uncertain" if stage == "abstract" else "an inclusion not shown by the full text is not_met"
        errs.append(f"{where}: decision is include but an inclusion criterion is unclear; {fix}")
    if decision == "exclude" and not (any_excl or any_incl_fail):
        errs.append(f"{where}: decision is exclude but no exclusion is met and no inclusion is not_met; "
                    "use uncertain (abstract) or record which criterion failed")
    if stage == "abstract" and decision == "uncertain" and (any_excl or any_incl_fail):
        errs.append(f"{where}: uncertain is for insufficient information; a clearly failed criterion means exclude")
    if stage == "fulltext" and text is not None:
        ev = rec.get("evidence")
        if ev is None:
            ev = []
        if not isinstance(ev, list):
            errs.append(f"{where}: evidence must be a list of {{criterion, quote}}")
        else:
            if decision == "include" and not ev:
                errs.append(f"{where}: evidence quote(s) required for full-text include")
            haystack, text_pairs = norm_text(text), _word_pairs(text)
            match = [evidence_match(e.get("quote", ""), haystack, text_pairs) if isinstance(e, dict) else "none"
                     for e in ev]
            flags["n_evidence"] = len(ev)
            # Inexact quotes are informational, never a reason to reject or re-judge a decision.
            flags["ungrounded_evidence"] = [e.get("criterion") if isinstance(e, dict) else None
                                            for e, m in zip(ev, match) if m == "none"]
            flags["inexact_evidence"] = [e.get("criterion") for e, m in zip(ev, match) if m == "close"]
            flags["evidence_check"] = EVIDENCE_CHECK
    return errs, flags


_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")
# A sign typeset apart from its digits ("− 34", common in publisher HTML) belongs to
# them when it starts the cell or follows a separator/equals; "23 - 36" and "23  - 36" stay ranges.
_DETACHED_SIGN = re.compile(r"(^|[,;(\[/=]\s*)([-+])\s+(?=\d)")


def _cell_numbers(cell: str) -> List[float]:
    s = unicodedata.normalize("NFKC", cell).replace("−", "-").replace("–", "-").replace("—", "-")
    s = _DETACHED_SIGN.sub(r"\1\2", s.strip())
    return [float(x) for x in _NUM.findall(s)]


def verify_point(xyz: List[float], grid: List[List[str]]) -> str:
    """'row' if all three values appear in one table row, 'table' if only somewhere
    in the table, else 'unverified'. Catches sign flips and invented foci."""
    want = Counter(round(float(v), 2) for v in xyz)
    table_counts: Counter = Counter()
    for row in grid:
        nums = Counter(round(v, 2) for cell in row for v in _cell_numbers(cell))
        table_counts.update(nums)
        if all(nums[v] >= c for v, c in want.items()):
            return "row"
    return "table" if all(table_counts[v] >= c for v, c in want.items()) else "unverified"


def validate_extraction(out: dict, item: dict, rv: Review) -> Tuple[List[str], Optional[dict]]:
    pmid = item["pmid"]
    where = f"pmid {pmid}"
    errs = []
    if str(out.get("pmid")) != pmid:
        errs.append(f"{where}: output pmid is {out.get('pmid')!r}")
    tables_out = out.get("tables")
    if not isinstance(tables_out, list):
        return errs + [f"{where}: 'tables' must be a list"], None
    by_id = {t.get("table_id"): t for t in tables_out if isinstance(t, dict)}
    known = {t["table_id"]: t for t in item["tables"]}
    missing = [t for t in item["must_report"] if t not in by_id]
    if missing:
        errs.append(f"{where}: no status reported for coordinate-candidate tables {missing}")
    unknown = [t for t in by_id if t not in known]
    if unknown:
        errs.append(f"{where}: unknown table_id(s) {unknown}")
    analyses: List[dict] = []
    tables_summary = []
    for tid, t in by_id.items():
        if tid not in known:
            continue
        status = t.get("status")
        if status not in {"parsed", "no_coordinates", "not_applicable", "failed"}:
            errs.append(f"{where} {tid}: status must be parsed/no_coordinates/not_applicable/failed")
            continue
        if status == "failed":
            errs.append(f"{where} {tid}: extraction reported failed ({t.get('note')}); retry this study")
            continue
        table_json = json.loads(Path(known[tid]["file"]).read_text())
        grid = table_json["grid"]
        table_space = t.get("space")
        if table_space not in ("MNI", "TAL", None):
            errs.append(f"{where} {tid}: space must be MNI, TAL or null")
        n_pts = n_row = n_tab = n_bad = 0
        tab_analyses = t.get("analyses") or []
        if status == "parsed" and not tab_analyses:
            errs.append(f"{where} {tid}: status parsed but no analyses")
        for k, a in enumerate(tab_analyses, 1):
            pts_out = []
            for j, p in enumerate(a.get("points") or []):
                xyz = p.get("xyz")
                if not (isinstance(xyz, list) and len(xyz) == 3
                        and all(type(v) in (int, float) and math.isfinite(v) for v in xyz)):
                    errs.append(f"{where} {tid} analysis {k} point {j}: xyz must be three numbers")
                    continue
                if any(abs(v) > 200 for v in xyz):
                    errs.append(f"{where} {tid} analysis {k} point {j}: |coordinate| > 200 mm")
                    continue
                space = p.get("space", table_space)
                if space not in ("MNI", "TAL", None):
                    errs.append(f"{where} {tid} analysis {k} point {j}: space must be MNI, TAL or null")
                    continue
                values = []
                for v in p.get("values") or []:
                    if isinstance(v, dict) and v.get("kind") in POINT_VALUE_KINDS:
                        values.append({"kind": v["kind"], "value": v.get("value")})
                check = verify_point(xyz, grid)
                n_pts += 1
                n_row += check == "row"
                n_tab += check == "table"
                n_bad += check == "unverified"
                pts_out.append({"xyz": [float(v) for v in xyz], "space": space, "values": values,
                                "verification": check})
            if not pts_out:
                continue
            analyses.append({
                "analysis_id": f"{pmid}-{tid}-a{k}",
                "table_id": tid,
                "table_label": known[tid]["label"],
                "table_caption": table_json.get("caption") or known[tid]["caption"],
                "table_footer": table_json.get("footer") or known[tid].get("footer") or "",
                **({"table_note": t["note"]} if t.get("note") else {}),
                "name": a.get("name"),
                "description": a.get("description"),
                "n_points": len(pts_out),
                "points": pts_out,
            })
        tables_summary.append({"table_id": tid, "status": status, "space": table_space, "note": t.get("note"),
                               "points": n_pts, "verified_row": n_row, "verified_table_only": n_tab,
                               "unverified": n_bad})
    if errs:
        return errs, None
    return [], {"pmid": pmid, "tables": tables_summary, "analyses": analyses}


def _instr_flag(rec: dict) -> dict:
    out = {k: True for k in ("excluded_by_instructions", "target_criteria_omitted") if rec.get(k)}
    if rec.get("excluded_by_instructions") and rec.get("instruction"):
        out["instruction"] = rec["instruction"]
    if rec.get("evidence"):
        out["evidence"] = rec["evidence"]
        if rec.get("evidence_match"):
            out["evidence_match"] = rec["evidence_match"]
    return out


def validate_selection(lines: List[dict], item: dict, targets: Dict[str, dict], global_ids: List[str],
                       instructions: Optional[str] = None, text: Optional[str] = None,
                       allow_partial: bool = False) -> Tuple[List[str], List[dict]]:
    pmid = item["pmid"]
    where = f"pmid {pmid}"
    errs = []
    needed = {(a["analysis_id"], t) for a in item["analyses"] for t in targets}
    present = set()
    all_seen = {}
    valid_seen = {}
    haystack = norm_text(text) if text is not None else None
    text_pairs = _word_pairs(text) if text is not None else None
    for rec in lines:
        rec_errs = []
        key = (rec.get("analysis_id"), rec.get("target"))
        if key not in needed:
            errs.append(f"{where}: unexpected analysis/target {key}")
            continue
        present.add(key)
        if not isinstance(rec.get("include"), bool):
            errs.append(f"{where} {key}: include must be true or false")
            continue
        crit = rec.get("criteria") if isinstance(rec.get("criteria"), dict) else {}
        target_ids = list(targets[key[1]]["criteria"])
        reported = [g for g in global_ids if g in crit] + [t for t in target_ids if t in crit]
        clearly_failed = any(crit[k] == "met" for k in reported if re.match(r"G?E\d", k)) or \
            any(crit[k] == "not_met" for k in reported if re.match(r"G?I\d", k))
        omitted = [t for t in target_ids if t not in crit]
        if rec.get("include") is False and clearly_failed and omitted:
            # A clearly failed criterion (global, or one of the target's) decides the exclusion, so
            # the target criteria left unstated cannot change it. Haiku judges stop at the first
            # failure (vbm_of_substance_use, 989 records); accept the omission, flagged, rather than
            # leave the study pending. Global criteria are still required: they are judged first.
            ids = global_ids + [t for t in target_ids if t in crit]
            rec = dict(rec, target_criteria_omitted=True)
        else:
            ids = global_ids + target_ids
        rec_errs += _check_criteria(rec, ids, f"{where} {key}")
        if not isinstance(rec.get("reason"), str) or not rec["reason"].strip():
            rec_errs.append(f"{where} {key}: reason is required")
        crit = rec.get("criteria") or {}
        failed = any(v == "met" for k, v in crit.items() if re.match(r"G?E\d", k)) or \
            any(v == "not_met" for k, v in crit.items() if re.match(r"G?I\d", k))
        unclear = any(v == "unclear" for k, v in crit.items() if re.match(r"G?I\d", k))
        if rec.get("include") is True and (failed or unclear):
            rec_errs.append(f"{where} {key}: include is true but a criterion failed or an inclusion is unclear")
        if rec.get("include") is False and not (failed or unclear):
            # Review instructions (global or the target's) may exclude an analysis no criterion fails,
            # e.g. a subgroup overlapping another analysis's sample. Accept it, flagged, only when the
            # judge copies the instruction it applied: without that, any instruction in the review
            # let a judge exclude a fully eligible analysis on a doubt no rule covers.
            applicable = " ".join(x for x in (instructions, targets[key[1]].get("instructions")) if x)
            quoted = rec.get("instruction")
            if isinstance(quoted, str) and len(quoted.split()) >= 3 and applicable \
                    and norm_text(quoted).strip(" .,;:") in norm_text(applicable):
                rec = dict(rec, excluded_by_instructions=True, instruction=quoted.strip())
            elif applicable:
                rec_errs.append(f"{where} {key}: include is false but every criterion passed; record which one "
                                "fails, or copy the review instruction that excludes it into `instruction`")
            else:
                rec_errs.append(f"{where} {key}: include is false but every criterion passed; record which one fails")
        ev = rec.get("evidence")
        if isinstance(ev, str) and ev.strip():
            ev_clean = ev.strip()
            rec = dict(rec, evidence=ev_clean)
            if haystack is not None and text_pairs is not None:
                rec["evidence_match"] = evidence_match(ev_clean, haystack, text_pairs)
        all_seen[key] = rec
        if rec_errs:
            errs += rec_errs
            continue
        valid_seen[key] = rec
    missing = needed - present
    if missing:
        errs.append(f"{where}: {len(missing)} analysis x target pairs have no decision, e.g. {sorted(missing)[:3]}")
    if allow_partial:
        return errs, list(valid_seen.values())
    return errs, list(all_seen.values())


# --------------------------------------------------------------------------- #
# Ingest
# --------------------------------------------------------------------------- #

def cmd_ingest(rv: Review, stage: str, agent: str) -> dict:
    version = require_protocol(rv)
    work = rv.work_dir(stage)
    done_dir = work / "done"
    report = {"stage": stage, "batches": 0, "accepted": 0, "rejected": 0, "missing_output": 0, "errors": []}
    for batch_path in batch_files(work):
        batch = json.loads(batch_path.read_text())
        out_path = _output_path(batch_path, stage)
        if not out_path.exists():
            report["missing_output"] += 1
            continue
        report["batches"] += 1
        if batch["_criteria_hash"] not in rv.accepted_criteria_hashes(stage):
            report["errors"].append(f"{batch['batch_id']}: criteria or skill changed since this batch was made; "
                                    "its output is discarded")
            report["rejected"] += len(batch["items"])
            _archive(batch_path, out_path, done_dir)
            continue
        accepted_rows: List[dict] = []
        items = {it["pmid"]: it for it in batch["items"]}
        base = {"stage": stage, "batch_id": batch["batch_id"], "agent": agent, "ingested_at": now(),
                "criteria_hash": batch["_criteria_hash"],
                # The version the judge's batch was made under; its criteria for this stage are current.
                "protocol_version": batch.get("_protocol_version", version)}

        if stage in ("abstract", "fulltext"):
            try:
                lines = read_jsonl(out_path)
            except LedgerError as exc:
                report["errors"].append(f"{batch['batch_id']}: {exc}")
                report["rejected"] += len(items)
                _archive(batch_path, out_path, done_dir)
                continue
            ids = list(batch["criteria"])
            seen = set()
            for rec in lines:
                pmid = str(rec.get("pmid", ""))
                if pmid not in items:
                    report["errors"].append(f"{batch['batch_id']}: pmid {pmid!r} is not in this batch")
                    continue
                if pmid in seen:
                    report["errors"].append(f"{batch['batch_id']}: pmid {pmid} appears twice; first kept")
                    continue
                seen.add(pmid)
                text = evidence_text(rv.doc_dir(pmid), items[pmid]["text_file"]) if stage == "fulltext" else None
                errs, flags = validate_screening(rec, stage, ids, text)
                if batch["_input_hashes"][pmid] != rv.input_hash(stage, pmid):
                    errs.append(f"pmid {pmid}: the input changed after the batch was made")
                if errs:
                    report["errors"] += [f"{batch['batch_id']}: {e}" for e in errs]
                    continue
                sel_rows: List[dict] = []
                decision = rec["decision"]
                if "_analyses_hashes" in batch:
                    # Combined: an included study carries a decision for every analysis x target.
                    # It stays included only if some analysis is eligible for some target.
                    if batch["_analyses_hashes"][pmid] != rv.input_hash("selection", pmid):
                        report["errors"].append(f"{batch['batch_id']}: pmid {pmid}: analyses changed after "
                                                "the batch was made")
                        continue
                    if decision == "include":
                        lines_sel = [dict(r, pmid=pmid) for r in rec.get("analyses") or [] if isinstance(r, dict)]
                        serrs, recs = validate_selection(lines_sel, items[pmid], batch["targets"],
                                                         list(batch["selection_criteria"]),
                                                         batch.get("selection_instructions"), text=text)
                        if serrs:
                            report["errors"] += [f"{batch['batch_id']}: {e}" for e in serrs]
                            continue
                        sel_rows = [dict(base, stage="selection", pmid=pmid,
                                         input_hash=batch["_analyses_hashes"][pmid], analysis_id=r["analysis_id"],
                                         target=r["target"], include=r["include"], criteria=r["criteria"],
                                         reason=r["reason"].strip(), **_instr_flag(r)) for r in recs]
                        if not any(r["include"] for r in sel_rows):
                            decision = "exclude"
                            flags["no_eligible_analysis"] = True
                    flags["judged_decision"] = rec["decision"]
                row = dict(base, pmid=pmid, input_hash=batch["_input_hashes"][pmid],
                           decision=decision, criteria=rec["criteria"], reason=rec["reason"].strip(),
                           **({"evidence": rec.get("evidence")} if stage == "fulltext" else {}),
                           **({"text_view": items[pmid]["text_view"]} if items[pmid].get("text_view") else {}),
                           **({"model": rec["model"]} if rec.get("model") else {}), **flags)
                accepted_rows.append(row)
                if sel_rows:
                    append_jsonl(rv.decisions_path("selection"), sel_rows)
            not_returned = set(items) - seen
            if not_returned:
                report["errors"].append(f"{batch['batch_id']}: no output for {sorted(not_returned)[:5]}"
                                        f"{'...' if len(not_returned) > 5 else ''} ({len(not_returned)} items)")
            append_jsonl(rv.decisions_path(stage), accepted_rows)

        elif stage == "extraction":
            for pmid, item in items.items():
                f = out_path / f"{pmid}.json"
                if not f.exists():
                    report["errors"].append(f"{batch['batch_id']}: no output file for pmid {pmid}")
                    continue
                try:
                    out = json.loads(f.read_text())
                except json.JSONDecodeError as exc:
                    report["errors"].append(f"{batch['batch_id']}: {f.name} is not valid JSON ({exc.msg})")
                    continue
                errs, record = validate_extraction(out, item, rv)
                if batch["_input_hashes"][pmid] != rv.input_hash(stage, pmid):
                    errs.append(f"pmid {pmid}: the document changed after the batch was made")
                if errs:
                    report["errors"] += [f"{batch['batch_id']}: {e}" for e in errs]
                    continue
                record.update(base, input_hash=batch["_input_hashes"][pmid])
                record["input_view"] = batch.get("input_view", "full")
                write_json(rv.root / "analyses" / f"{pmid}.json", record)
                accepted_rows.append(record)

        elif stage == "selection":
            try:
                lines = read_jsonl(out_path)
            except LedgerError as exc:
                report["errors"].append(f"{batch['batch_id']}: {exc}")
                report["rejected"] += len(items)
                _archive(batch_path, out_path, done_dir)
                continue
            by_pmid: Dict[str, List[dict]] = {}
            for rec in lines:
                by_pmid.setdefault(str(rec.get("pmid", "")), []).append(rec)
            global_ids = list(batch["criteria"])
            complete_pmids = set()
            for pmid, item in items.items():
                if batch["_input_hashes"][pmid] != rv.input_hash(stage, pmid):
                    report["errors"].append(f"{batch['batch_id']}: pmid {pmid}: analyses changed after the batch was made")
                    continue
                doc_dir = rv.doc_dir(pmid)
                text = evidence_text(doc_dir, item.get("text_file")) if (doc_dir / "text.md").exists() else None
                errs, recs = validate_selection(by_pmid.get(pmid, []), item, batch["targets"], global_ids,
                                                batch.get("instructions"), text=text, allow_partial=True)
                if recs:
                    # Accept valid (analysis x target) decisions so retries only re-judge missing/rejected pairs.
                    # cmd_export still refuses any study or analysis missing decisions.
                    view_meta = {"text_view": item.get("text_view", "full")}
                    if item.get("selection_text_version"):
                        view_meta["selection_text_version"] = item["selection_text_version"]
                    rows = [dict(base, pmid=pmid, input_hash=batch["_input_hashes"][pmid], analysis_id=r["analysis_id"],
                                 target=r["target"], include=r["include"], criteria=r["criteria"],
                                 reason=r["reason"].strip(), **_instr_flag(r), **view_meta,
                                 **({"output_format": "compact"} if batch.get("selection_format") == "compact" else {}))
                            for r in recs]
                    append_jsonl(rv.decisions_path(stage), rows)
                    accepted_rows.extend(rows)
                if errs:
                    report["errors"] += [f"{batch['batch_id']}: {e}" for e in errs]
                else:
                    complete_pmids.add(pmid)
            n_items = len(items)
            n_ok = len(complete_pmids)
            report["accepted"] += n_ok
            report["rejected"] += n_items - n_ok
            _archive(batch_path, out_path, done_dir)
            continue

        n_items = len(items)
        n_ok = len({r["pmid"] for r in accepted_rows})
        report["accepted"] += n_ok
        report["rejected"] += n_items - n_ok
        _archive(batch_path, out_path, done_dir)
    return report


def _archive(batch_path: Path, out_path: Path, done_dir: Path) -> None:
    done_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
    for p in (batch_path, out_path, batch_path.with_suffix(".texts.md")):
        if p.exists():
            shutil.move(str(p), str(done_dir / f"{stamp}_{p.name}"))


# --------------------------------------------------------------------------- #
# Importing pre-extracted analyses (records mode)
# --------------------------------------------------------------------------- #

_SPACE_NAMES = {"MNI": "MNI", "TAL": "TAL", "TALAIRACH": "TAL"}
_SPACE_LINE = re.compile(r"^-?\s*coordinate space:\s*(.+)$", re.I | re.M)


def _space(value: Optional[str]) -> Optional[str]:
    v = re.sub(r"[^A-Z]", "", (value or "").upper())
    if v.startswith("MNI"):
        return "MNI"
    return _SPACE_NAMES.get(v) or ("TAL" if v.startswith("TAL") else None)


def cmd_import_analyses(rv: Review, agent: str) -> dict:
    """Write analyses/<pmid>.json from pre-extracted records, for studies pending extraction.

    review.yaml `extraction.records` names a folder of <pmid>.analyses.json files, each
    {"analyses": [{"key", "name", "description", "table_id", "points": [{"coordinates",
    "space", "values"}], "document"}]}. This replaces the judged extraction stage: the
    record is the extractor. Points keep verification "source", since there is no table
    grid to check them against, and export accepts them. A point with no space takes the
    space its analysis states ("coordinate space: Talairach"). An analysis with no points
    is left out, as a judged extraction would leave it out. A study with no record file
    stays pending, and is reported.
    """
    records = records_source(rv.spec)
    if not records:
        raise LedgerError("review.yaml sets no extraction.records folder or extraction.neurostore")
    folder = Path(records).expanduser()
    folder = folder if folder.is_absolute() else rv.root / folder
    if not folder.is_dir():
        hint = "; run `neurostore.py records REVIEW` first" if "neurostore" in (rv.spec.get("extraction") or {}) else ""
        raise LedgerError(f"extraction.records folder {folder} does not exist{hint}")
    version = require_protocol(rv)
    report = {"imported": 0, "with_analyses": 0, "analyses": 0, "points": 0, "space_from_analysis": 0,
              "space_unknown": 0, "no_record": []}
    crit_hash = rv.criteria["extraction"]["hash"]
    for pmid in rv.pending("extraction"):
        if pmid in rv.reparse:
            report.setdefault("reparse", []).append(pmid)     # judged from the article instead
            continue
        src = folder / f"{pmid}.analyses.json"
        if not src.exists():
            report["no_record"].append(pmid)
            continue
        raw = src.read_bytes()
        analyses, tables = [], {}
        for a in json.loads(raw).get("analyses", []):
            stated = _SPACE_LINE.search(a.get("document") or "")
            fallback = _space(stated.group(1)) if stated else None
            pts = []
            for p in a.get("points") or []:
                xyz = p.get("coordinates")
                if not (isinstance(xyz, list) and len(xyz) == 3
                        and all(type(v) in (int, float) and math.isfinite(v) and abs(v) <= 200 for v in xyz)):
                    continue
                space = _space(p.get("space"))
                if space is None and fallback:
                    space = fallback
                    report["space_from_analysis"] += 1
                report["space_unknown"] += space is None
                values = [{"kind": v["kind"], "value": v.get("value")} for v in p.get("values") or []
                          if isinstance(v, dict) and v.get("kind") in POINT_VALUE_KINDS]
                pts.append({"xyz": [float(v) for v in xyz], "space": space, "values": values,
                            "verification": "source"})
            if not pts:
                continue
            tid = a.get("table_id") or "record"
            tables.setdefault(tid, 0)
            tables[tid] += len(pts)
            analyses.append({
                "analysis_id": f"{pmid}-{a.get('key') or len(analyses) + 1}",
                "table_id": tid, "table_label": tid, "table_caption": "",
                "name": a.get("name"),
                # The record's structured account of the contrast is what selection judges.
                "description": a.get("document") or a.get("description"),
                "n_points": len(pts), "points": pts,
            })
        record = {"pmid": pmid,
                  "tables": [{"table_id": t, "status": "imported", "space": None, "note": None, "points": n,
                              "verified_row": 0, "verified_table_only": 0, "unverified": 0, "from_records": n}
                             for t, n in tables.items()],
                  "analyses": analyses, "stage": "extraction", "batch_id": "import", "agent": agent,
                  "ingested_at": now(), "criteria_hash": crit_hash, "input_hash": rv.input_hash("extraction", pmid),
                  "protocol_version": version, "source": {"path": str(src), "sha256": sha(raw)}}
        write_json(rv.root / "analyses" / f"{pmid}.json", record)
        report["imported"] += 1
        report["with_analyses"] += bool(analyses)
        report["analyses"] += len(analyses)
        report["points"] += sum(x["n_points"] for x in analyses)
    return report


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# Package lock: the skill and judge files a workspace was installed with
# --------------------------------------------------------------------------- #

LOCK_NAME = ".synthesizer.lock"
# Workspaces installed before the package was renamed (autonima-skills) keep their lock, which
# is read until install.sh or `ledger.py lock` writes the new one.
OLD_LOCK_NAMES = (".autonima-skills.lock",)


def lock_file(workspace: Path) -> Path:
    """The workspace's lock: the current name, else an old one, else where the current one goes."""
    for name in (LOCK_NAME, *OLD_LOCK_NAMES):
        if (workspace / name).exists():
            return workspace / name
    return workspace / LOCK_NAME


def _tree_hashes(root: Path, prefix: str, names: str = "*") -> Dict[str, str]:
    out = {}
    if root.is_dir():
        for path in sorted(root.rglob(names)):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                out[f"{prefix}/{path.relative_to(root).as_posix()}"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def installed_files(workspace: Path) -> Dict[str, str]:
    """What a review in this workspace runs on: the package's skills, which install.sh links, so
    an edit to the package is live; and the judge definitions and judge settings in the
    workspace's .claude/agents, or the package's agents/ when the workspace has none."""
    agents = workspace / ".claude" / "agents"
    if not agents.is_dir():
        agents = SKILLS_ROOT.parent / "agents"
    return {**_tree_hashes(SKILLS_ROOT, "skills"), **_tree_hashes(agents, "agents", "cbma-*.md"),
            **_tree_hashes(agents, "agents", "judge_*.json")}


def _files_sha(files: Dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def cmd_lock(workspace: Path) -> dict:
    """Record the installed files, so that status can show any later edit to them."""
    import subprocess
    files = installed_files(workspace)
    # The interpreter that ran the lock is the one the review's scripts run with: install.sh
    # runs this with the workspace's environment (.venv), built from the package's uv.lock.
    lock = {"package": str(SKILLS_ROOT.parent), "locked_at": now(), "sha256": _files_sha(files), "git": None,
            "python": sys.executable, "files": files}
    def git(*args):
        return subprocess.run(["git", "-C", str(SKILLS_ROOT.parent), *args], capture_output=True, text=True,
                              check=True).stdout.strip()
    try:
        lock["git"] = {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain", "--", "."))}
    except (OSError, subprocess.CalledProcessError):
        pass                                            # not a git checkout: the file hashes still hold
    write_json(workspace / LOCK_NAME, lock)
    for name in OLD_LOCK_NAMES:          # superseded by the lock just written
        (workspace / name).unlink(missing_ok=True)
    return {k: v for k, v in lock.items() if k != "files"} | {"files": len(files)}


def find_cli(name: str, extra_dirs: Optional[List[Path]] = None) -> Optional[str]:
    """Locate a CLI binary on PATH, falling back to common macOS/Linux user install dirs.

    Desktop coding agents (Claude Desktop, Codex App, Antigravity) often launch subprocesses
    with a stripped GUI PATH that omits Homebrew, ~/.local/bin, or npm/nvm global bins.
    """
    import shutil
    hit = shutil.which(name)
    if hit:
        return hit
    home = Path.home()
    dirs: List[Path] = list(extra_dirs) if extra_dirs is not None else [
        home / ".local" / "bin",
        home / ".claude" / "local",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".npm-global" / "bin",
        home / ".volta" / "bin",
        home / ".bun" / "bin",
        home / ".cargo" / "bin",
    ]
    if extra_dirs is None:
        nvm = home / ".nvm" / "versions" / "node"
        if nvm.is_dir():
            for ver in sorted(nvm.iterdir(), reverse=True):
                dirs.append(ver / "bin")
    search_path = os.pathsep.join(str(d) for d in dirs if d.is_dir())
    if not search_path:
        return None
    try:
        return shutil.which(name, path=search_path)
    except TypeError:
        return None


def judge_endpoint(spec: dict) -> Tuple[str, Optional[str], Optional[str]]:
    """An openai-compatible review's endpoint (default: Ollama on this machine), the name of the
    environment variable holding its key, and the key itself (None when unset or not needed)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import single_response  # noqa: E402
    judges = spec.get("judges") or {}
    key_env = judges.get("api_key_env")
    return (judges.get("endpoint") or single_response.DEFAULT_ENDPOINT, key_env,
            os.environ.get(key_env) if key_env else None)


def endpoint_checks(spec: dict, add) -> None:
    """The judges' model server: reachable, serving the model, enforcing the response schema,
    and with a context window that fits a batch. One small real call (the probe) loads the model,
    so Ollama then reports the context window it actually runs with."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import single_response  # noqa: E402
    endpoint, key_env, key = judge_endpoint(spec)
    model = (spec.get("judges") or {}).get("model")
    if not model:
        add("judge_endpoint", False, "judges.model is not set: the name the server serves the model under")
        return
    if key_env and not key:
        add("judge_endpoint", False, f"judges.api_key_env names {key_env}, which is not set in this shell; "
                                     "the user exports it before starting the agent (never paste it into chat)")
        return
    try:
        result = single_response.probe(endpoint, model, "low", key, timeout=600)
    except (single_response.EndpointError, ValueError, TimeoutError) as exc:
        hint = ""
        if single_response.is_loopback(endpoint) and "unreachable" in str(exc):
            hint = " Start the server (Ollama: `ollama serve`, then `ollama pull " + model + "`)."
        add("judge_endpoint", False, f"{type(exc).__name__}: {str(exc)[:400]}{hint}")
        return
    identity = single_response.endpoint_identity(endpoint, model, key)
    weights = ", ".join(str(identity[k]) for k in ("parameter_size", "quantization_level") if identity.get(k))
    add("judge_endpoint", True, f"{endpoint} serves {model}" + (f" ({weights})" if weights else "")
        + (f", digest {single_response.identity_tag(identity)}" if identity.get("digest") else "")
        + f"; a small call took {result['seconds']}s"
        + ("; the model refused temperature, so judges sample at its default"
           if "temperature" in result.get("params_dropped", []) else ""))
    add("judge_schema", result["schema_enforced"],
        "the server constrains replies to the response schema" if result["schema_enforced"] else
        "the server ignored the response schema (response_format json_schema); judges would often return "
        f"unusable replies. Use a server that enforces it (Ollama, vLLM, llama.cpp, LM Studio). "
        f"Reply: {result['reply']!r}")
    add("judge_effort", True,
        "the model accepts reasoning effort, so each judge's effort applies" if result["effort_applied"] else
        "the model refused reasoning_effort: judges run at its default reasoning, and each attempt records that",
        required=False)
    context = identity.get("context_length")
    if type(context) is not int:
        add("judge_context", True, "the server does not report its context window; replies cut off or "
                                   "truncated prompts are refused per call", required=False)
    elif context < single_response.MIN_CONTEXT:
        add("judge_context", False,
            f"context window {context} tokens ({identity.get('context_source')}) is below the "
            f"{single_response.MIN_CONTEXT} a batch needs. Ollama: set OLLAMA_CONTEXT_LENGTH="
            f"{single_response.RECOMMENDED_CONTEXT} before `ollama serve`; vLLM: --max-model-len")
    else:
        add("judge_context", context >= single_response.RECOMMENDED_CONTEXT,
            f"context window {context} tokens ({identity.get('context_source')})"
            + ("" if context >= single_response.RECOMMENDED_CONTEXT else
               f"; under {single_response.RECOMMENDED_CONTEXT}, the largest full-text batches may not fit "
               "(those replies are refused and retried, and --size 1 helps)"),
            required=False)


def cmd_check(rv: "Review", harness: str = "claude") -> dict:
    """Before registration: can everything this review.yaml will need be imported and run?

    A missing package should surface while planning, not halfway through retrieval or at the
    meta-analysis. Checks the interpreter against the workspace lock, the Elsevier parser when a
    source declares `format: elsevier`, NiMARE when there are selection targets, and the judges'
    CLI and its login (judges run `claude -p` with the CLI's own login, not the session's)."""
    import importlib
    import shutil
    import subprocess
    checks: List[dict] = []

    def add(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"check": name, "ok": bool(ok), "required": required, "detail": detail})

    workspace = find_workspace(rv.root)
    lock_path = lock_file(workspace)
    locked = json.loads(lock_path.read_text()).get("python") if lock_path.exists() else None
    if locked:
        add("python", Path(locked) == Path(sys.executable),
            f"running {sys.executable}" if Path(locked) == Path(sys.executable)
            else f"running {sys.executable}; run the scripts with the workspace's {locked}")
    else:
        add("python", True, "the workspace lock names no interpreter; re-run install.sh to build the "
                            "workspace environment from uv.lock", required=False)

    def importable(*modules: str) -> Optional[str]:
        for m in modules:
            try:
                importlib.import_module(m)
            except Exception as exc:  # noqa: BLE001 - any import failure means "not usable"
                return f"{m}: {type(exc).__name__}: {exc}"
        return None

    sources = (rv.spec.get("fulltext") or {}).get("sources") or []
    if any(isinstance(s, dict) and s.get("format") == "elsevier" for s in sources):
        err = importable("elsevier_coordinate_extraction.extract.text",
                         "elsevier_coordinate_extraction.table_extraction")
        add("elsevier_parser", err is None, err or "importable",)
    if (rv.spec.get("selection") or {}).get("targets"):
        err = importable("nimare")
        if err is None:
            import nimare  # type: ignore
            add("nimare", True, f"nimare {getattr(nimare, '__version__', '?')}")
        else:
            add("nimare", False, err)
    if "neurostore" in (rv.spec.get("search") or {}):
        # Not required: a warning to show while the query can still change for free.
        sys.path.insert(0, str(SKILLS_ROOT / "neurostore" / "scripts"))
        import neurostore  # type: ignore
        try:
            query, _ = neurostore.resolve_query(rv.spec)
            terms = neurostore.imaging_terms(query)
            add("neurostore_query", not terms,
                f"imaging terms {terms}: {neurostore.IMAGING_WARNING}" if terms else "no imaging-method terms",
                required=False)
        except neurostore.NeuroStoreError as exc:
            add("neurostore_query", False, str(exc))
    if harness == "openai-compatible":
        endpoint_checks(rv.spec, add)
        return {"ok": all(c["ok"] for c in checks if c["required"]), "checks": checks}
    cli = {"claude": "claude", "codex": "codex", "gemini": "gemini"}[harness]
    cli_path = find_cli(cli)
    if not cli_path:
        add("judge_cli", False,
            f"`{cli}` is not on PATH; judges run as `{cli}` sessions "
            "(install and sign in to the CLI, or use your desktop coding agent's built-in subagent fallback)")
    elif harness == "claude":
        try:
            ok = subprocess.run([cli_path, "auth", "status"], capture_output=True, timeout=60).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        add("judge_cli", ok, "logged in" if ok else
            "the claude CLI is not logged in; the user runs `claude auth login` in a terminal")
    elif harness == "gemini":
        gemini_dir = Path.home() / ".gemini"
        settings_auth = False
        settings_file = gemini_dir / "settings.json"
        if settings_file.exists():
            try:
                gsettings = json.loads(settings_file.read_text())
                if isinstance(gsettings, dict):
                    sec_auth = (gsettings.get("security") or {}).get("auth") or {}
                    settings_auth = bool(sec_auth.get("selectedType") or gsettings.get("selectedAuthType"))
            except (OSError, ValueError):
                pass
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            add("judge_cli", True, "API key set")
        elif os.environ.get("GOOGLE_GENAI_USE_VERTEXAI") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            add("judge_cli", True, "Vertex AI / ADC configured")
        elif (gemini_dir / "oauth_creds.json").exists() or settings_auth:
            add("judge_cli", True, "logged in (~/.gemini)")
        else:
            add("judge_cli", False,
                "the gemini CLI does not appear to be logged in; run `gemini` in a terminal to sign in, "
                "or set GEMINI_API_KEY")
    else:
        try:
            proc = subprocess.run([cli_path, "login", "status"], capture_output=True, text=True, timeout=60)
            combined = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode == 0:
                add("judge_cli", True, "logged in")
            elif re.search(r"unrecognized|unknown (?:sub)?command|unexpected argument", combined, re.I):
                add("judge_cli", True, f"`{cli}` found (login status check unsupported by this CLI version)")
            else:
                add("judge_cli", False, "the codex CLI is not logged in; the user runs `codex login` in a terminal")
        except (OSError, subprocess.TimeoutExpired):
            add("judge_cli", False, "could not verify codex CLI login status")
    return {"ok": all(c["ok"] for c in checks if c["required"]), "checks": checks}


def package_drift(workspace: Path) -> dict:
    """Compare the installed files with the workspace's lock. Stage skills are already part of
    every decision's criteria hash; this also covers the scripts, the orchestrator and the judge
    settings, which are not."""
    path = lock_file(workspace)
    if not path.exists():
        return {"lock": "none", "hint": f"run install.sh, or `ledger.py lock {workspace}`"}
    lock = json.loads(path.read_text())
    old, new = lock.get("files", {}), installed_files(workspace)
    report = {"lock": "ok", "sha256": lock.get("sha256", "")[:16], "locked_at": lock.get("locked_at"),
              **({"git_commit": lock["git"]["commit"][:12]} if lock.get("git") else {}),
              **({"python": lock["python"]} if lock.get("python") else {})}
    if lock.get("package") != str(SKILLS_ROOT.parent):
        # Informational: a moved or re-cloned package with the same files is the same package.
        report["package_moved"] = {"locked": lock.get("package"), "running": str(SKILLS_ROOT.parent)}
    changed = sorted(k for k in old.keys() & new.keys() if old[k] != new[k])
    added, removed = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
    if changed or added or removed:
        report.update(lock="drift", changed=changed, added=added, removed=removed,
                      hint="the installed skills or judge settings differ from the workspace lock. "
                           "Show the user; re-lock only if they confirm the change was intended")
    return report


# --------------------------------------------------------------------------- #
# Protocol registration: what was registered, when, and every amendment since
# --------------------------------------------------------------------------- #
#
# REVIEW/protocol/v001.json, v002.json, ... are append-only. Each version holds review.yaml, the
# stage criteria hashes (which cover the stage skills) and the judge settings, and is chained to
# the one before it by hash. Judging, ingesting and exporting refuse to run while the live
# protocol differs from the latest version. Before any judgment, `register` records a new
# version freely. After one, only `amend`, confirmed by a person at a terminal with a reason,
# can: an agent's shell has no terminal. This is a guardrail and an audit trail. A local file
# cannot prove when it was written; Neurosynth Compose's server-side registration can.

JUDGES = {"abstract": "cbma-abstract-screener", "fulltext": "cbma-fulltext-screener",
          "extraction": "cbma-extractor", "selection": "cbma-selector"}
JUDGE_SETTING_FILES = ("judge_input_views", "judge_output_formats", "judge_thinking_budgets")


def judge_definition(review_root: Path, stage: str) -> Path:
    """The workspace's copy of a judge's definition (install.sh puts one in .claude/agents),
    or the package's own when the workspace has none, as in a Codex workspace."""
    mine = find_workspace(review_root) / ".claude" / "agents" / f"{JUDGES[stage]}.md"
    return mine if mine.is_file() else SKILLS_ROOT.parent / "agents" / f"{JUDGES[stage]}.md"


def judge_effort(review_root: Path, stage: str) -> str:
    m = re.search(r"^effort:\s*(\S+)", judge_definition(review_root, stage).read_text(), re.M)
    return m.group(1) if m else "default"


def judge_settings(review_root: Path) -> dict:
    """Everything outside review.yaml that changes how a judge works: each judge's effort, and the
    workspace's judge setting files."""
    agents = find_workspace(review_root) / ".claude" / "agents"
    settings = {"efforts": {s: judge_effort(review_root, s) for s in STAGES}}
    for name in JUDGE_SETTING_FILES:
        path = agents / f"{name}.json"
        settings[name] = json.loads(path.read_text()) if path.exists() else None
    return settings


def _transport_prompt_sha() -> Optional[str]:
    """Hash of the transport prompt constants (ROLE / COMPACT_SELECTION) so edits register."""
    try:
        import single_response  # noqa: E402
        return sha([single_response.VERSION, single_response.ROLE, single_response.COMPACT_SELECTION])
    except Exception:  # noqa: BLE001
        return None


def protocol_state(rv: "Review") -> dict:
    """The parts of the live protocol a registered version must match."""
    state = {"spec_sha256": hashlib.sha256(json.dumps(rv.spec, sort_keys=True).encode()).hexdigest(),
             "criteria_hashes": {s: rv.criteria[s]["hash"] for s in STAGES},
             "judge_settings": judge_settings(rv.root)}
    tsha = _transport_prompt_sha()
    if tsha:
        state["transport_sha256"] = tsha
    return state


def _record_sha(record: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in record.items() if k != "sha256"},
                                     sort_keys=True).encode()).hexdigest()


def protocol_versions(rv: "Review") -> List[dict]:
    """Every registered version, oldest first, after checking that none was edited, removed or
    re-chained, and that no decision names a version that is not there."""
    versions = []
    for path in sorted((rv.root / "protocol").glob("v*.json")):
        record = json.loads(path.read_text())
        n = len(versions) + 1
        if path.name != f"v{n:03d}.json" or record.get("version") != n:
            raise LedgerError(f"protocol/{path.name}: expected v{n:03d}.json; a version is missing or renamed")
        if record.get("sha256") != _record_sha(record):
            raise LedgerError(f"protocol/{path.name} was edited after it was registered")
        if record.get("previous_sha256") != (versions[-1]["sha256"] if versions else None):
            raise LedgerError(f"protocol/{path.name} does not follow v{n - 1:03d}; the chain was rewritten")
        versions.append(record)
    named = {r.get("protocol_version") for r in recorded_judgments(rv)} - {None}
    if named and max(named) > len(versions):
        raise LedgerError(f"decisions name protocol v{max(named):03d}, but only {len(versions)} versions exist; "
                          "protocol/ was altered")
    return versions


def recorded_judgments(rv: "Review") -> List[dict]:
    """Every recorded decision, valid or not, and every accepted extraction."""
    rows = [r for s in STAGES for r in read_jsonl(rv.decisions_path(s))]
    for path in sorted((rv.root / "analyses").glob("*.json")):
        rows.append(json.loads(path.read_text()))
    return rows


def _differences(head: dict, state: dict) -> List[str]:
    out = []
    if head["spec_sha256"] != state["spec_sha256"]:
        out.append("review.yaml")
    out += [f"{s} criteria or skill" for s in STAGES if head["criteria_hashes"][s] != state["criteria_hashes"][s]]
    out += [f"judge setting {k}" for k in sorted(state["judge_settings"])
            if head["judge_settings"].get(k) != state["judge_settings"][k]]
    if head.get("transport_sha256") and head["transport_sha256"] != state.get("transport_sha256"):
        out.append("transport prompt")
    return out


def require_protocol(rv: "Review") -> int:
    """The version in force, or a LedgerError saying what the user must do first."""
    versions = protocol_versions(rv)
    if not versions:
        raise LedgerError("no registered protocol. Show the user the numbered criteria (`ledger.py init`), and "
                          "once they confirm them, run `ledger.py register REVIEW`")
    head = versions[-1]
    changed = _differences(head, protocol_state(rv))
    if changed:
        what = ", ".join(changed)
        if not recorded_judgments(rv):
            raise LedgerError(f"{what} changed since protocol v{head['version']:03d}. Nothing has been judged yet: "
                              "once the user confirms the change, run `ledger.py register REVIEW`")
        raise LedgerError(f"{what} changed since protocol v{head['version']:03d} was registered, and judgments "
                          "exist. Only a person can amend a protocol: ask the user to run `ledger.py amend REVIEW "
                          "--reason \"...\"` in their own terminal, or revert the change. Never run amend yourself")
    return head["version"]


def _new_version(rv: "Review", versions: List[dict], kind: str, reason: Optional[str]) -> dict:
    workspace = find_workspace(rv.root)
    lock = lock_file(workspace)
    package = None
    if lock.exists():
        locked = json.loads(lock.read_text())
        package = {"lock_sha256": locked.get("sha256"), "git": locked.get("git"),
                   "drift": package_drift(workspace)["lock"]}
    judged = Counter(r.get("stage", "extraction") for r in recorded_judgments(rv))
    record = {"version": len(versions) + 1, "kind": kind, "registered_at": now(), "reason": reason,
              **protocol_state(rv), "review_yaml": (rv.root / "review.yaml").read_text(), "package": package,
              "judgments_recorded_before": dict(judged),
              "previous_sha256": versions[-1]["sha256"] if versions else None}
    record["sha256"] = _record_sha(record)
    path = rv.root / "protocol" / f"v{record['version']:03d}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8") as fh:              # never overwrite a version
        fh.write(json.dumps(record, indent=1, ensure_ascii=False) + "\n")
    return record


def _summary(record: dict) -> dict:
    return {k: record[k] for k in ("version", "kind", "registered_at", "reason")} | {"sha256": record["sha256"][:16]}


def cmd_register(rv: "Review", reason: Optional[str]) -> dict:
    """Register the protocol, or record a revision made before anything was judged."""
    versions = protocol_versions(rv)
    if versions and not _differences(versions[-1], protocol_state(rv)):
        return {"unchanged": True, **_summary(versions[-1])}
    if versions and recorded_judgments(rv):
        raise LedgerError("judgments exist, so this change is an amendment. Only a person can amend a protocol: "
                          "ask the user to run `ledger.py amend REVIEW --reason \"...\"` in their own terminal")
    record = _new_version(rv, versions, "registration" if not versions else "revision", reason)
    out = _summary(record)
    if record["judgments_recorded_before"]:
        out["warning"] = (f"registered after {sum(record['judgments_recorded_before'].values())} judgments were "
                          "already recorded; report this with the results")
    return out


def _confirm(prompt: str) -> str:
    """A person's answer at a terminal. An agent's shell has none, so this is where amendments stop."""
    if not sys.stdin.isatty():
        raise LedgerError("amendments are confirmed by a person at a terminal, and this one has none. "
                          "Ask the user to run this command in their own terminal")
    return input(prompt)


def _reopened_count(rv: "Review", stage: str, old_hash: str) -> int:
    if stage == "extraction":
        count = 0
        for path in sorted((rv.root / "analyses").glob("*.json")):
            if json.loads(path.read_text()).get("criteria_hash") == old_hash:
                count += 1
        return count
    keys = set()
    for r in read_jsonl(rv.decisions_path(stage)):
        if r.get("criteria_hash") == old_hash:
            key = (r["pmid"], r["analysis_id"], r["target"]) if stage == "selection" else (r["pmid"],)
            keys.add(key)
    return len(keys)


def cmd_amend(rv: "Review", reason: str) -> dict:
    import difflib
    if not reason or not reason.strip():
        raise LedgerError("an amendment needs --reason: why the protocol changes, in a sentence")
    versions = protocol_versions(rv)
    if not versions:
        raise LedgerError("no registered protocol to amend; run `ledger.py register REVIEW` first")
    head, state = versions[-1], protocol_state(rv)
    changed = _differences(head, state)
    if not changed:
        raise LedgerError(f"nothing differs from protocol v{head['version']:03d}; there is nothing to amend")
    n = head["version"] + 1
    print(f"Amending protocol v{head['version']:03d} -> v{n:03d}: {', '.join(changed)}")
    print("".join(difflib.unified_diff(head["review_yaml"].splitlines(True),
                                       (rv.root / "review.yaml").read_text().splitlines(True),
                                       f"review.yaml (v{head['version']:03d})", "review.yaml (now)")))
    for k in sorted(state["judge_settings"]):
        if head["judge_settings"].get(k) != state["judge_settings"][k]:
            print(f"{k}: {json.dumps(head['judge_settings'].get(k))} -> {json.dumps(state['judge_settings'][k])}")
    for s in STAGES:
        if head["criteria_hashes"][s] != state["criteria_hashes"][s]:
            reopened = _reopened_count(rv, s, head["criteria_hashes"][s])
            print(f"{s}: criteria change; {reopened} recorded decisions will be judged again")
    print(f"Reason: {reason.strip()}")
    if _confirm(f'Type "amend v{n:03d}" to register this amendment: ').strip() != f"amend v{n:03d}":
        raise LedgerError("not confirmed; the protocol is unchanged")
    return _summary(_new_version(rv, versions, "amendment", reason.strip()))


def protocol_report(rv: "Review") -> dict:
    """For status and export: the version chain and how many decisions each version made."""
    try:
        versions = protocol_versions(rv)
    except LedgerError as exc:
        return {"chain": "broken", "error": str(exc)}
    if not versions:
        return {"registered": False}
    made = Counter(r.get("protocol_version") for r in recorded_judgments(rv))
    head = versions[-1]
    return {"registered": True, "version": head["version"],
            "amendments": sum(v["kind"] == "amendment" for v in versions),
            "matches_live": not _differences(head, protocol_state(rv)),
            "versions": [dict(_summary(v), judgments=made.get(v["version"], 0)) for v in versions],
            "judgments_without_version": made.get(None, 0)}


def cmd_status(rv: Review, write: bool = True) -> dict:
    log_path = rv.root / "search" / "search_log.json"
    search_log = json.loads(log_path.read_text()) if log_path.exists() else {}
    a = Counter(r["decision"] for r in rv.valid_decisions("abstract").values())
    passed = rv.abstract_passed()
    ft_status = Counter(rv.fulltext_index.get(p, {}).get("status", "not_gathered") for p in passed)
    ft_source = Counter(rv.fulltext_index[p]["source"] for p in passed
                        if rv.fulltext_index.get(p, {}).get("source"))
    no_record = Counter()
    if text_records(rv.spec):
        # Why NeuroStore had no record of a study: read from its article instead (when fulltext.sources
        # lists more), or unavailable. Never an exclusion.
        records_index = rv.root / "neurostore" / "text_records.json"
        studies = json.loads(records_index.read_text()).get("studies", {}) if records_index.exists() else {}
        no_record = Counter(studies.get(p, {}).get("reason", "not_looked_up") for p in passed
                            if studies.get(p, {}).get("status") != "ready")
    f_dec = rv.valid_decisions("fulltext")
    f = Counter(r["decision"] for r in f_dec.values())
    ungrounded = inexact = 0
    for r in f_dec.values():
        if r.get("ungrounded_evidence") and r.get("evidence_check") != EVIDENCE_CHECK:
            # Flagged by the earlier verbatim-only check: re-check against the paper so the counts
            # mean the same for old and new decisions.
            text_path = rv.doc_dir(r["pmid"]) / "text.md"
            if text_path.exists():
                text = evidence_text(rv.doc_dir(r["pmid"]))
                hay, tp = norm_text(text), _word_pairs(text)
                m = [evidence_match(e.get("quote", ""), hay, tp) for e in r.get("evidence") or [] if isinstance(e, dict)]
                r = dict(r, ungrounded_evidence=[1 for x in m if x == "none"], inexact_evidence=[1 for x in m if x == "close"])
        ungrounded += bool(r.get("ungrounded_evidence"))
        inexact += bool(r.get("inexact_evidence"))
    no_eligible = sum(1 for r in f_dec.values() if r.get("no_eligible_analysis"))
    included = rv.fulltext_included()
    ext = {"studies": len(included), "extracted": 0, "with_analyses": 0, "analyses": 0, "points": 0,
           "points_verified_row": 0, "points_verified_table_only": 0, "points_unverified": 0,
           "points_from_records": 0, "pending": 0}
    ext_pending = set(rv.pending("extraction"))
    ext["pending"] = len(ext_pending)
    if records_source(rv.spec):
        # Records mode: say which pending studies NeuroStore had nothing for. With the judged
        # fallback the extraction stage takes those; without it they stay pending, reported.
        missing = neurostore_without_record(rv)
        ext["pending_without_record"] = sum(p in missing for p in ext_pending)
        ext["fallback"] = "judged" if judged_fallback(rv.spec) else "none"
    if rv.reparse:
        ext["reparse"] = {"studies": len(rv.reparse), "pending": sum(p in ext_pending for p in rv.reparse),
                          "without_text": sum(rv.fulltext_index.get(p, {}).get("status") not in ("available", "incomplete")
                                              for p in rv.reparse if p in passed)}
    for p in included:
        an = rv.analyses(p)
        if an is None or p in ext_pending:
            continue
        ext["extracted"] += 1
        ext["with_analyses"] += bool(an["analyses"])
        ext["analyses"] += len(an["analyses"])
        for t in an["tables"]:
            ext["points"] += t["points"]
            ext["points_verified_row"] += t["verified_row"]
            ext["points_verified_table_only"] += t["verified_table_only"]
            ext["points_unverified"] += t["unverified"]
            ext["points_from_records"] += t.get("from_records", 0)
    sel_dec = rv.valid_decisions("selection")
    targets = {}
    for t in rv.criteria["selection"]["payload"]["targets"]:
        inc = [k for k, r in sel_dec.items() if k[2] == t and r["include"]]
        targets[t] = {"analyses_included": len(inc), "studies_included": len({k[0] for k in inc})}
    status = {
        "identification": {
            "records": len(rv.records),
            "reported_by_pubmed": (search_log.get("query_result") or {}).get("reported_count"),
            "found_by_query_and_list": search_log.get("in_both_query_and_list"),
            "without_abstract": sum(1 for r in rv.records.values() if not r.get("has_abstract")),
        },
        "abstract_screening": {"screened": sum(a.values()), "include": a["include"], "uncertain": a["uncertain"],
                               "exclude": a["exclude"], "pending": len(rv.pending("abstract"))},
        "fulltext_retrieval": {"sought": len(passed), **{k: v for k, v in ft_status.items()},
                               "by_source": dict(ft_source),
                               **({"without_neurostore_record": dict(no_record)} if text_records(rv.spec) else {})},
        "fulltext_screening": {"screened": sum(f.values()), "include": f["include"], "exclude": f["exclude"],
                               "text_incomplete": f["incomplete"], "pending": len(rv.pending("fulltext")),
                               "decisions_with_ungrounded_evidence": ungrounded,
                               "decisions_with_inexact_evidence": inexact,
                               **({"text_view": dict(Counter(r.get("text_view", "full") for r in f_dec.values()))}
                                  if rv.fulltext_view != "full" else {}),
                               **({"excluded_no_eligible_analysis": no_eligible} if rv.combined else {})},
        "extraction": ext,
        "selection": {"pending_studies": len(rv.pending("selection")), "targets": targets},
        "criteria_hashes": {s: rv.criteria[s]["hash"] for s in STAGES},
        "protocol": protocol_report(rv),
        "package": package_drift(find_workspace(rv.root)),
        "generated_at": now(),
    }
    if write:
        write_json(rv.root / "results" / "prisma.json", status)
    return status


# --------------------------------------------------------------------------- #
# NiMADS export
# --------------------------------------------------------------------------- #

def cmd_export(rv: Review, allow_pending: bool, include_table_only: bool) -> dict:
    """Write results/nimads/{studyset,annotation}.json from full-text-included studies, and
    results/compose/project.json, the same review as a Compose project.

    Points are exported only when verified against their table (row-level by
    default). An analysis with a missing selection decision is left out of the
    studyset entirely rather than exported as false; without --allow-pending the
    export refuses while any are missing.
    """
    require_protocol(rv)
    protocol = protocol_report(rv)
    drop_unverified = (rv.spec.get("extraction") or {}).get("drop_unverified", True)
    targets = list(rv.criteria["selection"]["payload"]["targets"])
    sel = rv.valid_decisions("selection")
    pending_sel = rv.pending("selection")
    pending_ext = rv.pending("extraction")
    if (pending_sel or pending_ext) and not allow_pending:
        raise LedgerError(f"{len(pending_ext)} studies await extraction and {len(pending_sel)} await selection; "
                          "finish them or pass --allow-pending to export only completed studies")
    # "source": imported from a pre-extracted record, which is the extractor in that mode.
    ok_checks = ({"row", "table"} if include_table_only else {"row"}) | {"source"}
    studies, notes = [], []
    dropped = Counter()
    for pmid in rv.fulltext_included():
        a = rv.analyses(pmid)
        if a is None or pmid in pending_ext or pmid in pending_sel:
            dropped["study_pending"] += 1
            continue
        r = rv.records.get(pmid, {})
        nimads_analyses = []
        for x in a["analyses"]:
            if not all((pmid, x["analysis_id"], t) in sel for t in targets):
                dropped["analysis_without_decisions"] += 1
                continue
            pts = [p for p in x["points"] if p["verification"] in ok_checks or not drop_unverified]
            dropped["points_unverified"] += len(x["points"]) - len(pts)
            if not pts:
                dropped["analysis_no_verified_points"] += 1
                continue
            nimads_analyses.append({
                "id": x["analysis_id"], "name": x.get("name") or x["analysis_id"],
                "description": x.get("description"), "weights": [], "conditions": [], "images": [],
                "points": [{"id": f"{x['analysis_id']}-p{i}", "coordinates": p["xyz"], "space": p["space"],
                            "kind": None, "label_id": None, "values": p["values"],
                            "analysis_id": x["analysis_id"]} for i, p in enumerate(pts)],
                "study_id": pmid,
            })
            notes.append({"analysis_id": x["analysis_id"], "annotation_id": "cbma_skills",
                          "note": {t: sel[(pmid, x["analysis_id"], t)]["include"] for t in targets}})
        if not nimads_analyses:
            continue
        studies.append({
            "id": pmid, "pmid": pmid, "doi": r.get("doi"), "name": r.get("title"), "authors": ", ".join(r.get("authors") or []),
            "year": r.get("year"), "publication": r.get("journal"), "description": None,
            # "neurostore": judged from NeuroStore's record of the study, not from the article.
            "metadata": {"fulltext_source": rv.fulltext_index.get(pmid, {}).get("source")},
            "analyses": nimads_analyses,
        })
    name = rv.spec.get("name") or rv.root.name
    studyset = {"id": f"cbma_skills_{name}", "name": name, "description": rv.spec["objective"],
                "publication": None, "doi": None, "pmid": None, "studies": studies, "protocol": protocol}
    annotation = {"id": "cbma_skills", "name": "cbma_skills_selection",
                  "description": "Analysis selection decisions recorded by the Synthesizer ledger",
                  "studyset_id": studyset["id"], "note_keys": {t: "boolean" for t in targets}, "notes": notes,
                  "protocol": protocol}
    out = rv.root / "results" / "nimads"
    write_json(out / "studyset.json", studyset)
    write_json(out / "annotation.json", annotation)
    return {"studies": len(studies), "analyses": len(notes), "targets": targets, "dropped": dict(dropped),
            "protocol": {"version": protocol["version"], "amendments": protocol["amendments"]},
            "written": [str(out / "studyset.json"), str(out / "annotation.json")],
            "compose_project": write_compose_project(rv.root)}


def write_compose_project(root: Path) -> dict:
    """results/compose/project.json: the review as a Neurosynth Compose project, written by the
    neurostore skill's compose.py from this export. No network. The export has succeeded
    whatever happens here, so a failure is reported, not raised."""
    path = Path(__file__).resolve().parents[2] / "neurostore" / "scripts" / "compose.py"
    try:
        if not path.exists():
            raise FileNotFoundError(f"the neurostore skill is not installed ({path})")
        import importlib.util
        # compose.py imports this module as `ledger`; give it this one, also when it runs as __main__.
        sys.modules.setdefault("ledger", sys.modules[__name__])
        compose = sys.modules.get("synthesizer_compose")
        if compose is None:
            spec = importlib.util.spec_from_file_location("synthesizer_compose", path)
            compose = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(compose)
            sys.modules["synthesizer_compose"] = compose
        return compose.write_project_document(Path(root))
    except Exception as exc:  # noqa: BLE001
        # A document from an earlier export would no longer match this one.
        stale = Path(root) / "results" / "compose" / "project.json"
        if stale.exists():
            stale.unlink()
        return {"written": False, "why": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="before registering: are this review's dependencies and judge CLI usable?")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--harness", choices=JUDGE_HARNESSES, default=None)
    for name in ("init", "needs-fulltext", "status"):
        p = sub.add_parser(name)
        p.add_argument("review_dir", type=Path)
        if name == "status":
            p.add_argument("--json", action="store_true")
    p = sub.add_parser("batches")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--stage", choices=STAGES, required=True)
    p.add_argument("--size", type=int, default=25)
    p.add_argument("--limit", type=int, help="batch at most this many pending items (for pilots)")
    p.add_argument("--discard", action="store_true", help="drop un-ingested batch outputs")
    p = sub.add_parser("export")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--allow-pending", action="store_true")
    p.add_argument("--include-table-only", action="store_true",
                   help="also export points verified only somewhere in the table, not within one row")
    p = sub.add_parser("import-analyses", help="records mode: analyses from pre-extracted records")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--agent", help="what produced the records, e.g. pondie (default: neurostore with "
                                   "extraction.neurostore, else records)")
    p = sub.add_parser("ingest")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--stage", choices=STAGES, required=True)
    p.add_argument("--agent", default=os.environ.get("CBMA_AGENT", "unknown"),
                   help="harness/model that produced the output, e.g. claude-code/<model id>")
    p = sub.add_parser("register", help="register the protocol (or a revision, before anything is judged)")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--reason", help="optional for the first registration")
    p = sub.add_parser("amend", help="a person, at a terminal: amend the registered protocol")
    p.add_argument("review_dir", type=Path)
    p.add_argument("--reason", required=True, help="why the protocol changes, in a sentence")
    p = sub.add_parser("lock", help="record the installed skills and judge settings (install.sh runs this)")
    p.add_argument("workspace", type=Path)
    args = ap.parse_args(list(argv) if argv is not None else None)

    if args.cmd == "lock":
        print(json.dumps(cmd_lock(args.workspace.resolve()), indent=1))
        return 0
    try:
        rv = Review(args.review_dir)
        if args.cmd == "init":
            for d in ("search", "docs", "fulltext", "decisions", "work", "analyses", "results"):
                (rv.root / d).mkdir(parents=True, exist_ok=True)
            shown = {s: rv.criteria[s]["criteria"] for s in STAGES}
            # Target criteria live in the payload, not the global IDs; show them too.
            target_ids = {t: v["criteria"] for t, v in rv.criteria["selection"]["payload"]["targets"].items()}
            write_json(rv.root / "results" / "criteria.json",
                       {s: {"criteria": shown[s], "hash": rv.criteria[s]["hash"],
                            **({"targets": target_ids} if s == "selection" else {})} for s in STAGES})
            print(json.dumps({**shown, "targets": target_ids}, indent=1))
            print("review.yaml is valid; criteria IDs written to results/criteria.json", file=sys.stderr)
        elif args.cmd == "check":
            harness = args.harness or (rv.spec.get("judges") or {}).get("harness") or "claude"
            report = cmd_check(rv, harness)
            print(json.dumps(report, indent=1))
            return 0 if report["ok"] else 1
        elif args.cmd == "batches":
            paths = cmd_batches(rv, args.stage, args.size, args.limit, args.discard)
            print(json.dumps({"stage": args.stage, "batches": [str(p) for p in paths],
                              "items": sum(len(json.loads(p.read_text())["items"]) for p in paths)}, indent=1))
        elif args.cmd == "ingest":
            report = cmd_ingest(rv, args.stage, args.agent)
            print(json.dumps(report, indent=1))
            return 0 if not report["errors"] else 2
        elif args.cmd == "needs-fulltext":
            path = rv.root / "fulltext" / "needed.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            passed = rv.abstract_passed()
            path.write_text("".join(f"{p}\n" for p in passed))
            print(f"{len(passed)} PMIDs passed abstract screening -> {path}")
        elif args.cmd == "import-analyses":
            agent = args.agent or ("neurostore" if "neurostore" in (rv.spec.get("extraction") or {}) else "records")
            report = cmd_import_analyses(rv, agent)
            print(json.dumps({**report, "no_record": len(report["no_record"]),
                              "no_record_pmids": report["no_record"][:50]}, indent=1))
        elif args.cmd == "export":
            print(json.dumps(cmd_export(rv, args.allow_pending, args.include_table_only), indent=1))
        elif args.cmd == "register":
            print(json.dumps(cmd_register(rv, args.reason), indent=1))
        elif args.cmd == "amend":
            print(json.dumps(cmd_amend(rv, args.reason), indent=1))
        elif args.cmd == "status":
            status = cmd_status(rv)
            print(json.dumps(status, indent=1))
            if not status["protocol"].get("matches_live", False):
                print(f"WARNING: protocol: {status['protocol']}", file=sys.stderr)
            if status["package"]["lock"] == "drift":
                print("WARNING: installed skills or judge settings differ from the workspace lock: "
                      f"{status['package']}", file=sys.stderr)
    except LedgerError as exc:
        print(f"LEDGER ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
