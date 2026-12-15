#!/usr/bin/env python3
"""Push a finished review to the user's Neurosynth Compose account, as a project.

    python compose.py login  [--start | --finish] [--no-browser]
    python compose.py whoami
    python compose.py logout
    python compose.py status REVIEW
    python compose.py push   REVIEW [--dry-run] [--public] [--maps | --no-maps]
    python compose.py pull   REVIEW
    python compose.py decline REVIEW

What a push makes, all owned by the signed-in user (references/compose-push.md has the detail):
- a NeuroStore studyset linking the study versions the review read, with no copies. A study
  whose coordinates did not come from NeuroStore as it stands (judged extraction, a reparse,
  a version that changed since the review's snapshot) gets a study version of the user's own,
  which is what Compose's extraction step makes when a user edits a study;
- a NeuroStore annotation with one true/false column per meta-analysis;
- a Compose project, private unless --public, whose curation holds every screened record in
  the PRISMA columns with the criterion that excluded it, and whose provenance carries an
  `origin` block saying the project was made by Synthesizer;
- one Compose specification and meta-analysis per meta-analysis of the review.

Maps are held back while the project is private: Compose stores maps in a NeuroVault
collection, and it makes that collection public. --maps uploads them anyway; --public
uploads them unless --no-maps.

A push is resumable and repeatable. Every id it creates is written to REVIEW/compose/link.json
at once, so a push that stopped half-way continues, and a push after an amendment updates
the same project. Nothing is deleted on the platform.

A person's fixes on Compose outlast the next push. A push first reads the project as Compose
holds it, and every study placement, analysis selection and studyset entry a person changed
since the last push is kept as they left it (REVIEW/compose/edits.json), as is anything the
review did not make. `pull` does that reading alone, writes nothing to Compose, and turns the
fixes that disagree with the judges into the review's feedback (pilot/feedback.jsonl, `via:
compose`), from which the agent proposes criteria edits.

Sign-in is Auth0's device flow: the user opens a link, signs in to Neurosynth Compose and
approves; no password or token is typed here. Tokens are kept in the user's config folder
(~/.config/synthesizer), outside any review.

Exit codes: 0 done; 2 the review is not ready, or a usage error; 3 sign-in is needed or
still pending; 4 the platform refused or failed.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "cbma-review" / "scripts"))
import ledger  # noqa: E402

USER_AGENT = "neurosynth-synthesizer"
LINK_SCHEMA = 1
ORIGIN_SCHEMA = 2
# The parts of the project a push writes (provenance.managed). A push keeps what a person
# changed in them on Compose and says so with `keeps: "edits"`, so Compose leaves them
# editable instead of locking them.
MANAGED_PARTS = ["curation", "studyset", "annotation"]
PUSHED_SCHEMA = 1
EDITS_SCHEMA = 1

# The agent running this script, from a variable its harness sets for the commands it runs.
# NeuroStore records it as declared, never verified (neurostore ADR 0025). Claude Code's
# CLAUDECODE is documented; the others are what those harnesses set as of 2026-12 and may
# change. SYNTHESIZER_AGENT overrides them all (name or name/version).
AGENT_ENV = [("CLAUDECODE", "claude-code"), ("CODEX_SANDBOX", "codex"),
             ("CODEX_MANAGED_BY_NPM", "codex"), ("OPENCODE", "opencode"), ("GEMINI_CLI", "gemini-cli")]

# The client id is the public id of Auth0's native application for agents ("Neurostore
# agents"; `neurosynth-cli` on staging). It is not a secret. SYNTHESIZER_COMPOSE_CLIENT_ID
# overrides it.
ENVIRONMENTS = {
    "production": {
        "auth": "https://neurosynth.us.auth0.com", "audience": "https://neurostore.org/agents/",
        "store": "https://neurostore.org/api", "compose": "https://compose.neurosynth.org/api",
        "web": "https://compose.neurosynth.org", "client_id": "fuImM1qKAgyXIac1EsX0wucRJyInzesH",
    },
    "staging": {
        "auth": "https://neurosynth-staging.us.auth0.com", "audience": "https://staging.neurostore.xyz/agents/",
        "store": "https://staging.neurostore.xyz/api", "compose": "https://staging.synth.neurostore.xyz/api",
        "web": "https://staging.synth.neurostore.xyz", "client_id": "qwYFu72aLngXIwSDpIoIRyw8fVl3yQVy",
    },
}
SCOPE = "openid profile email read write offline_access"
NAME_CLAIM = "https://neurostore.org/name"

ESTIMATORS = {"mkdadensity": "MKDADensity", "ale": "ALE", "kda": "KDA"}
CORRECTORS = {"fdr": ("FDRCorrector", {}), "montecarlo": ("FWECorrector", {"method": "montecarlo"}),
              "bonferroni": ("FWECorrector", {"method": "bonferroni"})}

# Compose's own ids (neurosynth-frontend, stores/projects/ProjectStore.consts.ts). A project
# must carry them, or its curation and PRISMA views do not work.
PRISMA_COLUMNS = ("Identification", "Screening", "Eligibility", "Included")
SOURCE_NEUROSTORE = {"id": "neurosynth_neurostore_id_source", "label": "Neurostore"}
SOURCE_PUBMED = {"id": "neurosynth_pubmed_id_source", "label": "PubMed"}
IDENTIFICATION_SOURCES = [
    SOURCE_NEUROSTORE, SOURCE_PUBMED,
    {"id": "neurosynth_scopus_id_source", "label": "Scopus"},
    {"id": "neurosynth_web_of_science_id_source", "label": "Web of Science"},
    {"id": "neurosynth_psycinfo_id_source", "label": "PsycInfo"},
    {"id": "neurosynth_sleuth_id_source", "label": "Sleuth"},
    {"id": "neurosynth_reference_manager_id_source", "label": "Reference Manager"},
]


def _tag(tag_id: str, label: str, exclusion: bool = True, assignable: bool = True) -> dict:
    return {"id": tag_id, "label": label, "isExclusionTag": exclusion, "isAssignable": assignable}


TAG_DUPLICATE = _tag("neurosynth_duplicate_exclusion", "Duplicate")
TAG_EXCLUDE = _tag("neurosynth_exclude_exclusion", "Exclude")
TAG_IRRELEVANT = _tag("neurosynth_irrelevant_exclusion", "Irrelevant")
TAG_NOT_RETRIEVED = _tag("neurosynth_reports_not_retrieved_exclusion", "Reports not retrieved")
TAGS_ELIGIBILITY = [TAG_NOT_RETRIEVED, _tag("neurosynth_insufficient_detail_exclusion", "Insufficient Details"),
                    _tag("neurosynth_limited_rigor", "Limited Rigor"),
                    _tag("neurosynth_out_of_scope_exclusion", "Out of scope")]
INFO_TAGS = [_tag("neurosynth_untagged_tag", "Untagged studies", False, False),
             _tag("neurosynth_uncategorized_tag", "Uncategorized Studies", False, False),
             _tag("neurosynth_needs_review_tag", "Needs Review", False, False)]
TAG_NO_COORDINATES = _tag("synthesizer_no_coordinates", "Eligible, but no usable coordinates")
TAG_NO_ANALYSIS = _tag("synthesizer_fulltext_no_analysis", "No eligible analysis matched a meta-analysis")
TAG_NO_CRITERION = {"abstract": _tag("synthesizer_abstract_no_criterion", "Excluded without a specific criterion"),
                    "fulltext": _tag("synthesizer_fulltext_no_criterion", "Excluded without a specific criterion")}
LABEL_LENGTH = 90


class ComposeError(Exception):
    """The platform refused a request or failed; `status` is the HTTP status, if there was one."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class NotReady(Exception):
    """The review cannot be pushed as it stands."""


class SignInNeeded(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=1) + "\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# Environment and sign-in
# --------------------------------------------------------------------------- #

def environment(name: Optional[str] = None) -> dict:
    name = name or os.environ.get("SYNTHESIZER_COMPOSE_ENV") or "production"
    if name not in ENVIRONMENTS:
        raise NotReady(f"unknown environment {name!r}; use one of {sorted(ENVIRONMENTS)}")
    env = dict(ENVIRONMENTS[name], name=name)
    env["client_id"] = os.environ.get("SYNTHESIZER_COMPOSE_CLIENT_ID") or env["client_id"]
    return env


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "synthesizer"


