"""The agent loop, instrumented with Sentry Agent Tracing spans (manual instrumentation)."""
import json
import re
import time
import uuid

import openai
import sentry_sdk

from . import telemetry, tools

AGENT = "listing-fact-checker"

V1_SYSTEM = (
    "You fact-check a digital product listing against its download zip. Extract every checkable claim "
    "(counts, sizes, formats, tileable, loops, sample rate, licence file and so on), check each with the tools, "
    "then call submit_report with a verdict (true, false, cannot_check) and evidence for each claim.")

V2_SYSTEM = (
    "You fact-check the listing of a digital product against its download zip. Extract every checkable claim "
    "about the files (counts per category, total counts, pixel sizes, formats, transparency, tiling, loops, "
    "sample rate, bit depth, channels, download size, licence file) and verify each with a tool. Steps: "
    "1) list_files once for the folder tree. 2) Check many claims per call: tools take a list of globs, and you "
    "may call several tools at once. 3) call submit_report.\n"
    "Rules: a verdict of true or false needs a tool number that directly shows it; put that number in evidence. "
    "If no tool can measure it (how it was made, engine compatibility, visual style, licence terms vs. an engine) "
    "use cannot_check. 'Tiles on both axes' needs left_right and top_bottom; 'loops left to right' needs only "
    "left_right. Skip prices and store images.")


V3_SYSTEM = V2_SYSTEM + (
    "\nReport one entry per claim: every bullet or sentence with its own number or property is a separate "
    "claim, so a detailed listing has 12 or more. Evidence is a short sentence with the tool name and the value "
    "it returned, e.g. 'count_files */01_brick/*: 11'. A bare number is not evidence. Statements about the "
    "seller's own testing or process are cannot_check.")


def buyer_text(listing):
    """Drop what a buyer never reads and the Gumroad copy of the same text."""
    text = listing.split("\n## Gumroad")[0]
    drop = ("**Price", "**Why", "**Cover", "**Classification", "**Genre")
    return "\n".join(line for line in text.splitlines() if not line.startswith(drop))


CONFIG = {
    "v1": dict(system=V1_SYSTEM, tools=tools.V1_TOOLS, max_steps=10, max_out=2000, effort="medium",
               time_limit=600, force_report=False, retry_bad_call=False, listing=str),
    "v2": dict(system=V2_SYSTEM, tools=tools.V2_TOOLS, max_steps=9, report_by_step=7, max_out=2500, effort="low",
               time_limit=420, force_report=True, retry_bad_call=True, listing=buyer_text),
    "v3": dict(system=V3_SYSTEM, tools=tools.V3_TOOLS, max_steps=10, report_by_step=7, max_out=2500, effort="low",
               time_limit=420, force_report=True, retry_bad_call=True, listing=buyer_text, soft_force=True),
    # v4: same prompt and tools as v3; the report step only nudges (all tools stay declared), more steps
    "v4": dict(system=V3_SYSTEM, tools=tools.V3_TOOLS, max_steps=13, report_by_step=9, max_out=2500, effort="low",
               time_limit=420, force_report=True, retry_bad_call=True, listing=buyer_text, nudge=True),
}


def _messages_attr(messages):
    return json.dumps([{"role": m["role"], "parts": [{"type": "text", "content": str(m.get("content") or "")[:2000]}]
                        + [{"type": "tool_call", "id": c["id"], "name": c["function"]["name"],
                            "arguments": c["function"]["arguments"]} for c in m.get("tool_calls", [])]}
                       for m in messages])


def provider(model):
    return "gcp.gemini" if model.startswith("gemini") else "groq"


def _error_body(body):
    """Both providers return {"error": {...}}; Gemini sometimes wraps it in a list, and openai may unwrap it."""
    if isinstance(body, list):
        body = body[0] if body else {}
    if not isinstance(body, dict):
        return {}
    return body["error"] if isinstance(body.get("error"), dict) else body


def _retry_after(error, message):
    """Seconds to wait: the header when there is one (Groq), else 'retry in 12.3s' in the text (Gemini)."""
    value = error.response.headers.get("retry-after")
    found = re.search(r"retry in ([0-9.]+)s", message)
    return float(value or (found and found[1]) or 20) + 1


