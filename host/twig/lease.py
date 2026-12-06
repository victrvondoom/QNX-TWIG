"""Expiring authorization leases for risky changes (host reference verifier).

A lease binds one action (key=value) to an approver and a validity window, signed with HMAC-SHA256.
Verification fails closed: bad signature, expiry, not-yet-valid, wrong action, replay, clock skew.
The target-side check must use the same rules; this module is the reference and test vector source.
It does NOT enforce anything on a QNX target by itself.
"""
from __future__ import annotations
import hashlib, hmac, json, os, time


def _mac(key: bytes, body: dict) -> str:
    return hmac.new(key, json.dumps(body, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def issue(key: bytes, action: str, setting: str, value, approver: str, ttl_s: float, now: float | None = None) -> dict:
    if not 0 < ttl_s <= 3600:
        raise ValueError("ttl must be within (0, 3600] seconds")
    now = time.time() if now is None else now
    body = {"action": action, "key": setting, "value": value, "approver": approver, "nbf": now, "exp": now + ttl_s, "nonce": os.urandom(8).hex()}
    return {**body, "mac": _mac(key, body)}


def verify(key: bytes, lease: dict, action: str, setting: str, value, now: float | None = None, seen: set | None = None, skew_s: float = 1.0) -> tuple[bool, str]:
    now = time.time() if now is None else now
    try:
        body = {k: lease[k] for k in ("action", "key", "value", "approver", "nbf", "exp", "nonce")}
        mac = lease["mac"]
    except KeyError as e:
        return False, f"malformed lease: missing {e}"
    if not hmac.compare_digest(mac, _mac(key, body)):
        return False, "bad signature"
    if (body["action"], body["key"], body["value"]) != (action, setting, value):
        return False, "lease is for a different action"
    if now > body["exp"]:
        return False, "expired"
    if now + skew_s < body["nbf"]:
        return False, "not yet valid"
    if seen is not None:
        if body["nonce"] in seen:
            return False, "replayed"
        seen.add(body["nonce"])
    return True, "ok"
