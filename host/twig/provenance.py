"""Build and evidence provenance manifest: hashes, toolchain, git state, licences, SPDX-style SBOM (lite)."""
from __future__ import annotations
import hashlib, json, os, platform, shutil, subprocess, sys, time

BUNDLED = [{"name": "three.js", "version": "0.160.0", "license": "MIT", "path": "host/twig/web/three.module.min.js"}]


def sha256_file(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _run(*a, cwd=None):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=20, cwd=cwd)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def manifest(root: str, artifacts: list[str], target: dict | None = None) -> dict:
    """target: {"platform": "qnx"|"linux-sim"|..., "arch":..., "qnx_version":...} describes where results were COLLECTED."""
    files = []
    for a in artifacts:
        p = os.path.join(root, a)
        files.append({"path": a, "sha256": sha256_file(p), "bytes": os.path.getsize(p)} if os.path.isfile(p) else {"path": a, "missing": True})
    qcc = shutil.which("qcc")
    m = {"schema": 1, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
         "source": {"commit": _run("git", "rev-parse", "HEAD", cwd=root), "dirty": bool(_run("git", "status", "--porcelain", cwd=root)),
                    "licence": "Apache-2.0"},
         "toolchain": {"python": sys.version.split()[0], "host": platform.platform(), "gcc": (_run("gcc", "--version") or "").split("\n")[0] or None,
                       "qcc": (_run(qcc, "-V") if qcc else None) or ("not installed" if not qcc else "present"), "QNX_TARGET": os.environ.get("QNX_TARGET")},
         "target": target or {"platform": "unspecified"}, "artifacts": files, "bundled_components": BUNDLED,
         "claims": {"qnx_target_evidence": bool(target and target.get("platform") == "qnx"), "hardware_attestation": False}}
    m["manifest_sha256"] = hashlib.sha256(json.dumps({k: v for k, v in m.items() if k != "created"}, sort_keys=True).encode()).hexdigest()
    return m


def spdx(m: dict, name: str = "qnx-twig") -> dict:
    pk = [{"SPDXID": "SPDXRef-Root", "name": name, "licenseConcluded": "Apache-2.0", "downloadLocation": "NOASSERTION"}]
    pk += [{"SPDXID": f"SPDXRef-{c['name'].replace('.', '')}", "name": c["name"], "versionInfo": c["version"], "licenseConcluded": c["license"],
            "downloadLocation": "NOASSERTION"} for c in m["bundled_components"]]
    return {"spdxVersion": "SPDX-2.3", "dataLicense": "CC0-1.0", "SPDXID": "SPDXRef-DOCUMENT", "name": name, "packages": pk,
            "files": [{"fileName": a["path"], "checksums": [{"algorithm": "SHA256", "checksumValue": a["sha256"]}]} for a in m["artifacts"] if "sha256" in a]}


def verify_manifest(root: str, m: dict) -> list[str]:
    bad = []
    for a in m["artifacts"]:
        p = os.path.join(root, a["path"])
        if a.get("missing") or not os.path.isfile(p):
            bad.append(f"{a['path']}: missing")
        elif sha256_file(p) != a["sha256"]:
            bad.append(f"{a['path']}: hash mismatch")
    return bad
