"""Sentry Agent Tracing setup: scrubbing, local span copy, offline mode without a DSN."""
import json
import os
import re

import sentry_sdk
from sentry_sdk.transport import Transport

_SPANS = []
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}")
_USERDIR = re.compile(r"(?i)([a-z]:)?[\\/]+(users|home)[\\/]+[^\\/\"'\s]+")
_SECRET = re.compile(r"\b(gsk_|sk-|AIza|AQ\.|sntrys_|org_)[A-Za-z0-9_\-]{10,}")


def scrub(text):
    text = _EMAIL.sub("[email]", text)
    text = _USERDIR.sub("[userdir]", text)
    return _SECRET.sub("[secret]", text)


def _before_send_span(span, hint):
    attrs = span.get("attributes") or {}
    for key, value in list(attrs.items()):
        if isinstance(value, str):
            attrs[key] = scrub(value)
    attrs.pop("process.command_args", None)
    span["name"] = scrub(span.get("name", ""))
    _SPANS.append(span)
    return span


class _Discard(Transport):
    """Offline mode: spans are built by the SDK as usual, nothing leaves the machine."""

    def capture_envelope(self, envelope):
        pass


def init():
    """Return 'sentry' when SENTRY_DSN is set, else 'local'."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    options = dict(
        dsn=dsn or "https://offline@localhost/1",
        traces_sample_rate=1.0,
        default_integrations=False,
        auto_enabling_integrations=False,
        data_collection={"user_info": False},
        server_name="factchecker",
        release="0.2",
        before_send_span=_before_send_span,
    )
    if not dsn:
        options["transport"] = _Discard()
    sentry_sdk.init(**options)
    return "sentry" if dsn else "local"


def span(name, op, **attributes):
    attrs = {"sentry.op": op}
    attrs.update({k.replace("__", "."): v for k, v in attributes.items() if v is not None})
    return sentry_sdk.traces.start_span(name=name, attributes=attrs)


def drain(path):
    """Write the spans finished since the last drain to a JSON file and return them."""
    sentry_sdk.flush(timeout=10)
    spans = [{k: v for k, v in s.items() if k != "_segment_span"} for s in _SPANS]
    _SPANS.clear()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(spans, f, indent=1, default=str)
    return spans
