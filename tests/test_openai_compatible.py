"""The openai-compatible harness: judges as direct calls to a model server, against a fake one
that answers like Ollama (its OpenAI-compatible /v1 API beside its own /api)."""

import contextlib
import importlib.util
import io
import json
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
FIX = Path(__file__).parent / "fixtures"
MODEL = "qwen3-coder:30b"
DIGEST = "a2af6cc3eb7fa8be8504abaf9b04e88f17a119ec3f04a3addf55f92841195f5a"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pubmed = load("pubmed_search", SKILLS / "pubmed-search/scripts/pubmed_search.py")
ledger = load("ledger", SKILLS / "cbma-review/scripts/ledger.py")
run_stage = load("run_stage", SKILLS / "cbma-review/scripts/run_stage.py")
single_response = sys.modules["single_response"]
report = load("report_oc", SKILLS / "cbma-nimare/scripts/report.py")


class FakeOllama:
    """A model server. `mode` switches how it misbehaves; every request is kept in `calls`."""

    def __init__(self):
        self.mode = set()
        self.calls = []
        self.context = 65536
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, payload):
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.calls.append({"path": self.path, "headers": dict(self.headers)})
                if self.path == "/v1/models":
                    return self.reply(200, {"object": "list", "data": [{"id": MODEL, "owned_by": "library"}]})
                if self.path == "/api/tags":
                    return self.reply(200, {"models": [{"name": MODEL, "model": MODEL, "digest": DIGEST,
                                                        "details": {"family": "qwen3moe", "parameter_size": "30.5B",
                                                                    "quantization_level": "Q4_K_M"}}]})
                if self.path == "/api/ps":
                    return self.reply(200, {"models": [{"name": MODEL, "model": MODEL,
                                                        "context_length": outer.context}]})
                self.reply(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append({"path": self.path, "headers": dict(self.headers), "body": body})
                if self.path == "/api/show":
                    return self.reply(200, {"parameters": "temperature 0.7",
                                            "model_info": {"qwen3moe.context_length": 262144}})
                if self.path != "/v1/chat/completions":
                    return self.reply(404, {"error": "not found"})
                if "busy" in outer.mode:
                    return self.reply(503, {"error": "server busy, please try again"})
                if "no_temperature" in outer.mode and "temperature" in body:
                    # As Portkey relays Claude 5.5's refusal: other text in the body says "reasoning".
                    return self.reply(400, {"error": {"message": "anthropic error: `temperature` is deprecated "
                                                                 "for this model.", "type": "invalid_request_error"},
                                            "hook_results": {"checks": "reasoning guardrail passed"}})
                if "no_effort" in outer.mode and "reasoning_effort" in body:
                    return self.reply(400, {"error": {"message": f'"{MODEL}" does not support thinking'}})
                self.reply(200, outer.answer(body))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, body):
        system, prompt = body["messages"][0]["content"], body["messages"][1]["content"]
        schema = body["response_format"]["json_schema"]["schema"]
        if "marker" in schema["properties"]:            # ledger.py check's probe
            content = ('{"marker": "k7q", "answer": "Paris"}' if "ignore_schema" not in self.mode
                       else "The capital of France is Paris.")
        else:
            batch = json.load(open(re.search(r"^CBMA_SINGLE_RESPONSE_V\d batch=(.+)$", prompt, re.M).group(1)))
            items = json.loads(prompt.split("\n")[1])["items"]
            content = json.dumps({"items": [{"pmid": it["pmid"], "decision": "uncertain", "reason": "fake",
                                             "criteria": {k: "unclear" for k in batch["criteria"]}}
                                            for it in items], "unresolved": []})
        message = {"role": "assistant", "content": content}
        finish = "stop"
        if "tool" in self.mode:
            message = {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]}
        if "length" in self.mode:
            finish = "length"
        prompt_tokens = (len(system) + len(prompt)) // 4
        if "truncate" in self.mode:
            prompt_tokens //= 4                               # Ollama kept only the end of the prompt
        return {"id": "chatcmpl-1", "object": "chat.completion", "model": MODEL,
                "system_fingerprint": "fp_ollama",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 120,
                          "total_tokens": prompt_tokens + 120}}

    def chats(self):
        return [c for c in self.calls if c["path"] == "/v1/chat/completions"]

    def close(self):
        self.server.shutdown()


@pytest.fixture
def server():
    s = FakeOllama()
    yield s
    s.close()


