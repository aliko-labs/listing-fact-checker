"""Verdict quality from labels.json.
wrong: contradicts the files. unsupported: no tool result backs the verdict. missed: said cannot_check although
the tools could check it. invented: a claim the listing does not make."""
import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETS = {"v2 (4 completed listings)": ["vfx-v2-c262c9", "parallax-v2-508034", "psx-v2-c994db", "ui-v2-675bb7"],
        "latest run per listing (5)": ["vfx-v4-f27cc2", "parallax-v4-adc086", "psx-v4-bb0c81",
                                       "ui-v3-cfcaa1", "sfx_scifi-v4-bf2cd3"]}

labels = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
for name, runs in SETS.items():
    total, c = 0, collections.Counter()
    for r in runs:
        total += len(json.loads((HERE / "runs" / r / "run.json").read_text(encoding="utf-8"))["report"])
        for kind, idx in labels[r].items():
            c[kind] += len(idx)
    print("%-28s verdicts=%d ok=%d " % (name, total, total - sum(c.values())) +
          " ".join("%s=%d (%.0f%%)" % (k, c[k], 100 * c[k] / total) for k in ("wrong", "unsupported", "missed", "invented")))

V1 = sorted(d.name for d in (HERE / "runs").glob("*-v1-*"))
KEYS = ("model_calls", "model_errors", "tool_calls", "tool_errors", "input_tokens", "output_tokens",
        "reasoning_tokens", "latency_s", "rate_limit_wait_s")
for name, runs in {"v1 (5 listings)": V1, **SETS}.items():
    data = [json.loads((HERE / "runs" / r / "run.json").read_text(encoding="utf-8")) for r in runs]
    t = {k: round(sum(d[k] for d in data), 1) for k in KEYS}
    cost = (t["input_tokens"] * 0.33 + t["output_tokens"] * 0.71) / 1e6
    print(name, "completed=%d/%d" % (sum(d["status"] == "ok" for d in data), len(data)), t,
          "list_price_usd=%.3f" % cost)
everything = [json.loads(f.read_text(encoding="utf-8")) for f in (HERE / "runs").glob("*/run.json")]
i, o = sum(d["input_tokens"] for d in everything), sum(d["output_tokens"] for d in everything)
print("all %d runs: in=%d out=%d list_price_usd=%.3f" % (len(everything), i, o, (i * 0.33 + o * 0.71) / 1e6))
