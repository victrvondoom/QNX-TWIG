"""Flagsmith fleet integration.

Flagsmith holds the *desired* fleet configuration (per environment, per
device identity, with segments and percentage splits). `sync()` pulls the
values for one device and asks the device's twigd to apply them. twigd stays
authoritative: values outside the declared schema, or latched after a
guardrail trip, are refused on the target and reported back here.

Convention: Flagsmith feature `qnx_<twig key>` maps to Twig flag `<twig key>`
(prefix configurable). A feature with no value uses its enabled state as a
boolean. Credentials: FLAGSMITH_ENVIRONMENT_KEY (client-side SDK key) for
flags; FLAGSMITH_API_KEY (organisation API key) only for admin lookups.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .target import Target, TwigError, resolve_value

DEFAULT_URL = "https://api.flagsmith.com/api/v1"


class FlagsmithError(RuntimeError):
    pass


class Flagsmith:
    def __init__(self, env_key: str | None = None, base_url: str | None = None, timeout: float = 20.0):
        self.env_key = env_key or os.environ.get("FLAGSMITH_ENVIRONMENT_KEY", "")
        self.base = (base_url or os.environ.get("FLAGSMITH_API_URL", DEFAULT_URL)).rstrip("/")
        self.timeout = timeout

    def _req(self, path: str, headers: dict, body: dict | None = None):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode() if body is not None else None,
                                     {"Accept": "application/json", "Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise FlagsmithError(f"Flagsmith HTTP {e.code} on {path}: {e.read()[:200]!r}") from None
        except urllib.error.URLError as e:
            raise FlagsmithError(f"Flagsmith unreachable: {e}") from None

    def _sdk(self, path: str, body: dict | None = None):
        if not self.env_key:
            raise FlagsmithError("FLAGSMITH_ENVIRONMENT_KEY not set")
        return self._req(path, {"X-Environment-Key": self.env_key}, body)

    def _admin(self, path: str):
        key = os.environ.get("FLAGSMITH_API_KEY")
        return self._req(path, {"Authorization": f"Api-Key {key}"} if key else {})

    # ---- SDK (environment key) ----
    def flags(self, identity: str | None = None) -> list[dict]:
        if identity:
            return self._sdk("/identities/?identifier=" + urllib.parse.quote(identity)).get("flags", [])
        return self._sdk("/flags/")

    def set_traits(self, identity: str, traits: dict) -> None:
        self._sdk("/identities/", {"identifier": identity,
                                   "traits": [{"trait_key": k, "trait_value": v} for k, v in traits.items()]})

    # ---- admin (organisation API key) ----
    def environment_key(self, project_id: int, name: str) -> str:
        data = self._admin(f"/environments/?project={int(project_id)}")
        for e in data.get("results", data):
            if e.get("name", "").lower() == name.lower():
                return e["api_key"]
        raise FlagsmithError(f"no environment named {name!r} in project {project_id}")


def desired_values(flags: list[dict], prefix: str = "qnx_") -> dict[str, object]:
    out = {}
    for f in flags:
        name = (f.get("feature") or {}).get("name", "")
        if not name.startswith(prefix):
            continue
        v = f.get("feature_state_value")
        out[name[len(prefix):]] = f.get("enabled", False) if v in (None, "") else v
    return out


@dataclass
class SyncReport:
    applied: list[dict] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    refused: list[dict] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"applied": self.applied, "unchanged": self.unchanged,
                "refused": self.refused, "unknown": self.unknown}


def sync(fs: Flagsmith, target: Target, identity: str | None = None, prefix: str = "qnx_",
         dry_run: bool = False, report_latches: bool = False) -> SyncReport:
    want = desired_values(fs.flags(identity), prefix)
    cat = {f["key"]: f for f in target.flags().get("flags", [])}
    rep = SyncReport()
    for key, value in sorted(want.items()):
        flag = cat.get(key)
        if not flag:
            rep.unknown.append(key)
            continue
        v = resolve_value(flag, value)
        if v is None:
            rep.refused.append({"key": key, "value": value, "reasons": ["outside declared schema (host check)"]})
            continue
        if v == flag["value"]:
            rep.unchanged.append(key)
            continue
        if dry_run:
            rep.applied.append({"key": key, "from": flag["value"], "to": v, "dry_run": True})
            continue
        try:
            r = target.set(key, v)
            rep.applied.append({"key": key, "from": flag["value"], "to": v, "gen": r.get("gen")})
        except TwigError as e:
            rep.refused.append({"key": key, "value": value, "reasons": e.reasons})
    if report_latches and identity and rep.refused:
        # Feed refusals back so Flagsmith segments can exclude this device.
        fs.set_traits(identity, {f"twig_refused_{r['key']}": str(r["value"]) for r in rep.refused})
    return rep