class Run:
    def __init__(self, client, model, version, pack, label):
        self.client, self.model, self.version, self.pack = client, model, version, pack
        self.cfg = CONFIG[version]
        self.run_id = "%s-%s-%s" % (label, version, uuid.uuid4().hex[:6])
        self.label = label
        self.stats = dict(run_id=self.run_id, label=label, version=version, model=model, model_calls=0,
                          tool_calls=0, tool_errors=0, model_errors=0, input_tokens=0, output_tokens=0,
                          cached_tokens=0, reasoning_tokens=0, rate_limit_wait_s=0.0, errors=[], status="incomplete")
        self.report = None

    def _wait(self, seconds, why):
        with telemetry.span("wait rate_limit", "app.rate_limit_wait", app__wait__reason=why,
                            app__wait__seconds=seconds):
            time.sleep(seconds)
        self.stats["rate_limit_wait_s"] += seconds

    def chat(self, messages, schemas, step, tool_choice):
        cfg = self.cfg
        for attempt in range(6):
            error = None
            with telemetry.span(
                    "chat " + self.model, "gen_ai.chat", gen_ai__operation__name="chat",
                    gen_ai__provider__name=provider(self.model), gen_ai__request__model=self.model,
                    gen_ai__agent__name=AGENT, gen_ai__request__max_tokens=cfg["max_out"],
                    gen_ai__request__temperature=0.0, gen_ai__request__reasoning__level=cfg["effort"],
                    gen_ai__input__messages=_messages_attr(messages),
                    gen_ai__tool__definitions=json.dumps([s["function"] for s in schemas]),
                    app__step=step, app__attempt=attempt) as span:
                try:
                    r = self.client.chat.completions.create(
                        model=self.model, messages=messages, tools=schemas, tool_choice=tool_choice,
                        temperature=0.0, max_completion_tokens=cfg["max_out"], reasoning_effort=cfg["effort"])
                except openai.APIStatusError as e:
                    body = _error_body(e.body)
                    code = body.get("code") or str(e.status_code)
                    error = (e, e.status_code, code, str(body.get("message") or e)[:600])
                    span.status = "error"
                    span.set_attribute("error.type", str(code))
                    span.set_attribute("http.response.status_code", e.status_code)
                    span.set_attribute("app.error.message", telemetry.scrub(error[3]))
                except openai.APIConnectionError as e:
                    error = (e, 0, "connection_error", str(e)[:300])
                    span.status = "error"
                    span.set_attribute("error.type", "connection_error")
                else:
                    self.stats["model_calls"] += 1
                    u, choice = r.usage, r.choices[0]
                    details = getattr(u, "completion_tokens_details", None)
                    reasoning = getattr(details, "reasoning_tokens", 0) or 0
                    cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
                    self.stats["input_tokens"] += u.prompt_tokens
                    self.stats["output_tokens"] += u.completion_tokens
                    self.stats["cached_tokens"] += cached
                    self.stats["reasoning_tokens"] += reasoning
                    out = choice.message.model_dump(exclude_none=True)
                    for key, value in {
                        "gen_ai.response.model": r.model, "gen_ai.response.id": r.id,
                        "gen_ai.response.finish_reasons": json.dumps([choice.finish_reason]),
                        "gen_ai.usage.input_tokens": u.prompt_tokens,
                        "gen_ai.usage.cache_read.input_tokens": cached,
                        "gen_ai.usage.output_tokens": u.completion_tokens,
                        "gen_ai.usage.reasoning.output_tokens": reasoning,
                        "gen_ai.usage.total_tokens": u.total_tokens,
                        "gen_ai.output.messages": _messages_attr([out]),
                    }.items():
                        span.set_attribute(key, value)
                    return choice.message
            e, status, code, message = error
            self.stats["model_errors"] += 1
            self.stats["errors"].append({"step": step, "status": status, "code": code, "message": telemetry.scrub(message)})
            if status == 429 and attempt < 5:
                wait = _retry_after(e, message)
                if wait > 120 or "PerDay" in str(e.body):
                    raise RuntimeError("daily limit reached: " + message)
                self._wait(wait, "429")
            elif status in (0, 500, 503) and cfg["retry_bad_call"] and attempt < 2:
                self._wait(3.0, str(code))
            elif code == "tool_use_failed" and cfg["retry_bad_call"] and attempt < 2:
                continue
            else:
                raise e
        raise RuntimeError("retries exhausted")

    def tool(self, call):
        name, raw = call.function.name, call.function.arguments or "{}"
        with telemetry.span("execute_tool " + name, "gen_ai.execute_tool", gen_ai__operation__name="execute_tool",
                            gen_ai__tool__name=name, gen_ai__agent__name=AGENT,
                            gen_ai__tool__call__arguments=raw[:4000]) as span:
            self.stats["tool_calls"] += 1
            try:
                func = self.cfg["tools"][name][0]
                result = tools.dumps(func(self.pack, **json.loads(raw)))
            except Exception as e:  # reported back to the model, and visible in the trace
                self.stats["tool_errors"] += 1
                span.status = "error"
                span.set_attribute("error.type", type(e).__name__)
                result = tools.dumps({"error": "%s: %s" % (type(e).__name__, str(e)[:200])})
                self.stats["errors"].append({"tool": name, "args": raw[:200], "error": result[:250]})
            span.set_attribute("gen_ai.tool.call.result", result[:4000])
            span.set_attribute("app.tool.result_chars", len(result))
        return result

    def user_prompt(self):
        return "Fact-check this listing against the download zip.\n\n<listing>\n%s\n</listing>" % self.cfg["listing"](self.pack.listing)

    def loop(self):
        cfg = self.cfg
        schemas = [s for _, s in cfg["tools"].values()] + [tools.REPORT_SCHEMA]
        messages = [{"role": "system", "content": cfg["system"]}, {"role": "user", "content": self.user_prompt()}]
        start = time.monotonic()
        for step in range(cfg["max_steps"]):
            if time.monotonic() - start > cfg["time_limit"]:
                self.stats["status"] = "time_limit"
                return
            last = step == cfg["max_steps"] - 1
            choice = "auto"
            if cfg["force_report"] and (last or step >= cfg["report_by_step"]):
                if cfg.get("nudge"):
                    messages.append({"role": "user", "content": "Steps are running out: call submit_report now; "
                                     "mark anything you did not measure as cannot_check."})
                elif cfg.get("soft_force"):
                    schemas = [tools.REPORT_SCHEMA]
                    messages.append({"role": "user", "content": "No more checks. Call submit_report now; mark "
                                     "anything you did not measure as cannot_check."})
                else:
                    choice = {"type": "function", "function": {"name": "submit_report"}}
            msg = self.chat(messages, schemas, step, choice)
            entry = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                entry["tool_calls"] = [c.model_dump(exclude_none=True) for c in msg.tool_calls]
            messages.append(entry)
            if not msg.tool_calls:
                messages.append({"role": "user", "content": "Call submit_report with your findings."})
                continue
            for call in msg.tool_calls:
                if call.function.name == "submit_report":
                    try:
                        self.report = json.loads(call.function.arguments)["claims"]
                        self.stats["status"] = "ok"
                        return
                    except (ValueError, KeyError):
                        result = '{"error":"claims must be a JSON array"}'
                else:
                    result = self.tool(call)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        self.stats["status"] = "step_limit"

    def execute(self):
        start = time.monotonic()
        with sentry_sdk.new_scope() as scope:
            sentry_sdk.traces.new_trace()
            scope.set_attribute("gen_ai.conversation.id", self.run_id)
            with telemetry.span("invoke_agent " + AGENT, "gen_ai.invoke_agent", gen_ai__operation__name="invoke_agent",
                                gen_ai__agent__name=AGENT, gen_ai__request__model=self.model,
                                gen_ai__conversation__id=self.run_id, app__agent__version=self.version,
                                app__listing=self.label) as span:
                try:
                    self.loop()
                except Exception as e:
                    self.stats["status"] = "error"
                    self.stats["fatal"] = telemetry.scrub("%s: %s" % (type(e).__name__, str(e)[:400]))
                    span.status = "error"
                    span.set_attribute("error.type", type(e).__name__)
                s = self.stats
                s["latency_s"] = round(time.monotonic() - start, 2)
                s["claims"] = len(self.report or [])
                span.set_attribute("gen_ai.usage.input_tokens", s["input_tokens"])
                span.set_attribute("gen_ai.usage.output_tokens", s["output_tokens"])
                span.set_attribute("gen_ai.usage.reasoning.output_tokens", s["reasoning_tokens"])
                span.set_attribute("gen_ai.usage.total_tokens", s["input_tokens"] + s["output_tokens"])
                span.set_attribute("app.run.status", s["status"])
                span.set_attribute("app.run.claims", s["claims"])
                for verdict in ("true", "false", "cannot_check"):
                    span.set_attribute("app.run.verdict." + verdict,
                                       sum(c.get("verdict") == verdict for c in self.report or []))
        return self.stats
