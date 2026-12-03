"""Minimal JSON Schema (2020-12 subset) validator for skill inputs/outputs
and generated-UI components: type, properties, required,
additionalProperties, enum, minimum, maximum, minLength, maxLength, pattern,
items, maxItems."""
from __future__ import annotations

import re

_T = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(v, t: str) -> bool:
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _T[t])


def errors(v, s: dict, path: str = "$") -> list[str]:
    out: list[str] = []
    if not s:
        return out
    t = s.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        if not any(_is(v, x) for x in ts):
            return [f"{path}: expected {'/'.join(ts)}, got {type(v).__name__}"]
    if "enum" in s and v not in s["enum"]:
        out.append(f"{path}: must be one of {s['enum']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]:
            out.append(f"{path}: below minimum {s['minimum']}")
        if "maximum" in s and v > s["maximum"]:
            out.append(f"{path}: above maximum {s['maximum']}")
    if isinstance(v, str):
        if len(v) < s.get("minLength", 0):
            out.append(f"{path}: shorter than {s['minLength']}")
        if "maxLength" in s and len(v) > s["maxLength"]:
            out.append(f"{path}: longer than {s['maxLength']}")
        if "pattern" in s and not re.search(s["pattern"], v):
            out.append(f"{path}: does not match {s['pattern']}")
    if isinstance(v, dict):
        props = s.get("properties", {})
        for k in s.get("required", []):
            if k not in v:
                out.append(f"{path}.{k}: required")
        for k, x in v.items():
            if k in props:
                out += errors(x, props[k], f"{path}.{k}")
            elif s.get("additionalProperties") is False:
                out.append(f"{path}.{k}: not allowed")
            elif isinstance(s.get("additionalProperties"), dict):
                out += errors(x, s["additionalProperties"], f"{path}.{k}")
    if isinstance(v, list):
        if "maxItems" in s and len(v) > s["maxItems"]:
            out.append(f"{path}: more than {s['maxItems']} items")
        if "items" in s:
            for i, x in enumerate(v):
                out += errors(x, s["items"], f"{path}[{i}]")
    return out


def obj(required: list[str] | None = None, extra: bool = False, **props) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": extra}


STR = {"type": "string", "maxLength": 2000}
KEY = {"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,23}$"}
DEVICE = {"type": "string", "pattern": r"^[A-Za-z0-9._-]{1,64}$"}
VALUE = {"type": ["string", "integer"]}
ANY = {}
