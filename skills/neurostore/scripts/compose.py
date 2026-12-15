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
uploads them unless --no-maps. A review whose meta-analyses were not run here pushes without
maps (`maps: "not run"`), and the meta-analyses are set up on Compose for the user to run there.

What a push sends is the project document, REVIEW/results/compose/project.json: the review
as Compose models a project, written at every export (`ledger.py export` calls
write_project_document) and again by the push with the ids it made. Its `compose` part is
what Compose accepts; its `local` part never leaves the machine. `pull` writes the project as
Compose holds it in the same shape, to REVIEW/compose/remote.json.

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


def _exclusion_tag_id(stage: str, failed: List[str], combined: bool) -> str:
    """The exclusion tag of a record a stage excluded: the first criterion that failed."""
    if failed:
        return f"synthesizer_{stage}_{failed[0]}"
    if stage == "fulltext" and combined:
        return TAG_NO_ANALYSIS["id"]
    return TAG_NO_CRITERION[stage]["id"]


def placements_of(a: Optional[Tuple[str, List[str]]], f: Optional[Tuple[str, List[str]]], in_studyset: bool,
                  combined: bool, available: Optional[bool] = None) -> List[list]:
    """Where a record sits on the curation board, as [column, exclusion tag], from its abstract
    and full-text decisions, each (decision, failed criteria) or None.

    A record sits where its screening stopped, as in Compose: excluded at the abstract stays in
    Screening with the criterion that failed; no record or text, or excluded at full text, stays
    in Eligibility; the studies in the studyset are in Included. With `available` (whether its
    full text was retrieved) unknown, a record that passed the abstract and has no full-text
    decision may sit in either of two places, and both are returned."""
    if a is None:
        return [["Identification", None]]
    if a[0] == "exclude":
        return [["Screening", _exclusion_tag_id("abstract", a[1], combined)]]
    if f is None:
        places = {True: ["Eligibility", None], False: ["Eligibility", TAG_NOT_RETRIEVED["id"]]}
        return [places[available]] if available is not None else [places[True], places[False]]
    if f[0] != "include":
        return [["Eligibility", _exclusion_tag_id("fulltext", f[1], combined)]]
    if in_studyset:
        return [["Included", None]]
    return [["Eligibility", TAG_NO_COORDINATES["id"]]]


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

    special = {t["id"]: t for t in (TAG_NO_ANALYSIS, TAG_NO_COORDINATES, *TAG_NO_CRITERION.values())}

    def used_tag(stage: str, tag_id: str) -> None:
        key = tag_id[len(f"synthesizer_{stage}_"):]
        used[stage][tag_id] = special.get(tag_id) or \
            _criterion_tag(stage, key, rv.criteria[stage]["criteria"].get(key, key))

    for pmid in sorted(rv.records, key=lambda p: (len(p), p)):
        record = rv.records[pmid]
        ns_id = (snapshot.get(pmid) or {}).get("base_study_id")
        a, f = abstract.get((pmid,)), fulltext.get((pmid,))
        available = rv.fulltext_index.get(pmid, {}).get("status") in ("available", "incomplete")
        column, tag = placements_of(a and (a["decision"], _failed(a)), f and (f["decision"], _failed(f)),
                                    pmid in in_studyset, bool(rv.combined), available)[0]
        counts["records"] += 1
        if column == "Screening":
            used_tag("abstract", tag)
            counts["excluded_abstract"] += 1
        elif column == "Eligibility" and tag not in (None, TAG_NOT_RETRIEVED["id"]):
            used_tag("fulltext", tag)
            counts["no_coordinates" if tag == TAG_NO_COORDINATES["id"] else "excluded_fulltext"] += 1
        else:
            counts[{"Identification": "pending", "Included": "included"}.get(column) or
                   ("pending" if tag is None else "not_retrieved")] += 1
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


def storable(value):
    """`value` with every NUL character taken out of its strings. Compose with curation in tables
    (neurostuff/neurostore#1977) refuses a whole project that holds one, and a record's title or
    abstract, or a judge's quote, can carry one from the text it came from."""
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [storable(v) for v in value]
    return value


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
            # Run here: run_meta.py wrote its summary, a map or a reason it skipped this one.
            "run": bool(summary), "skipped": summary.get("skipped"),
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
    return storable({
        "review": str(review), "name": rv.spec.get("name") or review.name,
        "description": " ".join(str(rv.spec.get("objective") or "").split()),
        "records_mode": bool(ledger.text_records(rv.spec)), "combined": bool(rv.combined),
        "studies": studies, "notes": notes, "meta_analyses": metas, "curation": curation, "origin": origin,
        "review_document": build_review(rv, studyset, counts),
        "pending": {s: (status.get(k) or {}).get("pending", 0) for s, k in
                    (("abstract", "abstract_screening"), ("fulltext", "fulltext_screening"))},
    })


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
                           "analyses": m["analyses"], "maps": _maps_of(m, maps)} for m in plan["meta_analyses"]],
        "maps": maps_status(plan, maps),
    }


def _maps_of(m: dict, maps: bool) -> str:
    """What happens to one meta-analysis's maps, in the user's terms."""
    if m["fitted"]:
        return "uploaded to NeuroVault, public" if maps else "held back"
    if m.get("skipped"):
        return f"none: skipped here, {m['skipped']}"
    return "none: not run here (Compose can run it)" if not m.get("run") else "none fitted"


def maps_status(plan: dict, maps: bool) -> str:
    """What a push does with the maps: "uploaded" or "held", or "not run" when no meta-analysis
    was fitted on this machine (the review asked Compose to run them, or every one was skipped)."""
    if not any(m["fitted"] for m in plan["meta_analyses"]):
        return "not run"
    return "uploaded" if maps else "held"


# --------------------------------------------------------------------------- #
# The project as Compose holds it, kept in the review folder
# --------------------------------------------------------------------------- #

PROJECT_SCHEMA = 1
PROJECT_KEYS = ("name", "description", "type", "public", "tags", "provenance",
                "neurostore_studyset_id", "neurostore_annotation_id")
# What a push sends again when it updates a project: the name, description and visibility are
# the user's to change on Compose after the first push.
UPDATE_KEYS = ("provenance", "neurostore_studyset_id", "neurostore_annotation_id")
SPECIFICATION_KEYS = ("type", "estimator", "corrector", "filter", "conditions", "weights")
META_ANALYSIS_KEYS = ("name", "description", "tags", "provenance")
ABOUT_PROJECT = ("compose: the review as a Neurosynth Compose project, in the fields Compose accepts; a push sends it, "
                 "with the edits a person made on Compose laid over it. local: what this machine holds beyond it; "
                 "never sent.")
ABOUT_REMOTE = ("compose: the linked project as Compose held it when it was read, in the shape of "
                "results/compose/project.json. local: ids and times of that reading; never sent.")


def project_document_path(review: Path) -> Path:
    """The review as a Compose project. It sits with the review's other standard exports
    (results/nimads), is rebuilt from the ledger, and travels with a copied folder; the sync
    state with one particular project stays in compose/."""
    return review / "results" / "compose" / "project.json"


