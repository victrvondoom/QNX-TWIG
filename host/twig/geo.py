"""Geography for the TWIG Exchange map.

Three kinds of place, kept apart on purpose:

  QNX sites      public locations of QNX / BlackBerry QNX offices and labs,
                 each with the public source that states it (geo/qnx_sites.json).
                 Reference only: TWIG has no connection to them.
  this site      where THIS installation says it is. Set by a person with the
                 'approve' permission; stored and journaled; never guessed.
  declared       where a capsule's publisher says they were, opted into at share
                 time. Part of the sealed capsule (so it cannot be edited in
                 transit) but never verified: the map draws it as declared.

Every coordinate is rounded to 0.1 degree (about 11 km), so nothing finer than
a city ever enters a capsule or the store. The land mask (geo/land.json) is
generated from Natural Earth by scripts/gen-land-mask.js.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import unicodedata
from functools import lru_cache
from urllib.parse import urlparse

GEO_DIR = os.path.join(os.path.dirname(__file__), "geo")
KINDS = ("headquarters", "engineering", "lab", "sales", "support", "office")
PRECISION = 1          # decimal places kept: 0.1 degree, city level
META_KEY = "geo.here"


class GeoError(ValueError):
    """A place that cannot be accepted, with a reason a person can act on."""


def _num(v, lo: float, hi: float, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(str(v).strip())
        except ValueError:
            raise GeoError(f"{name} must be a number") from None
    if v != v or not lo <= v <= hi:                       # NaN or out of range
        raise GeoError(f"{name} must be between {lo:g} and {hi:g}")
    return round(float(v), PRECISION)


def _clean(text: str) -> str:
    """Drop control, format (bidi, zero-width) and other invisible characters,
    and fold all whitespace to single spaces."""
    text = re.sub(r"\s+", " ", text)
    return "".join(c for c in text if unicodedata.category(c)[0] != "C").strip()


def place(raw: dict, scrub=None) -> dict:
    """Validate and normalise {label, lat, lon} to city precision. `scrub`
    cleans the free-text label of paths, hosts, IPs and secrets."""
    if not isinstance(raw, dict):
        raise GeoError("a place is {label, lat, lon}")
    label = raw.get("label")
    if label is not None and not isinstance(label, str):
        raise GeoError("the place name must be text")
    label = _clean(label or "")
    if scrub:
        label = _clean(scrub(label))
    label = label[:60]
    if not label:
        raise GeoError("give the place a name, e.g. a city")
    return {"label": label, "lat": _num(raw.get("lat"), -90, 90, "latitude"),
            "lon": _num(raw.get("lon"), -180, 180, "longitude")}


def is_city_precision(p: dict) -> bool:
    return all(round(p[k], PRECISION) == p[k] for k in ("lat", "lon"))


@lru_cache(maxsize=1)
def land() -> dict:
    with open(os.path.join(GEO_DIR, "land.json"), encoding="utf-8") as f:
        d = json.load(f)
    if d.get("format") != "twig-land-mask" or len(base64.b64decode(d["bits"])) * 8 != d["width"] * d["height"]:
        raise GeoError("geo/land.json is not a twig land mask")
    return d


@lru_cache(maxsize=1)
def sites() -> dict:
    """The sourced QNX site list. Each entry must name its source; an entry
    without one is a bug in the data file, so loading fails loudly."""
    with open(os.path.join(GEO_DIR, "qnx_sites.json"), encoding="utf-8") as f:
        d = json.load(f)
    if d.get("format") != "twig-qnx-sites":
        raise GeoError("geo/qnx_sites.json is not a twig site list")
    out, seen = [], set()
    for s in d.get("sites") or []:
        missing = [k for k in ("name", "city", "country", "kind", "lat", "lon", "source") if not s.get(k) and s.get(k) != 0]
        if missing:
            raise GeoError(f"geo/qnx_sites.json: an entry lacks {', '.join(missing)}")
        p = place({"label": s["name"], "lat": s["lat"], "lon": s["lon"]})
        if s["kind"] not in KINDS:
            raise GeoError(f"site {s['name']!r}: kind must be one of {', '.join(KINDS)}")
        u = urlparse(str(s["source"]))
        if u.scheme != "https" or not u.netloc:
            raise GeoError(f"site {s['name']!r} has no https source")
        sid = s.get("id") or "-".join(f"{s['city']} {s['kind']}".lower().split())
        if sid in seen:
            raise GeoError(f"duplicate site id {sid!r}")
        seen.add(sid)
        out.append({"id": sid, "name": s["name"], "city": s["city"], "country": s["country"], "kind": s["kind"],
                    "lat": p["lat"], "lon": p["lon"], "source": s["source"], "note": s.get("note", "")})
    return {"as_of": d["as_of"], "about": d["about"], "sites": out}


class Geo:
    def __init__(self, store, journal):
        self.s, self.j = store, journal

    def here(self) -> dict | None:
        v = self.s.meta(META_KEY)
        return json.loads(v) if v else None

    def set_here(self, raw: dict, actor: str) -> dict:
        """Set where this installation is: a QNX site id, or {label, lat, lon}."""
        if raw.get("site"):
            s = next((x for x in sites()["sites"] if x["id"] == raw["site"]), None)
            if not s:
                raise GeoError(f"no QNX site {raw['site']!r}")
            p = {"label": s["city"][:60], "lat": s["lat"], "lon": s["lon"], "site": s["id"], "site_name": s["name"]}
        else:
            from .capsule import scrub
            p = place(raw, lambda t: scrub(t, "site", []))
        p.update(set_by=actor, t=time.time())
        self.s.meta(META_KEY, json.dumps(p))
        self.j.append("site_set", actor=actor, subject=p["label"], lat=p["lat"], lon=p["lon"])
        return p

    def clear_here(self, actor: str) -> None:
        if self.s.x("DELETE FROM meta WHERE k=?", (META_KEY,)):
            self.j.append("site_cleared", actor=actor)

    def view(self, cards: list[dict], with_land: bool = False) -> dict:
        """Everything the map draws, from stored data only."""
        st = sites()
        out = {"here": self.here(), "sites": st["sites"], "sites_as_of": st["as_of"], "sites_about": st["about"],
               "capsules": [{k: c.get(k) for k in ("id", "title", "app", "origin", "state", "simulated", "source", "publisher",
                                                    "verdict", "location", "published")} for c in cards]}
        if with_land:
            out["land"] = land()
        return out