def claims(token: str) -> dict:
    """The token's payload, unverified: the platform verifies it; here it only names the user."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


class Http:
    """One place every request goes through, so tests can stand in for the network."""

    timeout = 120

    def _open(self, method: str, url: str, data: Optional[bytes], headers: dict) -> Tuple[int, bytes]:
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ComposeError(f"could not reach {urllib.parse.urlsplit(url).netloc}: {exc}") from exc

    def send(self, method: str, url: str, data: Optional[bytes] = None, headers: Optional[dict] = None):
        status, raw = self._open(method, url, data, dict({"Accept": "application/json", "User-Agent": USER_AGENT},
                                                         **(headers or {})))
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = {"raw": raw[:500].decode("utf-8", "replace")}
        return status, body


class Tokens:
    """The user's sign-in for one environment: device flow, refresh, and the file that holds it."""

    def __init__(self, env: dict, http: Optional[Http] = None):
        self.env, self.http = env, http or Http()
        self.path = config_dir() / f"compose-{env['name']}.json"
        self.pending_path = config_dir() / f"compose-{env['name']}.pending.json"

    def _client_id(self) -> str:
        if not self.env.get("client_id"):
            raise NotReady("no Auth0 client id is set for this environment. Set SYNTHESIZER_COMPOSE_CLIENT_ID to "
                           "the client id of the \"Neurostore agents\" application (it is not a secret).")
        return self.env["client_id"]

    def _form(self, path: str, fields: dict):
        return self.http.send("POST", self.env["auth"] + path, urllib.parse.urlencode(fields).encode(),
                              {"Content-Type": "application/x-www-form-urlencoded"})

    def _save(self, granted: dict) -> dict:
        old = self.load() or {}
        state = {"access_token": granted["access_token"],
                 # Refresh tokens rotate: keep the new one, or the old one when none came back.
                 "refresh_token": granted.get("refresh_token") or old.get("refresh_token"),
                 "expires_at": int(time.time()) + int(granted.get("expires_in") or 3600),
                 "scope": granted.get("scope") or old.get("scope"), "environment": self.env["name"],
                 "email": granted.get("email") or old.get("email")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(state, fh)
        os.chmod(self.path, 0o600)
        return state

    def load(self) -> Optional[dict]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def start(self) -> dict:
        status, body = self._form("/oauth/device/code", {"client_id": self._client_id(), "scope": SCOPE,
                                                         "audience": self.env["audience"]})
        if status != 200 or not body or "device_code" not in body:
            raise ComposeError(f"sign-in could not start: {(body or {}).get('error_description') or body}", status)
        pending = dict(body, started_at=int(time.time()))
        write_json(self.pending_path, pending)
        os.chmod(self.pending_path, 0o600)
        return pending

    def finish(self, wait: float = 600, sleep=time.sleep) -> Optional[dict]:
        """Poll until the user has approved. None while they have not, within `wait` seconds."""
        try:
            pending = json.loads(self.pending_path.read_text())
        except (OSError, ValueError):
            raise SignInNeeded("no sign-in is in progress; run `compose.py login` first") from None
        interval = int(pending.get("interval") or 5)
        deadline = time.time() + wait
        expires = pending["started_at"] + int(pending.get("expires_in") or 900)
        while True:
            status, body = self._form("/oauth/token", {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": pending["device_code"], "client_id": self._client_id()})
            if status == 200 and body and body.get("access_token"):
                self.pending_path.unlink(missing_ok=True)
                self.path.unlink(missing_ok=True)      # a new sign-in may be a different account
                return self._save(dict(body, email=self._email(body["access_token"])))
            error = (body or {}).get("error")
            if error == "slow_down":
                interval += 5
            elif error != "authorization_pending":
                self.pending_path.unlink(missing_ok=True)
                raise SignInNeeded(f"sign-in was not completed ({error or status}): "
                                   f"{(body or {}).get('error_description') or 'start again with `compose.py login`'}")
            if time.time() + interval > min(deadline, expires):
                if time.time() + interval > expires:
                    self.pending_path.unlink(missing_ok=True)
                    raise SignInNeeded("the sign-in link expired; start again with `compose.py login`")
                return None
            sleep(interval)

    def _email(self, access_token: str) -> Optional[str]:
        """The account's email, so the user can tell which of their accounts they approved."""
        try:
            status, body = self.http.send("GET", self.env["auth"] + "/userinfo", None,
                                          {"Authorization": f"Bearer {access_token}"})
        except ComposeError:
            return None
        return body.get("email") if status == 200 and isinstance(body, dict) else None

    def access_token(self) -> str:
        state = self.load()
        if not state:
            raise SignInNeeded("not signed in to Neurosynth Compose; run `compose.py login`")
        if state["expires_at"] - time.time() > 120:
            return state["access_token"]
        return self.refresh()

    def refresh(self) -> str:
        state = self.load() or {}
        if not state.get("refresh_token"):
            raise SignInNeeded("the sign-in has expired; run `compose.py login`")
        status, body = self._form("/oauth/token", {"grant_type": "refresh_token", "client_id": self._client_id(),
                                                   "refresh_token": state["refresh_token"]})
        if status != 200 or not body or not body.get("access_token"):
            raise SignInNeeded("the sign-in has expired; run `compose.py login`")
        return self._save(body)["access_token"]

    def identity(self) -> dict:
        state = self.load()
        if not state:
            return {"signed_in": False, "environment": self.env["name"]}
        c = claims(state["access_token"])
        return {"signed_in": True, "environment": self.env["name"], "user": c.get("sub"),
                "name": c.get(NAME_CLAIM) or c.get("name"), "email": state.get("email"), "scope": state.get("scope"),
                "expires_at": dt.datetime.fromtimestamp(state["expires_at"], dt.timezone.utc).isoformat(timespec="seconds"),
                "refreshable": bool(state.get("refresh_token"))}

    def logout(self) -> bool:
        state = self.load()
        if state and state.get("refresh_token") and self.env.get("client_id"):
            # Ends the whole refresh-token family; the access token lapses within the hour.
            try:
                self._form("/oauth/revoke", {"client_id": self.env["client_id"], "token": state["refresh_token"]})
            except ComposeError:
                pass
        existed = self.path.exists()
        self.path.unlink(missing_ok=True)
        self.pending_path.unlink(missing_ok=True)
        return existed


class Api:
    """NeuroStore (`store`) and Compose (`compose`) as the signed-in user.

    Reads are retried on a server error or a rate limit. Writes are sent once: a repeated
    POST could make a second record, and the link file makes a failed push resumable instead.
    """

    def __init__(self, env: dict, tokens: Tokens, http: Optional[Http] = None, retries: int = 3, delay: float = 2.0):
        self.env, self.tokens, self.http = env, tokens, http or tokens.http
        self.retries, self.delay = retries, delay
        self.n_writes = 0
        # Neurostore-Agent, -Tool and -Push: who is writing, sent on every request of a push
        self.declared: Dict[str, str] = {}

    def _url(self, service: str, path: str, params: Optional[dict] = None) -> str:
        url = f"{self.env[service]}/{path.lstrip('/')}"
        return url + (f"?{urllib.parse.urlencode(params)}" if params else "")

    def _send(self, method: str, url: str, data: Optional[bytes], content_type: Optional[str]):
        refreshed = False
        attempt = 0
        while True:
            headers = dict(self.declared, Authorization=f"Bearer {self.tokens.access_token()}")
            if content_type:
                headers["Content-Type"] = content_type
            status, body = self.http.send(method, url, data, headers)
            if status == 401 and not refreshed:
                self.tokens.refresh()
                refreshed = True
                continue
            if method == "GET" and status in (429, 500, 502, 503, 504) and attempt + 1 < self.retries:
                attempt += 1
                time.sleep(self.delay * attempt)
                continue
            return status, body

    def call(self, method: str, service: str, path: str, body=None, params: Optional[dict] = None,
             missing_ok: bool = False):
        data = json.dumps(body).encode() if body is not None else None
        status, out = self._send(method, self._url(service, path, params), data,
                                 "application/json" if body is not None else None)
        if method != "GET":
            self.n_writes += 1
        if status == 404 and missing_ok:
            return None
        if status >= 400:
            raise ComposeError(_failure(method, service, path, status, out), status)
        return out

    def upload(self, service: str, path: str, fields: Dict[str, str], files: List[Tuple[str, Path]]):
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in fields.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode()
                         + str(value).encode() + b"\r\n")
        for name, file in files:
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                         f"filename=\"{file.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
                         + file.read_bytes() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        status, out = self._send("PUT", self._url(service, path), b"".join(parts),
                                 f"multipart/form-data; boundary={boundary}")
        self.n_writes += 1
        if status >= 400:
            raise ComposeError(_failure("PUT", service, path, status, out), status)
        return out


def _failure(method: str, service: str, path: str, status: int, body) -> str:
    detail = body.get("detail") or body.get("message") or body.get("title") or body if isinstance(body, dict) else body
    hint = {401: " (sign in again: `compose.py login`)",
            403: " (the sign-in lacks the `write` permission, or the record belongs to someone else)"}.get(status, "")
    return f"{method} {service} /{path.lstrip('/')} failed with {status}: {str(detail)[:400]}{hint}"


# --------------------------------------------------------------------------- #
# What a push would send, from the review folder alone
# --------------------------------------------------------------------------- #

def link_path(review: Path) -> Path:
    return review / "compose" / "link.json"


def load_link(review: Path) -> dict:
    try:
        return json.loads(link_path(review).read_text())
    except (OSError, ValueError):
        return {"schema": LINK_SCHEMA}


def check_link_folder(review: Path, link: dict) -> Optional[str]:
    """The folder a link was written in, if this one is a copy of it; None when it is this one.

    link.json names the folder that pushed. A copied folder carries the original's link.json,
    and its push would replace the original's project. When the named folder still holds a
    link to the same project, this folder is a copy. When it is gone, the folder was moved
    (or the review cloned elsewhere) and the link is this folder's."""
    named = link.get("review_path")
    if not named or not link.get("project_id") or Path(named) == review:
        return None
    other = load_link(Path(named)) if (Path(named) / "compose" / "link.json").exists() else {}
    if other.get("project_id") == link["project_id"] and other.get("environment") == link.get("environment"):
        return named
    return None


def refuse_copied_link(review: Path, link: dict) -> None:
    copied_from = check_link_folder(review, link)
    if copied_from:
        raise NotReady(f"this folder's compose/link.json was copied from {copied_from}, which is linked to the "
                       f"same project; pushing here would replace that review's project. Remove "
                       f"{link_path(review)} to push this folder as a new project")


def _meta_specs(spec: dict) -> Dict[str, dict]:
    selection = spec.get("selection") or {}
    return {t["name"]: t for t in (selection.get("meta_analyses") or selection.get("targets") or [])}


def running_agent(environ=None) -> Optional[str]:
    """The agent harness running this script, as `name` or `name/version`; None if unknown."""
    environ = os.environ if environ is None else environ
    override = (environ.get("SYNTHESIZER_AGENT") or "").strip()
    if override:
        return override
    for variable, name in AGENT_ENV:
        if environ.get(variable):
            return name
    return None


def declared_headers(origin: dict, push_id: str, environ=None) -> Dict[str, str]:
    """What a push says about itself to NeuroStore and Compose (neurostore ADR 0025)."""
    try:
        version = json.loads((HERE.parents[2] / "plugin.json").read_text()).get("version")
    except (OSError, ValueError):
        version = None
    tool = "synthesizer" + (f"/{version}" if version else "")
    commit = (origin.get("package") or {}).get("commit")
    if commit:
        tool += f"; commit={commit}"
    headers = {"Neurostore-Tool": tool, "Neurostore-Push": push_id}
    agent = running_agent(environ)
    if agent:
        headers["Neurostore-Agent"] = agent
    return headers


def judge_model(spec: dict) -> Optional[str]:
    """The judges' model, without the gateway route in front of it: a route can name an account."""
    model = (spec.get("judges") or {}).get("model")
    return str(model).rsplit("/", 1)[-1] if model else None


def _failed(decision: dict) -> List[str]:
    return [k for k, v in (decision.get("criteria") or {}).items()
            if (k.lstrip("G")[:1] == "I" and v == "not_met") or (k.lstrip("G")[:1] == "E" and v == "met")]


def _criterion_tag(stage: str, key: str, text: str) -> dict:
    label = f"Not met: {text}" if key.lstrip("G")[:1] == "I" else text
    label = " ".join(label.split())
    if len(label) > LABEL_LENGTH:
        label = label[:LABEL_LENGTH - 1].rstrip() + "…"
    return _tag(f"synthesizer_{stage}_{key}", label)


def stub_id(pmid: str) -> str:
    """A record's curation id: stable across pushes, so Compose keeps a record's identity (and
    the edits made to it) when the project is updated."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"synthesizer:{pmid}"))


def _stub(record: dict, source: dict, import_id: str, exclusion: Optional[str], neurostore_id: Optional[str]) -> dict:
    pmid = str(record.get("pmid") or "")
    authors = record.get("authors") or []
    stub = {
        "id": stub_id(pmid),
        "title": record.get("title") or "", "authors": ", ".join(authors) if isinstance(authors, list) else str(authors),
        "keywords": "", "pmid": pmid, "pmcid": record.get("pmcid") or "", "doi": record.get("doi") or "",
        "articleYear": str(record["year"]) if record.get("year") else "", "journal": record.get("journal") or "",
        "abstractText": record.get("abstract") or "",
        "articleLink": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
        "exclusionTag": exclusion, "identificationSource": source, "tags": [], "importId": import_id,
    }
    if neurostore_id:
        stub["neurostoreId"] = neurostore_id
    return stub


def build_curation(rv: "ledger.Review", in_studyset: set, snapshot: dict) -> dict:
    """Every record the review found, in Compose's PRISMA columns.

    A record sits where its screening stopped, as in Compose: excluded at the abstract stays
    in Screening with the criterion that failed; no record or text, or excluded at full text,
    stays in Eligibility; the studies in the studyset are in Included. A record with more than
    one failed criterion carries the first, since Compose gives a record one exclusion.
    """
    by_neurostore = "neurostore" in (rv.spec.get("search") or {})
    source = SOURCE_NEUROSTORE if by_neurostore else SOURCE_PUBMED
    import_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"synthesizer-import:{rv.spec.get('name') or rv.root.name}"))
    abstract, fulltext = rv.valid_decisions("abstract"), rv.valid_decisions("fulltext")
    columns: Dict[str, List[dict]] = {c: [] for c in PRISMA_COLUMNS}
    used: Dict[str, Dict[str, dict]] = {"abstract": {}, "fulltext": {}}
    counts = {"records": 0, "pending": 0, "excluded_abstract": 0, "not_retrieved": 0, "excluded_fulltext": 0,
              "no_coordinates": 0, "included": 0}

    def exclusion(stage: str, decision: dict) -> str:
        failed = _failed(decision)
        if failed:
            tag = _criterion_tag(stage, failed[0], rv.criteria[stage]["criteria"].get(failed[0], failed[0]))
        elif stage == "fulltext" and rv.combined:
            tag = TAG_NO_ANALYSIS
        else:
            tag = TAG_NO_CRITERION[stage]
        used[stage][tag["id"]] = tag
        return tag["id"]

    for pmid in sorted(rv.records, key=lambda p: (len(p), p)):
        record = rv.records[pmid]
        ns_id = (snapshot.get(pmid) or {}).get("base_study_id")
        a, f = abstract.get((pmid,)), fulltext.get((pmid,))
        counts["records"] += 1
        if a is None:
            column, tag = "Identification", None
            counts["pending"] += 1
        elif a["decision"] == "exclude":
            column, tag = "Screening", exclusion("abstract", a)
            counts["excluded_abstract"] += 1
        elif f is None:
            available = rv.fulltext_index.get(pmid, {}).get("status") in ("available", "incomplete")
            column, tag = "Eligibility", (None if available else TAG_NOT_RETRIEVED["id"])
            counts["pending" if available else "not_retrieved"] += 1
        elif f["decision"] != "include":
            column, tag = "Eligibility", exclusion("fulltext", f)
            counts["excluded_fulltext"] += 1
        elif pmid in in_studyset:
            column, tag = "Included", None
            counts["included"] += 1
        else:
            column, tag = "Eligibility", TAG_NO_COORDINATES["id"]
            used["fulltext"][TAG_NO_COORDINATES["id"]] = TAG_NO_COORDINATES
            counts["no_coordinates"] += 1
        columns[column].append(_stub(record, source, import_id, tag, ns_id))

    search = rv.spec.get("search") or {}
    name = " ".join(str(search.get("query") or "a list of PMIDs").split())
    return {
        "columns": [{"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"synthesizer-column:{c}")), "name": c,
                     "stubStudies": columns[c]} for c in PRISMA_COLUMNS],
        "prismaConfig": {"isPrisma": True,
                         "identification": {"exclusionTags": [TAG_DUPLICATE]},
                         "screening": {"exclusionTags": [TAG_IRRELEVANT] + list(used["abstract"].values())},
                         "eligibility": {"exclusionTags": TAGS_ELIGIBILITY + list(used["fulltext"].values())}},
        "infoTags": INFO_TAGS, "exclusionTags": [TAG_EXCLUDE, TAG_DUPLICATE],
        "identificationSources": IDENTIFICATION_SOURCES,
        "imports": [{"id": import_id, "name": f"Synthesizer: {name}"[:200], "date": now(),
                     "importModeUsed": "NEUROSTORE_IMPORT" if by_neurostore else "PUBMED_IMPORT",
                     "numImported": counts["records"]}],
        "_counts": counts,
    }


REVIEW_SCHEMA = 1
QUOTE_LENGTH = 400        # characters kept of each quote
QUOTES_PER_DECISION = 4


def _clip(text, limit: int) -> Optional[str]:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def _quotes(decision: dict) -> List[dict]:
    evidence = decision.get("evidence")
    if isinstance(evidence, str):            # a selection decision quotes one passage
        return [{"criterion": None, "quote": _clip(evidence, QUOTE_LENGTH)}] if evidence.strip() else []
    return [{"criterion": e.get("criterion"), "quote": _clip(e.get("quote"), QUOTE_LENGTH)}
            for e in (evidence or [])[:QUOTES_PER_DECISION] if isinstance(e, dict) and e.get("quote")]


def build_review(rv: "ledger.Review", studyset: dict, counts: dict) -> dict:
    """What Compose's Review tab shows: the protocol, where records were lost, and every judge's
    decision with its reason and quotes. The judges' own words, not the user's audit, which stays
    in the review folder. Kept compact: it rides in the project's provenance."""
    criteria = {stage: dict(rv.criteria[stage]["criteria"]) for stage in ("abstract", "fulltext")}
    selection = rv.criteria["selection"]
    targets = selection["payload"]["targets"]
    meta_specs = _meta_specs(rv.spec)

    def exclusions(stage: str, decisions: dict) -> List[dict]:
        n, alone, none = {}, {}, 0
        for d in decisions.values():
            if d.get("decision") != "exclude":
                continue
            failed = _failed(d)
            for c in failed:
                n[c] = n.get(c, 0) + 1
            if len(failed) == 1:
                alone[failed[0]] = alone.get(failed[0], 0) + 1
            none += not failed
        rows = [{"criterion": c, "excluded": k, "only_reason": alone.get(c, 0)}
                for c, k in sorted(n.items(), key=lambda kv: -kv[1])]
        if none:
            rows.append({"criterion": None, "excluded": none, "only_reason": 0})
        return rows

    def study(pmid: str) -> dict:
        r = rv.records.get(pmid) or {}
        return {"pmid": pmid, "title": r.get("title"), "year": r.get("year"), "journal": r.get("journal")}

    stages = {}
    for stage in ("abstract", "fulltext"):
        decided = rv.valid_decisions(stage)
        stages[stage] = {
            "exclusions": exclusions(stage, decided),
            "decisions": [dict(study(k[0]), decision=d.get("decision"), failed=_failed(d),
                               unclear=[c for c, v in (d.get("criteria") or {}).items() if v == "unclear"],
                               reason=_clip(d.get("reason"), 600), quotes=_quotes(d))
                          for k, d in sorted(decided.items(), key=lambda kv: (len(kv[0][0]), kv[0][0]))],
        }

    names = {a["id"]: a.get("name") or a["id"] for s in studyset.get("studies") or [] for a in s.get("analyses") or []}
    in_studyset = {str(s.get("pmid") or s["id"]) for s in studyset.get("studies") or []}
    # `local_analysis_id` is the review's own id; the push adds `analysis_id`, NeuroStore's,
    # which is what the annotation and Compose know the analysis by.
    selections = [{"pmid": pmid, "analysis": names.get(aid, aid), "local_analysis_id": aid, "target": target,
                   "selected": str(d.get("include")).lower() == "true", "failed": _failed(d),
                   "reason": _clip(d.get("reason"), 400), "quotes": _quotes(d)}
                  for (pmid, aid, target), d in sorted(rv.valid_decisions("selection").items())
                  if pmid in in_studyset]
    search = rv.spec.get("search") or {}
    return {
        "schema": REVIEW_SCHEMA,
        "objective": " ".join(str(rv.spec.get("objective") or "").split()) or None,
        "search": {"source": "neurostore" if "neurostore" in search else "pubmed",
                   "query": search.get("query") or (search.get("neurostore") or {}).get("query"),
                   "date_from": search.get("date_from"), "date_to": search.get("date_to")},
        "criteria": {**criteria, "selection_global": dict(selection["criteria"]),
                     "selection_targets": {t: dict(v.get("criteria") or {}) for t, v in targets.items()}},
        "targets": [{"name": t, "description": (meta_specs.get(t) or {}).get("description") or ""} for t in targets],
        "funnel": counts,
        "stages": stages,
        "studies": {pmid: study(pmid)["title"] for pmid in sorted(in_studyset)},
        "selections": selections,
    }


def _files(folder: Path) -> dict:
    if not folder.is_dir():
        return {"maps": [], "cluster_tables": [], "diagnostic_tables": []}
    return {"maps": sorted(folder.glob("*.nii.gz")),
            "cluster_tables": sorted(folder.glob("*_tab-clust.tsv")),
            "diagnostic_tables": sorted(p for p in folder.glob("*.tsv") if "_diag-" in p.name)}


def _search_label(spec: dict) -> str:
    """The search as one line, as the curation import names it."""
    search = spec.get("search") or {}
    query = search.get("query") or (search.get("neurostore") or {}).get("query")
    return " ".join(str(query or "a list of PMIDs").split())


def protocol_history(review: Path, versions: List[dict]) -> List[dict]:
    """Every protocol version: when and why it was registered, the search it ran, and what it
    changed from the version before (the search, a stage's criteria, the meta-analyses)."""
    import yaml  # ledger needs PyYAML too

    out, before = [], None
    for v in versions:
        try:
            record = json.loads((review / "protocol" / f"v{int(v['version']):03d}.json").read_text())
            spec = yaml.safe_load(record.get("review_yaml") or "") or {}
        except (OSError, ValueError, TypeError, yaml.YAMLError):
            record, spec = {}, None
        state = None if spec is None else {
            "search": spec.get("search") or {},
            "criteria": record.get("criteria_hashes") or {},
            "meta_analyses": sorted(_meta_specs(spec)),
        }
        changed = None
        if before is not None and state is not None:
            changed = (["search"] if state["search"] != before["search"] else []) + \
                      [f"{stage} criteria" for stage in ledger.STAGES
                       if state["criteria"].get(stage) != before["criteria"].get(stage)] + \
                      (["meta-analyses"] if state["meta_analyses"] != before["meta_analyses"] else [])
        out.append({**{k: v.get(k) for k in ("version", "kind", "registered_at", "reason", "sha256", "judgments")},
                    "search": None if spec is None else _search_label(spec),
                    "meta_analyses": None if state is None else state["meta_analyses"],
                    "changed": changed})
        before = state if state is not None else before
    return out


def build_plan(review: Path) -> dict:
    """Everything a push sends, read from the review folder; no network."""
    review = review.resolve()
    rv = ledger.Review(review)
    status = ledger.cmd_status(rv, write=False)
    nimads = review / "results" / "nimads"
    if not (nimads / "studyset.json").exists() or not (nimads / "annotation.json").exists():
        raise NotReady("the review has no export yet: finish analysis selection, then run `ledger.py export`")
    studyset = json.loads((nimads / "studyset.json").read_text())
    annotation = json.loads((nimads / "annotation.json").read_text())
    protocol = status.get("protocol") or {}
    exported = (studyset.get("protocol") or {}).get("version")
    if exported != protocol.get("version"):
        raise NotReady(f"the export was made under protocol version {exported}, and the review is at version "
                       f"{protocol.get('version')}: run `ledger.py export` and `run_meta.py` again first")
    if not studyset.get("studies"):
        raise NotReady("the export holds no studies, so there is nothing to push")

    snapshot_path = review / "neurostore" / "analyses.json"
    snapshot = (json.loads(snapshot_path.read_text()).get("studies") or {}) if snapshot_path.exists() else {}
    notes = {n["analysis_id"]: n.get("note") or {} for n in annotation.get("notes") or []}
    names = list(rv.criteria["selection"]["payload"]["targets"])

    studies = []
    for study in studyset["studies"]:
        pmid = str(study.get("pmid") or study["id"])
        ns = snapshot.get(pmid) or {}
        known = {f"{pmid}-{a['neurostore_id']}": a["neurostore_id"] for a in ns.get("analyses") or []}
        accepted = rv.analyses(pmid) or {}
        analyses = [{"local_id": a["id"], "neurostore_id": known.get(a["id"]), "name": a.get("name") or a["id"],
                     "description": a.get("description"),
                     "points": [{"coordinates": p["coordinates"], "space": p.get("space"), "values": p.get("values") or []}
                                for p in a.get("points") or []]} for a in study.get("analyses") or []]
        # Linked only when every analysis is NeuroStore's own, imported unchanged. Anything the
        # review extracted or re-parsed itself needs a study version of the user's own.
        linked = bool(ns.get("version_id")) and accepted.get("agent") == "neurostore" \
            and all(a["neurostore_id"] for a in analyses)
        studies.append({"pmid": pmid, "name": study.get("name"), "doi": study.get("doi"), "authors": study.get("authors"),
                        "year": study.get("year"), "publication": study.get("publication"),
                        "mode": "link" if linked else "own", "reason": None if linked else
                        ("the review extracted this study's coordinates itself" if not ns.get("version_id") or
                         accepted.get("agent") != "neurostore" else "some analyses are not NeuroStore's"),
                        "version_id": ns.get("version_id"), "base_study_id": ns.get("base_study_id"),
                        "analyses": analyses})

    curation = build_curation(rv, {s["pmid"] for s in studies}, snapshot)
    counts = curation.pop("_counts")
    meta_specs, spec_meta = _meta_specs(rv.spec), rv.spec.get("meta") or {}
    meta_root = review / "results" / "meta"
    metas = []
    for i, name in enumerate(names):
        folder = meta_root / name
        summary = json.loads((folder / "summary.json").read_text()) if (folder / "summary.json").exists() else {}
        estimator = (summary.get("estimator") or spec_meta.get("estimator") or "mkdadensity").lower()
        corrector = (summary.get("corrector") or spec_meta.get("corrector") or "fdr").lower()
        if estimator not in ESTIMATORS or corrector not in CORRECTORS:
            raise NotReady(f"meta-analysis {name!r} uses {estimator}/{corrector}, which Compose has no name for")
        corrector_type, corrector_args = CORRECTORS[corrector]
        selected = sum(1 for n in notes.values() if n.get(name) is True)
        files = _files(folder)
        boilerplate, bib = folder / "boilerplate.txt", folder / "references.bib"
        metas.append({
            "name": name, "order": i, "description": (meta_specs.get(name) or {}).get("description") or "",
            "estimator": {"type": ESTIMATORS[estimator], "args": dict(spec_meta.get("estimator_args") or {})},
            "corrector": {"type": corrector_type, "args": dict(corrector_args, **(spec_meta.get("corrector_args") or {}))},
            "analyses": selected, "studies": summary.get("studies"), "fitted": bool(files["maps"]),
            "summary": {k: summary.get(k) for k in ("analyses", "studies", "spaces", "unknown_space") if k in summary},
            "files": files,
            "method_description": boilerplate.read_text().strip() if boilerplate.exists() else None,
            "method_references": bib.read_text() if bib.exists() else None,
        })

    head = (protocol.get("versions") or [{}])[-1]
    # The package that registered the protocol is on the protocol record itself.
    try:
        record = json.loads((review / "protocol" / f"v{int(protocol.get('version')):03d}.json").read_text())
    except (OSError, ValueError, TypeError):
        record = {}
    registered = record.get("package") or {}
    package = {"git_commit": (registered.get("git") or {}).get("commit"), "sha256": registered.get("lock_sha256")}
    origin = {
        "schema": ORIGIN_SCHEMA, "source": "synthesizer",
        "package": {"commit": package.get("git_commit"), "sha256": package.get("sha256")},
        "review": rv.spec.get("name") or review.name,
        "protocol": {"version": protocol.get("version"), "amendments": protocol.get("amendments"),
                     "sha256": head.get("sha256"), "registered_at": head.get("registered_at"),
                     "versions": protocol_history(review, protocol.get("versions") or [])},
        "judges": {"harness": (rv.spec.get("judges") or {}).get("harness"), "model": judge_model(rv.spec)},
        "route": {"search": "neurostore" if "neurostore" in (rv.spec.get("search") or {}) else "pubmed",
                  "records": bool(ledger.text_records(rv.spec)), "combined": bool(rv.combined)},
        "counts": counts,
    }
    return {
        "review": str(review), "name": rv.spec.get("name") or review.name,
        "description": " ".join(str(rv.spec.get("objective") or "").split()),
        "records_mode": bool(ledger.text_records(rv.spec)),
        "studies": studies, "notes": notes, "meta_analyses": metas, "curation": curation, "origin": origin,
        "review_document": build_review(rv, studyset, counts),
        "pending": {s: (status.get(k) or {}).get("pending", 0) for s, k in
                    (("abstract", "abstract_screening"), ("fulltext", "fulltext_screening"))},
    }


def describe(plan: dict, link: dict, public: bool, maps: bool) -> dict:
    """The plan in the terms the user is asked to agree to."""
    own = [s for s in plan["studies"] if s["mode"] == "own"]
    return {
        "project": {"name": plan["name"], "visibility": "public" if public else "private",
                    "already_pushed": bool(link.get("project_id")), "url": link.get("url")},
        "records": plan["origin"]["counts"],
        "studies": {"in_studyset": len(plan["studies"]), "linked_to_neurostore": len(plan["studies"]) - len(own),
                    "as_your_own_version": len(own), "own_version_pmids": [s["pmid"] for s in own]},
        "meta_analyses": [{"name": m["name"], "estimator": m["estimator"]["type"], "corrector": m["corrector"]["type"],
                           "analyses": m["analyses"], "maps": ("uploaded to NeuroVault, public" if maps and m["fitted"]
                                                               else "none fitted" if not m["fitted"] else "held back")}
                          for m in plan["meta_analyses"]],
        "maps": "uploaded" if maps else "held",
    }


# --------------------------------------------------------------------------- #
# A person's edits on Compose: read, kept, and learned from
# --------------------------------------------------------------------------- #

def pushed_path(review: Path) -> Path:
    """Exactly what the last push wrote, and what the review itself decided, per item."""
    return review / "compose" / "pushed.json"


def edits_path(review: Path) -> Path:
    """The edits a person made on Compose that stand, with who and when."""
    return review / "compose" / "edits.json"


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _fingerprint(analyses) -> str:
    """A study version's analyses and coordinates, as NeuroStore returns them or a push sends
    them, rounded so that formatting differences do not count as edits."""
    rows = []
    for a in analyses or []:
        if not isinstance(a, dict):
            continue
        points = []
        for p in a.get("points") or []:
            if not isinstance(p, dict):
                continue
            xyz = p.get("coordinates") or [p.get("x"), p.get("y"), p.get("z")]
            try:
                points.append([round(float(c), 1) for c in xyz])
            except (TypeError, ValueError):
                points.append([str(c) for c in xyz])
        rows.append([str(a.get("name") or ""), sorted(points)])
    return sha(sorted(rows))


def _plan_content(study: dict) -> str:
    """What resolve_studies compares to decide whether the user's own version is still current."""
    return sha([study["name"], study["analyses"]])


def decision_edits(api: Api, project_id: str) -> Optional[List[dict]]:
    """Compose's record of each edit a person made to a tool's decision, oldest first, or None
    from a Compose that keeps no such record."""
    out, page = [], 1
    while True:
        got = api.call("GET", "compose", f"projects/{project_id}/decision-edits",
                       params={"page": page, "page_size": 1000}, missing_ok=True)
        if got is None:
            return None if page == 1 else out
        rows = [r for r in (got.get("results") or []) if isinstance(r, dict)] if isinstance(got, dict) else []
        out.extend(rows)
        total = (got.get("metadata") or {}).get("total_count") if isinstance(got, dict) else None
        if len(rows) < 1000 or (total is not None and len(out) >= total):
            return out
        page += 1


def read_compose(api: Api, link: dict, known: Dict[str, str]) -> dict:
    """The project, studyset and annotation as they stand on the platform now. `known` maps
    study version ids the review knows to their PMIDs; any other version is looked up."""
    project = api.call("GET", "compose", f"projects/{link['project_id']}", missing_ok=True)
    if project is None:
        raise ComposeError(f"project {link['project_id']} is gone from Compose; remove compose/link.json to push "
                           f"this review as a new project", 404)
    curation = (project.get("provenance") or {}).get("curationMetadata") or {}
    placements, stubs = {}, {}
    for column in curation.get("columns") or []:
        for stub in column.get("stubStudies") or []:
            if isinstance(stub, dict) and stub.get("id"):
                placements[stub["id"]] = [column.get("name"), stub.get("exclusionTag") or None]
                stubs[stub["id"]] = stub
    state = {"project": project, "updated_at": project.get("updated_at"), "curation": curation,
             "placements": placements, "stubs": stubs, "studyset": None, "annotation": None, "versions": {},
             "records": decision_edits(api, link["project_id"])}

    if link.get("studyset_id"):
        got = api.call("GET", "store", f"studysets/{link['studyset_id']}", params={"nested": "false"},
                       missing_ok=True)
        if got is not None:
            by_pmid, foreign = {}, []
            for vid in _ids(got.get("studies")):
                pmid = known.get(vid)
                if pmid is None:
                    study = api.call("GET", "store", f"studies/{vid}", params={"nested": "false"}, missing_ok=True) or {}
                    pmid = str(study.get("pmid") or "") or None
                    state["versions"][vid] = _ids(study.get("analyses"))
                if pmid and pmid not in by_pmid:
                    by_pmid[pmid] = vid
                else:
                    foreign.append(vid)
            state["studyset"] = {"by_pmid": by_pmid, "foreign": foreign}

    if link.get("annotation_id"):
        got = api.call("GET", "store", f"annotations/{link['annotation_id']}", missing_ok=True)
        if got is not None:
            notes = {}
            for n in got.get("notes") or []:
                if not isinstance(n, dict):
                    continue
                analysis, study = n.get("analysis"), n.get("study")
                analysis = analysis.get("id") if isinstance(analysis, dict) else analysis
                study = study.get("id") if isinstance(study, dict) else study
                if analysis:
                    notes[analysis] = {"study": study, "note": dict(n.get("note") or {})}
            keys = got.get("note_keys") or {}
            if isinstance(keys, list):
                keys = {k: {"type": "boolean"} for k in keys}
            state["annotation"] = {"notes": notes, "note_keys": dict(keys)}
    return state


def _known_versions(plan: dict, link: dict, base: dict) -> Dict[str, str]:
    known = {s["version_id"]: s["pmid"] for s in plan["studies"] if s.get("version_id")}
    known.update({made["study_id"]: pmid for pmid, made in (link.get("own_studies") or {}).items()})
    for pmid, entry in (base.get("studyset") or {}).items():
        for vid in (entry.get("value"), entry.get("review")):
            if isinstance(vid, str):
                known.setdefault(vid, pmid)
    return known


def _placements(curation: dict) -> Dict[str, list]:
    """PMID -> [column, exclusion tag] of each record in a curation board the review built."""
    return {stub["pmid"]: [column["name"], stub.get("exclusionTag") or None]
            for column in curation.get("columns") or [] for stub in column.get("stubStudies") or [] if stub.get("pmid")}


def _analysis_key(local: Optional[str], store: str, column: str) -> str:
    """An analysis x meta-analysis: by the review's own analysis id, which survives a new study
    version, or by NeuroStore's for an analysis the review never read."""
    return f"{local}|{column}" if local else f"store:{store}|{column}"


def _local_ids(plan: dict, link: dict, base: dict) -> Dict[str, Tuple[str, str]]:
    """NeuroStore analysis id -> (the review's analysis id, PMID), for the analyses the review knows."""
    out = {}
    for s in plan["studies"]:
        for a in s["analyses"]:
            if a.get("neurostore_id") and s["mode"] == "link":
                out[a["neurostore_id"]] = (a["local_id"], s["pmid"])
    for pmid, made in (link.get("own_studies") or {}).items():
        for local, store in (made.get("analyses") or {}).items():
            out[store] = (local, pmid)
    for entry in (base.get("analyses") or {}).values():
        if entry.get("local") and entry.get("analysis_id"):
            out.setdefault(entry["analysis_id"], (entry["local"], entry.get("pmid")))
    return out


def expected_versions(plan: dict, link: dict) -> Dict[str, str]:
    """PMID -> the version the review would put in the studyset, before anything is made:
    NeuroStore's, the user's own from an earlier push, or "a new version"."""
    out = {}
    for s in plan["studies"]:
        made = (link.get("own_studies") or {}).get(s["pmid"])
        if s["mode"] == "link":
            out[s["pmid"]] = s["version_id"]
        elif made and made.get("content") == _plan_content(s):
            out[s["pmid"]] = made["study_id"]
        else:
            out[s["pmid"]] = "a new version"
    return out


def _record_for(records: Optional[List[dict]], kind: str, match) -> Optional[dict]:
    """The newest of Compose's decision-edit records of this kind that `match` accepts."""
    found = None
    for r in records or []:
        if r.get("kind") == kind and match(r.get("item") or {}, r.get("after")):
            found = r
    return found


def _rule(key: str, cur, b: Optional[dict], new, standing: dict, make, report: dict):
    """One decision: what the push writes, keeping and recording a person's edit.

    The reference is what the review itself decided at the last push (or, with no record of
    the last push, what it decides now). Compose holding something else means a person changed
    it, and that stands until they set it back to the review's decision."""
    ref = b["review"] if b is not None else new
    s = standing.get(key)
    if cur == ref:
        # The review came round to a standing edit at the last push, and nobody touched it since.
        if s is not None and s["value"] == cur and b is not None and b.get("value") == cur:
            report["kept"] += 1
            return cur
        if s is not None:
            del standing[key]
            report["withdrawn"].append(key)
        return new
    if s is None or s["value"] != cur:
        standing[key] = make(cur, ref)
        report["new"] += 1
    report["kept"] += 1
    return cur


def reconcile(review: Path, plan: dict, link: dict, state: dict, base: dict, api: Optional[Api] = None) -> dict:
    """Every edit a person made on Compose, checked against what the last push wrote.

    Updates REVIEW/compose/edits.json and returns the standing edits and what the push should
    write in their place. Reads only: a study version the user owns is fetched when the review
    would replace it, to see whether a person edited it."""
    when = now()
    standing = (_load_json(edits_path(review), {}) or {}).get("edits") or {}
    records = state.get("records")
    report = {kind: {"kept": 0, "new": 0, "withdrawn": []} for kind in ("study", "studyset", "analysis")}

    def attribution(record: Optional[dict]) -> dict:
        if record is None:
            return {"recorded": False, "by": None, "at": None, "note": None, "record_id": None}
        return {"recorded": True, "by": record.get("user_id"), "at": record.get("created_at"),
                "note": record.get("note"), "record_id": record.get("id")}

    # Studies: where each record sits on the curation board.
    new_place = _placements(plan["curation"])
    column_names = {c.get("id"): c.get("name") for c in state["curation"].get("columns") or []}
    base_studies = base.get("studies")
    pmids = set(new_place) | set(base_studies or {}) | {e["pmid"] for e in standing.values() if e["kind"] == "study"}
    for pmid in sorted(pmids):
        key, sid = f"study:{pmid}", stub_id(pmid)
        cur = state["placements"].get(sid)

        def make(cur_value, ref, pmid=pmid, sid=sid):
            def match(item, after):
                if item.get("pmid") != pmid and item.get("stub_id") != sid:
                    return False
                if cur_value is None:
                    return not after
                after = after or {}
                column = after.get("column") or column_names.get(after.get("column_id"))
                return column == cur_value[0] and (after.get("exclusion_tag_id") or None) == cur_value[1]
            return dict(kind="study", pmid=pmid, value=cur_value, review=ref, first_seen=when,
                        **attribution(_record_for(records, "study", match)))
        b = (base_studies or {}).get(pmid) if base_studies is not None else None
        _rule(key, cur, b, new_place.get(pmid), standing, make, report["study"])

    # The studyset: which version of each study it holds.
    studyset = state.get("studyset")
    expected = expected_versions(plan, link)
    if studyset is not None:
        base_set = base.get("studyset")
        pmids = set(expected) | set(base_set or {}) | set(studyset["by_pmid"]) | \
            {e["pmid"] for e in standing.values() if e["kind"] == "studyset"}
        for pmid in sorted(pmids):
            key, cur = f"studyset:{pmid}", studyset["by_pmid"].get(pmid)
            b = (base_set or {}).get(pmid) if base_set is not None else None
            made = (link.get("own_studies") or {}).get(pmid) or {}
            plan_version = next((s.get("version_id") for s in plan["studies"] if s["pmid"] == pmid), None)
            if b is None and cur and cur in {made.get("study_id"), plan_version}:
                b = {"review": cur, "value": cur}   # a version the review made or read, not a person's
            if cur and b is not None and cur == b.get("review") and expected.get(pmid) == "a new version" \
                    and cur == made.get("study_id") and made.get("fingerprint") and api is not None:
                # The review would replace the user's own version: keep it if a person edited it.
                live = api.call("GET", "store", f"studies/{cur}", params={"nested": "true"}, missing_ok=True) or {}
                if _fingerprint(live.get("analyses")) != made["fingerprint"]:
                    state["versions"][cur] = _ids(live.get("analyses"))
                    if (standing.get(key) or {}).get("value") != cur:
                        standing[key] = dict(kind="studyset", pmid=pmid, value=cur, review="a new version",
                                             first_seen=when, label="edited in Compose", **attribution(None))
                        report["studyset"]["new"] += 1
                    report["studyset"]["kept"] += 1
                    continue

            def make(cur_value, ref, pmid=pmid):
                label = "removed in Compose" if cur_value is None else "added in Compose" if ref is None \
                    else "another version chosen in Compose"
                return dict(kind="studyset", pmid=pmid, value=cur_value, review=ref, first_seen=when, label=label,
                            **attribution(None))
            _rule(key, cur, b, expected.get(pmid), standing, make, report["studyset"])

    # Analyses: whether each is in each meta-analysis.
    annotation = state.get("annotation")
    names = [m["name"] for m in plan["meta_analyses"]]
    if annotation is not None:
        locals_ = _local_ids(plan, link, base)
        base_an = base.get("analyses")
        items = {}                                  # key -> (store id, local id, pmid, column)
        for key, entry in (base_an or {}).items():
            items[key] = (entry["analysis_id"], entry.get("local"), entry.get("pmid"), entry["column"])
        for key, e in standing.items():
            if e["kind"] == "analysis":
                items.setdefault(key, (e["analysis_id"], e.get("local"), e.get("pmid"), e["column"]))
        if base_an is None:
            # No record of the last push: every analysis the review knows that Compose annotates.
            for store, row in annotation["notes"].items():
                if store in locals_:
                    local, pmid = locals_[store]
                    for n in names:
                        items.setdefault(_analysis_key(local, store, n), (store, local, pmid, n))
        # A new study version renames the review's analyses: find the current one by its local id.
        now_of = {lo: s for s, (lo, _) in locals_.items() if s in annotation["notes"]}
        for key in sorted(items):
            store, local, pmid, column = items[key]
            if local:
                store = now_of.get(local, store)
            row = annotation["notes"].get(store)
            if row is None or not isinstance(row["note"].get(column), bool):
                continue                            # not annotated now: the study left the studyset
            cur = row["note"][column]
            new = bool((plan["notes"].get(local) or {}).get(column)) if local else False

            def make(cur_value, ref, store=store, local=local, pmid=pmid, column=column):
                def match(item, after):
                    return item.get("analysis_id") == store and item.get("column") == column and \
                        (after or {}).get("included") == cur_value
                return dict(kind="analysis", pmid=pmid, local=local, analysis_id=store, column=column,
                            value=cur_value, review=ref, first_seen=when,
                            **attribution(_record_for(records, "analysis", match)))
            b = (base_an or {}).get(key) if base_an is not None else None
            _rule(key, cur, b, new, standing, make, report["analysis"])

    write_json(edits_path(review), {"schema": EDITS_SCHEMA, "updated_at": when, "edits": standing})
    ours = {stub_id(p) for p in pmids_all(plan, base)}
    left_alone = {
        "stubs_not_the_reviews": sum(1 for sid in state["placements"] if sid not in ours),
        "annotation_columns_not_the_reviews": sorted(set((annotation or {}).get("note_keys") or {}) - set(names)),
        "studies_without_pmid": len((studyset or {}).get("foreign") or []),
    }
    return {"standing": standing, "report": report, "left_alone": left_alone,
            "not_recorded": sum(1 for e in standing.values() if e["kind"] != "studyset" and not e["recorded"]),
            "records": records is not None}


def pmids_all(plan: dict, base: dict) -> set:
    """Every PMID whose curation record is the review's: on its board now, or at the last push."""
    return set(_placements(plan["curation"])) | set(base.get("studies") or {})


def overlay_curation(new: dict, standing: dict, state: dict, ours: set) -> dict:
    """The review's new board with each standing study edit laid over it, and everything on the
    board the review did not make (records, tags, imports, sources) left as it is."""
    board = json.loads(json.dumps(new))
    columns = {c["name"]: c for c in board["columns"]}
    current = state["curation"]
    by_id = {stub["id"]: stub for c in board["columns"] for stub in c["stubStudies"]}

    for e in standing.values():
        if e["kind"] != "study":
            continue
        sid = stub_id(e["pmid"])
        stub = by_id.get(sid) or state["stubs"].get(sid)
        for c in board["columns"]:
            c["stubStudies"] = [s for s in c["stubStudies"] if s["id"] != sid]
        if e["value"] is None or stub is None:
            continue
        name, tag = e["value"]
        if name not in columns:
            theirs = next((c for c in current.get("columns") or [] if c.get("name") == name), {})
            columns[name] = {"id": theirs.get("id") or str(uuid.uuid5(uuid.NAMESPACE_URL, f"synthesizer-column:{name}")),
                             "name": name, "stubStudies": []}
            board["columns"].append(columns[name])
        columns[name]["stubStudies"].append(dict(stub, exclusionTag=tag))

    # Info tags a person put on the review's records stay on them.
    for c in board["columns"]:
        for stub in c["stubStudies"]:
            mine = state["stubs"].get(stub["id"])
            if mine and mine.get("tags"):
                stub["tags"] = mine["tags"]

    # Records a person added stay in their column.
    for c in current.get("columns") or []:
        theirs = [s for s in c.get("stubStudies") or [] if isinstance(s, dict) and s.get("id") not in ours]
        if not theirs:
            continue
        name = c.get("name")
        if name not in columns:
            columns[name] = {"id": c.get("id"), "name": name, "stubStudies": []}
            board["columns"].append(columns[name])
        columns[name]["stubStudies"].extend(theirs)

    def merge(mine: list, theirs) -> list:
        have = {t.get("id") for t in mine}
        return mine + [t for t in theirs or [] if isinstance(t, dict) and t.get("id") not in have]

    prisma, theirs = board["prismaConfig"], current.get("prismaConfig") or {}
    for phase in ("identification", "screening", "eligibility"):
        prisma[phase]["exclusionTags"] = merge(prisma[phase]["exclusionTags"],
                                               (theirs.get(phase) or {}).get("exclusionTags"))
    for field in ("infoTags", "exclusionTags", "identificationSources", "imports"):
        board[field] = merge(board[field], current.get(field))
    return board


def _stage_outcome(place: Optional[list], stage: str) -> Optional[str]:
    """What a placement on the board says about a screening stage: include, exclude, or nothing."""
    if not place or place[0] not in PRISMA_COLUMNS:
        return None
    at, column = PRISMA_COLUMNS.index(place[0]), {"abstract": 1, "fulltext": 2}[stage]
    if at > column:
        return "include"
    if at == column and place[1]:
        return "exclude"
    return None


def _criterion(tag: Optional[str], stage: str, rec: dict) -> List[str]:
    prefix = f"synthesizer_{stage}_"
    key = tag[len(prefix):] if tag and tag.startswith(prefix) else None
    return [key] if key and key in (rec.get("criteria") or {}) else []


def learn(review: Path, plan: dict, kept: dict, labels: Dict[str, str]) -> dict:
    """Turn the standing edits that disagree with the judges into the review's feedback, once per
    decision, value and criteria; an edit a person withdrew becomes an agreement."""
    import pilot  # beside ledger, in cbma-review/scripts

    rv = ledger.Review(review)
    path = pilot.feedback_path(rv)
    existing = ledger.read_jsonl(path)
    done = {((r.get("compose") or {}).get("key"), r["stage"], json.dumps((r.get("compose") or {}).get("value")),
             r["criteria_hash"], r["verdict"]) for r in existing if r.get("via") == "compose"}
    latest = {}
    for r in existing:
        latest[(r["stage"], r["pmid"], r.get("analysis_id"), r.get("target"))] = r
    new_place = _placements(plan["curation"])
    rows, valid = [], {}

    def decisions(stage: str) -> dict:
        if stage not in valid:
            valid[stage] = rv.valid_decisions(stage)
        return valid[stage]

    def describe_place(place) -> str:
        if not place:
            return "removed"
        return place[0] + (f" ({labels.get(place[1], place[1])})" if place[1] else "")

    def add(make_row, key: str, e: dict) -> None:
        try:
            row = make_row()
        except ledger.LedgerError:
            return                                  # a decision the feedback cannot name; the edit still stands
        row["compose"] = {"key": key, "kind": e["kind"], "value": e["value"], "recorded": e["recorded"],
                          "by": e.get("by"), "at": e.get("at")}
        mark = (key, row["stage"], json.dumps(e["value"]), row["criteria_hash"], row["verdict"])
        if mark not in done:
            done.add(mark)
            rows.append(row)

    for key, e in sorted(kept["standing"].items()):
        when = f" on {e['at'][:10]}" if e.get("at") else ""
        extra = (f" Their note: {e['note']}" if e.get("note") else "") + \
            ("" if e["recorded"] else " (Compose has no record of who made this edit or when.)")
        if e["kind"] == "study":
            review_place = new_place.get(e["pmid"])
            if e["value"] == review_place:
                continue
            note = f"Changed in Compose{when}: {describe_place(review_place)} -> {describe_place(e['value'])}.{extra}"
            for stage in ("abstract", "fulltext"):
                rec = decisions(stage).get((e["pmid"],))
                outcome = _stage_outcome(e["value"], stage)
                if rec is None or outcome is None:
                    continue
                judged = "exclude" if rec["decision"] == "exclude" else "include" if stage == "abstract" or \
                    rec["decision"] == "include" else None
                if judged is None or judged == outcome:
                    continue
                tag = (e["value"] or [None, None])[1] if outcome == "exclude" else (review_place or [None, None])[1]
                add(lambda: pilot.verdict_row(rec, stage, e["pmid"], "disagree", _criterion(tag, stage, rec), note,
                                              via="compose"), key, e)
        elif e["kind"] == "analysis" and e.get("local"):
            rec = decisions("selection").get((e["pmid"], e["local"], e["column"]))
            if rec is None or bool(rec.get("include")) == e["value"]:
                continue
            note = (f"{'Ticked' if e['value'] else 'Unticked'} for {e['column']} in Compose{when}.{extra}")
            add(lambda: pilot.verdict_row(rec, "selection", e["pmid"], "disagree", [], note, analysis=e["local"],
                                          target=e["column"], via="compose"), key, e)

    # A person who set a decision back to the judges' agrees with it now.
    for kind in ("study", "analysis"):
        for key in kept["report"][kind]["withdrawn"]:
            for k, r in list(latest.items()):
                c = r.get("compose") or {}
                if r.get("via") != "compose" or c.get("key") != key or r["verdict"] != "disagree" \
                        or r["criteria_hash"] not in rv.accepted_criteria_hashes(r["stage"]):
                    continue
                stage, pmid, analysis, target = k
                key_ = (pmid,) if stage != "selection" else (pmid, analysis, target)
                rec = decisions(stage).get(key_)
                if rec is None:
                    continue
                add(lambda: pilot.verdict_row(rec, stage, pmid, "agree", [], "Set back to the judges' decision in Compose.",
                                              analysis=analysis, target=target, via="compose"),
                    key, {"kind": kind, "value": None, "recorded": False})

    if rows:
        ledger.append_jsonl(path, rows)
    return {"disagree": sum(r["verdict"] == "disagree" for r in rows), "agree": sum(r["verdict"] == "agree" for r in rows)}


def _tag_labels(*curations: dict) -> Dict[str, str]:
    labels = {}
    for cur in curations:
        tags = list(cur.get("infoTags") or []) + list(cur.get("exclusionTags") or [])
        for phase in (cur.get("prismaConfig") or {}).values():
            if isinstance(phase, dict):
                tags += phase.get("exclusionTags") or []
        labels.update({t["id"]: t.get("label") or t["id"] for t in tags if isinstance(t, dict) and t.get("id")})
    return labels


def summarize_edits(kept: dict, learned: dict) -> dict:
    """What a pull or push says about the edits made on Compose."""
    return {
        "kept": {k: v["kept"] for k, v in kept["report"].items()},
        "new_since_last_push": {k: v["new"] for k, v in kept["report"].items()},
        "withdrawn": {k: len(v["withdrawn"]) for k, v in kept["report"].items()},
        "not_recorded": kept["not_recorded"],
        "compose_keeps_a_record": kept["records"],
        "left_alone": kept["left_alone"],
        "feedback": learned,
    }


def cmd_pull(review: Path, api: Api) -> dict:
    """Read the edits made on Compose since the last push, record them, and learn from them.
    Writes nothing to Compose."""
    review = review.resolve()
    link = load_link(review)
    refuse_copied_link(review, link)
    if not link.get("project_id"):
        raise NotReady("this review has not been pushed to Compose yet, so there is nothing to pull")
    if link.get("environment") not in (None, api.env["name"]):
        raise NotReady(f"this review is linked to a project on {link['environment']}, and you are signed in to "
                       f"{api.env['name']}")
    plan = build_plan(review)
    base = _load_json(pushed_path(review), {})
    state = read_compose(api, link, _known_versions(plan, link, base))
    kept = reconcile(review, plan, link, state, base, api)
    learned = learn(review, plan, kept, _tag_labels(state["curation"], plan["curation"]))
    return dict(summarize_edits(kept, learned), pulled=True, project_id=link["project_id"],
                edits=str(edits_path(review)))


# --------------------------------------------------------------------------- #
# The push
# --------------------------------------------------------------------------- #

def _ids(items) -> List[str]:
    return [x["id"] if isinstance(x, dict) else x for x in items or []]


def resolve_studies(api: Api, plan: dict, link: dict, save, skip: Iterable[str] = ()) -> List[dict]:
    """Each study's NeuroStore id, and each local analysis's: linked, or the user's own version.
    Studies in `skip` are left out: a person chose their version on Compose.

    Returns, per study, {pmid, study_id, analyses: {local_id: store_id}, all_analyses: [store ids]}.
    """
    out = []
    skip = set(skip)
    own_link = link.setdefault("own_studies", {})
    for study in plan["studies"]:
        pmid, mode = study["pmid"], study["mode"]
        if pmid in skip:
            continue
        if mode == "link":
            live = api.call("GET", "store", f"studies/{study['version_id']}", params={"nested": "false"}, missing_ok=True)
            live_ids = set(_ids((live or {}).get("analyses")))
            wanted = {a["neurostore_id"] for a in study["analyses"]}
            if live is not None and wanted <= live_ids:
                out.append({"pmid": pmid, "study_id": study["version_id"], "mode": "link",
                            "analyses": {a["local_id"]: a["neurostore_id"] for a in study["analyses"]},
                            "all_analyses": sorted(live_ids)})
                continue
            # NeuroStore's version has changed since the review read it. The maps were fitted on
            # what the review read, so that is what the user's own version holds.
            study = dict(study, reason="NeuroStore's version of this study changed after the review read it")
        content = _plan_content(study)
        made = own_link.get(pmid)
        if made and made.get("content") == content and \
                api.call("GET", "store", f"studies/{made['study_id']}", params={"nested": "false"}, missing_ok=True):
            ids = made["analyses"]
        else:
            body = {"name": study["name"], "pmid": pmid, "doi": study.get("doi"), "authors": study.get("authors"),
                    "year": study.get("year"), "publication": study.get("publication"),
                    "metadata": {"synthesizer": {"reason": study["reason"], "review": plan["name"]}},
                    "analyses": [{"name": a["name"], "description": a.get("description"), "order": i,
                                  "points": [{"coordinates": p["coordinates"], "space": p.get("space"), "order": j,
                                              "values": p.get("values") or []} for j, p in enumerate(a["points"])]}
                                 for i, a in enumerate(study["analyses"])]}
            body = {k: v for k, v in body.items() if v is not None}
            created = api.call("POST", "store", "studies/", body, params={"nested": "true"})
            returned = sorted((a for a in created.get("analyses") or [] if isinstance(a, dict)),
                              key=lambda a: a.get("order") if a.get("order") is not None else 0)
            if len(returned) != len(study["analyses"]):
                raise ComposeError(f"NeuroStore returned {len(returned)} analyses for study {pmid}, "
                                   f"not the {len(study['analyses'])} sent")
            ids = {a["local_id"]: r["id"] for a, r in zip(study["analyses"], returned)}
            # The fingerprint tells a later push whether a person edited this version on Compose.
            own_link[pmid] = {"study_id": created["id"], "content": content, "analyses": ids, "reason": study["reason"],
                              "fingerprint": _fingerprint(body["analyses"])}
            save()
        out.append({"pmid": pmid, "study_id": own_link[pmid]["study_id"], "mode": "own", "analyses": ids,
                    "all_analyses": sorted(ids.values())})
    return out


def _spec_core(spec: dict) -> dict:
    """What a person changes in a specification on Compose: the estimator, corrector and filter."""
    def part(value):
        value = value or {}
        return {"type": value.get("type"), "args": value.get("args") or {}}
    return {"estimator": part(spec.get("estimator")), "corrector": part(spec.get("corrector")),
            "filter": spec.get("filter")}


def push(review: Path, api: Api, public: Optional[bool] = None, maps: Optional[bool] = None,
         log=lambda message: print(message, file=sys.stderr)) -> dict:
    review = review.resolve()
    plan = build_plan(review)
    link = load_link(review)
    env = api.env
    if link.get("environment") not in (None, env["name"]):
        raise NotReady(f"this review is linked to a project on {link['environment']}, and you are signed in to "
                       f"{env['name']}; remove {link_path(review)} to push it as a new project")
    refuse_copied_link(review, link)
    link.update(schema=LINK_SCHEMA, environment=env["name"], review_path=str(review))
    link.pop("declined", None)
    if public is None:
        public = bool(link.get("public", False))
    if maps is None:
        maps = public

    def save():
        write_json(link_path(review), link)

    # Every request of this push carries the same push id, so the platform's activity record
    # shows it as one push; the agent and tool are what it declares about itself.
    push_id = str(uuid.uuid4())
    api.declared = declared_headers(plan["origin"], push_id)

    # What Compose holds now, so that a person's edits there are kept, not replaced.
    base = _load_json(pushed_path(review), {})
    pushed = {"schema": PUSHED_SCHEMA, "push_id": push_id, "started_at": now()}
    state, kept = None, None
    if link.get("project_id"):
        log("compose: reading the project as it stands, to keep the edits made there")
        state = read_compose(api, link, _known_versions(plan, link, base))
        kept = reconcile(review, plan, link, state, base, api)
    standing = kept["standing"] if kept else {}

    def save_base() -> None:
        write_json(pushed_path(review), dict(base, **pushed))

    # The studyset: the review's versions, except where a person chose another (or none).
    chosen = {e["pmid"]: e["value"] for e in standing.values() if e["kind"] == "studyset"}
    log(f"studies: checking {len(plan['studies'])} against NeuroStore")
    resolved = resolve_studies(api, plan, link, save, skip=chosen)
    expected = expected_versions(plan, link)
    review_version = dict(expected, **{s["pmid"]: s["study_id"] for s in resolved})
    own, theirs = link.get("own_studies") or {}, []
    for pmid, vid in sorted(chosen.items()):
        made = own.get(pmid) or {}
        if vid and vid == made.get("study_id"):
            # The user's own version from an earlier push, edited on Compose: the review's selections still apply.
            listed = (state or {}).get("versions", {}).get(vid) or sorted((made.get("analyses") or {}).values())
            resolved.append({"pmid": pmid, "study_id": vid, "mode": "own", "analyses": made.get("analyses") or {},
                             "all_analyses": sorted(set(listed)), "edited": True})
        elif vid:
            theirs.append(vid)
    foreign = list(((state or {}).get("studyset") or {}).get("foreign") or [])
    study_ids = list(dict.fromkeys([s["study_id"] for s in resolved] + theirs + foreign))

    body = {"name": plan["name"], "description": plan["description"], "studies": study_ids}
    if link.get("studyset_id"):
        api.call("PUT", "store", f"studysets/{link['studyset_id']}", body)
    else:
        link["studyset_id"] = api.call("POST", "store", "studysets/", body)["id"]
        save()
    pushed["studyset"] = {pmid: {"value": chosen[pmid] if pmid in chosen else review_version.get(pmid),
                                 "review": review_version.get(pmid)}
                          for pmid in sorted(set(review_version) | set(chosen))}
    save_base()
    log(f"studyset {link['studyset_id']}: {len(study_ids)} studies")

    names = [m["name"] for m in plan["meta_analyses"]]
    note_keys = {m["name"]: {"type": "boolean", "order": m["order"], "default": False} for m in plan["meta_analyses"]}
    if not link.get("annotation_id"):
        link["annotation_id"] = api.call("POST", "store", "annotations/", {
            "name": f"{plan['name']}: analysis selection", "studyset": link["studyset_id"], "note_keys": note_keys,
            "description": "Which analyses each meta-analysis includes, as selected in a Synthesizer review"})["id"]
        save()
    # Every analysis of every study gets a note, as NeuroStore requires; the ones the review
    # did not select, or never read, are false in every column. A person's ticks stand, and
    # columns and studies a person added keep what they hold.
    annotation = (state or {}).get("annotation") or {"notes": {}, "note_keys": {}}
    extra = {k: v for k, v in annotation["note_keys"].items() if k not in note_keys}

    def kept_value(current: dict, k: str):
        spec = extra.get(k)
        return current[k] if k in current else (spec.get("default") if isinstance(spec, dict) else None)

    rows, analyses_base = [], {}
    for s in resolved:
        local_of = {store: local for local, store in s["analyses"].items()}
        for analysis_id in s["all_analyses"]:
            local = local_of.get(analysis_id)
            current = (annotation["notes"].get(analysis_id) or {}).get("note") or {}
            note = {}
            for n in names:
                if s.get("edited") and local is None:
                    note[n] = bool(current.get(n, False))   # an analysis a person added to the version
                    continue
                key = _analysis_key(local, analysis_id, n)
                review_value = bool((plan["notes"].get(local) or {}).get(n)) if local else False
                note[n] = standing[key]["value"] if key in standing else review_value
                analyses_base[key] = {"analysis_id": analysis_id, "local": local, "pmid": s["pmid"],
                                      "study_id": s["study_id"], "column": n, "value": note[n], "review": review_value}
            note.update({k: kept_value(current, k) for k in extra})
            rows.append({"analysis": analysis_id, "study": s["study_id"], "note": note})
    for vid in theirs + foreign:
        listed = [a for a, r in annotation["notes"].items() if r.get("study") == vid] or \
            (state or {}).get("versions", {}).get(vid) or []
        for analysis_id in listed:
            current = (annotation["notes"].get(analysis_id) or {}).get("note") or {}
            note = {n: bool(current.get(n, False)) for n in names}
            note.update({k: kept_value(current, k) for k in extra})
            rows.append({"analysis": analysis_id, "study": vid, "note": note})
    api.call("PUT", "store", f"annotations/{link['annotation_id']}", {"note_keys": dict(note_keys, **extra), "notes": rows})
    pushed.update(analyses=analyses_base, columns=names)
    save_base()
    log(f"annotation {link['annotation_id']}: {len(rows)} analyses, columns {', '.join(names)}")

    # The curation board: the review's, with a person's moves laid over it.
    review_place = _placements(plan["curation"])
    curation = plan["curation"]
    if state is not None:
        curation = overlay_curation(curation, standing, state, {stub_id(p) for p in pmids_all(plan, base)})
    moved = {e["pmid"]: e["value"] for e in standing.values() if e["kind"] == "study"}

    store_ids = {local: store for st in resolved for local, store in st["analyses"].items()}
    origin = dict(plan["origin"], pushed_at=now(), maps="uploaded" if maps else "held",
                  agent=api.declared.get("Neurostore-Agent"))
    provenance = {
        "type": "CBMA", "curationMetadata": curation,
        "extractionMetadata": {"studysetId": link["studyset_id"], "annotationId": link["annotation_id"],
                               "studyStatusList": [{"id": i, "status": "completed"} for i in study_ids]},
        "metaAnalysisMetadata": {"canEditMetaAnalyses": True},
        "origin": origin,
        # A push writes these parts and keeps a person's edits to them, so Compose leaves them editable.
        "managed": {"by": "synthesizer", "parts": MANAGED_PARTS, "keeps": "edits"},
        # Read by Compose's Review tab; Compose keeps provenance keys it does not know.
        "synthesizerReview": dict(plan["review_document"], selections=[
            dict(sel, analysis_id=store_ids.get(sel.get("local_analysis_id")))
            for sel in plan["review_document"]["selections"]]),
    }
    project = {"provenance": provenance, "neurostore_studyset_id": link["studyset_id"],
               "neurostore_annotation_id": link["annotation_id"]}
    if link.get("project_id"):
        # The name, description and visibility are the user's to change on Compose after the
        # first push; only an explicit --public changes visibility here.
        if public != link.get("public"):
            project["public"] = public
        if state is not None:
            # A save on Compose since the push read the project would be replaced unread.
            fresh = api.call("GET", "compose", f"projects/{link['project_id']}", params={"include_provenance": "false"})
            if (fresh or {}).get("updated_at") != state["updated_at"]:
                raise ComposeError(f"the project was saved on Compose at {(fresh or {}).get('updated_at')}, while this "
                                   f"push was running and after it read the edits made there. The studyset and "
                                   f"annotation were updated; the project was not. Push again: it reads that save too.",
                                   409)
        api.call("PUT", "compose", f"projects/{link['project_id']}", project)
    else:
        project.update(name=plan["name"], description=plan["description"], type="CBMA", public=public,
                       tags=["Synthesizer"])
        link["project_id"] = api.call("POST", "compose", "projects", project)["id"]
    link.update(public=public, url=f"{env['web']}/projects/{link['project_id']}/meta-analyses")
    save()
    pushed.update(pushed_at=now(), studies={pmid: {"value": moved[pmid] if pmid in moved else review_place.get(pmid),
                                                   "review": review_place.get(pmid)}
                                            for pmid in sorted(set(review_place) | set(moved))})
    save_base()
    log(f"project {link['project_id']} ({'public' if public else 'private'})")

    metas = link.setdefault("meta_analyses", {})
    specs_kept = []
    for m in plan["meta_analyses"]:
        entry = metas.setdefault(m["name"], {})
        spec = {"type": "CBMA", "estimator": m["estimator"], "corrector": m["corrector"], "filter": m["name"],
                "conditions": [True], "weights": [1]}
        if not entry.get("specification_id"):
            entry["specification_id"] = api.call("POST", "compose", "specifications", spec)["id"]
            entry.update(specification=sha(spec), sent=spec)
            save()
        elif entry.get("specification") != sha(spec):
            live = api.call("GET", "compose", f"specifications/{entry['specification_id']}", missing_ok=True) \
                if state is not None and entry.get("sent") else None
            if live is not None and _spec_core(live) != _spec_core(entry["sent"]):
                specs_kept.append(m["name"])            # a person changed it on Compose: theirs stands
                log(f"meta-analysis {m['name']}: its specification was changed on Compose, so it is kept")
            else:
                api.call("PUT", "compose", f"specifications/{entry['specification_id']}", spec)
                entry.update(specification=sha(spec), sent=spec)
                save()
        elif not entry.get("sent"):
            entry["sent"] = spec                        # what an earlier push sent, kept from now on
            save()
        if not entry.get("meta_analysis_id"):
            # As Compose's own frontend does: the snapshot rows first, then the meta-analysis.
            snap = api.call("POST", "compose", "snapshot-studysets", {"neurostore_id": link["studyset_id"]})
            api.call("POST", "compose", "snapshot-annotations", {"neurostore_id": link["annotation_id"],
                                                                 "snapshot_studyset_id": snap["id"]})
            entry["meta_analysis_id"] = api.call("POST", "compose", "meta-analyses", {
                "name": m["name"], "description": m["description"], "specification": entry["specification_id"],
                "project": link["project_id"], "tags": ["Synthesizer"],
                "provenance": {"origin": {"schema": ORIGIN_SCHEMA, "source": "synthesizer"}}})["id"]
            save()
        log(f"meta-analysis {m['name']}: {entry['meta_analysis_id']}")
        if maps and m["fitted"]:
            content = sha([origin["protocol"], [(p.name, p.stat().st_size) for p in m["files"]["maps"]]])
            if any(r.get("content") == content for r in entry.get("results") or []):
                log(f"  maps: already uploaded for this protocol version")
                continue
            # The result names the studyset and annotation as they stand for this run, as
            # compose-runner's results do; Compose keeps one snapshot row per distinct content.
            snap = api.call("POST", "compose", "snapshot-studysets", {"neurostore_id": link["studyset_id"]})
            noted = api.call("POST", "compose", "snapshot-annotations", {"neurostore_id": link["annotation_id"],
                                                                         "snapshot_studyset_id": snap["id"]})
            result = api.call("POST", "compose", "meta-analysis-results", {
                "meta_analysis_id": entry["meta_analysis_id"],
                "snapshot_studyset_id": snap["id"], "snapshot_annotation_id": noted["id"],
                "cli_version": f"synthesizer {origin['package'].get('commit') or ''}".strip(),
                "cli_args": {"source": "synthesizer", "protocol": origin["protocol"], "summary": m["summary"],
                             "estimator": m["estimator"], "corrector": m["corrector"]}})
            fields = {k: m[k] for k in ("method_description", "method_references") if m.get(k)}
            files = ([("statistical_maps", p) for p in m["files"]["maps"]]
                     + [("cluster_tables", p) for p in m["files"]["cluster_tables"]]
                     + [("diagnostic_tables", p) for p in m["files"]["diagnostic_tables"]])
            api.upload("compose", f"meta-analysis-results/{result['id']}", fields, files)
            entry.setdefault("results", []).append({"result_id": result["id"], "content": content, "pushed_at": now(),
                                                    "protocol_version": origin["protocol"]["version"]})
            save()
            log(f"  maps: {len(m['files']['maps'])} uploaded")

    edits = None
    if kept is not None:
        learned = learn(review, plan, kept, _tag_labels(state["curation"], plan["curation"]))
        edits = dict(summarize_edits(kept, learned), specifications_kept=specs_kept)
    gone = sorted(set(metas) - set(names))
    link.setdefault("pushes", []).append({"at": now(), "push_id": push_id,
                                          "protocol_version": origin["protocol"]["version"],
                                          "maps": "uploaded" if maps else "held"})
    save()
    return {"pushed": True, "url": link["url"], "project_id": link["project_id"], "public": public,
            "studyset_id": link["studyset_id"], "annotation_id": link["annotation_id"],
            "studies": {"linked": sum(s["mode"] == "link" for s in resolved),
                        "own_version": sum(s["mode"] == "own" for s in resolved)},
            "meta_analyses": {n: metas[n]["meta_analysis_id"] for n in names},
            "maps": "uploaded" if maps else "held",
            "no_longer_in_the_protocol": gone, "writes": api.n_writes,
            "compose_edits": edits}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def cmd_status(review: Path, tokens: Tokens) -> dict:
    link = load_link(review)
    out = {"signed_in": tokens.identity()["signed_in"], "environment": tokens.env["name"],
           "declined": bool(link.get("declined")), "pushed": bool(link.get("project_id")), "url": link.get("url"),
           "last_push": (link.get("pushes") or [None])[-1],
           "compose_edits_kept": len((_load_json(edits_path(review.resolve()), {}) or {}).get("edits") or {})}
    try:
        refuse_copied_link(review.resolve(), link)
        plan = build_plan(review)
        out.update(ready=True, default=plan["records_mode"], plan=describe(plan, link, bool(link.get("public")), False))
    except (NotReady, ledger.LedgerError) as exc:
        out.update(ready=False, why=str(exc))
    return out


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", choices=sorted(ENVIRONMENTS), default=None,
                    help="default production, or SYNTHESIZER_COMPOSE_ENV")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("login", help="sign in to Neurosynth Compose in the browser")
    p.add_argument("--start", action="store_true", help="print the sign-in link and return")
    p.add_argument("--finish", action="store_true", help="wait for a sign-in started with --start")
    p.add_argument("--wait", type=float, default=600, help="seconds to wait for the approval (default 600)")
    p.add_argument("--no-browser", action="store_true")
    sub.add_parser("whoami")
    sub.add_parser("logout")
    for name in ("status", "push", "pull", "decline"):
        p = sub.add_parser(name)
        p.add_argument("review_dir", type=Path)
        if name == "push":
            p.add_argument("--dry-run", action="store_true", help="say what would be sent; send nothing")
            p.add_argument("--public", action="store_true", help="make the project public (default private)")
            g = p.add_mutually_exclusive_group()
            g.add_argument("--maps", dest="maps", action="store_true", default=None,
                           help="upload the maps: Compose puts them in a public NeuroVault collection")
            g.add_argument("--no-maps", dest="maps", action="store_false")
    args = ap.parse_args(list(argv) if argv is not None else None)

    def show(value) -> None:
        print(json.dumps(value, indent=1))

    try:
        env = environment(args.env)
        tokens = Tokens(env)
        if args.cmd == "login":
            if not args.finish:
                pending = tokens.start()
                link = pending.get("verification_uri_complete") or pending["verification_uri"]
                opened = False if args.no_browser or args.start else webbrowser.open(link)
                show({"open": link, "code": pending.get("user_code"), "opened_in_browser": bool(opened),
                      "expires_in_minutes": int(pending.get("expires_in") or 900) // 60,
                      "next": "the user signs in and approves; then run `compose.py login --finish`"})
                if args.start:
                    return 0
            if tokens.finish(wait=args.wait) is None:
                show({"signed_in": False, "waiting": True, "next": "run `compose.py login --finish` again"})
                return 3
            show(tokens.identity())
        elif args.cmd == "whoami":
            show(tokens.identity())
        elif args.cmd == "logout":
            show({"signed_out": tokens.logout()})
        elif args.cmd == "status":
            show(cmd_status(args.review_dir, tokens))
        elif args.cmd == "pull":
            show(cmd_pull(args.review_dir, Api(env, tokens)))
        elif args.cmd == "decline":
            link = load_link(args.review_dir.resolve())
            link.update(schema=LINK_SCHEMA, declined=True, declined_at=now())
            write_json(link_path(args.review_dir.resolve()), link)
            show({"declined": True})
        elif args.cmd == "push":
            review = args.review_dir.resolve()
            link = load_link(review)
            public = True if args.public else None
            if args.dry_run:
                refuse_copied_link(review, link)
                is_public = bool(args.public or link.get("public"))
                show(dict(describe(build_plan(review), link, is_public, is_public if args.maps is None else args.maps),
                          dry_run=True))
                return 0
            show(push(review, Api(env, tokens), public=public, maps=args.maps))
        return 0
    except SignInNeeded as exc:
        show({"sign_in_needed": str(exc)})
        return 3
    except (NotReady, ledger.LedgerError) as exc:
        show({"not_ready": str(exc)})
        return 2
    except ComposeError as exc:
        show({"error": str(exc), "status": exc.status,
              "resume": "run the same command again: a push continues from the last record it made"})
        return 4


if __name__ == "__main__":
    sys.exit(main())