def remote_path(review: Path) -> Path:
    """The linked project as Compose held it at the last pull, in the project document's shape."""
    return review / "compose" / "remote.json"


def specification_body(m: dict) -> dict:
    return {"type": "CBMA", "estimator": m["estimator"], "corrector": m["corrector"], "filter": m["name"],
            "conditions": [True], "weights": [1]}


def _relative(review: Path, path) -> str:
    try:
        return str(Path(path).relative_to(review))
    except ValueError:
        return str(path)


def _link_ids(link: dict) -> dict:
    return {"environment": link.get("environment"), "project": link.get("project_id"), "url": link.get("url"),
            "studyset": link.get("studyset_id"), "annotation": link.get("annotation_id"),
            "meta_analyses": {name: {"specification": e.get("specification_id"), "meta_analysis": e.get("meta_analysis_id")}
                              for name, e in (link.get("meta_analyses") or {}).items()}}


def project_document(plan: dict, link: dict, maps: bool = False, public: Optional[bool] = None,
                     versions: Optional[Dict[str, str]] = None, analysis_ids: Optional[Dict[str, str]] = None,
                     push: Optional[dict] = None) -> dict:
    """The review as Compose models a project, and what this machine holds beyond it.

    `compose.project` is the project body a push creates (an update sends its provenance and
    the two NeuroStore ids); `compose.meta_analyses` are the meta-analyses, each with the
    specification it is made with, as Compose nests them. Ids not yet made (the NeuroStore
    studyset and annotation, a study version of the user's own) are filled in by the push.
    `versions` and `analysis_ids` are the study versions and NeuroStore analysis ids the push
    resolved; without them, what the review and the last push already know. `push` adds the
    push's own fields to the origin.
    """
    review = Path(plan["review"])
    if versions is None:
        versions = expected_versions(plan, link)
    chosen = {pmid: vid for pmid, vid in versions.items() if vid and vid != NEW_VERSION}
    if analysis_ids is None:
        analysis_ids = {a["local_id"]: a["neurostore_id"] for s in plan["studies"]
                        if s["mode"] == "link" and chosen.get(s["pmid"]) == s["version_id"] for a in s["analyses"]}
        for pmid, made in (link.get("own_studies") or {}).items():
            if made.get("study_id") and chosen.get(pmid) == made["study_id"]:
                analysis_ids.update(made.get("analyses") or {})
    listed = list(dict.fromkeys(chosen[s["pmid"]] for s in plan["studies"] if s["pmid"] in chosen))
    origin = dict(plan["origin"], **(push or {}), maps=maps_status(plan, maps))
    provenance = {
        "type": "CBMA", "curationMetadata": plan["curation"],
        "extractionMetadata": {"studysetId": link.get("studyset_id"), "annotationId": link.get("annotation_id"),
                               "studyStatusList": [{"id": i, "status": "completed"} for i in listed]},
        "metaAnalysisMetadata": {"canEditMetaAnalyses": True},
        "origin": origin,
        # A push writes these parts and keeps a person's edits to them, so Compose leaves them editable.
        "managed": {"by": "synthesizer", "parts": MANAGED_PARTS, "keeps": "edits"},
        # Read by Compose's Review tab; Compose keeps provenance keys it does not know. The
        # next push rebuilds this push's decisions from it when the folder's own record of them
        # is missing or out of date, so it also says which version of each study the review chose.
        "synthesizerReview": dict(plan["review_document"], selections=[
            dict(sel, analysis_id=analysis_ids.get(sel.get("local_analysis_id")))
            for sel in plan["review_document"]["selections"]],
            studyset_versions={pmid: vid for pmid, vid in sorted(versions.items()) if vid}),
    }
    project = {"name": plan["name"], "description": plan["description"], "type": "CBMA",
               "public": bool(link.get("public", False)) if public is None else bool(public),
               "tags": ["Synthesizer"], "provenance": provenance,
               "neurostore_studyset_id": link.get("studyset_id"), "neurostore_annotation_id": link.get("annotation_id")}
    metas = [{"name": m["name"], "description": m["description"], "tags": ["Synthesizer"],
              "provenance": {"origin": {"schema": ORIGIN_SCHEMA, "source": "synthesizer"}},
              "specification": specification_body(m)} for m in plan["meta_analyses"]]
    local = {
        "written_at": now(),
        "nimads": {"studyset": "results/nimads/studyset.json", "annotation": "results/nimads/annotation.json"},
        "compose": _link_ids(link),
        "studies": [{"pmid": s["pmid"], "mode": s["mode"], "version": versions.get(s["pmid"]), "reason": s["reason"],
                     "analyses": {a["local_id"]: analysis_ids.get(a["local_id"]) for a in s["analyses"]}}
                    for s in plan["studies"]],
        "meta_analyses": {m["name"]: {"run": m["run"], "fitted": m["fitted"], "skipped": m["skipped"],
                                      "analyses": m["analyses"], "studies": m["studies"], "summary": m["summary"],
                                      "maps": [_relative(review, p) for p in m["files"]["maps"]],
                                      "method_description": m["method_description"]}
                          for m in plan["meta_analyses"]},
        "pending": plan["pending"],
    }
    return {"schema": PROJECT_SCHEMA, "about": ABOUT_PROJECT,
            "compose": {"project": project, "meta_analyses": metas}, "local": local}


def write_project_document(review: Path) -> dict:
    """Write results/compose/project.json from the review as it stands; no network. The ids of
    an earlier push are used only when compose/link.json is this folder's own."""
    review = review.resolve()
    plan = build_plan(review)
    link = load_link(review)
    if check_link_folder(review, link):
        link = {"schema": LINK_SCHEMA}
    doc = project_document(plan, link)
    write_json(project_document_path(review), doc)
    return {"written": str(project_document_path(review)), "maps": doc["compose"]["project"]["provenance"]["origin"]["maps"]}


def remote_document(api: "Api", link: dict, state: dict) -> dict:
    """The linked project as Compose holds it now, in the project document's shape (GETs only)."""
    project = state["project"]
    wanted = [e.get("meta_analysis_id") for e in (link.get("meta_analyses") or {}).values()]
    wanted += [m.get("id") if isinstance(m, dict) else m for m in project.get("meta_analyses") or []]
    metas, ids = [], {}
    for mid in dict.fromkeys(m for m in wanted if m):
        meta = api.call("GET", "compose", f"meta-analyses/{mid}", missing_ok=True)
        if meta is None:
            continue
        spec_ref = meta.get("specification")
        spec = spec_ref if isinstance(spec_ref, dict) else \
            api.call("GET", "compose", f"specifications/{spec_ref}", missing_ok=True) if spec_ref else None
        entry = {k: meta[k] for k in META_ANALYSIS_KEYS if k in meta}
        entry["specification"] = None if spec is None else {k: spec[k] for k in SPECIFICATION_KEYS if k in spec}
        metas.append(entry)
        ids[meta.get("name") or mid] = {"meta_analysis": mid,
                                        "specification": (spec or {}).get("id") or (spec_ref if isinstance(spec_ref, str) else None)}
    local = {"read_at": now(), "updated_at": project.get("updated_at"),
             "compose": dict(_link_ids(link), meta_analyses=ids),
             "studyset": ((state.get("studyset") or {}).get("ids")),
             "annotation_columns": sorted(((state.get("annotation") or {}).get("note_keys") or {}))}
    return {"schema": PROJECT_SCHEMA, "about": ABOUT_REMOTE,
            "compose": {"project": {k: project[k] for k in PROJECT_KEYS if k in project}, "meta_analyses": metas},
            "local": local}


