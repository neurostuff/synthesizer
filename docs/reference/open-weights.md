# Open-weights models

!!! warning "Experimental: requires manual setup"
    Open-weights judges and OpenCode are still in development. You'll need to serve your own model and tune context length, batch size, and timeouts for your hardware ([below](#tuning-for-your-hardware)). Local open-weights models haven't been benchmarked for accuracy or completed a full review end to end yet—if you have a Claude, Codex, or Gemini subscription, use that instead.

Synthesizer can send judging batches directly to any OpenAI-compatible model server—such as [Ollama](https://ollama.com), LM Studio, llama.cpp, vLLM, SGLang, or a hosted open-weights provider—instead of a coding-agent CLI.

```yaml
judges:
  harness: openai-compatible
  model: qwen3-coder:30b                  # model name as served by the endpoint
  endpoint: http://127.0.0.1:11434/v1     # default: local Ollama
  api_key_env: OPENROUTER_API_KEY         # only if the server requires a key
```

## Key requirements and behavior

- **Structured JSON output.** The server must enforce the judge's JSON schema; `ledger.py check` runs a quick test call and stops if the server ignores it.
- **Context window.** Set the server's context length to at least 64k tokens (32k is the hard minimum). On Ollama, start the server with `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`; on vLLM, raise the maximum model length. If a server silently truncates a long prompt, Synthesizer detects the mismatch and stops the stage.
- **Provenance and protocol.** The endpoint is locked into the registered protocol, so switching servers requires an amendment like changing models. With Ollama, Synthesizer also records the model's exact weight digest in the ledger so a later `ollama pull` doesn't obscure which weights ran.
- **API keys.** When using a hosted provider, `api_key_env` names the environment variable holding your key; the key itself is never written into the review folder. Local servers need no key.
- **Concurrency.** Local endpoints default to one judge at a time (`--parallel 1`) so queued batches don't time out. Increase `--parallel` when using vLLM, SGLang, or a hosted provider.

## Running a full review with OpenCode

[OpenCode](https://opencode.ai) is an open-source coding agent that runs on local models. It reads the skills installed into `.claude/skills`, so it can run the review while judges call the same model server.

1. Start your model server with a 64k context window and pull a model:
   ```bash
   OLLAMA_CONTEXT_LENGTH=65536 ollama serve
   ollama pull qwen3-coder:30b
   ```
2. Set up a Synthesizer workspace with `install.sh`:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/neurostuff/synthesizer/main/install.sh | bash -s -- ./reviews
   ```
3. Start OpenCode in that workspace and choose your model with `/models`:
   ```bash
   cd ./reviews && opencode
   ```
4. Start a review as in the [Quick start](../quickstart.md). During planning, choose the same model OpenCode is already running so your machine doesn't have to swap models in and out of memory between batches.

## Tuning for your hardware

Synthesizer's defaults assume a fast hosted model. On local hardware, you'll usually need to adjust a few settings:

- **Memory.** The model, context window, and cache must fit in GPU or unified memory—spilling into system RAM slows generation to a crawl. Plan on at least a 24 GB GPU or a high-memory Apple Silicon Mac (neither has been benchmarked yet).
- **Ollama prompt cache.** If Ollama runs low on memory or starts swapping, set `LLAMA_ARG_CACHE_RAM=0` before `ollama serve` to turn off its RAM prompt cache.
- **Batch sizes.** Smaller batches keep prompts and replies shorter—try `run_stage.py --size 5` for abstracts (default 25) and `--size 1` for full texts. After changing `--size`, rebuild pending batches with `ledger.py batches REVIEW --stage STAGE --size N --discard`.
- **Timeouts.** `run_stage.py` stops after `--time-budget` (default 540 s) and cancels individual judges after `--judge-timeout` (default 900 s). On slower hardware, raise both (for example `--time-budget 3600 --judge-timeout 1800`) or lower `--size` so each batch finishes well inside the budget—an interrupted batch restarts from scratch on the next run.
- **Sampling.** Judges run at `temperature: 0`, which can cause some reasoning models (such as Qwen) to over-think and hit timeouts.
