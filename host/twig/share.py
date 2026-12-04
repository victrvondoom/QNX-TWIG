"""Transports for TWIG Exchange capsules.

- `FileProvider`: export to / import from a local file. Always available.
  The file can travel by email, chat, a repository, a USB stick.
- `GistProvider`: publish to / import from GitHub Gists (stdlib urllib).
  Token: $TWIG_GITHUB_TOKEN only (a token with the `gist` scope). A generic
  $GITHUB_TOKEN is ignored on purpose: it is often set for something else.
  Publishing needs a token and an explicit visibility:
    unlisted  a GitHub *secret* gist. It is NOT private: anyone with the link
              can read it, and GitHub does not list or search it.
    public    listed on the account and searchable.
  Importing a public or secret gist needs no token.

Network safety: only https://gist.github.com, https://api.github.com and
https://gist.githubusercontent.com are ever contacted; redirects to any other
host are refused; responses are size-limited; the token is never logged,
returned or written into a capsule (error text is passed through redaction).
A publish counts as done only after GitHub returns the gist AND a read-back
of the stored file has the same digest as the capsule."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from . import capsule as C
from .security import redact

ALLOWED_HOSTS = {"gist.github.com", "api.github.com", "gist.githubusercontent.com"}
API = "https://api.github.com"
GIST_ID = re.compile(r"^[0-9a-f]{20,40}$")
VISIBILITIES = ("unlisted", "public")
UA = "twig-exchange/1"


class ShareError(RuntimeError):
    """A transport failed. `kind` is one of: not_configured, bad_url, auth, rate_limited,
    not_found, unavailable, network, malformed, too_large, verify_failed, refused."""

    def __init__(self, kind: str, message: str):
        self.kind = kind
        super().__init__(redact(message))


# ------------------------------------------------------------------- file --
class FileProvider:
    name = "file"

    @staticmethod
    def default_name(cid: str) -> str:
        return f"{cid}.twig-capsule.json"

    def export(self, text: str, path: str) -> dict:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return {"provider": "file", "path": path, "bytes": len(text.encode())}

    def read(self, path: str) -> bytes:
        if not path.endswith(".json"):
            raise ShareError("refused", "only .json capsule files are accepted")
        try:
            st = os.stat(path)
            if not os.path.isfile(path):
                raise ShareError("refused", f"{os.path.basename(path)} is not a regular file")
            if st.st_size > C.MAX_BYTES:
                raise ShareError("too_large", f"{st.st_size} bytes; the limit is {C.MAX_BYTES}")
            with open(path, "rb") as f:
                return f.read(C.MAX_BYTES + 1)
        except FileNotFoundError:
            raise ShareError("not_found", f"no such file: {os.path.basename(path)}") from None
        except PermissionError:
            raise ShareError("refused", f"cannot read {os.path.basename(path)}: permission denied") from None
        except IsADirectoryError:
            raise ShareError("refused", f"{os.path.basename(path)} is a directory") from None


# ------------------------------------------------------------------- gist --
class _NoForeignRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlparse(newurl)
        if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
            raise ShareError("refused", f"redirect to {u.hostname or newurl[:40]} refused (not a GitHub gist host)")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def gist_id_from_url(url: str) -> str:
    """Accept only gist URLs (or a bare gist id). Anything else, including
    localhost, IP addresses and internal hosts, is refused before any request."""
    url = (url or "").strip()
    if GIST_ID.match(url):
        return url
    u = urllib.parse.urlparse(url)
    if u.scheme != "https":
        raise ShareError("bad_url", "only https gist links are accepted")
    if u.hostname not in ALLOWED_HOSTS or u.port not in (None, 443) or u.username or u.password:
        raise ShareError("bad_url", f"not a GitHub gist link (host {u.hostname!r}); accepted: "
                                    "https://gist.github.com/<user>/<id>")
    parts = [p for p in u.path.split("/") if p]
    if u.hostname == "api.github.com":
        if len(parts) >= 2 and parts[0] == "gists" and GIST_ID.match(parts[1]):
            return parts[1]
    else:
        for p in parts[:3]:
            if GIST_ID.match(p):
                return p
    raise ShareError("bad_url", "could not find a gist id in the link")


class GistProvider:
    name = "github-gist"

    def __init__(self, token: str | None = None, opener=None, timeout: float = 20.0):
        # Only TWIG_GITHUB_TOKEN, deliberately. A generic GITHUB_TOKEN is often present for
        # something else (CI, a dev container); publishing under it would surprise its owner.
        self._token = token if token is not None else os.environ.get("TWIG_GITHUB_TOKEN")
        self.opener = opener or urllib.request.build_opener(_NoForeignRedirect())
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self._token)

    def status(self) -> dict:
        return {"provider": self.name, "can_publish": self.configured, "can_import": True,
                "token_env": "TWIG_GITHUB_TOKEN (scope: gist); a generic GITHUB_TOKEN is ignored",
                "note": "unlisted = GitHub secret gist: not listed, but readable by anyone with the link"}

    def _req(self, method: str, url: str, body: dict | None = None, auth: bool = True) -> tuple[int, dict, bytes]:
        u = urllib.parse.urlparse(url)
        if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
            raise ShareError("refused", f"{u.hostname} is not an allowed gist host")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": UA}
        if auth and self._token:
            headers["Authorization"] = "Bearer " + self._token
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                raw = r.read(C.MAX_BYTES * 2 + 1)
                if len(raw) > C.MAX_BYTES * 2:
                    raise ShareError("too_large", "response too large")
                return r.status, dict(r.headers or {}), raw
        except ShareError:
            raise
        except urllib.error.HTTPError as e:
            hdr = {k.lower(): v for k, v in (e.headers or {}).items()}
            if e.code == 401:
                raise ShareError("auth", "GitHub rejected the token (401): check TWIG_GITHUB_TOKEN and its 'gist' "
                                         "scope") from None
            if e.code in (403, 429) and (hdr.get("x-ratelimit-remaining") == "0" or e.code == 429):
                raise ShareError("rate_limited", "GitHub rate limit reached; try again after "
                                 f"{hdr.get('x-ratelimit-reset', 'a while')} (epoch seconds)") from None
            if e.code == 403:
                raise ShareError("auth", "GitHub refused the request (403): the token may lack the 'gist' scope") from None
            if e.code == 404:
                raise ShareError("not_found", "gist not found (wrong link, deleted, or not visible to you)") from None
            if e.code >= 500:
                raise ShareError("unavailable", f"GitHub is unavailable (HTTP {e.code}); nothing was published") from None
            raise ShareError("refused", f"GitHub answered HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ShareError("network", f"could not reach GitHub ({getattr(e, 'reason', e)}); nothing was sent "
                                        "or received") from None

    def publish(self, text: str, cid: str, visibility: str, description: str = "") -> dict:
        if visibility not in VISIBILITIES:
            raise ShareError("refused", "choose visibility explicitly: 'unlisted' or 'public'")
        if not self.configured:
            raise ShareError("not_configured", "no GitHub token: set TWIG_GITHUB_TOKEN (scope 'gist') to publish, or "
                                               "export the capsule file and send it yourself")
        fname = FileProvider.default_name(cid)
        code, _, raw = self._req("POST", f"{API}/gists", {
            "description": (description or f"TWIG experiment capsule {cid}")[:200],
            "public": visibility == "public", "files": {fname: {"content": text}}})
        try:
            g = json.loads(raw)
            gid, url = g["id"], g["html_url"]
        except (ValueError, KeyError, TypeError):
            raise ShareError("malformed", "GitHub's reply did not describe a gist; treat the publish as failed") from None
        if code != 201 or not GIST_ID.match(str(gid)):
            raise ShareError("malformed", f"unexpected reply (HTTP {code}); treat the publish as failed")
        back, att = self.fetch(gid)
        if C.digest_of(C.parse(back)) != C.digest_of(json.loads(text)):
            raise ShareError("verify_failed", f"gist {gid} was created but its content does not read back identically")
        return {"provider": self.name, "visibility": visibility, "url": url, "gist_id": gid, "owner": att.get("owner"),
                "verified_readback": True,
                "warning": "unlisted: anyone who has this link can read the capsule" if visibility == "unlisted" else
                "public: listed on your GitHub profile and searchable"}

    def fetch(self, url_or_id: str) -> tuple[bytes, dict]:
        gid = gist_id_from_url(url_or_id)
        _, _, raw = self._req("GET", f"{API}/gists/{gid}")
        try:
            g = json.loads(raw)
            files = g["files"]
        except (ValueError, KeyError, TypeError):
            raise ShareError("malformed", "GitHub's reply is not a gist") from None
        if not isinstance(files, dict) or not files:
            raise ShareError("malformed", "the gist has no files")
        names = sorted(files, key=lambda n: (not n.endswith(".twig-capsule.json"), not n.endswith(".json"), n))
        f = files[names[0]]
        if not names[0].endswith(".json"):
            raise ShareError("refused", "the gist has no .json capsule file")
        if (f.get("size") or 0) > C.MAX_BYTES:
            raise ShareError("too_large", f"capsule file is {f.get('size')} bytes; the limit is {C.MAX_BYTES}")
        content = f.get("content")
        if f.get("truncated") or content is None:
            raw_url = str(f.get("raw_url") or "")
            ru = urllib.parse.urlparse(raw_url)
            if ru.scheme != "https" or ru.hostname != "gist.githubusercontent.com":
                raise ShareError("refused", "the gist's raw link is not on gist.githubusercontent.com")
            _, _, body = self._req("GET", raw_url, auth=False)
        else:
            body = content.encode("utf-8")
        owner = (g.get("owner") or {}).get("login")
        att = {"kind": "github-gist", "gist_id": gid, "url": g.get("html_url"), "owner": owner,
               "public": bool(g.get("public")), "updated_at": g.get("updated_at"),
               "attests": "GitHub reports which account owns the gist; that is not proof the measurement is honest"}
        return body, att


def providers() -> dict:
    return {"file": {"provider": "file", "can_publish": True, "can_import": True,
                     "note": "export a .twig-capsule.json and send it by any channel"},
            "github-gist": GistProvider().status()}
