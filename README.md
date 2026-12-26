# Listing fact-checker

A small tool-using agent that reads a digital product's listing and its download zip, extracts the checkable claims
(counts, pixel sizes, formats, tiling, loops, sample rate, licence file) and answers `true`, `false` or `cannot_check`
with evidence. Instrumented with Sentry Agent Tracing (manual `gen_ai.*` spans).

- Model: `openai/gpt-oss-120b` (open weight) on Groq's free tier, official `groq` client.
- Harness: a plain Python loop (`factchecker/agent.py`), no agent framework.
- Read only: the zip is read in memory, nothing is extracted or modified.

**It is a helper, not a judge.** On our five packs 14 of 93 verdicts had no measurement behind them (see below).

## Setup (Windows, PowerShell)

    python -m venv .venv
    .\.venv\Scripts\python -m pip install -r requirements.txt

`GROQ_API_KEY` is read from the environment, else from `..\..\.env` (override with `FACTCHECK_ENV_FILE`).

## Run

    .\.venv\Scripts\python run.py --version v4 vfx parallax psx ui sfx_scifi
    .\.venv\Scripts\python run.py --listing C:\path\LISTING.md --zip C:\path\pack.zip

Labels are defined in `listings.json` (paths relative to the parent folder).

### With Sentry

Create a Python project in Sentry, then:

    $env:SENTRY_DSN = "<DSN from the project settings>"
    .\.venv\Scripts\python run.py --version v4 vfx parallax psx ui sfx_scifi
    .\.venv\Scripts\python run.py --version v1 parallax        # the failing first draft, for the "before" trace
    .\.venv\Scripts\python run.py --version v2 parallax sfx_scifi   # the false "false" and the rejected forced call
    .\.venv\Scripts\python run.py --version v3 parallax            # the fixed seam test
    Remove-Item Env:SENTRY_DSN

This is about 55 model calls. The model does not repeat itself exactly, so a rerun may not show the same failure.
Then open Explore > Agents (and Conversations; each run is one conversation). Without `SENTRY_DSN` the same spans are
built by the SDK and written only to `runs\<run id>\spans.json`.

Groq's free tier allowed 100 requests per day and 8,000 tokens per minute for this model (seen 2026-12-26). One full
pass over five listings used 30 successful model calls, so budget for about two passes a day.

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

## Measured results (2026-12-26, `python score.py`)

| | v1 | v2 | latest per listing |
|---|---|---|---|
| runs completed | 0/5 | 4/5 | 5/5 |
| verdicts | 0 | 41 | 93 |
| input + output tokens | 61,962 | 86,758 | 87,234 |
| wrong verdicts | n/a | 1 (2%) | 0 (0%) |
| verdicts without measurement | n/a | 7 (17%) | 14 (15%) |
| said cannot_check but could check | n/a | 6 (15%) | 6 (6%) |
| claims not in the listing | n/a | 0 | 2 (2%) |

"Latest" is v4 for four listings and v3 for `ui` (the v4 `ui` run hit the daily request limit). Labels were made by the
AI assistant that built the agent, against plain Python checks; no second reviewer. `skybox_space` and `psx_horror`
were never checked by the agent (daily limit).

The run files behind this table (`runs/`) and our packs are not in the repository, so `score.py` and `ground_truth.py`
only work with your own runs and labels. `analyze.py` works on any run you make. To try it, use `--listing` and `--zip`.

## Known limits

- It can still return `true` without measuring (for example "4x nearest-neighbour" from a file count).
- Different runs extract different claims; a claim that is missing from the report was not checked.
- The tiling test is a heuristic: it compares the wrap-around edge with normal neighbouring pixel steps.
- WAV loop test only; OGG loop points are not tested. Colour count and transparency are not measured by any tool.

## Licence

MIT (`LICENSE`). Dependencies: sentry-sdk (MIT), groq (Apache-2.0), numpy (BSD-3-Clause), Pillow (MIT-CMU).