# --------------------------------------------------------------------------- #
# A person's edits on Compose: read, kept, and learned from
# --------------------------------------------------------------------------- #

# Compose says how each recorded edit was made. Only the browser's (and older records, which
# do not say) are a person's verdict on the judges: an agent may record its own reviews there.
PERSON_CHANNELS = ("browser", None)
# What the studyset would hold for a study the review is about to make a new version of.
NEW_VERSION = "a new version"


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


def _when(value) -> Optional[dt.datetime]:
    try:
        moment = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)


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


def read_studyset(api: Api, studyset_id: str) -> Optional[List[str]]:
    got = api.call("GET", "store", f"studysets/{studyset_id}", params={"nested": "false"}, missing_ok=True)
    return None if got is None else _ids(got.get("studies"))


def read_annotation(api: Api, annotation_id: str) -> Optional[dict]:
    """The annotation's notes by NeuroStore analysis id ({study, name, note}) and its columns."""
    got = api.call("GET", "store", f"annotations/{annotation_id}", missing_ok=True)
    if got is None:
        return None
    notes = {}
    for n in got.get("notes") or []:
        if not isinstance(n, dict):
            continue
        analysis, study = n.get("analysis"), n.get("study")
        analysis = analysis.get("id") if isinstance(analysis, dict) else analysis
        study = study.get("id") if isinstance(study, dict) else study
        if analysis:
            notes[analysis] = {"study": study, "name": n.get("analysis_name"), "note": dict(n.get("note") or {})}
    keys = got.get("note_keys") or {}
    if isinstance(keys, list):
        keys = {k: {"type": "boolean"} for k in keys}
    return {"notes": notes, "note_keys": dict(keys)}


def _annotation_changed(before: dict, after: Optional[dict]) -> bool:
    """Whether someone saved the annotation in between. Notes NeuroStore added or dropped when
    the push updated the studyset do not count; a changed value or column does."""
    if after is None:
        return True
    if set(before["note_keys"]) != set(after["note_keys"]):
        return True
    return any(after["notes"][a]["note"] != row["note"] for a, row in before["notes"].items() if a in after["notes"])


def read_project(api: Api, project_id: str) -> Optional[dict]:
    """The project with every record on its curation board, or None if it is gone.

    Compose with curation in tables (neurostuff/neurostore#1977) may one day leave the records out
    of a project read unless `include_stubs` asks for them; a Compose without that parameter
    refuses it with 400, so it is asked for and, once refused, left off for this session. A board
    whose columns come back without their records is never read as empty: the push would take
    every record as removed by a person and delete them all."""
    path = f"projects/{project_id}"
    if getattr(api, "stubs_param", True):
        try:
            project = api.call("GET", "compose", path, params={"include_stubs": "true"}, missing_ok=True)
        except ComposeError as exc:
            if exc.status != 400 or "include_stubs" not in str(exc):
                raise
            api.stubs_param = False
            project = api.call("GET", "compose", path, missing_ok=True)
    else:
        project = api.call("GET", "compose", path, missing_ok=True)
    columns = (((project or {}).get("provenance") or {}).get("curationMetadata") or {}).get("columns") or []
    if any(not isinstance(c, dict) or not isinstance(c.get("stubStudies"), list) for c in columns):
        raise ComposeError(f"Compose sent project {project_id}'s curation board without its records, so this push "
                           f"cannot tell what a person changed there; nothing was written. Update Synthesizer, or "
                           f"report this if it is up to date.")
    return project


def read_compose(api: Api, link: dict, known: Dict[str, str]) -> dict:
    """The project, studyset and annotation as they stand on the platform now, and Compose's
    record of the edits made to them. `known` maps study version ids the review knows to their
    PMIDs; any other version is looked up."""
    project = read_project(api, link["project_id"])
    if project is None:
        raise ComposeError(f"project {link['project_id']} is gone from Compose; remove compose/link.json to push "
                           f"this review as a new project", 404)
    provenance = project.get("provenance") or {}
    curation = provenance.get("curationMetadata") or {}
    placements, stubs = {}, {}
    for column in curation.get("columns") or []:
        for stub in column.get("stubStudies") or []:
            if isinstance(stub, dict) and stub.get("id"):
                placements[stub["id"]] = [column.get("name"), stub.get("exclusionTag") or None]
                stubs[stub["id"]] = stub
    doc = provenance.get("synthesizerReview")
    state = {"project": project, "updated_at": project.get("updated_at"), "origin": provenance.get("origin") or {},
             "review_doc": doc if isinstance(doc, dict) else None, "curation": curation,
             "placements": placements, "stubs": stubs, "studyset": None, "annotation": None, "versions": {},
             "names": {}, "records": decision_edits(api, link["project_id"])}

    if link.get("studyset_id"):
        ids = read_studyset(api, link["studyset_id"])
        if ids is not None:
            by_pmid, foreign, pmid_of = {}, [], {}
            for vid in ids:
                pmid = known.get(vid)
                if pmid is None:
                    study = api.call("GET", "store", f"studies/{vid}", params={"nested": "true"}, missing_ok=True) or {}
                    pmid = str(study.get("pmid") or "") or None
                    state["versions"][vid] = _ids(study.get("analyses"))
                    state["names"].update({a["id"]: a.get("name") for a in study.get("analyses") or []
                                           if isinstance(a, dict) and a.get("id")})
                pmid_of[vid] = pmid
                if pmid and pmid not in by_pmid:
                    by_pmid[pmid] = vid
                else:
                    foreign.append(vid)
            state["studyset"] = {"ids": ids, "by_pmid": by_pmid, "foreign": foreign, "pmid_of": pmid_of}

    if link.get("annotation_id"):
        state["annotation"] = read_annotation(api, link["annotation_id"])
        for analysis, row in ((state["annotation"] or {}).get("notes") or {}).items():
            if row.get("name"):
                state["names"][analysis] = row["name"]
    return state


def _known_versions(plan: dict, link: dict, base: dict) -> Dict[str, str]:
    known = {s["version_id"]: s["pmid"] for s in plan["studies"] if s.get("version_id")}
    known.update({made["study_id"]: pmid for pmid, made in (link.get("own_studies") or {}).items()})
    for pmid, entry in (base.get("studyset") or {}).items():
        for vid in (entry.get("value"), entry.get("review")):
            if isinstance(vid, str) and vid != NEW_VERSION:
                known.setdefault(vid, pmid)
    return known


