"""compose.py: push a finished review to Neurosynth Compose. The platform and Auth0 are faked."""

import base64
import datetime
import importlib.util
import json
import shutil
import stat
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
from test_review_page import review  # noqa: E402,F401  (30 records, 2 included studies, targets food and drug)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


compose = load("compose", ROOT / "skills/neurostore/scripts/compose.py")
P0, P1 = "10000000", "10000001"


def ids(studies):
    """A studyset's study version ids, whether sent as ids or as {id, curation_stub_uuid}."""
    return [s["id"] if isinstance(s, dict) else s for s in studies]


def jwt(sub="auth0|user", name="Ada"):
    body = base64.urlsafe_b64encode(json.dumps({"sub": sub, compose.NAME_CLAIM: name}).encode()).decode().rstrip("=")
    return f"h.{body}.s"


class Platform:
    """Auth0, NeuroStore and Compose in memory. Every request is recorded as (method, service, path)."""

    def __init__(self):
        self.calls, self.bodies, self.records, self.headers = [], [], {}, []
        self.n = 0
        self.pending_polls = 0
        self.fail = {}                                  # (method, path prefix) -> status, once
        self.unauthorized_once = False
        self.live = {"V0": ["0", "1", "2", "9"]}        # NeuroStore's study versions and their analyses
        self.uploads = []
        self.refreshes = 0
        self.decision_edits = []                        # Compose's records of a person's edits; None: no endpoint
        self.clock = 0
        self.analysis_names = {"0": "food > neutral", "1": "drug > neutral", "2": "food > neutral, obese",
                               "9": "fixation"}
        self.queries = []                               # (method, path, query) of every request
        self.refused_params = set()                     # query parameters this Compose's spec does not have
        self.stubless = False                           # a project read leaves the board's records out

    def name_of(self, analysis):
        """An analysis's name, as NeuroStore adds it to each note of an annotation."""
        if analysis in self.analysis_names:
            return self.analysis_names[analysis]
        return next((a.get("name") for r in self.records.values() for a in r.get("analyses") or []
                     if isinstance(a, dict) and a.get("id") == analysis), None)

    def saved(self, record):
        """Compose stamps a project's updated_at on every save, by a push or by the browser."""
        self.clock += 1
        record["updated_at"] = f"2026-12-15T09:{self.clock:02d}:00"

    def _new(self, kind, body):
        self.n += 1
        record = dict(json.loads(json.dumps(body)), id=f"{kind}{self.n}")
        self.records[record["id"]] = record
        if kind == "projects":
            self.saved(record)
        return record

    def __call__(self, method, url, data, headers):
        parts = urllib.parse.urlsplit(url)
        env = compose.ENVIRONMENTS["production"]
        if url.startswith(env["auth"]) and parts.path == "/userinfo":
            self.calls.append((method, "auth", parts.path))
            return 200, json.dumps({"sub": "auth0|user", "email": "ada@example.org"}).encode()
        if url.startswith(env["auth"]):
            form = dict(urllib.parse.parse_qsl(data.decode()))
            self.calls.append((method, "auth", parts.path))
            if parts.path == "/oauth/device/code":
                assert form["audience"] == env["audience"] and "write" in form["scope"] and form["client_id"] == "cid"
                return 200, json.dumps({"device_code": "dc", "user_code": "ABCD-EFGH", "interval": 0, "expires_in": 900,
                                        "verification_uri": "https://a/activate",
                                        "verification_uri_complete": "https://a/activate?user_code=ABCD-EFGH"}).encode()
            if parts.path == "/oauth/revoke":
                return 200, b""
            if form["grant_type"] == "refresh_token":
                self.refreshes += 1
                return 200, json.dumps({"access_token": jwt(), "refresh_token": f"r{self.refreshes}", "expires_in": 3600}).encode()
            if self.pending_polls:
                self.pending_polls -= 1
                return 403, json.dumps({"error": "authorization_pending"}).encode()
            return 200, json.dumps({"access_token": jwt(), "refresh_token": "r0", "expires_in": 3600,
                                    "scope": "openid read write offline_access"}).encode()
        service = "store" if url.startswith(env["store"]) else "compose"
        path = parts.path[len(urllib.parse.urlsplit(env[service]).path):].strip("/")
        query = dict(urllib.parse.parse_qsl(parts.query))
        self.queries.append((method, path, query))
        self.calls.append((method, service, path))
        self.headers.append((method, service, path, dict(headers)))
        assert headers["Authorization"].startswith("Bearer h.")
        if self.unauthorized_once:
            self.unauthorized_once = False
            return 401, b"{}"
        for (m, prefix), status in list(self.fail.items()):
            if m == method and path.startswith(prefix):
                del self.fail[(m, prefix)]
                return status, json.dumps({"detail": "boom"}).encode()
        if headers.get("Content-Type", "").startswith("multipart/"):
            self.uploads.append((path, data))
            return 200, json.dumps({"id": path.split("/")[-1]}).encode()
        body = json.loads(data) if data else None
        self.bodies.append((method, service, path, body))
        kind, _, rid = path.partition("/")
        if method == "GET" and kind == "projects" and rid.endswith("/decision-edits"):
            if self.decision_edits is None:
                return 404, b"{}"
            rows = [dict(e, id=f"de{i}", project_id=rid.split("/")[0]) for i, e in enumerate(self.decision_edits)]
            return 200, json.dumps({"results": rows, "metadata": {"total_count": len(rows)}}).encode()
        if method == "GET":
            extra = sorted(set(query) & self.refused_params)
            if extra:
                return 400, json.dumps({"detail": f"Extra query parameter(s) {', '.join(extra)} not in spec"}).encode()
            if kind == "projects" and self.stubless and rid in self.records:
                record = json.loads(json.dumps(self.records[rid]))
                for column in record["provenance"]["curationMetadata"]["columns"]:
                    column.pop("stubStudies", None)
                return 200, json.dumps(record).encode()
            if kind == "studies" and rid in self.live:
                return 200, json.dumps({"id": rid, "analyses": self.live[rid]}).encode()
            if rid not in self.records:
                return 404, b"{}"
            record = self.records[rid]
            if kind == "annotations":
                record = dict(record, notes=[dict(n, analysis_name=self.name_of(n["analysis"]))
                                             for n in record.get("notes") or []])
            return 200, json.dumps(record).encode()
        if method == "PUT":
            self.records[rid].update(json.loads(json.dumps(body)))
            if kind == "projects":
                self.saved(self.records[rid])
            return 200, json.dumps(self.records[rid]).encode()
        if kind == "studies":
            body = dict(body, analyses=[dict(a, id=f"an{self.n}-{i}") for i, a in enumerate(body["analyses"])])
        return 200, json.dumps(self._new(kind, body)).encode()

    def made(self, method, service, kind):
        return [c for c in self.calls if c[0] == method and c[1] == service and c[2].split("/")[0] == kind]

    def last(self, method, service, kind):
        return [b for b in self.bodies if b[0] == method and b[1] == service and b[2].split("/")[0] == kind][-1][3]


@pytest.fixture
def platform(monkeypatch, tmp_path):
    fake = Platform()
    monkeypatch.setattr(compose.Http, "_open", lambda self, method, url, data, headers: fake(method, url, data, headers))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SYNTHESIZER_COMPOSE_CLIENT_ID", "cid")
    monkeypatch.delenv("SYNTHESIZER_COMPOSE_ENV", raising=False)
    return fake


@pytest.fixture
def api(platform):
    tokens = compose.Tokens(compose.environment())
    tokens.start()
    assert tokens.finish(sleep=lambda s: None)
    return compose.Api(compose.environment(), tokens)


@pytest.fixture
def finished(review):
    """The fixture review with an export: P0 read from NeuroStore (3 analyses), P1 extracted by judges."""
    names = ["food > neutral", "drug > neutral", "food > neutral, obese"]
    points = [{"coordinates": [1, 2, 3], "space": "MNI", "values": []}] * 2
    nimads = review / "results" / "nimads"
    nimads.mkdir(parents=True)
    (nimads / "studyset.json").write_text(json.dumps({"protocol": {"version": None}, "studies": [
        {"id": P0, "pmid": P0, "name": f"Paper {P0}", "year": 2010, "authors": "Doe J", "publication": "J",
         "analyses": [{"id": f"{P0}-{i}", "name": n, "points": points} for i, n in enumerate(names)]},
        {"id": P1, "pmid": P1, "name": f"Paper {P1}", "year": 2010, "authors": "Roe R", "publication": "J",
         "analyses": [{"id": f"{P1}-0", "name": "rest > task", "points": points}]}]}))
    (nimads / "annotation.json").write_text(json.dumps({"notes": [
        {"analysis_id": f"{P0}-0", "note": {"food": True, "drug": False}},
        {"analysis_id": f"{P0}-1", "note": {"food": False, "drug": True}},
        {"analysis_id": f"{P0}-2", "note": {"food": True, "drug": False}},
        {"analysis_id": f"{P1}-0", "note": {"food": False, "drug": False}}]}))
    (review / "neurostore").mkdir()
    (review / "neurostore" / "analyses.json").write_text(json.dumps({"schema": 1, "studies": {P0: {
        "pmid": P0, "base_study_id": "B0", "version_id": "V0",
        "analyses": [{"neurostore_id": str(i), "name": n} for i, n in enumerate(names)]}}}))
    accepted = review / "analyses" / f"{P0}.json"
    accepted.write_text(json.dumps(dict(json.loads(accepted.read_text()), agent="neurostore")))
    food = review / "results" / "meta" / "food"
    food.mkdir(parents=True)
    (food / "z_corr-FDR_method-indep.nii.gz").write_bytes(b"map")
    (food / "z_corr-FDR_method-indep_tab-clust.tsv").write_text("Cluster ID\tX\tY\tZ\n")
    (food / "summary.json").write_text(json.dumps({"estimator": "ale", "corrector": "montecarlo", "studies": 1, "analyses": 2}))
    (food / "boilerplate.txt").write_text("An ALE meta-analysis was performed.")
    return review