def review(tmp_path, judges):
    ws = tmp_path / "ws"
    rv = ws / "review"
    (rv / "search").mkdir(parents=True)
    (rv / "review.yaml").write_text("objective: t\nsearch: {query: q}\nscreening:\n  abstract: {inclusion: [H]}\n"
                                    "  fulltext: {inclusion: [W]}\njudges:\n"
                                    + "".join(f"  {k}: {json.dumps(v)}\n" for k, v in judges.items()))
    recs = pubmed.parse_pubmed_xml((FIX / "pubmed_efetch.xml").read_bytes())
    (rv / "search" / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    import shutil
    shutil.copytree(ROOT / "agents", ws / ".claude" / "agents")
    with contextlib.redirect_stdout(io.StringIO()):
        assert ledger.main(["register", str(rv)]) == 0
    return ws, rv


def run(rv, capsys, *extra):
    code = run_stage.main([str(rv), "--stage", "abstract", "--size", "2", *extra])
    return code, json.loads(capsys.readouterr().out)


def test_judges_call_the_server_with_the_strict_schema_and_record_its_weights(tmp_path, capsys, server):
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": server.endpoint})
    code, summary = run(rv, capsys)
    assert code == 0 and summary["done"] and summary["accepted"] == 3
    # The digest names the weights behind the tag, so a re-pulled tag shows in every decision.
    agent = f"openai-compatible/{MODEL}@{DIGEST[:12]}/effort-low/single-response-v3"
    assert summary["agent"] == agent
    assert {json.loads(l)["agent"] for l in open(rv / "decisions" / "abstract.jsonl")} == {agent}
    assert summary["server"]["quantization_level"] == "Q4_K_M" and summary["server"]["context_length"] == 65536
    assert summary["usage"]["attempts_with_unknown_usage"] == 0 and summary["usage"]["output_tokens"] == 240
    for call in server.chats():
        body = call["body"]
        assert body["model"] == MODEL and body["temperature"] == 0 and body["stream"] is False
        assert body["reasoning_effort"] == "low" and "tools" not in body
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"]["schema"]["required"] == ["items", "unresolved"]
        assert "## Scientific skill: screen-studies" in body["messages"][0]["content"]
        assert "Authorization" not in call["headers"]          # a local server needs no key
    attempt = next((rv / "work" / "abstract" / "judge_responses").glob("*/attempt.json"))
    record = json.loads(attempt.read_text())
    assert record["harness"] == "openai-compatible" and record["effort_applied"] is True
    assert record["served_model"] == MODEL and record["status"] == "completed"
    assert json.loads((attempt.parent / "server.json").read_text())["digest"] == DIGEST
    assert "messages" not in json.loads((attempt.parent / "request.json").read_text())


def test_a_model_without_adjustable_reasoning_is_judged_at_its_default_and_says_so(tmp_path, capsys, server):
    server.mode.add("no_effort")
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": server.endpoint})
    code, summary = run(rv, capsys)
    assert code == 0 and summary["accepted"] == 3
    assert [("reasoning_effort" in c["body"]) for c in server.chats()] == [True, False, True, False]
    records = [json.loads(p.read_text()) for p in (rv / "work" / "abstract" / "judge_responses").glob("*/attempt.json")]
    assert {r["effort_applied"] for r in records} == {False}


def test_a_parameter_the_model_refuses_is_dropped_and_recorded(tmp_path, capsys, server):
    """Claude 5.5 refuses temperature; through a gateway, the refusal arrives in a body that also
    says "reasoning" elsewhere, which once dropped the effort instead."""
    server.mode.add("no_temperature")
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": server.endpoint})
    code, summary = run(rv, capsys)
    assert code == 0 and summary["accepted"] == 3
    accepted = [c["body"] for c in server.chats() if "temperature" not in c["body"]]
    assert accepted and all(b["reasoning_effort"] == "low" for b in accepted)
    records = [json.loads(p.read_text()) for p in (rv / "work" / "abstract" / "judge_responses").glob("*/attempt.json")]
    assert {(r["effort_applied"], tuple(r["params_dropped"])) for r in records} == {(True, ("temperature",))}
    # Cloudflare-fronted gateways refuse Python's default agent (error 1010).
    assert all(c["headers"]["User-Agent"].startswith("synthesizer-judges/") for c in server.chats())


def test_a_server_that_is_down_stops_the_stage_and_refunds_attempts(tmp_path, capsys):
    with socket.socket() as s:                                  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{s.getsockname()[1]}/v1"
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": endpoint})
    code, summary = run(rv, capsys, "--max-attempts", "1")
    assert code == 5 and summary["provider_blocked"] and summary["accepted"] == 0
    assert "endpoint unreachable" in summary["judge_failures"][0]["error"]
    state = json.loads((rv / "work" / "abstract" / "openai-compatible_runner" / "state.json").read_text())
    assert set(state["attempts"].values()) == {0}                # the study can still be judged


@pytest.mark.parametrize("mode, blocked, words", [
    ("truncate", True, "context window too small"),
    ("busy", True, "HTTP 503"),
    ("tool", False, "judge used a tool"),
    ("length", False, "finish_reason=length"),
])
def test_a_reply_that_cannot_be_trusted_saves_nothing(tmp_path, capsys, server, mode, blocked, words):
    """Ollama answers a prompt longer than its context window from the end it kept; such a reply,
    a reply cut off at the output limit, and a tool call are all refused."""
    server.mode.add(mode)
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": server.endpoint})
    code, summary = run(rv, capsys, "--rounds", "1")
    assert summary["accepted"] == 0 and not (rv / "decisions" / "abstract.jsonl").exists()
    assert words in summary["judge_failures"][0]["error"]
    assert summary["provider_blocked"] is blocked and (code == 5) is blocked


def test_the_key_comes_from_the_named_variable_and_is_never_written(tmp_path, capsys, server, monkeypatch):
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": server.endpoint,
                               "api_key_env": "JUDGE_TEST_KEY"})
    monkeypatch.delenv("JUDGE_TEST_KEY", raising=False)
    code, summary = run(rv, capsys)
    assert code == 1 and "JUDGE_TEST_KEY" in summary["ledger_error"] and not server.chats()
    monkeypatch.setenv("JUDGE_TEST_KEY", "sk-secret-123")
    code, summary = run(rv, capsys)
    assert code == 0 and summary["accepted"] == 3
    assert {c["headers"]["Authorization"] for c in server.chats()} == {"Bearer sk-secret-123"}
    written = [p.read_text(errors="replace") for p in rv.rglob("*") if p.is_file()]
    assert not any("sk-secret-123" in text for text in written)
    assert "sk-secret-123" not in json.dumps(summary)


