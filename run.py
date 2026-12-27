"""Usage: python run.py [--version v1|v2] [--model M] label [label ...]   (labels: see listings.json)"""
import argparse
import json
import os
import sys
from pathlib import Path

from factchecker import agent, telemetry, tools

HERE = Path(__file__).resolve().parent
PROVIDERS = {"gcp.gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY"),
             "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY")}


def load_key(name):
    """Read one value from the environment or the workspace .env. Never printed or traced."""
    if os.environ.get(name):
        return os.environ[name]
    env = Path(os.environ.get("FACTCHECK_ENV_FILE", HERE.parent.parent / ".env"))
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip("\"'")
    sys.exit(name + " is not set")


def main():
    listings = json.loads((HERE / "listings.json").read_text(encoding="utf-8"))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("labels", nargs="*", help="keys of listings.json")
    p.add_argument("--version", default="v4", choices=sorted(agent.CONFIG))
    p.add_argument("--model", default="gemini-3.1-flash-lite")
    p.add_argument("--listing", help="ad-hoc listing file (with --zip)")
    p.add_argument("--zip", help="ad-hoc download zip (with --listing)")
    args = p.parse_args()
    if args.listing and args.zip:
        listings["adhoc"] = {"listing": args.listing, "zip": args.zip}
        args.labels = ["adhoc"]
    if not args.labels:
        p.error("give at least one label: " + ", ".join(listings))

    import openai
    # both providers speak the OpenAI chat format; the model name picks the endpoint and the key
    base_url, key = PROVIDERS[agent.provider(args.model)]
    client = openai.OpenAI(base_url=base_url, api_key=load_key(key), max_retries=0, timeout=90)
    mode = telemetry.init()
    print("tracing:", mode)
    for label in args.labels:
        item = listings[label]
        base = HERE.parent
        text = (base / item["listing"]).read_text(encoding="utf-8")
        run = agent.Run(client, args.model, args.version, tools.Pack(base / item["zip"], text), label)
        stats = run.execute()
        out = HERE / "runs" / run.run_id
        out.mkdir(parents=True)
        telemetry.drain(out / "spans.json")
        (out / "run.json").write_text(json.dumps({**stats, "report": run.report}, indent=1), encoding="utf-8")
        print("%s %s status=%s claims=%d model_calls=%d tool_calls=%d tool_errors=%d model_errors=%d in=%d out=%d "
              "latency=%.1fs wait=%.0fs" % (label, run.run_id, stats["status"], stats["claims"], stats["model_calls"],
                                            stats["tool_calls"], stats["tool_errors"], stats["model_errors"],
                                            stats["input_tokens"], stats["output_tokens"], stats["latency_s"],
                                            stats["rate_limit_wait_s"]))
        if "fatal" in stats:
            print("  fatal:", stats["fatal"])
        for c in run.report or []:
            print("  [%s] %s -- %s" % (c.get("verdict"), c.get("claim"), str(c.get("evidence"))[:120]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