def _placements(curation: dict) -> Dict[str, list]:
    """PMID -> [column, exclusion tag] of each record in a curation board the review built."""
    return {stub["pmid"]: [column["name"], stub.get("exclusionTag") or None]
            for column in curation.get("columns") or [] for stub in column.get("stubStudies") or [] if stub.get("pmid")}


def _ours(plan: dict, state: dict) -> set:
    """The curation records a push made: the review's now, and any on Compose with the id only a
    push gives a record (a person's records get ids of their own)."""
    return {stub_id(p) for p in _placements(plan["curation"])} | \
        {sid for sid, stub in state["stubs"].items() if stub.get("pmid") and sid == stub_id(str(stub["pmid"]))}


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


def _local_names(plan: dict) -> Tuple[Dict[Tuple[str, str], str], Dict[str, str]]:
    """(PMID, analysis name) -> the review's analysis id, for names a study uses once; and each
    of the review's analyses' names."""
    seen, names = {}, {}
    for s in plan["studies"]:
        for a in s["analyses"]:
            names[a["local_id"]] = a["name"]
            seen.setdefault((s["pmid"], a["name"]), []).append(a["local_id"])
    return {k: v[0] for k, v in seen.items() if len(v) == 1}, names


def _review_versions(plan: dict, link: dict) -> set:
    """Study versions the review itself reads or made."""
    return {s["version_id"] for s in plan["studies"] if s.get("version_id")} | \
        {made["study_id"] for made in (link.get("own_studies") or {}).values() if made.get("study_id")}


def expected_versions(plan: dict, link: dict) -> Dict[str, str]:
    """PMID -> the version the review would put in the studyset, before anything is made:
    NeuroStore's, the user's own from an earlier push, or NEW_VERSION."""
    out = {}
    for s in plan["studies"]:
        made = (link.get("own_studies") or {}).get(s["pmid"])
        if s["mode"] == "link":
            out[s["pmid"]] = s["version_id"]
        elif made and made.get("content") == _plan_content(s):
            out[s["pmid"]] = made["study_id"]
        else:
            out[s["pmid"]] = NEW_VERSION
    return out


def choose_base(review: Path, plan: dict, link: dict, state: dict) -> Tuple[dict, str]:
    """What the review decided and wrote at the last push, and how that is known: "pushed" (this
    folder's pushed.json, when it is the push Compose holds), "rebuilt" (from what that push put
    in the project's provenance) or "none" (a project pushed before either existed)."""
    saved = _load_json(pushed_path(review), {}) or {}
    held = (state.get("origin") or {}).get("push_id")
    if saved and held and saved.get("project_push_id") == held:
        return saved, "pushed"
    doc = state.get("review_doc")
    if doc and isinstance(doc.get("stages"), dict):
        return rebuild_base(plan, link, state), "rebuilt"
    return {}, "none"


def rebuild_base(plan: dict, link: dict, state: dict) -> dict:
    """The last push's decisions, from the review document it wrote into the project
    (provenance.synthesizerReview), for a folder whose pushed.json is missing or is not that
    push's: one moved, restored or cloned elsewhere. The board is placed by the code that
    places the review's own; where that document cannot say (a record never screened, a full
    text never judged), what Compose holds is taken as the review's when the review could
    have placed it there."""
    doc = state["review_doc"]
    decided = {stage: {str(d.get("pmid")): (d.get("decision"), list(d.get("failed") or []))
                       for d in ((doc.get("stages") or {}).get(stage) or {}).get("decisions") or []
                       if isinstance(d, dict) and d.get("pmid")}
               for stage in ("abstract", "fulltext")}
    included = {str(p) for p in doc.get("studies") or {}}
    on_board = {str(stub["pmid"]) for sid, stub in state["stubs"].items()
                if stub.get("pmid") and sid == stub_id(str(stub["pmid"]))}
    studies = {}
    for pmid in set(decided["abstract"]) | set(decided["fulltext"]) | on_board:
        options = placements_of(decided["abstract"].get(pmid), decided["fulltext"].get(pmid), pmid in included,
                                plan["combined"])
        cur = state["placements"].get(stub_id(pmid))
        ref = cur if cur in options else options[0]
        studies[pmid] = {"value": ref, "review": ref}

    notes = (state.get("annotation") or {}).get("notes") or {}
    holder = {}
    for sel in doc.get("selections") or []:
        row = notes.get(sel.get("analysis_id")) if isinstance(sel, dict) else None
        if row and row.get("study"):
            holder.setdefault(str(sel.get("pmid")), row["study"])
    written = doc.get("studyset_versions") or {}
    made = link.get("own_studies") or {}
    read = {s["pmid"]: s.get("version_id") for s in plan["studies"]}
    studyset = {}
    for pmid in included:
        vid = written.get(pmid) or holder.get(pmid) or (made.get(pmid) or {}).get("study_id") or read.get(pmid)
        if vid:
            studyset[pmid] = {"value": vid, "review": vid}

    analyses = {}
    for sel in doc.get("selections") or []:
        if not isinstance(sel, dict) or not (sel.get("analysis_id") and sel.get("local_analysis_id") and sel.get("target")):
            continue
        pmid, selected = str(sel.get("pmid")), sel.get("selected") is True
        analyses[_analysis_key(sel["local_analysis_id"], sel["analysis_id"], sel["target"])] = {
            "analysis_id": sel["analysis_id"], "local": sel["local_analysis_id"], "pmid": pmid,
            "study_id": (studyset.get(pmid) or {}).get("value"), "column": sel["target"],
            "value": selected, "review": selected}
    origin = state.get("origin") or {}
    return {"schema": PUSHED_SCHEMA, "push_id": origin.get("push_id"), "project_push_id": origin.get("push_id"),
            "started_at": origin.get("pushed_at"),
            "studies": studies, "studyset": studyset, "analyses": analyses}


def _rule(key: str, cur, b: Optional[dict], new, standing: dict, make, report: dict, known: bool):
    """One decision: keep and record a person's edit, or let the review's new decision through.

    The reference is what the review itself decided at the last push. With a record of that
    push, an item it does not list was not the review's then (`known`), so the reference is
    nothing. Without one, an item Compose lacks is new to the review, not removed by a person,
    and an item Compose holds is compared with the review's new decision. Compose holding
    something other than the reference means a person changed it, and that stands until they
    set it back to the review's decision."""
    if b is not None:
        ref = b["review"]
    elif known or cur is None:
        ref = None
    else:
        ref = new
    s = standing.get(key)
    if cur == ref:
        # The review came round to a standing edit at the last push, and nobody touched it since.
        if s is not None and s["value"] == cur and b is not None and b.get("value") == cur:
            report["kept"] += 1
            return
        if s is not None:
            del standing[key]
            report["withdrawn"].append(key)
        return
    if s is None or s["value"] != cur:
        standing[key] = make(cur, ref)
        report["new"] += 1
    report["kept"] += 1


