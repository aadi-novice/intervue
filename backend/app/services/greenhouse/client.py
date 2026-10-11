"""
Greenhouse Harvest v3 HTTP client (httpx only).

Auth: OAuth 2.0 client credentials (Harvest v1/v2 and their API keys were retired on
2026-08-31). POST https://auth.greenhouse.io/token with HTTP Basic (client id/secret) returns a
short-lived bearer token. Data lives under https://harvest.greenhouse.io/v3.

Safety: the API hosts are fixed. The bearer token is only ever sent to those two hosts, and
pagination links are followed only when they point back at harvest.greenhouse.io over https.
Attachment downloads (signed, possibly redirected to object storage) never carry the token and
are validated hop by hop with the shared SSRF guard.
"""

import time
from collections.abc import Iterator
from urllib.parse import urlparse

import httpx

from app.core.errors import DomainError, Invalid
from app.core.ssrf import validate_outbound_url

AUTH_HOST = "auth.greenhouse.io"
API_HOST = "harvest.greenhouse.io"
TOKEN_URL = f"https://{AUTH_HOST}/token"
API_BASE = f"https://{API_HOST}/v3"
MAX_RETRIES = 5
MAX_WAIT_SECONDS = 60
DEFAULT_WAIT_SECONDS = 5
MAX_REDIRECTS = 3
MAX_PAGES = 400  # hard stop against a misbehaving cursor loop


class GreenhouseError(DomainError):
    status, code = 502, "greenhouse_error"


class GreenhouseAuthError(GreenhouseError):
    status, code = 422, "greenhouse_auth_failed"


class DownloadTooLarge(GreenhouseError):
    code = "attachment_too_large"


def _retry_after(r: httpx.Response) -> float:
    raw = r.headers.get("retry-after", "")
    try:
        return min(max(float(raw), 0.0), MAX_WAIT_SECONDS)
    except ValueError:
        return DEFAULT_WAIT_SECONDS


class GreenhouseClient:
    def __init__(self, client_id: str, client_secret: str, sub: str | None = None,
                 http: httpx.Client | None = None):
        self._id, self._secret, self._sub = client_id, client_secret, sub
        self._own = http is None
        self.http = http or httpx.Client(timeout=30, follow_redirects=False)
        self._token: str | None = None

    def close(self) -> None:
        if self._own:
            self.http.close()

    # -- auth ------------------------------------------------------------------
    def _fetch_token(self) -> str:
        data = {"grant_type": "client_credentials"}
        if self._sub:
            data["sub"] = self._sub
        for attempt in range(MAX_RETRIES + 1):
            try:
                r = self.http.post(TOKEN_URL, data=data, auth=(self._id, self._secret))
            except httpx.HTTPError as e:
                raise GreenhouseError(f"Could not reach Greenhouse ({type(e).__name__})", "greenhouse_unreachable")
            if r.status_code == 429 and attempt < MAX_RETRIES:
                time.sleep(_retry_after(r))
                continue
            break
        if r.status_code in (400, 401, 403):
            raise GreenhouseAuthError("Greenhouse rejected these credentials")
        if r.status_code != 200:
            raise GreenhouseError(f"Greenhouse token endpoint answered HTTP {r.status_code}")
        try:
            token = r.json()["access_token"]
        except (ValueError, KeyError, TypeError):
            raise GreenhouseError("Unexpected token response from Greenhouse")
        self._token = token
        return token

    # -- requests --------------------------------------------------------------
    def _request(self, method: str, url: str, **kw) -> httpx.Response:
        p = urlparse(url)
        if p.scheme != "https" or p.hostname != API_HOST:
            raise GreenhouseError("Refusing to call a non-Greenhouse host", "unsafe_url")
        refreshed = False
        for attempt in range(MAX_RETRIES + 1):
            token = self._token or self._fetch_token()
            try:
                r = self.http.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kw)
            except httpx.HTTPError as e:
                raise GreenhouseError(f"Could not reach Greenhouse ({type(e).__name__})", "greenhouse_unreachable")
            if r.status_code == 429 and attempt < MAX_RETRIES:
                time.sleep(_retry_after(r))
                continue
            if r.status_code == 401 and not refreshed:
                refreshed, self._token = True, None  # expired token: one fresh attempt
                continue
            if r.status_code in (401, 403):
                raise GreenhouseAuthError(
                    "Greenhouse denied the request: check the credential's Harvest v3 scopes and permissions"
                )
            if r.status_code == 429:
                raise GreenhouseError("Greenhouse rate limit: still throttled after retries", "greenhouse_rate_limited")
            if r.status_code >= 400:
                raise GreenhouseError(f"Greenhouse answered HTTP {r.status_code}")
            return r
        raise GreenhouseError("Greenhouse request failed")  # pragma: no cover

    def pages(self, path: str, params: dict | None = None) -> Iterator[list[dict]]:
        """Cursor pagination: follow `Link: <...>; rel="next"` until it disappears."""
        url, q = f"{API_BASE}{path}", {"per_page": 100, **(params or {})}
        for _ in range(MAX_PAGES):
            r = self._request("GET", url, params=q)
            try:
                rows = r.json()
            except ValueError:
                raise GreenhouseError("Greenhouse returned invalid JSON")
            if not isinstance(rows, list):
                raise GreenhouseError("Unexpected response shape from Greenhouse")
            yield rows
            nxt = r.links.get("next", {}).get("url")
            if not nxt or not rows:
                return
            url, q = nxt, None  # the cursor URL is used verbatim, with no other parameters

    def list(self, path: str, params: dict | None = None, limit: int | None = None) -> list[dict]:
        out: list[dict] = []
        for page in self.pages(path, params):
            out.extend(page)
            if limit and len(out) >= limit:
                return out[:limit]
        return out

    def post_note(self, candidate_id: str, application_id: str, body: str, user_id: str | None) -> None:
        payload: dict = {
            "candidate_id": int(candidate_id), "application_id": int(application_id),
            "body": body, "visibility": "admin_only", "note_type": "NOTE",
        }
        if user_id:
            payload["user_id"] = int(user_id)
        self._request("POST", f"{API_BASE}/notes", json=payload)

    # -- attachments -----------------------------------------------------------
    def download(self, url: str, max_bytes: int) -> bytes:
        """Fetch a signed attachment URL (no credentials sent), capped at `max_bytes`."""
        for _ in range(MAX_REDIRECTS + 1):
            try:
                safe = validate_outbound_url(url)
            except Invalid as e:
                raise GreenhouseError(f"Unsafe attachment URL: {e.detail}", "unsafe_url")
            if urlparse(safe).scheme != "https":
                raise GreenhouseError("Attachment URL must be https", "unsafe_url")
            try:
                with self.http.stream("GET", safe) as r:
                    if r.is_redirect:
                        loc = r.headers.get("location")
                        if not loc:
                            raise GreenhouseError("Bad redirect from attachment host")
                        url = str(httpx.URL(safe).join(loc))
                        continue
                    if r.status_code != 200:
                        raise GreenhouseError(f"Attachment download answered HTTP {r.status_code}")
                    try:
                        if int(r.headers.get("content-length", "0")) > max_bytes:
                            raise DownloadTooLarge("Attachment is larger than the allowed size")
                    except ValueError:
                        pass
                    buf = bytearray()
                    for chunk in r.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise DownloadTooLarge("Attachment is larger than the allowed size")
                    return bytes(buf)
            except httpx.HTTPError as e:
                raise GreenhouseError(f"Attachment download failed ({type(e).__name__})")
        raise GreenhouseError("Too many redirects downloading attachment")
