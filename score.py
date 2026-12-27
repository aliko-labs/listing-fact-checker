"""Numbers behind the README table: one gemini-3.1-flash-lite run per version and listing.
Verdict quality comes from labels.json. unsupported: no tool result backs the verdict. misread: the claim in the
report is not what the listing says. wrong: contradicts the files."""
import collections
import json
from pathlib import Path

from analyze import cost_usd

HERE = Path(__file__).resolve().parent
MODEL = "gemini-3.1-flash-lite"
TRIAL = {"parallax-v4-f6a235"}  # the first run after the switch, not part of the matrix
KEYS = ("model_calls", "model_errors", "tool_calls", "tool_errors", "input_tokens", "output_tokens", "latency_s",
        "rate_limit_wait_s")

labels = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
runs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((HERE / "runs").glob("*/run.json"))]
runs = [r for r in runs if r["model"] == MODEL and r["run_id"] not in TRIAL]
for version in ("v1", "v2", "v3", "v4"):
    group = [r for r in runs if r["version"] == version]
    t = {k: round(sum(r[k] for r in group), 1) for k in KEYS}
    cost = sum(cost_usd(HERE / "runs" / r["run_id"]) for r in group)
    verdicts = collections.Counter(c["verdict"] for r in group for c in r["report"] or [])
    print(version, "reports=%d/%d" % (sum(r["status"] == "ok" for r in group), len(group)), "verdicts=%d" % sum(verdicts.values()),
          dict(verdicts), "tokens=%d" % (t["input_tokens"] + t["output_tokens"]), t, "list_price_usd=%.4f" % cost)
    if all(r["run_id"] in labels for r in group):
        kinds = collections.Counter({k: 0 for k in ("wrong", "unsupported", "misread")})
        for r in group:
            for kind, idx in labels[r["run_id"]].items():
                kinds[kind] += len(idx)
        print("   labels:", ", ".join("%s=%d (%.0f%%)" % (k, n, 100 * n / sum(verdicts.values())) for k, n in kinds.items()))