def _attribution(record: Optional[dict]) -> dict:
    """Who made an edit and when, from Compose's record of it: their NeuroStore username, never
    their sign-in id, since edits.json and the feedback sit in folders people share."""
    if record is None:
        return {"recorded": False, "by": None, "at": None, "note": None, "record_id": None, "channel": None}
    return {"recorded": True, "by": record.get("username"), "at": record.get("created_at"),
            "note": record.get("note"), "record_id": record.get("id"), "channel": record.get("channel")}


def _record_for(records: Optional[List[dict]], e: dict, column_names: Dict[str, str]) -> Optional[dict]:
    """The newest of Compose's decision-edit records that set this item to the edit's value."""
    found = None
    for r in records or []:
        item, after = r.get("item") or {}, r.get("after")
        if r.get("kind") != e["kind"]:
            continue
        if e["kind"] == "study":
            if str(item.get("pmid") or "") != e["pmid"] and item.get("stub_id") != stub_id(e["pmid"]):
                continue
            if e["value"] is None:
                ok = not after
            else:
                after = after or {}
                column = after.get("column") or column_names.get(after.get("column_id"))
                ok = column == e["value"][0] and (after.get("exclusion_tag_id") or None) == e["value"][1]
        else:
            same = item.get("analysis_id") == e["analysis_id"] or (
                e.get("analysis_name") and str(item.get("pmid") or "") == str(e.get("pmid"))
                and item.get("analysis_name") == e["analysis_name"])
            ok = same and item.get("column") == e["column"] and (after or {}).get("included") == e["value"]
        if ok:
            found = r
    return found


def learnable(e: dict) -> bool:
    """Whether a standing edit is a person's verdict on the judges: one made in the browser, or
    unrecorded but found against a record of the last push. Never one an agent recorded, nor one
    a push without any record of the last push could only guess was a person's."""
    if e["kind"] not in ("study", "analysis"):
        return False
    if e.get("recorded"):
        return e.get("channel") in PERSON_CHANNELS
    return e.get("basis", "pushed") != "none"


def not_in_effect(records: Optional[List[dict]], state: dict, since: Optional[str],
                  column_names: Dict[str, str]) -> List[dict]:
    """Edits Compose recorded since the last push began that what it holds does not show: a save
    that failed after its record was made, or one a push wrote over."""
    start = _when(since) if since else None
    latest = {}
    for r in records or []:
        moment = _when(r.get("created_at"))
        if start and moment and moment < start:
            continue
        item = r.get("item") or {}
        if r.get("kind") == "study" and (item.get("stub_id") or item.get("pmid")):
            latest[("study", item.get("stub_id") or stub_id(str(item["pmid"])))] = r
        elif r.get("kind") == "analysis" and item.get("analysis_id") and item.get("column"):
            latest[("analysis", item["analysis_id"], item["column"])] = r
    notes = (state.get("annotation") or {}).get("notes") or {}
    pmid_of = (state.get("studyset") or {}).get("pmid_of") or {}
    out = []
    for k, r in latest.items():
        item, after = r.get("item") or {}, r.get("after")
        if k[0] == "study":
            want = [(after or {}).get("column") or column_names.get((after or {}).get("column_id")),
                    (after or {}).get("exclusion_tag_id") or None] if after else None
            held = state["placements"].get(k[1])
            entry = {"kind": "study", "pmid": item.get("pmid")}
        else:
            # A person's version of the study renames its analyses: the same name in the same study.
            row = notes.get(k[1]) or next((n for n in notes.values() if item.get("analysis_name")
                                           and n.get("name") == item["analysis_name"]
                                           and (pmid_of.get(n.get("study")) or n.get("study"))
                                           in (str(item.get("pmid") or ""), item.get("study_id"))), None)
            want = (after or {}).get("included")
            held = row["note"].get(k[2]) if row else None
            entry = {"kind": "analysis", "pmid": item.get("pmid"), "analysis": item.get("analysis_name") or k[1],
                     "column": k[2]}
        if held != want:
            out.append(dict(entry, recorded=want, compose=held, by=r.get("username"), at=r.get("created_at")))
    return out


def membership(plan: dict, standing: dict) -> set:
    """The PMIDs the studyset holds once a push lays the standing edits over the review's."""
    pmids = {s["pmid"] for s in plan["studies"]}
    for e in standing.values():
        if e["kind"] == "studyset":
            (pmids.add if e["value"] else pmids.discard)(e["pmid"])
    return pmids


def board_and_studyset_differ(plan: dict, standing: dict) -> List[dict]:
    """Standing board edits the studyset does not follow: a record a person excluded that the
    studyset still holds, or one they included that it lacks. Compose keeps the two apart until
    the person syncs them there ("Fix this issue"); a push does not sync them either."""
    held = membership(plan, standing)
    out = []
    for e in standing.values():
        if e["kind"] != "study":
            continue
        included = bool(e["value"]) and e["value"][0] == "Included"
        if included != (e["pmid"] in held):
            out.append({"pmid": e["pmid"], "board": e["value"], "in_studyset": e["pmid"] in held})
    return sorted(out, key=lambda r: r["pmid"])


def review_changes(plan: dict, link: dict, base: dict, standing: dict) -> dict:
    """The review's own decisions that differ from its decisions at the last push, and whether
    a person's edit holds each one where it is."""
    new_place, expected = _placements(plan["curation"]), expected_versions(plan, link)
    out = {"study": [], "studyset": [], "analysis": []}
    for pmid in sorted(set(new_place) | set(base.get("studies") or {})):
        before, after = ((base.get("studies") or {}).get(pmid) or {}).get("review"), new_place.get(pmid)
        if before != after:
            out["study"].append({"pmid": pmid, "from": before, "to": after,
                                 "held_by_an_edit": f"study:{pmid}" in standing})
    for pmid in sorted(set(expected) | set(base.get("studyset") or {})):
        before, after = ((base.get("studyset") or {}).get(pmid) or {}).get("review"), expected.get(pmid)
        if before != after:
            out["studyset"].append({"pmid": pmid, "from": before, "to": after,
                                    "held_by_an_edit": f"studyset:{pmid}" in standing})
    for key, entry in sorted((base.get("analyses") or {}).items()):
        local = entry.get("local")
        after = bool((plan["notes"].get(local) or {}).get(entry["column"])) if local else False
        if local and local not in plan["notes"]:
            continue                                # the study left the review: its studyset entry says so
        if entry.get("review") != after:
            out["analysis"].append({"pmid": entry.get("pmid"), "analysis": local or entry["analysis_id"],
                                    "column": entry["column"], "from": entry.get("review"), "to": after,
                                    "held_by_an_edit": key in standing})
    return out


