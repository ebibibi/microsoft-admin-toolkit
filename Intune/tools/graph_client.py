"""Microsoft Graph client shared by the deployment tools in this folder.

Reads every page, and retries throttled requests using the Retry-After header.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

GRAPH = "https://graph.microsoft.com/beta"
ATTEMPTS = 6
MAX_WAIT = 300


class Graph:
    def __init__(self, token: str, timeout: int = 120):
        self.token = token
        self.timeout = timeout

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        """`path` is relative to the beta endpoint, or a full Graph URL such as @odata.nextLink."""
        url = path if path.startswith("https://") else f"{GRAPH}/{path}"
        if not url.startswith("https://graph.microsoft.com/"):
            raise ValueError("refusing to send the token outside Microsoft Graph")
        # A throttled request was not processed, so any method can be repeated. After 503 and 504
        # a write may have been processed, so only reads are repeated.
        retryable = {429, 503, 504} if method == "GET" else {429}
        for attempt in range(1, ATTEMPTS + 1):
            req = urllib.request.Request(
                url,
                method=method,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as res:
                    raw = res.read()
                return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as err:
                wait = retry_after(err, attempt)
                if err.code not in retryable or attempt == ATTEMPTS or wait > MAX_WAIT:
                    detail = err.read().decode(errors="replace")[:500]
                    raise RuntimeError(f"{method} {path} -> {err.code}: {detail}") from err
                print(f"{method} -> {err.code}, retrying in {wait} s", file=sys.stderr)
                time.sleep(wait)
        raise AssertionError("unreachable")

    def get_all(self, path: str) -> list[dict]:
        items: list[dict] = []
        while path:
            page = self.call("GET", path)
            items += page["value"]
            path = page.get("@odata.nextLink")
        return items

    def show_replaced_assignments(self, path: str) -> None:
        """The assign action replaces every existing assignment, so print them first."""
        for old in self.get_all(f"{path}/assignments"):
            print(f"replacing assignment: {json.dumps(old, ensure_ascii=False)}")


def retry_after(err: urllib.error.HTTPError, attempt: int) -> int:
    value = err.headers.get("Retry-After", "") if err.headers else ""
    return int(value) if value.isdigit() else 2 ** attempt
