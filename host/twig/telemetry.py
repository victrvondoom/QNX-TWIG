"""Tracing with OpenTelemetry GenAI span names (invoke_workflow, invoke_agent,
execute_tool; `gen_ai.*` attributes), stored locally and exportable as
OTLP/JSON, to a file or to any OTLP/HTTP collector
($OTEL_EXPORTER_OTLP_ENDPOINT, e.g. a local Jaeger or Grafana Tempo)."""
from __future__ import annotations

import json
import os
import secrets
import time
import urllib.request

from .store import Store, dumps


class Telemetry:
    def __init__(self, store: Store):
        self.s = store

    @staticmethod
    def new_trace() -> str:
        return secrets.token_hex(16)

    def start(self, name: str, trace: str | None, parent: str | None = None, attrs: dict | None = None) -> str:
        sid = secrets.token_hex(8)
        self.s.x("INSERT INTO spans VALUES (?,?,?,?,?,NULL,?,NULL)",
                 (sid, trace or self.new_trace(), parent, name, time.time_ns(),
                  dumps({k: v for k, v in (attrs or {}).items() if v is not None})))
        return sid

    def end(self, sid: str, status: str = "OK", attrs: dict | None = None) -> None:
        row = self.s.one("SELECT attrs FROM spans WHERE span_id=?", (sid,))
        a = json.loads(row["attrs"]) if row else {}
        a.update({k: v for k, v in (attrs or {}).items() if v is not None})
        self.s.x("UPDATE spans SET end_ns=?, status=?, attrs=? WHERE span_id=?", (time.time_ns(), status, dumps(a), sid))

    def spans(self, trace: str) -> list[dict]:
        return [{**r, "attrs": json.loads(r["attrs"])} for r in
                self.s.q("SELECT * FROM spans WHERE trace_id=? ORDER BY start_ns", (trace,))]

    def otlp(self, trace: str) -> dict:
        def val(v):
            if isinstance(v, bool):
                return {"boolValue": v}
            if isinstance(v, int):
                return {"intValue": str(v)}
            if isinstance(v, float):
                return {"doubleValue": v}
            return {"stringValue": v if isinstance(v, str) else dumps(v)}
        spans = [{"traceId": s["trace_id"], "spanId": s["span_id"], "parentSpanId": s["parent"] or "",
                  "name": s["name"], "kind": 1, "startTimeUnixNano": str(s["start_ns"]),
                  "endTimeUnixNano": str(s["end_ns"] or s["start_ns"]),
                  "attributes": [{"key": k, "value": val(v)} for k, v in s["attrs"].items()],
                  "status": {"code": 2 if s["status"] == "ERROR" else 1}} for s in self.spans(trace)]
        return {"resourceSpans": [{"resource": {"attributes": [
            {"key": "service.name", "value": {"stringValue": "qnx-twig"}}]},
            "scopeSpans": [{"scope": {"name": "twig"}, "spans": spans}]}]}

    def export(self, trace: str, path: str | None = None) -> dict:
        body = self.otlp(trace)
        ep = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        out = {"spans": len(body["resourceSpans"][0]["scopeSpans"][0]["spans"])}
        if path:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(body, f)
            out["file"] = path
        if ep:
            req = urllib.request.Request(ep.rstrip("/") + "/v1/traces", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                out["collector_status"] = r.status
        return out