def test_sign_in_is_a_link_the_user_opens_and_the_token_is_kept_private(platform):
    tokens = compose.Tokens(compose.environment())
    pending = tokens.start()
    assert pending["verification_uri_complete"].endswith("ABCD-EFGH")
    platform.pending_polls = 2
    assert tokens.finish(sleep=lambda s: None)["access_token"]
    who = tokens.identity()
    assert who["signed_in"] and who["name"] == "Ada" and who["user"] == "auth0|user"
    assert who["email"] == "ada@example.org"       # which of the user's accounts approved the link
    assert stat.S_IMODE(tokens.path.stat().st_mode) == 0o600
    assert not tokens.pending_path.exists()


def test_an_unapproved_sign_in_is_reported_as_waiting_not_as_failed(platform):
    tokens = compose.Tokens(compose.environment())
    tokens.start()
    platform.pending_polls = 99
    assert tokens.finish(wait=0, sleep=lambda s: None) is None
    assert tokens.pending_path.exists() and not tokens.identity()["signed_in"]


def test_an_expired_token_is_refreshed_and_the_rotated_refresh_token_kept(platform, api):
    state = json.loads(api.tokens.path.read_text())
    api.tokens.path.write_text(json.dumps(dict(state, expires_at=0)))
    api.tokens.access_token()
    assert platform.refreshes == 1 and json.loads(api.tokens.path.read_text())["refresh_token"] == "r1"


def test_without_a_sign_in_the_push_says_so(platform, finished):
    assert compose.main(["push", str(finished)]) == 3
    assert not compose.link_path(finished).exists()


def test_a_review_without_an_export_is_not_ready(platform, review):
    with pytest.raises(compose.NotReady, match="no export"):
        compose.build_plan(review)


def test_every_record_is_placed_where_its_screening_stopped(finished):
    plan = compose.build_plan(finished)
    columns = {c["name"]: c["stubStudies"] for c in plan["curation"]["columns"]}
    assert list(columns) == list(compose.PRISMA_COLUMNS)
    assert sum(len(v) for v in columns.values()) == 30
    assert [s["pmid"] for s in columns["Included"]] == [P0, P1]
    # 10 never judged; 14 excluded at the abstract; 2 passed it without a text; 2 excluded at full text.
    assert len(columns["Identification"]) == 10 and all(s["exclusionTag"] is None for s in columns["Identification"])
    assert len(columns["Screening"]) == 14
    assert {s["exclusionTag"] for s in columns["Screening"]} == {"synthesizer_abstract_I2"}
    tags = [s["exclusionTag"] for s in columns["Eligibility"]]
    assert tags.count(compose.TAG_NOT_RETRIEVED["id"]) == 2 and "synthesizer_fulltext_I2" in tags
    screening = {t["id"]: t["label"] for t in plan["curation"]["prismaConfig"]["screening"]["exclusionTags"]}
    assert screening["synthesizer_abstract_I2"] == "Not met: Task fMRI"
    assert plan["origin"]["counts"] == {"records": 30, "pending": 10, "excluded_abstract": 14, "not_retrieved": 2,
                                        "excluded_fulltext": 2, "no_coordinates": 0, "included": 2}
    stub = columns["Included"][0]
    assert stub["neurostoreId"] == "B0" and stub["identificationSource"] == compose.SOURCE_PUBMED
    assert stub["abstractText"] == f"Abstract of {P0}."


