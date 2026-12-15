"""compose.py: push a finished review to Neurosynth Compose. The platform and Auth0 are faked."""

import base64
import importlib.util
import json
import shutil
import stat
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
            if kind == "studies" and rid in self.live:
                return 200, json.dumps({"id": rid, "analyses": self.live[rid]}).encode()
            return (200, json.dumps(self.records[rid]).encode()) if rid in self.records else (404, b"{}")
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
    assert studyset["studies"][0] == "V0" and len(studyset["studies"]) == 2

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
    assert "V0" not in platform.last("POST", "store", "studysets")["studies"]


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
    assert [m["maps"] for m in plan["meta_analyses"]] == ["uploaded to NeuroVault, public", "none fitted"]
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


# --------------------------------------------------------------------------- #
# A person's fixes on Compose outlast the next push
# --------------------------------------------------------------------------- #

pilot = load("pilot", ROOT / "skills/cbma-review/scripts/pilot.py")
FOOD_TAG, P6 = "synthesizer_abstract_I2", "10000006"   # P6 was excluded at the abstract for I2


class Person:
    """Someone fixing the pushed project on Compose as the website does: the board or the
    annotation saved, and a decision-edit record of each change (unless `record` is false,
    as for a script, or a Compose without the record)."""

    def __init__(self, platform, review):
        self.platform = platform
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
                                                     user_id="auth0|user", created_at=f"2026-12-15T10:{n:02d}:00"))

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

    def tick(self, analysis, column, value, record=True):
        row = next(n for n in self.annotation["notes"] if n["analysis"] == analysis)
        before, row["note"][column] = row["note"].get(column), value
        if record:
            self.record({"kind": "analysis", "item": {"analysis_id": analysis, "study_id": row["study"], "column": column},
                         "before": {"included": before}, "after": {"included": value}})


def pushed_board(platform):
    columns = platform.last("PUT", "compose", "projects")["provenance"]["curationMetadata"]["columns"]
    return {s["pmid"] or s["id"]: (c["name"], s.get("exclusionTag")) for c in columns for s in c["stubStudies"]}


def pushed_notes(platform):
    return {n["analysis"]: n["note"] for n in platform.last("PUT", "store", "annotations")["notes"]}


def feedback(review):
    return [r for r in compose.ledger.read_jsonl(review / "pilot" / "feedback.jsonl") if r.get("via") == "compose"]


def test_a_persons_fixes_on_compose_are_kept_by_the_next_push_and_reported(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    person.move(P0, "Screening", FOOD_TAG, note="adolescents only")   # the judges included it
    person.move(P6, "Included")                                      # the judges excluded it for I2
    person.tick("0", "food", False)                                  # the judges selected it
    person.tick("an0-0", "food", True)                               # P1's analysis, which they did not

    out = compose.push(finished, api, log=lambda m: None)

    board, notes = pushed_board(platform), pushed_notes(platform)
    assert board[P0] == ("Screening", FOOD_TAG) and board[P6] == ("Included", None)
    assert board[P1] == ("Included", None) and board["10000007"] == ("Screening", FOOD_TAG)
    assert notes["0"]["food"] is False and notes["an0-0"]["food"] is True and notes["2"]["food"] is True
    edits = out["compose_edits"]
    assert edits["kept"] == {"study": 2, "studyset": 0, "analysis": 2} and edits["new_since_last_push"] == edits["kept"]
    assert edits["not_recorded"] == 0 and edits["compose_keeps_a_record"] is True

    # Each edit says who made it and when, from Compose's record.
    standing = json.loads(compose.edits_path(finished).read_text())["edits"]
    assert standing[f"study:{P0}"]["value"] == ["Screening", FOOD_TAG] and standing[f"study:{P0}"]["review"] == ["Included", None]
    assert standing[f"study:{P0}"]["by"] == "auth0|user" and standing[f"study:{P0}"]["note"] == "adolescents only"
    assert standing["10000000-0|food"]["recorded"] and standing["10000000-0|food"]["at"] == "2026-12-15T10:02:00"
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
                                   "studies_without_pmid": 0}
    assert edits["kept"] == {"study": 0, "studyset": 0, "analysis": 0} and not feedback(finished)


def test_a_study_version_a_person_chose_on_compose_is_kept(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    person = Person(platform, finished)
    # The person swaps NeuroStore's version of P0 for a clone they corrected, and selects in it.
    platform.records["C0"] = {"id": "C0", "pmid": P0, "analyses": [{"id": "c0a", "name": "food > neutral"},
                                                                   {"id": "c0b", "name": "drug > neutral"}]}
    person.studyset["studies"] = ["C0" if s == "V0" else s for s in person.studyset["studies"]]
    person.annotation["notes"] = [n for n in person.annotation["notes"] if n["study"] != "V0"] + [
        {"analysis": "c0a", "study": "C0", "note": {"food": True, "drug": False}},
        {"analysis": "c0b", "study": "C0", "note": {"food": False, "drug": False}}]

    out = compose.push(finished, api, log=lambda m: None)

    studies = platform.last("PUT", "store", "studysets")["studies"]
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
    person.studyset["studies"] = ["V0" if s == "C0" else s for s in person.studyset["studies"]]
    out = compose.push(finished, api, log=lambda m: None)
    assert out["compose_edits"]["withdrawn"]["studyset"] == 1 and "V0" in platform.last("PUT", "store", "studysets")["studies"]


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
    assert own in platform.last("PUT", "store", "studysets")["studies"]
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


def test_the_first_push_of_an_older_project_keeps_every_difference_as_not_recorded(platform, api, finished):
    compose.push(finished, api, log=lambda m: None)
    compose.pushed_path(finished).unlink()                 # pushed before pushed.json existed,
    platform.decision_edits = None                         # to a Compose that keeps no record of edits
    person = Person(platform, finished)
    person.move(P6, "Included")
    person.tick("0", "food", False)

    out = compose.push(finished, api, log=lambda m: None)

    edits = out["compose_edits"]
    assert edits["kept"] == {"study": 1, "studyset": 0, "analysis": 1} and edits["not_recorded"] == 2
    assert edits["compose_keeps_a_record"] is False
    standing = json.loads(compose.edits_path(finished).read_text())["edits"]
    assert {k: e["recorded"] for k, e in standing.items()} == {f"study:{P6}": False, "10000000-0|food": False}
    assert pushed_board(platform)[P6] == ("Included", None) and pushed_notes(platform)["0"]["food"] is False
    assert "no record" in next(r for r in feedback(finished) if r["pmid"] == P6)["note"]
    assert compose.pushed_path(finished).exists()
