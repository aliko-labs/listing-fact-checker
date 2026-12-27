# Listing fact-checker

A small tool-using agent that reads a digital product's listing and its download zip, extracts the checkable claims
(counts, pixel sizes, formats, tiling, loops, sample rate, licence file) and answers `true`, `false` or `cannot_check`
with evidence. Instrumented with Sentry Agent Tracing (manual `gen_ai.*` spans).

- Model: `gemini-3.1-flash-lite` by default. `--model openai/gpt-oss-120b` uses Groq instead. Both go through the `openai` client.
- Harness: a plain Python loop (`factchecker/agent.py`), no agent framework.
- Read only: the zip is read in memory, nothing is extracted or modified.

**It is a helper, not a judge.** On our five packs 5 of 47 verdicts had no measurement behind them, and it skips claims without saying so (see below).

## Setup (Windows, PowerShell)

    python -m venv .venv
    .\.venv\Scripts\python -m pip install -r requirements.txt

`GEMINI_API_KEY` (or `GROQ_API_KEY` for a Groq model) is read from the environment, else from `..\..\.env` (override with `FACTCHECK_ENV_FILE`).

## Run

    .\.venv\Scripts\python run.py --version v4 vfx parallax psx ui sfx_scifi
    .\.venv\Scripts\python run.py --listing C:\path\LISTING.md --zip C:\path\pack.zip

Labels are defined in `listings.json` (paths relative to the parent folder).

### With Sentry

Create a Python project in Sentry, then:

    $env:SENTRY_DSN = "<DSN from the project settings>"
    .\.venv\Scripts\python run.py --version v4 vfx parallax psx ui sfx_scifi
    .\.venv\Scripts\python run.py --version v1 vfx      # the first draft, for the "before" trace
    .\.venv\Scripts\python run.py --version v2 psx      # the wrong "false" from the first seam test
    Remove-Item Env:SENTRY_DSN

The model does not repeat itself exactly, so a rerun may not show the same failure.
Then open Explore > Agents (and Conversations; each run is one conversation). Without `SENTRY_DSN` the same spans are
built by the SDK and written only to `runs\<run id>\spans.json`.

Both providers have rate limits; the agent waits for the time the API asks for and records the wait as its own span.

## Files

| File | What |
|---|---|
| `factchecker/agent.py` | loop, step and time limits, spans; configs `v1` to `v4` |
| `factchecker/tools.py` | 7 tools: list_files, count_files, image_info, seam_test, audio_info, read_text, search_listing (+ submit_report) |
| `factchecker/telemetry.py` | Sentry init, scrubbing (e-mail, user folders, key and org ids), local span copy |
| `analyze.py` | tables from the span files (`--spans` prints each trace) |
| `ground_truth.py` | plain Python counts, no model |
| `labels.json`, `score.py` | hand labels and the numbers below |
| `check_dsn_path.py` | proves the DSN path emits the spans, against a server on 127.0.0.1 |

## Measured results (2026-12-27, `gemini-3.1-flash-lite`, five listings, one run each, `python score.py`)

| | v1 | v2 | v3 | v4 |
|---|---|---|---|---|
| runs with a report | 4/5 | 5/5 | 5/5 | 5/5 |
| verdicts | 21 | 42 | 46 | 47 |
| input + output tokens | 464,944 | 55,533 | 44,257 | 44,597 |
| list price, USD | 0.054 | 0.018 | 0.015 | 0.015 |

The 47 v4 verdicts, checked by hand: 0 wrong, 5 (11%) without a measurement, 1 misread claim. The agent also left out
35 per-category counts from three listings without reporting them. Labels were made by the AI assistant that built the
agent, against plain Python checks; no second reviewer.

The run files behind this table (`runs/`) and our packs are not in the repository, so `score.py` and `ground_truth.py`
only work with your own runs and labels. `analyze.py` works on any run you make. To try it, use `--listing` and `--zip`.

## Known limits

- It can still return `true` without measuring (for example "4x nearest-neighbour" from a file count).
- Different runs extract different claims; a claim that is missing from the report was not checked.
- The tiling test is a heuristic: it compares the wrap-around edge with normal neighbouring pixel steps.
- WAV loop test only; OGG loop points are not tested. Colour count and transparency are not measured by any tool.

## Licence

MIT (`LICENSE`). Dependencies: sentry-sdk (MIT), openai (Apache-2.0), numpy (BSD-3-Clause), Pillow (MIT-CMU).