def test_the_review_tab_gets_every_judges_decision_with_its_reason(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    review = platform.last("POST", "compose", "projects")["provenance"]["synthesizerReview"]
    assert review["schema"] == compose.REVIEW_SCHEMA and review["funnel"]["included"] == 2
    abstract = review["stages"]["abstract"]
    assert len(abstract["decisions"]) == 20                  # 10 of the 30 records were never judged
    assert abstract["exclusions"][0] == {"criterion": "I2", "excluded": 14, "only_reason": 14}
    excluded = next(d for d in abstract["decisions"] if d["decision"] == "exclude")
    assert excluded["failed"] == ["I2"] and excluded["title"]
    assert review["criteria"]["abstract"]["I2"] == "Task fMRI"
    assert {t["name"] for t in review["targets"]} == {"food", "drug"}
    # Selection decisions only for studies in the studyset, named as the studyset names them.
    assert review["selections"] and {s["pmid"] for s in review["selections"]} <= {P0, P1}
    assert all(isinstance(s["selected"], bool) and s["analysis"] for s in review["selections"])
    # Each selection names the analysis by the review's id and by NeuroStore's, as the annotation does
    # (here P1's analysis, in the study version the push made).
    annotated = {n["analysis"] for n in platform.last("PUT", "store", "annotations")["notes"]}
    assert {(s["local_analysis_id"], s["analysis_id"]) for s in review["selections"]} == {(f"{P1}-0", "an0-0")}
    assert {s["analysis_id"] for s in review["selections"]} <= annotated


def test_a_gateway_route_never_leaves_with_the_judges_model():
    assert compose.judge_model({"judges": {"model": "@org-user-1234/claude-sonnet-5-5"}}) == "claude-sonnet-5-5"


def test_a_push_links_neurostores_studies_and_makes_a_private_labelled_project(platform, api, finished):
    out = compose.push(finished, api, log=lambda m: None)
    assert out["studies"] == {"linked": 1, "own_version": 1} and out["maps"] == "held" and not out["public"]

    # P0 is linked as it stands; P1, which judges extracted, becomes a study version of the user's own.
    own = platform.last("POST", "store", "studies")
    assert own["pmid"] == P1 and [a["name"] for a in own["analyses"]] == ["rest > task"]
    studyset = platform.last("POST", "store", "studysets")
    assert ids(studyset["studies"])[0] == "V0" and len(studyset["studies"]) == 2
    # Each study names its curation record, so Compose's sync between board and studyset finds it.
    assert studyset["studies"][0] == {"id": "V0", "curation_stub_uuid": compose.stub_id(P0)}

    # Every analysis of every study has a note, including the one NeuroStore holds and the review never read.
    notes = {n["analysis"]: n["note"] for n in platform.last("PUT", "store", "annotations")["notes"]}
    assert notes["0"] == {"food": True, "drug": False} and notes["1"] == {"food": False, "drug": True}
    assert notes["9"] == {"food": False, "drug": False} and len(notes) == 5

    project = platform.last("POST", "compose", "projects")
    assert project["public"] is False and project["type"] == "CBMA" and project["tags"] == ["Synthesizer"]
    provenance = project["provenance"]
    assert provenance["origin"]["source"] == "synthesizer" and provenance["origin"]["maps"] == "held"
    assert provenance["metaAnalysisMetadata"] == {"canEditMetaAnalyses": True}
    assert provenance["extractionMetadata"]["studyStatusList"][0] == {"id": "V0", "status": "completed"}
    assert provenance["curationMetadata"]["prismaConfig"]["isPrisma"] is True

    specs = [b[3] for b in platform.bodies if b[:3] == ("POST", "compose", "specifications")]
    assert [s["filter"] for s in specs] == ["food", "drug"]
    assert specs[0]["estimator"]["type"] == "ALE" and specs[0]["corrector"] == {"type": "FWECorrector", "args": {"method": "montecarlo"}}
    assert specs[1]["estimator"]["type"] == "MKDADensity" and specs[1]["corrector"]["type"] == "FDRCorrector"
    assert len(platform.made("POST", "compose", "meta-analyses")) == 2
    # Held: no result and no file leaves the machine.
    assert not platform.made("POST", "compose", "meta-analysis-results") and not platform.uploads

    link = json.loads(compose.link_path(finished).read_text())
    assert link["project_id"] == out["project_id"] and link["url"].endswith(f"/projects/{out['project_id']}/meta-analyses")


def test_every_request_of_a_push_says_which_agent_and_tool_made_it(platform, api, finished, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("SYNTHESIZER_AGENT", raising=False)
    compose.push(finished, api, log=lambda m: None)
    compose.push(finished, api, log=lambda m: None)

    sent = [h for h in platform.headers if h[0] != "GET"]
    assert {h[3]["Neurostore-Agent"] for h in sent} == {"claude-code"}
    assert all(h[3]["Neurostore-Tool"].startswith("synthesizer/") for h in sent)
    pushes = [h[3]["Neurostore-Push"] for h in sent]
    assert len(set(pushes)) == 2 and {h[1] for h in sent} == {"store", "compose"}
    link = json.loads(compose.link_path(finished).read_text())
    assert [p["push_id"] for p in link["pushes"]] == list(dict.fromkeys(pushes))

    provenance = platform.last("PUT", "compose", "projects")["provenance"]
    assert provenance["managed"] == {"by": "synthesizer", "parts": ["curation", "studyset", "annotation"], "keeps": "edits"}
    assert provenance["origin"]["push_id"] == pushes[-1]         # the push the project holds
    assert provenance["origin"]["schema"] == 2 and provenance["origin"]["agent"] == "claude-code"


def test_the_agent_comes_from_the_harness_or_the_override():
    assert compose.running_agent({"CLAUDECODE": "1"}) == "claude-code"
    assert compose.running_agent({"OPENCODE": "1"}) == "opencode"
    assert compose.running_agent({"SYNTHESIZER_AGENT": "codex/0.9", "CLAUDECODE": "1"}) == "codex/0.9"
    assert compose.running_agent({}) is None
    headers = compose.declared_headers({"package": {"commit": "abc1234"}}, "push-1", environ={})
    assert headers["Neurostore-Tool"].endswith("; commit=abc1234") and "Neurostore-Agent" not in headers


def test_a_second_push_updates_the_same_project_and_creates_nothing(platform, api, finished):
    first = compose.push(finished, api, log=lambda m: None)
    posts = [c for c in platform.calls if c[0] == "POST"]
    second = compose.push(finished, api, log=lambda m: None)
    assert [c for c in platform.calls if c[0] == "POST"] == posts
    assert second["project_id"] == first["project_id"] and second["meta_analyses"] == first["meta_analyses"]
    assert len(json.loads(compose.link_path(finished).read_text())["pushes"]) == 2
    # The update leaves the name and visibility alone: they are the user's to change on Compose.
    assert set(platform.last("PUT", "compose", "projects")) == {"provenance", "neurostore_studyset_id", "neurostore_annotation_id"}


def test_a_copied_review_folder_does_not_push_over_the_original(platform, api, finished, tmp_path, capsys):
    first = compose.push(finished, api, log=lambda m: None)
    copy = tmp_path / "copy-v2"
    shutil.copytree(finished, copy)

    with pytest.raises(compose.NotReady, match="copied from"):
        compose.push(copy, api, log=lambda m: None)
    assert compose.main(["push", str(copy), "--dry-run"]) == 2
    assert "copied from" in capsys.readouterr().out

    # Without the copied link, the copy is a project of its own.
    compose.link_path(copy).unlink()
    assert compose.push(copy, api, log=lambda m: None)["project_id"] != first["project_id"]

    # A folder that was moved, not copied, keeps its project.
    moved = tmp_path / "moved"
    shutil.move(str(finished), moved)
    assert compose.push(moved, api, log=lambda m: None)["project_id"] == first["project_id"]
    assert json.loads(compose.link_path(moved).read_text())["review_path"] == str(moved.resolve())


def test_the_protocol_history_says_what_each_version_searched_and_changed(tmp_path):
    def version(n, query, abstract, targets):
        spec = {"search": {"query": query}, "selection": {"meta_analyses": [{"name": t} for t in targets]}}
        (tmp_path / "protocol").mkdir(exist_ok=True)
        (tmp_path / "protocol" / f"v{n:03d}.json").write_text(json.dumps({
            "review_yaml": json.dumps(spec),
            "criteria_hashes": {"abstract": abstract, "fulltext": "f", "extraction": "e", "selection": "s"}}))
        return {"version": n, "kind": "amendment" if n > 1 else "registration", "registered_at": f"t{n}",
                "reason": f"why {n}", "sha256": f"sha{n}", "judgments": n * 10}

    versions = [version(1, "food  cues", "a1", ["food"]), version(2, "food cues", "a2", ["food"]),
                version(3, "food OR drug cues", "a2", ["food", "drug"])]
    history = compose.protocol_history(tmp_path, versions)

    assert [h["search"] for h in history] == ["food cues", "food cues", "food OR drug cues"]
    assert [h["changed"] for h in history] == [None, ["search", "abstract criteria"], ["search", "meta-analyses"]]
    assert history[2]["meta_analyses"] == ["drug", "food"] and history[2]["reason"] == "why 3"
    assert history[1]["judgments"] == 20


def test_a_push_that_failed_half_way_continues_from_what_it_made(platform, api, finished):
    platform.fail[("POST", "projects")] = 503
    with pytest.raises(compose.ComposeError, match="503"):
        compose.push(finished, api, log=lambda m: None)
    link = json.loads(compose.link_path(finished).read_text())
    assert link["studyset_id"] and link["annotation_id"] and "project_id" not in link
    out = compose.push(finished, api, log=lambda m: None)
    assert out["pushed"]
    assert len(platform.made("POST", "store", "studysets")) == 1 and len(platform.made("POST", "store", "studies")) == 1


def test_a_study_neurostore_changed_since_the_review_becomes_the_users_own_version(platform, api, finished):
    platform.live["V0"] = ["0", "2"]                    # analysis 1, which the review selected, is gone
    out = compose.push(finished, api, log=lambda m: None)
    assert out["studies"] == {"linked": 0, "own_version": 2}
    made = [b[3] for b in platform.bodies if b[:3] == ("POST", "store", "studies")]
    assert {m["pmid"] for m in made} == {P0, P1}
    changed = next(m for m in made if m["pmid"] == P0)
    assert len(changed["analyses"]) == 3 and "changed" in changed["metadata"]["synthesizer"]["reason"]
    assert "V0" not in ids(platform.last("POST", "store", "studysets")["studies"])


def test_maps_leave_only_when_asked_and_only_once_per_version(platform, api, finished):
    out = compose.push(finished, api, maps=True, log=lambda m: None)
    assert out["maps"] == "uploaded"
    # Only food has maps; drug was not fitted.
    assert len(platform.made("POST", "compose", "meta-analysis-results")) == 1 and len(platform.uploads) == 1
    path, data = platform.uploads[0]
    assert b'name="statistical_maps"; filename="z_corr-FDR_method-indep.nii.gz"' in data
    assert b'name="cluster_tables"' in data and b"An ALE meta-analysis was performed." in data
    # The result names the snapshots of the studyset and annotation it was run on.
    result = platform.last("POST", "compose", "meta-analysis-results")
    assert platform.records[result["snapshot_studyset_id"]]["neurostore_id"] == out["studyset_id"]
    assert platform.records[result["snapshot_annotation_id"]]["neurostore_id"] == out["annotation_id"]
    compose.push(finished, api, maps=True, log=lambda m: None)
    assert len(platform.uploads) == 1


def test_a_public_push_uploads_maps_and_says_so_in_the_plan(platform, api, finished):
    plan = compose.describe(compose.build_plan(finished), {}, public=True, maps=True)
    assert plan["project"]["visibility"] == "public"
    assert [m["maps"] for m in plan["meta_analyses"]] == ["uploaded to NeuroVault, public",
                                                          "none: not run here (Compose can run it)"]
    out = compose.push(finished, api, public=True, log=lambda m: None)
    assert out["public"] and out["maps"] == "uploaded" and platform.last("POST", "compose", "projects")["public"] is True


def test_a_rejected_token_is_refreshed_once_and_the_request_repeated(platform, api, finished):
    platform.unauthorized_once = True
    assert compose.push(finished, api, log=lambda m: None)["pushed"]
    assert platform.refreshes == 1


def test_status_and_decline_are_kept_beside_the_review_not_in_its_protocol(platform, finished, capsys):
    before = (finished / "review.yaml").read_text()
    assert compose.main(["status", str(finished)]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["ready"] and not status["pushed"] and not status["signed_in"] and status["default"] is False
    assert compose.main(["decline", str(finished)]) == 0
    capsys.readouterr()
    assert compose.main(["status", str(finished)]) == 0
    assert json.loads(capsys.readouterr().out)["declined"] is True
    assert (finished / "review.yaml").read_text() == before


def test_the_dry_run_sends_nothing(platform, finished, capsys):
    assert compose.main(["push", str(finished), "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] and plan["studies"] == {"in_studyset": 2, "linked_to_neurostore": 1, "as_your_own_version": 1,
                                                   "own_version_pmids": [P1]}
    assert platform.calls == [] and not compose.link_path(finished).exists()
    assert not compose.project_document_path(finished).exists()


# --------------------------------------------------------------------------- #
# A person's fixes on Compose outlast the next push
# --------------------------------------------------------------------------- #

pilot = load("pilot", ROOT / "skills/cbma-review/scripts/pilot.py")
FOOD_TAG, P6 = "synthesizer_abstract_I2", "10000006"   # P6 was excluded at the abstract for I2


class Person:
    """Someone fixing the pushed project on Compose as the website does: the board or the
    annotation saved, and a decision-edit record of each change (unless `record` is false,
    as for a script, or a Compose without the record)."""

    def __init__(self, platform, review, channel="browser"):
        self.platform, self.channel = platform, channel
        self.link = json.loads(compose.link_path(review).read_text())

    @property
    def project(self):
        return self.platform.records[self.link["project_id"]]

    @property
    def board(self):
        return self.project["provenance"]["curationMetadata"]

    @property
    def annotation(self):
        return self.platform.records[self.link["annotation_id"]]

    @property
    def studyset(self):
        return self.platform.records[self.link["studyset_id"]]

    def record(self, edit):
        if self.platform.decision_edits is not None:
            n = len(self.platform.decision_edits)
            self.platform.decision_edits.append(dict({"decided_by": "synthesizer", "note": None}, **edit,
                                                     user_id="auth0|user", username="ada", channel=self.channel,
                                                     created_at=(datetime.datetime.now(datetime.timezone.utc) +
                                                                 datetime.timedelta(minutes=n + 1)).isoformat()))

    def column(self, name):
        return next(c for c in self.board["columns"] if c["name"] == name)

    def where(self, pmid):
        sid = compose.stub_id(pmid)
        return next(((c, s) for c in self.board["columns"] for s in c["stubStudies"] if s["id"] == sid), (None, None))

    def move(self, pmid, column, tag=None, record=True, note=None):
        old, stub = self.where(pmid)
        old["stubStudies"].remove(stub)
        new = self.column(column)
        new["stubStudies"].append(dict(stub, exclusionTag=tag))
        self.platform.saved(self.project)
        if record:
            self.record({"kind": "study", "item": {"stub_id": stub["id"], "pmid": pmid}, "note": note,
                         "before": {"column_id": old["id"], "column": old["name"],
                                    "exclusion_tag_id": stub.get("exclusionTag"), "exclusion": None},
                         "after": {"column_id": new["id"], "column": column, "exclusion_tag_id": tag, "exclusion": None}})

    def tick(self, analysis, column, value, record=True, pmid=None):
        row = next(n for n in self.annotation["notes"] if n["analysis"] == analysis)
        before, row["note"][column] = row["note"].get(column), value
        if record:
            self.record({"kind": "analysis", "after": {"included": value}, "before": {"included": before},
                         "item": {"analysis_id": analysis, "study_id": row["study"], "column": column,
                                  "analysis_name": self.platform.name_of(analysis), "pmid": pmid}})

    def studies(self):
        return ids(self.studyset["studies"])

    def set_studies(self, studies):
        self.studyset["studies"] = list(studies)

    def edit_neurostores_study(self, old, clone, pmid, analyses):
        """What the website does when a person edits a study NeuroStore owns: a clone of their own
        takes its place in the studyset, and the annotation's notes move to the clone's analyses,
        matched by name. `analyses` maps each clone analysis id to its name."""
        self.platform.records[clone] = {"id": clone, "pmid": pmid,
                                        "analyses": [{"id": a, "name": n} for a, n in analyses.items()]}
        self.set_studies([clone if s == old else s for s in self.studies()])
        by_name = {self.platform.name_of(n["analysis"]): n for n in self.annotation["notes"] if n["study"] == old}
        notes = [n for n in self.annotation["notes"] if n["study"] != old]
        for a, name in analyses.items():
            note = (by_name.get(name) or {}).get("note") or {k: False for k in self.annotation["note_keys"]}
            notes.append({"analysis": a, "study": clone, "note": dict(note)})
        self.annotation["notes"] = notes


def pushed_board(platform):
    written = [b[3] for b in platform.bodies if b[0] in ("POST", "PUT") and b[1:3] == ("compose", "projects")
               or (b[0] == "PUT" and b[1] == "compose" and b[2].startswith("projects/"))]
    columns = written[-1]["provenance"]["curationMetadata"]["columns"]
    return {s["pmid"] or s["id"]: (c["name"], s.get("exclusionTag")) for c in columns for s in c["stubStudies"]}


def pushed_notes(platform):
    return {n["analysis"]: n["note"] for n in platform.last("PUT", "store", "annotations")["notes"]}


def pushed_studies(platform):
    return ids(platform.last("PUT", "store", "studysets")["studies"])


def pushed_studyset_pmids(platform, review):
    """The PMIDs of the review's studies in the last studyset written."""
    link = json.loads(compose.link_path(review).read_text())
    own = {made["study_id"]: pmid for pmid, made in (link.get("own_studies") or {}).items()}
    return {own.get(v) or {"V0": P0}.get(v) or v for v in pushed_studies(platform)}


def export_without(review, pmid):
    """The review's export as it would be had the review left PMID out (its studies and notes)."""
    nimads = review / "results" / "nimads"
    studyset = json.loads((nimads / "studyset.json").read_text())
    annotation = json.loads((nimads / "annotation.json").read_text())
    kept = [s for s in studyset["studies"] if s["pmid"] != pmid]
    gone = {a["id"] for s in studyset["studies"] if s["pmid"] == pmid for a in s["analyses"]}
    (nimads / "studyset.json").write_text(json.dumps(dict(studyset, studies=kept)))
    (nimads / "annotation.json").write_text(json.dumps(dict(annotation, notes=[
        n for n in annotation["notes"] if n["analysis_id"] not in gone])))
    return studyset, annotation


def export_restore(review, saved):
    nimads = review / "results" / "nimads"
    (nimads / "studyset.json").write_text(json.dumps(saved[0]))
    (nimads / "annotation.json").write_text(json.dumps(saved[1]))


def feedback(review):
    return [r for r in compose.ledger.read_jsonl(review / "pilot" / "feedback.jsonl") if r.get("via") == "compose"]


def test_a_persons_fixes_on_compose_are_kept_by_the_next_push_and_reported(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    person.move(P0, "Screening", FOOD_TAG, note="adolescents only")   # the judges included it
    person.move(P6, "Included")                                      # the judges excluded it for I2
    person.tick("0", "food", False, pmid=P0)                         # the judges selected it
    person.tick("an0-0", "food", True, pmid=P1)                      # P1's analysis, which they did not

    out = compose.push(finished, api, log=lambda m: None)

    board, notes = pushed_board(platform), pushed_notes(platform)
    assert board[P0] == ("Screening", FOOD_TAG) and board[P6] == ("Included", None)
    assert board[P1] == ("Included", None) and board["10000007"] == ("Screening", FOOD_TAG)
    assert notes["0"]["food"] is False and notes["an0-0"]["food"] is True and notes["2"]["food"] is True
    edits = out["compose_edits"]
    assert edits["kept"] == {"study": 2, "studyset": 0, "analysis": 2} and edits["new_since_last_push"] == edits["kept"]
    assert edits["not_recorded"] == 0 and edits["compose_keeps_a_record"] is True
    assert edits["last_push_known_from"] == "pushed" and edits["recorded_by_agents"] == 0
    # Compose keeps the board and the studyset apart until the person syncs them; the push says where.
    assert edits["board_and_studyset_differ"] == [
        {"pmid": P0, "board": ["Screening", FOOD_TAG], "in_studyset": True},
        {"pmid": P6, "board": ["Included", None], "in_studyset": False}]
    assert P0 in {s for s in pushed_studyset_pmids(platform, finished)}

    # Each edit says who made it and when, from Compose's record: the username, never the sign-in id.
    standing = json.loads(compose.edits_path(finished).read_text())["edits"]
    assert standing[f"study:{P0}"]["value"] == ["Screening", FOOD_TAG] and standing[f"study:{P0}"]["review"] == ["Included", None]
    assert standing[f"study:{P0}"]["by"] == "ada" and standing[f"study:{P0}"]["note"] == "adolescents only"
    assert standing[f"study:{P0}"]["channel"] == "browser"
    assert standing["10000000-0|food"]["recorded"]
    assert standing["10000000-0|food"]["at"] == platform.decision_edits[2]["created_at"]
    assert "auth0|" not in compose.edits_path(finished).read_text()
    assert "auth0|" not in (finished / "pilot" / "feedback.jsonl").read_text()
    base = json.loads(compose.pushed_path(finished).read_text())
    assert base["studies"][P0] == {"value": ["Screening", FOOD_TAG], "review": ["Included", None]}
    assert base["analyses"]["10000000-0|food"] == dict(base["analyses"]["10000000-0|food"], value=False, review=True)

    # The disagreements with the judges become feedback, at the stage that made the decision.
    rows = {(r["stage"], r["pmid"], r.get("target")): r for r in feedback(finished)}
    assert set(rows) == {("abstract", P0, None), ("abstract", P6, None), ("selection", P1, "food")}
    assert rows[("abstract", P0, None)]["criteria"] == ["I2"] and rows[("abstract", P0, None)]["judged"] == "include"
    assert "adolescents only" in rows[("abstract", P0, None)]["note"]
    assert rows[("abstract", P6, None)]["criteria"] == ["I2"] and rows[("abstract", P6, None)]["judged"] == "exclude"
    assert rows[("selection", P1, "food")]["analysis_id"] == f"{P1}-0"
    assert all(r["verdict"] == "disagree" for r in rows.values())   # P0-0 has no current selection decision

    # The next push keeps them again, and learns nothing twice.
    again = compose.push(finished, api, log=lambda m: None)["compose_edits"]
    assert again["kept"] == edits["kept"] and again["new_since_last_push"] == {"study": 0, "studyset": 0, "analysis": 0}
    assert pushed_board(platform)[P0] == ("Screening", FOOD_TAG) and pushed_notes(platform)["0"]["food"] is False
    assert len(feedback(finished)) == 3 and again["feedback"] == {"disagree": 0, "agree": 0}


def test_a_fix_set_back_to_the_judges_decision_is_withdrawn(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    person.move(P6, "Included")
    compose.push(finished, api, log=lambda m: None)
    person.move(P6, "Screening", FOOD_TAG)

    out = compose.push(finished, api, log=lambda m: None)

    assert out["compose_edits"]["withdrawn"]["study"] == 1 and out["compose_edits"]["kept"]["study"] == 0
    assert json.loads(compose.edits_path(finished).read_text())["edits"] == {}
    assert pushed_board(platform)[P6] == ("Screening", FOOD_TAG)
    # The person agrees with the judges now: the latest verdict on that decision says so.
    assert [r["verdict"] for r in feedback(finished) if r["pmid"] == P6] == ["disagree", "agree"]
    summary = pilot.cmd_summary(compose.ledger.Review(finished))["abstract"]
    assert summary["agree"] == 1 and summary["disagree"] == 0


def test_records_tags_and_columns_a_person_added_are_left_as_they_are(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    theirs = {"id": "theirs-1", "pmid": "", "title": "A paper the person added", "exclusionTag": None, "tags": []}
    person.column("Identification")["stubStudies"].append(theirs)
    flag = {"id": "flag", "label": "check with James", "isExclusionTag": False, "isAssignable": True}
    person.board["infoTags"].append(flag)
    person.where(P0)[1]["tags"] = [flag]
    person.annotation["note_keys"]["mine"] = {"type": "boolean", "order": 9, "default": False}
    for row in person.annotation["notes"]:
        row["note"]["mine"] = row["analysis"] == "1"

    out = compose.push(finished, api, log=lambda m: None)

    columns = platform.last("PUT", "compose", "projects")["provenance"]["curationMetadata"]
    assert theirs in next(c for c in columns["columns"] if c["name"] == "Identification")["stubStudies"]
    assert flag in columns["infoTags"]
    assert next(s for c in columns["columns"] for s in c["stubStudies"] if s["pmid"] == P0)["tags"] == [flag]
    annotation = platform.last("PUT", "store", "annotations")
    assert annotation["note_keys"]["mine"] == {"type": "boolean", "order": 9, "default": False}
    notes = pushed_notes(platform)
    assert notes["1"]["mine"] is True and notes["0"]["mine"] is False and notes["an0-0"]["mine"] is False
    assert notes["1"]["drug"] is True                     # the review's own columns are still the review's
    edits = out["compose_edits"]
    assert edits["left_alone"] == {"stubs_not_the_reviews": 1, "annotation_columns_not_the_reviews": ["mine"],
                                   "studies_not_the_reviews": 0}
    assert edits["kept"] == {"study": 0, "studyset": 0, "analysis": 0} and not feedback(finished)


def test_a_study_version_a_person_chose_on_compose_is_kept(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    # The person swaps NeuroStore's version of P0 for a clone they corrected, and selects in it.
    platform.records["C0"] = {"id": "C0", "pmid": P0, "analyses": [{"id": "c0a", "name": "food > neutral"},
                                                                   {"id": "c0b", "name": "drug > neutral"}]}
    person.set_studies(["C0" if s == "V0" else s for s in person.studies()])
    person.annotation["notes"] = [n for n in person.annotation["notes"] if n["study"] != "V0"] + [
        {"analysis": "c0a", "study": "C0", "note": {"food": True, "drug": False}},
        {"analysis": "c0b", "study": "C0", "note": {"food": False, "drug": False}}]

    out = compose.push(finished, api, log=lambda m: None)

    studies = pushed_studies(platform)
    assert "C0" in studies and "V0" not in studies and len(studies) == 2
    notes = pushed_notes(platform)
    assert notes["c0a"] == {"food": True, "drug": False} and notes["c0b"] == {"food": False, "drug": False}
    assert not {"0", "1", "2", "9"} & set(notes)
    standing = json.loads(compose.edits_path(finished).read_text())["edits"]
    assert standing[f"studyset:{P0}"]["value"] == "C0" and standing[f"studyset:{P0}"]["review"] == "V0"
    assert standing[f"studyset:{P0}"]["label"] == "another version chosen in Compose"
    assert out["compose_edits"]["kept"]["studyset"] == 1
    assert out["studies"] == {"linked": 0, "own_version": 1}
    assert not feedback(finished)                          # coordinate edits are kept, not learned from

    # Put back, it is the review's again.
    person.set_studies(["V0" if s == "C0" else s for s in person.studies()])
    out = compose.push(finished, api, log=lambda m: None)
    assert out["compose_edits"]["withdrawn"]["studyset"] == 1 and "V0" in pushed_studies(platform)


def test_the_users_own_version_edited_on_compose_is_not_replaced(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    own = json.loads(compose.link_path(finished).read_text())["own_studies"][P1]["study_id"]
    platform.records[own]["analyses"][0]["points"][0]["coordinates"] = [10, 20, 30]   # a person fixed a peak
    studyset = finished / "results" / "nimads" / "studyset.json"
    exported = json.loads(studyset.read_text())
    exported["studies"][1]["analyses"][0]["name"] = "task > rest"     # and the review would make a new version
    studyset.write_text(json.dumps(exported))

    out = compose.push(finished, api, log=lambda m: None)

    assert len(platform.made("POST", "store", "studies")) == 1        # none made over the person's
    assert own in pushed_studies(platform)
    standing = json.loads(compose.edits_path(finished).read_text())["edits"][f"studyset:{P1}"]
    assert standing["value"] == own and standing["label"] == "edited in Compose"
    assert out["compose_edits"]["kept"]["studyset"] == 1
    assert "an0-0" in pushed_notes(platform)


def test_a_specification_changed_on_compose_is_not_overwritten(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    food = json.loads(compose.link_path(finished).read_text())["meta_analyses"]["food"]["specification_id"]
    platform.records[food]["corrector"] = {"type": "FDRCorrector", "args": {"alpha": 0.01}}
    summary = finished / "results" / "meta" / "food" / "summary.json"
    summary.write_text(json.dumps(dict(json.loads(summary.read_text()), corrector="fdr")))   # refitted

    out = compose.push(finished, api, log=lambda m: None)

    assert not platform.made("PUT", "compose", "specifications")
    assert out["compose_edits"]["specifications_kept"] == ["food"]
    assert platform.records[food]["corrector"] == {"type": "FDRCorrector", "args": {"alpha": 0.01}}

    # Left as the push sent it, the specification follows the review again.
    platform.records[food]["corrector"] = {"type": "FWECorrector", "args": {"method": "montecarlo"}}
    out = compose.push(finished, api, log=lambda m: None)
    assert len(platform.made("PUT", "compose", "specifications")) == 1 and out["compose_edits"]["specifications_kept"] == []
    assert platform.records[food]["corrector"]["type"] == "FDRCorrector"


def test_a_save_on_compose_during_a_push_stops_it_before_the_project(platform, api, finished, monkeypatch, capsys):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    read = compose.read_compose

    def read_then_the_browser_saves(*args, **kwargs):
        state = read(*args, **kwargs)
        person.move(P6, "Included")                        # saved after the push read the project
        return state
    monkeypatch.setattr(compose, "read_compose", read_then_the_browser_saves)
    puts = len(platform.made("PUT", "compose", "projects"))

    assert compose.main(["push", str(finished)]) == 4
    assert "saved on Compose" in json.loads(capsys.readouterr().out)["error"]
    assert len(platform.made("PUT", "compose", "projects")) == puts
    assert person.where(P6)[0]["name"] == "Included"

    # Pushed again, the push reads that save too, and keeps it.
    monkeypatch.setattr(compose, "read_compose", read)
    out = compose.push(finished, api, log=lambda m: None)
    assert pushed_board(platform)[P6] == ("Included", None) and out["compose_edits"]["kept"]["study"] == 1


def test_pull_records_the_fixes_and_their_feedback_and_writes_nothing_to_compose(platform, api, finished, capsys):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    person.move("10000002", "Included")                    # the judges excluded it at full text, for I2
    person.tick("an0-0", "drug", True)
    sent = len([c for c in platform.calls if c[0] != "GET"])

    assert compose.main(["pull", str(finished)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["pulled"] and out["kept"] == {"study": 1, "studyset": 0, "analysis": 1}
    assert out["feedback"] == {"disagree": 2, "agree": 0}
    assert len([c for c in platform.calls if c[0] != "GET"]) == sent
    assert set(json.loads(compose.edits_path(finished).read_text())["edits"]) == {"study:10000002", f"{P1}-0|drug"}

    rows = {(r["stage"], r["pmid"]): r for r in feedback(finished)}
    assert rows[("fulltext", "10000002")]["criteria"] == ["I2"] and rows[("selection", P1)]["target"] == "drug"
    summary = pilot.cmd_summary(compose.ledger.Review(finished))
    assert summary["fulltext"]["disagreements_by_criterion"]["I2"][0]["pmid"] == "10000002"
    assert summary["selection"]["disagree"] == 1

    assert compose.main(["pull", str(finished)]) == 0
    assert json.loads(capsys.readouterr().out)["feedback"] == {"disagree": 0, "agree": 0} and len(feedback(finished)) == 2
    # The push that follows keeps them.
    compose.push(finished, api, log=lambda m: None)
    assert pushed_board(platform)["10000002"] == ("Included", None) and pushed_notes(platform)["an0-0"]["drug"] is True


def test_without_its_pushed_record_a_push_reads_the_last_push_from_the_project(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    compose.pushed_path(finished).unlink()                 # the folder lost its record of the push,
    platform.decision_edits = None                         # on a Compose that keeps no record of edits
    person = Person(platform, finished)
    person.move(P6, "Included")
    person.tick("0", "food", False)

    out = compose.push(finished, api, log=lambda m: None)

    edits = out["compose_edits"]
    assert edits["last_push_known_from"] == "rebuilt"
    assert edits["kept"] == {"study": 1, "studyset": 0, "analysis": 1} and edits["not_recorded"] == 2
    assert edits["compose_keeps_a_record"] is False
    standing = json.loads(compose.edits_path(finished).read_text())["edits"]
    assert {k: e["recorded"] for k, e in standing.items()} == {f"study:{P6}": False, "10000000-0|food": False}
    assert pushed_board(platform)[P6] == ("Included", None) and pushed_notes(platform)["0"]["food"] is False
    # Found against what the last push decided, an unrecorded edit is still a person's.
    assert "no record" in next(r for r in feedback(finished) if r["pmid"] == P6)["note"]
    assert json.loads(compose.pushed_path(finished).read_text())["project_push_id"] == \
        platform.last("PUT", "compose", "projects")["provenance"]["origin"]["push_id"]


def test_the_first_push_of_a_project_older_than_the_review_tab_keeps_differences_and_learns_nothing(
        platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    compose.pushed_path(finished).unlink()
    person = Person(platform, finished)
    person.project["provenance"].pop("synthesizerReview")   # pushed before the review document existed
    person.project["provenance"]["origin"].pop("push_id")
    platform.decision_edits = None
    person.move(P6, "Included")
    person.tick("0", "food", False)

    out = compose.push(finished, api, log=lambda m: None)

    edits = out["compose_edits"]
    assert edits["last_push_known_from"] == "none" and edits["not_recorded"] == 2
    assert edits["kept"] == {"study": 1, "studyset": 0, "analysis": 1}
    assert pushed_board(platform)[P6] == ("Included", None) and pushed_notes(platform)["0"]["food"] is False
    # Without any record of the last push, a difference may be the review's own change: kept, never learned.
    assert not feedback(finished) and edits["feedback"] == {"disagree": 0, "agree": 0}
    assert compose.pushed_path(finished).exists()


def test_a_study_or_record_new_to_the_review_is_not_taken_for_a_removal(platform, api, finished):
    saved = export_without(finished, P1)                   # the first push left P1 out of the studyset
    compose.push(finished, api, log=lambda m: None)
    assert pushed_board(platform)[P1] == ("Eligibility", compose.TAG_NO_COORDINATES["id"])
    export_restore(finished, saved)                        # tuned criteria now include it,
    records = finished / "search" / "records.jsonl"        # and a wider search finds another record
    records.write_text(records.read_text() + json.dumps({"pmid": "10000030", "title": "Paper 10000030",
                                                         "abstract": "New.", "journal": "J", "year": 2011}) + "\n")

    out = compose.push(finished, api, log=lambda m: None)

    own = json.loads(compose.link_path(finished).read_text())["own_studies"][P1]["study_id"]
    assert own in pushed_studies(platform) and "an" in "".join(pushed_notes(platform))
    assert pushed_board(platform)[P1] == ("Included", None)
    assert pushed_board(platform)["10000030"] == ("Identification", None)
    assert json.loads(compose.edits_path(finished).read_text())["edits"] == {}
    assert out["compose_edits"]["kept"] == {"study": 0, "studyset": 0, "analysis": 0}


def test_a_stale_pushed_record_gives_way_to_the_push_the_project_holds(platform, api, finished, tmp_path):
    saved = export_without(finished, P1)
    compose.push(finished, api, log=lambda m: None)
    stale = compose.pushed_path(finished).read_text()      # e.g. a copy restored from before the next push
    export_restore(finished, saved)
    compose.push(finished, api, log=lambda m: None)        # P1 in, as the project now holds
    compose.pushed_path(finished).write_text(stale)
    export_without(finished, P1)                           # and an amendment takes it out again

    out = compose.push(finished, api, log=lambda m: None)

    assert out["compose_edits"]["last_push_known_from"] == "rebuilt"
    assert P1 not in pushed_studyset_pmids(platform, finished)
    assert pushed_board(platform)[P1] == ("Eligibility", compose.TAG_NO_COORDINATES["id"])
    assert json.loads(compose.edits_path(finished).read_text())["edits"] == {}
    assert not feedback(finished)


def test_an_amendment_lands_on_a_project_whose_pushed_record_is_missing(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    compose.pushed_path(finished).unlink()
    export_without(finished, P1)                           # the amended review drops P1

    out = compose.push(finished, api, log=lambda m: None)

    assert out["compose_edits"]["last_push_known_from"] == "rebuilt"
    assert pushed_board(platform)[P1] == ("Eligibility", compose.TAG_NO_COORDINATES["id"])
    assert P1 not in pushed_studyset_pmids(platform, finished)
    assert json.loads(compose.edits_path(finished).read_text())["edits"] == {} and not feedback(finished)


def test_a_study_a_person_edited_on_compose_keeps_the_reviews_analyses_by_name(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    person.tick("0", "food", False, pmid=P0)               # recorded against NeuroStore's analysis
    # Then they correct a peak: the website clones NeuroStore's study and renames its analyses.
    person.edit_neurostores_study("V0", "C0", P0, {"c0a": "food > neutral", "c0b": "drug > neutral",
                                                   "c0c": "food > neutral, obese", "c0x": "an added contrast"})
    person.tick("c0x", "food", True, record=False)
    annotation = finished / "results" / "nimads" / "annotation.json"   # and the review drops one analysis
    exported = json.loads(annotation.read_text())
    for n in exported["notes"]:
        if n["analysis_id"] == f"{P0}-2":
            n["note"]["food"] = False
    annotation.write_text(json.dumps(exported))

    out = compose.push(finished, api, log=lambda m: None)

    notes = pushed_notes(platform)
    assert notes["c0a"]["food"] is False                   # the person's tick, on the clone's analysis
    assert notes["c0b"]["drug"] is True                    # the review's decisions, matched by name
    assert notes["c0c"]["food"] is False                   # the review's change lands on the clone
    assert notes["c0x"]["food"] is True                    # an analysis only the person's version has
    standing = json.loads(compose.edits_path(finished).read_text())["edits"]
    assert standing["10000000-0|food"]["analysis_id"] == "c0a" and standing["10000000-0|food"]["recorded"]
    assert standing[f"studyset:{P0}"]["value"] == "C0"
    assert out["compose_edits"]["kept"] == {"study": 0, "studyset": 1, "analysis": 1}
    assert out["compose_edits"]["recorded_but_not_in_effect"] == []   # the record names NeuroStore's analysis

    # The study leaves the studyset: the edits to its analyses go with it, and are not learned again.
    person.set_studies([s for s in person.studies() if s != "C0"])
    person.annotation["notes"] = [n for n in person.annotation["notes"] if n["study"] != "C0"]
    out = compose.push(finished, api, log=lambda m: None)
    assert out["compose_edits"]["gone"] == ["10000000-0|food"]
    assert "10000000-0|food" not in json.loads(compose.edits_path(finished).read_text())["edits"]


def test_a_save_to_the_annotation_during_a_push_stops_it_before_the_annotation(platform, api, finished, monkeypatch):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    resolve = compose.resolve_studies

    def resolve_while_the_browser_saves(*args, **kwargs):
        out = resolve(*args, **kwargs)
        person.tick("1", "drug", False, pmid=P0)           # saved after the push read the annotation
        return out
    monkeypatch.setattr(compose, "resolve_studies", resolve_while_the_browser_saves)
    puts = {k: len(platform.made("PUT", s, k)) for s, k in (("store", "annotations"), ("compose", "projects"))}

    with pytest.raises(compose.ComposeError, match="annotation was changed on Compose") as stopped:
        compose.push(finished, api, log=lambda m: None)
    assert stopped.value.status == 409 and "the annotation and the project were not" in str(stopped.value)
    assert {k: len(platform.made("PUT", s, k)) for s, k in (("store", "annotations"), ("compose", "projects"))} == puts

    monkeypatch.setattr(compose, "resolve_studies", resolve)
    out = compose.push(finished, api, log=lambda m: None)
    assert pushed_notes(platform)["1"]["drug"] is False and out["compose_edits"]["kept"]["analysis"] == 1


def test_a_save_to_the_studyset_during_a_push_stops_it_before_the_studyset(platform, api, finished, monkeypatch):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    resolve = compose.resolve_studies

    def resolve_while_the_browser_saves(*args, **kwargs):
        out = resolve(*args, **kwargs)
        person.set_studies([s for s in person.studies() if s != "V0"])
        return out
    monkeypatch.setattr(compose, "resolve_studies", resolve_while_the_browser_saves)
    puts = len(platform.made("PUT", "store", "studysets"))

    with pytest.raises(compose.ComposeError, match="studyset was changed on Compose") as stopped:
        compose.push(finished, api, log=lambda m: None)
    assert "Nothing in the project, studyset or annotation was written" in str(stopped.value)
    assert len(platform.made("PUT", "store", "studysets")) == puts


def test_an_edit_compose_recorded_but_does_not_hold_is_reported(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    _, stub = person.where(P6)                             # recorded, but the save itself failed
    person.record({"kind": "study", "item": {"stub_id": stub["id"], "pmid": P6},
                   "before": {"column": "Screening", "exclusion_tag_id": FOOD_TAG},
                   "after": {"column": "Included", "exclusion_tag_id": None}})

    out = compose.push(finished, api, log=lambda m: None)

    missing = out["compose_edits"]["recorded_but_not_in_effect"]
    assert missing == [{"kind": "study", "pmid": P6, "recorded": ["Included", None], "compose": ["Screening", FOOD_TAG],
                        "by": "ada", "at": platform.decision_edits[0]["created_at"]}]
    assert pushed_board(platform)[P6] == ("Screening", FOOD_TAG) and out["compose_edits"]["kept"]["study"] == 0


def test_an_edit_an_agent_recorded_is_kept_but_never_learned_from(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    agent = Person(platform, finished, channel="agent-app")
    agent.move(P6, "Included")

    out = compose.push(finished, api, log=lambda m: None)

    assert pushed_board(platform)[P6] == ("Included", None) and out["compose_edits"]["kept"]["study"] == 1
    assert out["compose_edits"]["recorded_by_agents"] == 1
    assert not feedback(finished)


def test_the_dry_run_of_a_pushed_review_previews_what_compose_keeps_with_reads_only(platform, api, finished, capsys):
    compose.push(finished, api, log=lambda m: None)
    Person(platform, finished).move(P6, "Included")        # someone fixed things on Compose,
    export_without(finished, P1)                           # and the criteria changed since
    sent = len([c for c in platform.calls if c[0] != "GET"])
    edits_before = compose.edits_path(finished).exists()

    assert compose.main(["push", str(finished), "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)["compose_edits"]

    assert preview["read"] and preview["kept"]["study"] == 1
    assert preview["standing"][f"study:{P6}"]["value"] == ["Included", None]
    assert preview["standing"][f"study:{P6}"]["by"] == "ada"
    changes = preview["the_reviews_changes"]
    assert {"pmid": P1, "from": ["Included", None], "to": ["Eligibility", compose.TAG_NO_COORDINATES["id"]],
            "held_by_an_edit": False} in changes["study"]
    assert [c["pmid"] for c in changes["studyset"]] == [P1]
    assert preview["board_and_studyset_differ"] == [{"pmid": P6, "board": ["Included", None], "in_studyset": False}]
    assert preview["feedback"] == {"disagree": 1, "agree": 0}   # what a push would add; nothing is written
    assert len([c for c in platform.calls if c[0] != "GET"]) == sent
    assert compose.edits_path(finished).exists() == edits_before and not feedback(finished)

    api.tokens.path.unlink()                               # signed out: the plan, and why Compose was not read
    assert compose.main(["push", str(finished), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["compose_edits"]["read"] is False


# --------------------------------------------------------------------------- #
# The end of a review: the meta-analyses here, the push without them, or neither;
# and the project document, which is what a push sends
# --------------------------------------------------------------------------- #

run_meta = load("run_meta", ROOT / "skills/cbma-nimare/scripts/run_meta.py")
LEDGER = ROOT / "skills/cbma-review/scripts/ledger.py"


def registered(review):
    """The fixture's decisions name protocol v001: register it as it stood before they were made."""
    aside = review.parent / "decisions-aside"
    (review / "decisions").rename(aside)
    compose.ledger.cmd_register(compose.ledger.Review(review), "test")
    aside.rename(review / "decisions")
    return review


def board_of(doc):
    columns = doc["compose"]["project"]["provenance"]["curationMetadata"]["columns"]
    return {s["pmid"]: (c["name"], s.get("exclusionTag")) for c in columns for s in c["stubStudies"]}


def test_neither_path_the_export_alone_writes_the_review_as_a_compose_project(platform, review):
    """Neither the meta-analyses nor the push for now: `ledger.py export` writes the project
    document beside the NiMADS files, and nothing leaves the machine."""
    registered(review)
    done = subprocess.run([sys.executable, str(LEDGER), "export", str(review)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    written = json.loads(done.stdout)["compose_project"]
    assert written == {"written": str(compose.project_document_path(review.resolve())), "maps": "not run"}

    doc = json.loads(compose.project_document_path(review).read_text())
    assert doc["schema"] == 1 and set(doc) == {"schema", "about", "compose", "local"}
    project = doc["compose"]["project"]
    # The fields and shapes Compose accepts, as a push creates the project.
    assert list(project) == list(compose.PROJECT_KEYS)
    assert project["type"] == "CBMA" and project["public"] is False and project["tags"] == ["Synthesizer"]
    assert project["neurostore_studyset_id"] is None and project["neurostore_annotation_id"] is None
    provenance = project["provenance"]
    assert list(provenance) == ["type", "curationMetadata", "extractionMetadata", "metaAnalysisMetadata", "origin",
                                "managed", "synthesizerReview"]
    assert provenance["curationMetadata"]["prismaConfig"]["isPrisma"] is True
    assert provenance["origin"]["maps"] == "not run" and "pushed_at" not in provenance["origin"]
    assert provenance["managed"]["keeps"] == "edits" and provenance["synthesizerReview"]["selections"]
    # Both studies were extracted by judges: their study versions are made by the first push.
    assert provenance["extractionMetadata"]["studyStatusList"] == []
    assert [s["version"] for s in doc["local"]["studies"]] == [compose.NEW_VERSION] * 2
    assert provenance["synthesizerReview"]["studyset_versions"] == {P0: compose.NEW_VERSION, P1: compose.NEW_VERSION}
    assert doc["compose"]["meta_analyses"][0] == {
        "name": "food", "description": "", "tags": ["Synthesizer"],
        "provenance": {"origin": {"schema": 2, "source": "synthesizer"}},
        "specification": {"type": "CBMA", "estimator": {"type": "MKDADensity", "args": {}},
                          "corrector": {"type": "FDRCorrector", "args": {}}, "filter": "food",
                          "conditions": [True], "weights": [1]}}
    assert doc["local"]["meta_analyses"]["food"]["run"] is False and doc["local"]["meta_analyses"]["food"]["maps"] == []
    assert doc["local"]["nimads"]["studyset"] == "results/nimads/studyset.json"
    assert not (review / "compose").exists() and platform.calls == []

    # An export that cannot write the document removes the earlier one, which no longer matches.
    (review / "results" / "nimads" / "studyset.json").unlink()
    assert compose.ledger.write_compose_project(review)["written"] is False
    assert not compose.project_document_path(review).exists()


def test_meta_analyses_here_the_document_follows_the_maps_and_a_push_holds_them(platform, api, review):
    """The meta-analyses run here: run_meta.py brings the document up to date with what it
    fitted and skipped; a push afterwards holds the maps unless asked."""
    led = compose.ledger
    registered(review)
    led.cmd_export(led.Review(review), False, False)
    food, drug = review / "results" / "meta" / "food", review / "results" / "meta" / "drug"
    food.mkdir(parents=True)
    drug.mkdir(parents=True)
    (food / "z_corr-FDR_method-indep.nii.gz").write_bytes(b"map")
    (food / "summary.json").write_text(json.dumps({"estimator": "mkdadensity", "corrector": "fdr", "studies": 12}))
    (drug / "summary.json").write_text(json.dumps({"estimator": "mkdadensity", "corrector": "fdr", "studies": 1,
                                                   "skipped": "only 1 studies (< --min-studies 10)"}))

    assert run_meta.refresh_compose_project(review)["maps"] == "held"
    doc = json.loads(compose.project_document_path(review).read_text())
    assert doc["local"]["meta_analyses"]["food"]["maps"] == ["results/meta/food/z_corr-FDR_method-indep.nii.gz"]
    assert doc["local"]["meta_analyses"]["drug"]["skipped"].startswith("only 1 studies")
    plan = compose.describe(compose.build_plan(review), {}, public=False, maps=False)
    assert [m["maps"] for m in plan["meta_analyses"]] == ["held back", "none: skipped here, only 1 studies "
                                                                       "(< --min-studies 10)"]

    out = compose.push(review, api, log=lambda m: None)
    assert out["maps"] == "held" and not platform.uploads
    assert compose.push(review, api, maps=True, log=lambda m: None)["maps"] == "uploaded"
    assert len(platform.uploads) == 1                      # food only: drug has no map


def test_the_push_without_maps_sets_the_meta_analyses_up_on_compose(platform, api, finished, capsys):
    """Pushed for Compose to run: no map was fitted here, and the push says so."""
    shutil.rmtree(finished / "results" / "meta")
    plan = compose.describe(compose.build_plan(finished), {}, public=False, maps=False)
    assert plan["maps"] == "not run"
    assert [m["maps"] for m in plan["meta_analyses"]] == ["none: not run here (Compose can run it)"] * 2

    out = compose.push(finished, api, maps=True, log=lambda m: None)     # asked, but there are none
    assert out["pushed"] and out["maps"] == "not run"
    assert platform.last("POST", "compose", "projects")["provenance"]["origin"]["maps"] == "not run"
    # Each meta-analysis is on Compose, ready to run, with the review's method (review.yaml `meta`).
    specs = [b[3] for b in platform.bodies if b[:3] == ("POST", "compose", "specifications")]
    assert [(s["filter"], s["estimator"]["type"], s["corrector"]["type"]) for s in specs] == [
        ("food", "MKDADensity", "FDRCorrector"), ("drug", "MKDADensity", "FDRCorrector")]
    assert len(platform.made("POST", "compose", "meta-analyses")) == 2
    assert not platform.made("POST", "compose", "meta-analysis-results") and not platform.uploads
    assert json.loads(compose.link_path(finished).read_text())["pushes"][-1]["maps"] == "not run"

    assert compose.main(["status", str(finished)]) == 0
    assert json.loads(capsys.readouterr().out)["plan"]["maps"] == "not run"


def test_what_a_push_sends_is_the_project_document_in_the_review_folder(platform, api, finished):
    out = compose.push(finished, api, log=lambda m: None)
    path = compose.project_document_path(finished)
    doc = json.loads(path.read_text())
    link = json.loads(compose.link_path(finished).read_text())
    assert out["project_document"] == str(path)

    # The first push creates the project, its specifications and meta-analyses from the document.
    assert platform.last("POST", "compose", "projects") == doc["compose"]["project"]
    specs = [b[3] for b in platform.bodies if b[:3] == ("POST", "compose", "specifications")]
    assert specs == [m["specification"] for m in doc["compose"]["meta_analyses"]]
    metas = [b[3] for b in platform.bodies if b[:3] == ("POST", "compose", "meta-analyses")]
    assert metas == [dict(m, specification=link["meta_analyses"][m["name"]]["specification_id"],
                          project=link["project_id"]) for m in doc["compose"]["meta_analyses"]]
    # The document names what the push made; its local part never leaves the machine.
    provenance = doc["compose"]["project"]["provenance"]
    assert provenance["origin"]["push_id"] == link["pushes"][-1]["push_id"] and provenance["origin"]["maps"] == "held"
    assert provenance["extractionMetadata"]["studysetId"] == link["studyset_id"] == doc["local"]["compose"]["studyset"]
    assert doc["local"]["compose"]["project"] == link["project_id"]
    assert doc["local"]["compose"]["meta_analyses"]["food"]["meta_analysis"] == link["meta_analyses"]["food"]["meta_analysis_id"]
    assert not any(isinstance(b[3], dict) and "local" in b[3] for b in platform.bodies)

    # An update sends the document's provenance and NeuroStore ids, with a person's edits laid over it.
    person = Person(platform, finished)
    person.move(P0, "Screening", FOOD_TAG)
    compose.push(finished, api, log=lambda m: None)
    doc = json.loads(path.read_text())
    put = platform.last("PUT", "compose", "projects")
    assert set(put) == set(compose.UPDATE_KEYS)
    assert {k: put[k] for k in ("neurostore_studyset_id", "neurostore_annotation_id")} == \
        {k: doc["compose"]["project"][k] for k in ("neurostore_studyset_id", "neurostore_annotation_id")}
    assert {k: v for k, v in put["provenance"].items() if k != "curationMetadata"} == \
        {k: v for k, v in doc["compose"]["project"]["provenance"].items() if k != "curationMetadata"}
    assert board_of(doc)[P0] == ("Included", None)          # the review's decision, in the document,
    assert pushed_board(platform)[P0] == ("Screening", FOOD_TAG)   # and the person's, on Compose


def test_pull_writes_the_project_as_compose_holds_it_beside_the_reviews(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    person.move(P0, "Screening", FOOD_TAG)
    person.project["name"] = "Food cues, checked"
    spec = platform.records[person.link["meta_analyses"]["food"]["specification_id"]]
    spec["corrector"] = {"type": "FDRCorrector", "args": {}}
    sent = len([c for c in platform.calls if c[0] != "GET"])

    out = compose.cmd_pull(finished, api)
    assert len([c for c in platform.calls if c[0] != "GET"]) == sent
    remote = json.loads(compose.remote_path(finished).read_text())
    local = json.loads(compose.project_document_path(finished).read_text())
    assert out["remote"] == str(compose.remote_path(finished))

    # The same shape as the review's own document, so the two compare like with like.
    assert set(remote) == set(local)
    assert set(remote["compose"]["project"]) == set(local["compose"]["project"])
    assert set(remote["compose"]["project"]["provenance"]) == set(local["compose"]["project"]["provenance"])
    assert [set(m) for m in remote["compose"]["meta_analyses"]] == [set(m) for m in local["compose"]["meta_analyses"]]
    assert [m["name"] for m in remote["compose"]["meta_analyses"]] == ["food", "drug"]
    # What a person changed on Compose shows in Compose's; the review's stays as the review made it.
    assert remote["compose"]["project"]["name"] == "Food cues, checked" != local["compose"]["project"]["name"]
    assert board_of(remote)[P0] == ("Screening", FOOD_TAG) and board_of(local)[P0] == ("Included", None)
    assert remote["compose"]["meta_analyses"][0]["specification"]["corrector"]["type"] == "FDRCorrector"
    assert local["compose"]["meta_analyses"][0]["specification"]["corrector"]["type"] == "FWECorrector"
    assert remote["local"]["compose"]["project"] == person.link["project_id"] and remote["local"]["read_at"]


def test_a_project_read_asks_for_every_record_and_stops_asking_where_compose_refuses(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    compose.push(finished, api, log=lambda m: None)
    project = compose.load_link(finished)["project_id"]
    asked = [q for m, p, q in platform.queries if m == "GET" and p == f"projects/{project}" and "include_stubs" in q]
    assert asked and all(q["include_stubs"] == "true" for q in asked)

    platform.refused_params = {"include_stubs"}             # a Compose without curation in tables
    platform.queries.clear()
    out = compose.push(finished, api, log=lambda m: None)

    reads = [q for m, p, q in platform.queries if m == "GET" and p == f"projects/{project}"]
    assert out["pushed"] and reads[0] == {"include_stubs": "true"} and len(reads) >= 3
    assert all("include_stubs" not in q for q in reads[1:]) and len(pushed_board(platform)) == 30


def test_a_board_read_without_its_records_stops_the_push_before_it_writes(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    Person(platform, finished).move(P6, "Included")
    writes = api.n_writes
    platform.stubless = True

    with pytest.raises(compose.ComposeError, match="without its records"):
        compose.push(finished, api, log=lambda m: None)

    assert api.n_writes == writes
    platform.stubless = False
    person = Person(platform, finished)
    assert sum(len(c["stubStudies"]) for c in person.board["columns"]) == 30 and person.where(P6)[0]["name"] == "Included"


def test_nul_characters_never_reach_compose(platform, api, finished):
    records = finished / "search" / "records.jsonl"
    rows = [json.loads(line) for line in records.read_text().splitlines()]
    for row in rows:
        if row["pmid"] == P6:
            row.update(title="Paper\x00 6", abstract="An abstract\x00 with a NUL.")
    records.write_text("".join(json.dumps(r) + "\n" for r in rows))

    compose.push(finished, api, log=lambda m: None)

    assert "\\u0000" not in json.dumps(platform.bodies)
    stub = next(s for c in platform.last("POST", "compose", "projects")["provenance"]["curationMetadata"]["columns"]
                for s in c["stubStudies"] if s["pmid"] == P6)
    assert (stub["title"], stub["abstractText"]) == ("Paper 6", "An abstract with a NUL.")