def reconcile(review: Path, plan: dict, link: dict, state: dict, base: dict, basis: str,
              api: Optional[Api] = None, write: bool = True) -> dict:
    """Every edit a person made on Compose, checked against what the last push wrote.

    Updates REVIEW/compose/edits.json (unless `write` is false) and returns the standing edits
    and what the push should write in their place. Reads only: a study version the user owns
    is fetched when the review would replace it, to see whether a person edited it."""
    when = now()
    standing = json.loads(json.dumps((_load_json(edits_path(review), {}) or {}).get("edits") or {}))
    records = state.get("records")
    report = {kind: {"kept": 0, "new": 0, "withdrawn": [], "gone": []} for kind in ("study", "studyset", "analysis")}
    known = basis != "none"
    column_names = {c.get("id"): c.get("name") for c in state["curation"].get("columns") or []}

    # Studies: where each record sits on the curation board.
    new_place = _placements(plan["curation"])
    base_studies = base.get("studies") or {}
    pmids = set(new_place) | set(base_studies) | {e["pmid"] for e in standing.values() if e["kind"] == "study"}
    for pmid in sorted(pmids):
        b = base_studies.get(pmid)

        def make(cur_value, ref, pmid=pmid, b=b):
            return dict(kind="study", pmid=pmid, value=cur_value, review=ref, first_seen=when,
                        basis=basis if (b is not None or known) else "none", **_attribution(None))
        _rule(f"study:{pmid}", state["placements"].get(stub_id(pmid)), b, new_place.get(pmid), standing, make,
              report["study"], known)

    # The studyset: which version of each study it holds.
    studyset = state.get("studyset")
    expected = expected_versions(plan, link)
    if studyset is not None:
        base_set = base.get("studyset") or {}
        pmids = set(expected) | set(base_set) | set(studyset["by_pmid"]) | \
            {e["pmid"] for e in standing.values() if e["kind"] == "studyset"}
        for pmid in sorted(pmids):
            key, cur = f"studyset:{pmid}", studyset["by_pmid"].get(pmid)
            b = base_set.get(pmid)
            made = (link.get("own_studies") or {}).get(pmid) or {}
            plan_version = next((s.get("version_id") for s in plan["studies"] if s["pmid"] == pmid), None)
            if b is None and cur and cur in {made.get("study_id"), plan_version}:
                b = {"review": cur, "value": cur}   # a version the review made or read, not a person's
            if cur and b is not None and cur == b.get("review") and expected.get(pmid) == NEW_VERSION \
                    and cur == made.get("study_id") and made.get("fingerprint") and api is not None:
                # The review would replace the user's own version: keep it if a person edited it.
                live = api.call("GET", "store", f"studies/{cur}", params={"nested": "true"}, missing_ok=True) or {}
                if _fingerprint(live.get("analyses")) != made["fingerprint"]:
                    state["versions"][cur] = _ids(live.get("analyses"))
                    if (standing.get(key) or {}).get("value") != cur:
                        standing[key] = dict(kind="studyset", pmid=pmid, value=cur, review=NEW_VERSION,
                                             first_seen=when, label="edited in Compose", basis=basis,
                                             **_attribution(None))
                        report["studyset"]["new"] += 1
                    report["studyset"]["kept"] += 1
                    continue

            def make(cur_value, ref, pmid=pmid, b=b):
                label = "removed in Compose" if cur_value is None else "added in Compose" if ref is None \
                    else "another version chosen in Compose"
                return dict(kind="studyset", pmid=pmid, value=cur_value, review=ref, first_seen=when, label=label,
                            basis=basis if (b is not None or known) else "none", **_attribution(None))
            _rule(key, cur, b, expected.get(pmid), standing, make, report["studyset"], known)

    # Analyses: whether each is in each meta-analysis.
    annotation = state.get("annotation")
    names = [m["name"] for m in plan["meta_analyses"]]
    local_of = {}                                   # NeuroStore id annotated now -> (the review's id, PMID)
    if annotation is not None:
        notes = annotation["notes"]
        locals_ = _local_ids(plan, link, base)
        by_name, local_name = _local_names(plan)
        primary = (studyset or {}).get("by_pmid") or {}
        pmid_of_primary = {vid: pmid for pmid, vid in primary.items()}
        ours = _review_versions(plan, link)
        for store in notes:
            if store in locals_:
                local_of[store] = locals_[store]
        # A person's version of a study (a clone the website made when they edited one NeuroStore
        # owns) renames its analyses: the review's analysis is the one of the same name.
        for store, row in notes.items():
            pmid = pmid_of_primary.get(row.get("study"))
            if store in local_of or pmid is None or row.get("study") in ours:
                continue
            local = by_name.get((pmid, row.get("name") or state["names"].get(store)))
            if local:
                local_of[store] = (local, pmid)
        now_of = {}
        for store, (local, pmid) in sorted(local_of.items()):
            if local not in now_of or notes[store].get("study") == primary.get(pmid):
                now_of[local] = store

        base_an = base.get("analyses") or {}
        items = {}                                  # key -> (store id, local id, pmid, column)
        for key, entry in base_an.items():
            items[key] = (entry["analysis_id"], entry.get("local"), entry.get("pmid"), entry["column"])
        for key, e in standing.items():
            if e["kind"] == "analysis":
                items.setdefault(key, (e["analysis_id"], e.get("local"), e.get("pmid"), e["column"]))
        if basis != "pushed":
            # Without this folder's record of the last push: every analysis the review knows that
            # Compose annotates, and those of the review's own versions it never read.
            for store, (local, pmid) in local_of.items():
                for n in names:
                    items.setdefault(_analysis_key(local, store, n), (store, local, pmid, n))
            for store, row in notes.items():
                if store not in local_of and row.get("study") in ours:
                    for n in names:
                        items.setdefault(_analysis_key(None, store, n),
                                         (store, None, (studyset or {}).get("pmid_of", {}).get(row["study"]), n))
        for key in sorted(items):
            store, local, pmid, column = items[key]
            current = now_of.get(local) if local else (store if store in notes else None)
            row = notes.get(current) if current else None
            if row is None or not isinstance(row["note"].get(column), bool):
                # Not annotated now: the study left the studyset, or its analysis is gone.
                if key in standing:
                    del standing[key]
                    report["analysis"]["gone"].append(key)
                continue
            cur = row["note"][column]
            new = bool((plan["notes"].get(local) or {}).get(column)) if local else False
            b = base_an.get(key)
            if b is None and not local:
                b = {"review": False, "value": False}   # never read by the review: always left out
            item_known = basis == "pushed" or b is not None
            name = row.get("name") or state["names"].get(current) or local_name.get(local)

            def make(cur_value, ref, current=current, local=local, pmid=pmid, column=column, name=name,
                     item_known=item_known):
                return dict(kind="analysis", pmid=pmid, local=local, analysis_id=current, analysis_name=name,
                            column=column, value=cur_value, review=ref, first_seen=when,
                            basis=basis if item_known else "none", **_attribution(None))
            _rule(key, cur, b, new, standing, make, report["analysis"], item_known)
            if key in standing:
                standing[key].update(analysis_id=current, analysis_name=name)

    # Who made each standing edit and when, from the newest record that set it to its value.
    if records is not None:
        for e in standing.values():
            if e["kind"] in ("study", "analysis"):
                e.update(_attribution(_record_for(records, e, column_names)))

    if write:
        write_json(edits_path(review), {"schema": EDITS_SCHEMA, "updated_at": when, "edits": standing})
    ours_stubs = _ours(plan, state)
    left_alone = {
        "stubs_not_the_reviews": sum(1 for sid in state["placements"] if sid not in ours_stubs),
        "annotation_columns_not_the_reviews": sorted(set((annotation or {}).get("note_keys") or {}) - set(names)),
        # A study without a PMID, or a second version of one the studyset already holds.
        "studies_not_the_reviews": len((studyset or {}).get("foreign") or []),
    }
    since = base.get("started_at") or (state.get("origin") or {}).get("pushed_at")
    return {"standing": standing, "report": report, "left_alone": left_alone, "basis": basis,
            "not_recorded": sum(1 for e in standing.values() if e["kind"] != "studyset" and not e["recorded"]),
            "by_agents": sum(1 for e in standing.values() if e.get("recorded")
                             and e.get("channel") not in PERSON_CHANNELS),
            "records": records is not None, "local_of": local_of,
            "not_in_effect": not_in_effect(records, state, since, column_names),
            "board_and_studyset_differ": board_and_studyset_differ(plan, standing),
            "changes": review_changes(plan, link, base, standing) if basis != "none" else None}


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


