"""Read span files from runs/ and print what happened. Usage: python analyze.py [run_id_substring] [--spans]"""
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# USD per million tokens, list prices seen 2026-12-26/27 (both providers also have a free tier)
# (input, output, cached input)
PRICES = {"gemini-3.1-flash-lite": (0.25, 1.50, 0.025), "openai/gpt-oss-120b": (0.33, 0.71, 0.33)}


def cost_usd(run_dir):
    """List price of one run, from its chat spans: cached input tokens are cheaper than new ones."""
    run, spans = load(run_dir)
    price_in, price_out, price_cached = PRICES.get(run["model"], (0, 0, 0))
    total = 0.0
    for a in (s["attributes"] for s in spans):
        if a["sentry.op"] == "gen_ai.chat" and "gen_ai.usage.input_tokens" in a:
            cached = a.get("gen_ai.usage.cache_read.input_tokens", 0)
            total += (a["gen_ai.usage.input_tokens"] - cached) * price_in + cached * price_cached
            total += a["gen_ai.usage.output_tokens"] * price_out
    return total / 1e6


def load(run_dir):
    return (json.loads((run_dir / "run.json").read_text(encoding="utf-8")),
            sorted(json.loads((run_dir / "spans.json").read_text(encoding="utf-8")), key=lambda s: s["start_timestamp"]))


def main(argv):
    wanted = [a for a in argv if not a.startswith("--")]
    dirs = sorted((d for d in (HERE / "runs").iterdir() if (d / "run.json").exists()
                   and (not wanted or any(w in d.name for w in wanted))), key=lambda d: d.stat().st_mtime)
    totals = collections.defaultdict(collections.Counter)
    for d in dirs:
        run, spans = load(d)
        by_op = collections.Counter()
        result_chars = collections.Counter()
        for s in spans:
            a = s["attributes"]
            by_op[a["sentry.op"]] += s["end_timestamp"] - s["start_timestamp"]
            if a["sentry.op"] == "gen_ai.execute_tool":
                result_chars[a["gen_ai.tool.name"]] += a.get("app.tool.result_chars", 0)
        print("%-30s %-10s claims=%-3d chat_ok=%d chat_err=%d tools=%d in=%d out=%d reasoning=%d latency=%.1fs" % (
            d.name, run["status"], run["claims"], run["model_calls"], run["model_errors"], run["tool_calls"],
            run["input_tokens"], run["output_tokens"], run["reasoning_tokens"], run["latency_s"]))
        print("   seconds by span op: " + ", ".join("%s=%.1f" % (k.split(".")[-1], v) for k, v in by_op.items()
                                                   if not k.endswith("invoke_agent")))
        print("   tool result chars: " + ", ".join("%s=%d" % kv for kv in result_chars.most_common()))
        if "--spans" in argv:
            t0 = spans[0]["start_timestamp"]
            for s in spans:
                a = s["attributes"]
                print("   %6.1fs %6.2fs %-5s %-28s %s" % (
                    s["start_timestamp"] - t0, s["end_timestamp"] - s["start_timestamp"], s["status"], s["name"],
                    ("in=%s out=%s" % (a["gen_ai.usage.input_tokens"], a["gen_ai.usage.output_tokens"])
                     if "gen_ai.usage.input_tokens" in a else
                     a.get("error.type") or ("%s -> %d chars" % (a.get("gen_ai.tool.call.arguments", "")[:60],
                                                                 a.get("app.tool.result_chars", 0))
                                             if "gen_ai.tool.name" in a else ""))))
        t = totals[run["version"], run["model"]]
        t["runs"] += 1
        t["list_price_usd"] += cost_usd(d)
        t["completed"] += run["status"] == "ok"
        for k in ("claims", "model_calls", "model_errors", "tool_calls", "tool_errors", "input_tokens",
                  "output_tokens", "reasoning_tokens", "latency_s", "rate_limit_wait_s"):
            t[k] += run[k]
    for (version, model), t in totals.items():
        print(version, model, {k: round(v, 4) for k, v in t.items()})


if __name__ == "__main__":
    main(sys.argv[1:])
