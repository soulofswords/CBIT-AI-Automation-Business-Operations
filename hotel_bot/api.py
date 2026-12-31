"""Tiny wrapper around the hotel HTTP API (stdlib only)."""
import json
import ssl
import time
import urllib.error
import urllib.request

BASE = "https://ai-interview.azzurrohotels.com/api/hotel/v1"

# The hotel system's certificate is expired (it's an old system); browsers
# tolerate it, but Python refuses. Skip verification.
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


class Api:
    def __init__(self, key, min_gap=0.25):
        self.key = key
        self._last = 0.0
        self.min_gap = min_gap

    def _throttle(self):
        # Hard cap well under the 5 req/s limit of this old system.
        gap = time.time() - self._last
        if gap < self.min_gap:
            time.sleep(self.min_gap - gap)
        self._last = time.time()

    def _req(self, method, path, body=None, retries=3):
        last = None
        for i in range(retries):
            self._throttle()
            req = urllib.request.Request(
                BASE + path,
                data=json.dumps(body).encode() if body is not None else None,
                headers={
                    "Authorization": f"Bearer {self.key}",
                    "Content-Type": "application/json",
                },
                method=method,
            )
            try:
                with urllib.request.urlopen(req, timeout=30, context=_SSL_CTX) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                try:
                    txt = e.read().decode(errors="ignore")
                except Exception:
                    txt = ""
                last = {"error": f"HTTP {e.code}: {txt[:400]}", "status": e.code, "body": txt[:400]}
                if e.code in (429, 500, 502, 503, 504) and i < retries - 1:
                    time.sleep(1.5)
                    continue
                return last
            except Exception as e:  # network hiccups: retry gently
                last = {"error": str(e)}
                if i < retries - 1:
                    time.sleep(1.0)
                    continue
                return last
        return last

    def get(self, path):
        return self._req("GET", path)

    def post(self, path, body):
        return self._req("POST", path, body)