def learn(review: Path, plan: dict, kept: dict, labels: Dict[str, str], write: bool = True) -> dict:
    """Turn a person's standing edits that disagree with the judges into the review's feedback,
    once per decision, value and criteria; an edit a person withdrew becomes an agreement.
    Edits an agent recorded, and those a push without a record of the last push could only
    guess at, are kept but never learned from."""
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
                          "by": e.get("by"), "at": e.get("at"), "channel": e.get("channel")}
        mark = (key, row["stage"], json.dumps(e["value"]), row["criteria_hash"], row["verdict"])
        if mark not in done:
            done.add(mark)
            rows.append(row)

    for key, e in sorted(kept["standing"].items()):
        if not learnable(e):
            continue
        who = f" by {e['by']}" if e.get("by") else ""
        when = f" on {e['at'][:10]}" if e.get("at") else ""
        extra = (f" Their note: {e['note']}" if e.get("note") else "") + \
            ("" if e["recorded"] else " (Compose has no record of who made this edit or when.)")
        if e["kind"] == "study":
            review_place = new_place.get(e["pmid"])
            if e["value"] == review_place:
                continue
            note = f"Changed in Compose{who}{when}: {describe_place(review_place)} -> {describe_place(e['value'])}.{extra}"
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
            note = f"{'Ticked' if e['value'] else 'Unticked'} for {e['column']} in Compose{who}{when}.{extra}"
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
                rec = decisions(stage).get((pmid,) if stage != "selection" else (pmid, analysis, target))
                if rec is None:
                    continue
                add(lambda: pilot.verdict_row(rec, stage, pmid, "agree", [], "Set back to the judges' decision in Compose.",
                                              analysis=analysis, target=target, via="compose"),
                    key, {"kind": kind, "value": None, "recorded": False})

    if rows and write:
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
    """What a pull, push or dry run says about the edits made on Compose."""
    return {
        "kept": {k: v["kept"] for k, v in kept["report"].items()},
        "new_since_last_push": {k: v["new"] for k, v in kept["report"].items()},
        "withdrawn": {k: len(v["withdrawn"]) for k, v in kept["report"].items()},
        "gone": kept["report"]["analysis"]["gone"],
        "not_recorded": kept["not_recorded"],
        "recorded_by_agents": kept["by_agents"],
        "compose_keeps_a_record": kept["records"],
        "last_push_known_from": kept["basis"],
        "recorded_but_not_in_effect": kept["not_in_effect"],
        "board_and_studyset_differ": kept["board_and_studyset_differ"],
        "left_alone": kept["left_alone"],
        "feedback": learned,
    }


def _read_and_reconcile(review: Path, plan: dict, link: dict, api: Api, write: bool) -> Tuple[dict, dict, dict]:
    saved = _load_json(pushed_path(review), {}) or {}
    state = read_compose(api, link, _known_versions(plan, link, saved))
    base, basis = choose_base(review, plan, link, state)
    return state, base, reconcile(review, plan, link, state, base, basis, api, write=write)


def _linked_project(review: Path, api: Api) -> dict:
    link = load_link(review)
    refuse_copied_link(review, link)
    if not link.get("project_id"):
        raise NotReady("this review has not been pushed to Compose yet, so there is nothing to pull")
    if link.get("environment") not in (None, api.env["name"]):
        raise NotReady(f"this review is linked to a project on {link['environment']}, and you are signed in to "
                       f"{api.env['name']}")
    return link


def cmd_pull(review: Path, api: Api) -> dict:
    """Read the edits made on Compose since the last push, record them, and learn from them;
    write the project as Compose holds it to compose/remote.json. Writes nothing to Compose."""
    review = review.resolve()
    link = _linked_project(review, api)
    plan = build_plan(review)
    state, base, kept = _read_and_reconcile(review, plan, link, api, write=True)
    learned = learn(review, plan, kept, _tag_labels(state["curation"], plan["curation"]))
    # Compose's project beside the review's own (results/compose/project.json), in the same shape.
    write_json(remote_path(review), remote_document(api, link, state))
    return dict(summarize_edits(kept, learned), pulled=True, project_id=link["project_id"],
                edits=str(edits_path(review)), remote=str(remote_path(review)))