@pytest.mark.parametrize("judges, words", [
    ({"harness": "openai-compatible"}, "judges.model is required"),
    ({"harness": "openai-compatible", "model": MODEL, "api_key_env": "sk-abc123"}, "never hold the key"),
    ({"harness": "openai-compatible", "model": MODEL, "endpoint": "localhost:11434"}, "http(s) URL"),
    ({"harness": "claude", "model": "m", "endpoint": "http://x/v1"}, "only to harness openai-compatible"),
    ({"harness": "ollama", "model": MODEL}, "judges.harness must be one of"),
])
def test_review_yaml_judges_are_validated(judges, words):
    spec = {"objective": "t", "search": {"query": "q"}, "screening": {"abstract": {"inclusion": ["H"]}},
            "judges": judges}
    with pytest.raises(ledger.LedgerError, match=re.escape(words)):
        ledger.validate_spec(spec)


def checks(rv):
    return {c["check"]: c for c in ledger.cmd_check(ledger.Review(rv), "openai-compatible")["checks"]}


def test_check_reports_the_server_its_schema_enforcement_and_context(tmp_path, server):
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": server.endpoint})
    report_ = checks(rv)
    assert report_["judge_endpoint"]["ok"] and "Q4_K_M" in report_["judge_endpoint"]["detail"]
    assert DIGEST[:12] in report_["judge_endpoint"]["detail"]
    assert report_["judge_schema"]["ok"] and report_["judge_effort"]["ok"] and report_["judge_context"]["ok"]
    server.mode.add("ignore_schema")
    server.context = 4096                                       # Ollama's old default window
    report_ = checks(rv)
    assert not report_["judge_schema"]["ok"] and "Paris" in report_["judge_schema"]["detail"]
    assert not report_["judge_context"]["ok"] and report_["judge_context"]["required"]
    assert "OLLAMA_CONTEXT_LENGTH" in report_["judge_context"]["detail"]
    server.context = 40960                                      # fits, below the recommendation: a warning
    server.mode.discard("ignore_schema")
    report_ = checks(rv)
    assert not report_["judge_context"]["ok"] and not report_["judge_context"]["required"]
    assert ledger.cmd_check(ledger.Review(rv), "openai-compatible")["ok"]


def test_check_says_how_to_start_a_local_server_that_is_down(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{s.getsockname()[1]}/v1"
    ws, rv = review(tmp_path, {"harness": "openai-compatible", "model": MODEL, "endpoint": endpoint})
    report_ = checks(rv)
    assert not report_["judge_endpoint"]["ok"] and f"ollama pull {MODEL}" in report_["judge_endpoint"]["detail"]


def test_the_default_endpoint_is_ollama_on_this_machine():
    assert ledger.judge_endpoint({"judges": {"harness": "openai-compatible", "model": MODEL}})[0] == \
        "http://127.0.0.1:11434/v1"
    assert single_response.server_root("http://gpu-box:11434/v1") == "http://gpu-box:11434"
    assert single_response.is_loopback("http://localhost:8000/v1")
    assert not single_response.is_loopback("https://openrouter.ai/api/v1")


@pytest.mark.parametrize("agent, model", [
    ("claude-code/claude-sonnet-5-5/effort-low/single-response-v3", "claude-sonnet-5-5"),
    ("openai-compatible/Qwen/Qwen3-Coder-30B-A3B-Instruct/effort-medium/single-response-v3",
     "Qwen/Qwen3-Coder-30B-A3B-Instruct"),
    (f"openai-compatible/{MODEL}@{DIGEST[:12]}/effort-low/single-response-v3", f"{MODEL}@{DIGEST[:12]}"),
    ("claude-code/m1", "m1"),
    ("records", "records"),
])
def test_the_results_page_reads_model_names_that_contain_slashes(agent, model):
    assert report.judge_model(agent) == model