def preview_edits(review: Path, plan: dict, api: Api) -> dict:
    """What a push would keep and change on Compose, read with GETs only; nothing is written,
    on Compose or in the review folder."""
    review = review.resolve()
    link = _linked_project(review, api)
    state, base, kept = _read_and_reconcile(review, plan, link, api, write=False)
    learned = learn(review, plan, kept, _tag_labels(state["curation"], plan["curation"]), write=False)
    return dict(summarize_edits(kept, learned), read=True,
                standing={k: {f: e.get(f) for f in ("kind", "pmid", "local", "analysis_name", "column", "value",
                                                     "review", "label", "recorded", "by", "at", "channel")}
                          for k, e in sorted(kept["standing"].items())},
                the_reviews_changes=kept["changes"])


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
    saved = _load_json(pushed_path(review), {}) or {}
    pushed = {"schema": PUSHED_SCHEMA, "push_id": push_id, "started_at": now()}
    state, kept, base = None, None, {}
    if link.get("project_id"):
        log("compose: reading the project as it stands, to keep the edits made there")
        state = read_compose(api, link, _known_versions(plan, link, saved))
        base, basis = choose_base(review, plan, link, state)
        kept = reconcile(review, plan, link, state, base, basis, api)
    standing = kept["standing"] if kept else {}

    def save_base() -> None:
        write_json(pushed_path(review), dict(base, **pushed))

    def unchanged(part: str, written: str) -> None:
        """Stop before writing `part` if someone saved it on Compose since the push read it."""
        if state is None:
            return
        if part == "studyset" and state["studyset"] is not None:
            moved = set(read_studyset(api, link["studyset_id"]) or []) != set(state["studyset"]["ids"])
        elif part == "annotation" and state["annotation"] is not None:
            moved = _annotation_changed(state["annotation"], read_annotation(api, link["annotation_id"]))
        else:
            return
        if moved:
            raise ComposeError(f"the {part} was changed on Compose while this push was running, after it read the "
                               f"edits made there. {written} Push again: it reads that change too.", 409)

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
            theirs.append((pmid, vid))
    current_set = (state or {}).get("studyset") or {}
    foreign = list(current_set.get("foreign") or [])
    entries = [(s["pmid"], s["study_id"]) for s in resolved] + theirs
    study_ids = list(dict.fromkeys([vid for _, vid in entries] + foreign))

    # Each study names its curation record, so that Compose's "Fix this issue" between the
    # board and the studyset finds the entry the push made (NeuroStore keeps the first one given).
    stub_of = {vid: stub_id(pmid) for pmid, vid in entries}
    body = {"name": plan["name"], "description": plan["description"],
            "studies": [{"id": vid, "curation_stub_uuid": stub_of[vid]} if vid in stub_of else vid for vid in study_ids]}
    if link.get("studyset_id"):
        unchanged("studyset", "Nothing in the project, studyset or annotation was written.")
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
    # Every analysis of every study gets a note, as NeuroStore requires. The review decides the
    # analyses it knows (in a person's version of a study, by name) and every analysis of its own
    # versions, false where it did not select them or never read them; a person's ticks stand
    # over its decisions. Analyses a person added, and columns they added, keep what they hold.
    annotation = (state or {}).get("annotation") or {"notes": {}, "note_keys": {}}
    extra = {k: v for k, v in annotation["note_keys"].items() if k not in note_keys}
    local_map = dict((kept or {}).get("local_of") or {})

    def kept_value(current: dict, k: str):
        spec = extra.get(k)
        return current[k] if k in current else (spec.get("default") if isinstance(spec, dict) else None)

    versions = [(s["study_id"], s["pmid"], s["all_analyses"], not s.get("edited"),
                 {store: (local, s["pmid"]) for local, store in s["analyses"].items()}) for s in resolved]
    for pmid, vid in theirs:
        listed = [a for a, r in annotation["notes"].items() if r.get("study") == vid] or \
            (state or {}).get("versions", {}).get(vid) or []
        versions.append((vid, pmid, listed, False, {}))
    for vid in foreign:
        listed = [a for a, r in annotation["notes"].items() if r.get("study") == vid] or \
            (state or {}).get("versions", {}).get(vid) or []
        versions.append((vid, None, listed, False, None))
    rows, analyses_base = [], {}
    for vid, pmid, listed, the_reviews, mapping in versions:
        for analysis_id in listed:
            current = (annotation["notes"].get(analysis_id) or {}).get("note") or {}
            found = None if mapping is None else (mapping.get(analysis_id) or local_map.get(analysis_id))
            local = found[0] if found else None
            note = {}
            for n in names:
                if local is None and not the_reviews:
                    note[n] = bool(current.get(n, False))   # an analysis only a person's version has
                    continue
                key = _analysis_key(local, analysis_id, n)
                review_value = bool((plan["notes"].get(local) or {}).get(n)) if local else False
                note[n] = standing[key]["value"] if key in standing else review_value
                analyses_base[key] = {"analysis_id": analysis_id, "local": local, "pmid": pmid, "study_id": vid,
                                      "column": n, "value": note[n], "review": review_value}
            note.update({k: kept_value(current, k) for k in extra})
            rows.append({"analysis": analysis_id, "study": vid, "note": note})
    unchanged("annotation", "The studyset was updated; the annotation and the project were not.")
    api.call("PUT", "store", f"annotations/{link['annotation_id']}", {"note_keys": dict(note_keys, **extra), "notes": rows})
    pushed.update(analyses=analyses_base, columns=names)
    save_base()
    log(f"annotation {link['annotation_id']}: {len(rows)} analyses, columns {', '.join(names)}")

    # The project document: the review as Compose holds a project, written to the review folder
    # and sent from there. What goes to Compose is that document with a person's edits that
    # stand laid over it: their moves on the curation board, and their studyset.
    store_ids = {local: store for st in resolved for local, store in st["analyses"].items()}
    doc = project_document(plan, link, maps, public=public, versions=review_version, analysis_ids=store_ids,
                           push={"pushed_at": now(), "push_id": push_id, "agent": api.declared.get("Neurostore-Agent")})
    write_json(project_document_path(review), doc)
    origin = doc["compose"]["project"]["provenance"]["origin"]
    sent = json.loads(json.dumps(doc["compose"]["project"]))
    review_place = _placements(plan["curation"])
    if state is not None:
        sent["provenance"]["curationMetadata"] = overlay_curation(plan["curation"], standing, state, _ours(plan, state))
    sent["provenance"]["extractionMetadata"]["studyStatusList"] = [{"id": i, "status": "completed"} for i in study_ids]
    moved = {e["pmid"]: e["value"] for e in standing.values() if e["kind"] == "study"}

    if link.get("project_id"):
        project = {k: sent[k] for k in UPDATE_KEYS}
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
        link["project_id"] = api.call("POST", "compose", "projects", sent)["id"]
    link.update(public=public, url=f"{env['web']}/projects/{link['project_id']}/meta-analyses")
    save()
    # The project now holds this push: pushed.json is its record until another push replaces it.
    pushed.update(pushed_at=origin["pushed_at"], project_push_id=push_id,
                  studies={pmid: {"value": moved[pmid] if pmid in moved else review_place.get(pmid),
                                  "review": review_place.get(pmid)}
                           for pmid in sorted(set(review_place) | set(moved))})
    save_base()
    log(f"project {link['project_id']} ({'public' if public else 'private'})")

    metas = link.setdefault("meta_analyses", {})
    specs_kept = []
    for m, body in zip(plan["meta_analyses"], doc["compose"]["meta_analyses"]):
        entry = metas.setdefault(m["name"], {})
        spec = body["specification"]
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
            entry["meta_analysis_id"] = api.call("POST", "compose", "meta-analyses", dict(
                body, specification=entry["specification_id"], project=link["project_id"]))["id"]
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
                                          "protocol_version": origin["protocol"]["version"], "maps": origin["maps"]})
    save()
    doc["local"]["compose"] = _link_ids(link)          # the ids this push made
    write_json(project_document_path(review), doc)
    return {"pushed": True, "url": link["url"], "project_id": link["project_id"], "public": public,
            "studyset_id": link["studyset_id"], "annotation_id": link["annotation_id"],
            "studies": {"linked": sum(s["mode"] == "link" for s in resolved),
                        "own_version": sum(s["mode"] == "own" for s in resolved)},
            "meta_analyses": {n: metas[n]["meta_analysis_id"] for n in names},
            "maps": origin["maps"], "project_document": str(project_document_path(review)),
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
                plan = build_plan(review)
                out = dict(describe(plan, link, is_public, is_public if args.maps is None else args.maps), dry_run=True)
                if link.get("project_id"):
                    # What the push would keep and change on Compose, read with GETs only.
                    try:
                        out["compose_edits"] = preview_edits(review, plan, Api(env, tokens))
                    except (SignInNeeded, NotReady, ComposeError) as exc:
                        out["compose_edits"] = {"read": False, "why": str(exc)}
                show(out)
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
