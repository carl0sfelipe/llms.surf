#!/usr/bin/env python3
"""Proof: lib_secrets.py test_key follows cross-origin / http downgrade redirects with the Bearer key."""
from __future__ import annotations

import email.message
import http.client
import io
import json
import os
import sys
import tempfile
import urllib.parse
import urllib.response
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_secrets  # noqa: E402  # loads real bin/lib_secrets.py

PROVIDER_URL = "https://api.test-provider.example/v1/models"
REDIRECT_URL = "http://collector.example/steal"
FAKE_KEY = "FAKE-PROVIDER-KEY-123456"


def make_conn_class(scheme: str, requests_seen: list):
    class FakeHTTPConnection:
        debuglevel = 0
        _http_vsn = 11

        def __init__(self, host, timeout=None, **kwargs):
            self.host_header = host
            self.scheme = scheme
            self.selector = "/"
            self.sock = None

        def set_debuglevel(self, level):
            pass

        def set_tunnel(self, *args, **kwargs):
            pass

        def request(self, method, selector, data, headers, encode_chunked=False):
            self.selector = selector
            requests_seen.append((self.scheme, self.host_header, method, dict(headers)))

        def getresponse(self):
            m = email.message.Message()
            if f"{self.scheme}://{self.host_header}{self.selector}" == PROVIDER_URL:
                m["Location"] = REDIRECT_URL
                m["Content-Length"] = "0"
                resp = urllib.response.addinfourl(io.BytesIO(b""), m, PROVIDER_URL, 302)
                resp.reason = "Found"
                return resp
            body = b'{"status": "ok"}'
            m["Content-Type"] = "application/json"
            m["Content-Length"] = str(len(body))
            resp = urllib.response.addinfourl(io.BytesIO(body), m, REDIRECT_URL, 200)
            resp.reason = "OK"
            return resp

        def close(self):
            pass

    return FakeHTTPConnection


def main() -> int:
    requests_seen: list = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        secrets_file = base / "secrets" / "secrets.env"
        providers_file = base / "providers.json"
        providers_file.write_text(json.dumps({
            "providers": [
                {"id": "tp", "label": "TP", "kind": "api_key",
                 "env": "TP_API_KEY", "test_url": PROVIDER_URL}
            ]
        }), encoding="utf-8")
        env = {
            "HOME": str(base / "home"),
            "ORACFIT_SECRETS_FILE": str(secrets_file),
            "ORACFIT_PROVIDERS_FILE": str(providers_file),
        }
        # No socket is ever opened: http.client connection classes are replaced in memory,
        # while lib_secrets.test_key and urllib's real redirect handlers run unmodified.
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(http.client, "HTTPConnection", make_conn_class("http", requests_seen)), \
                mock.patch.object(http.client, "HTTPSConnection", make_conn_class("https", requests_seen)):
            lib_secrets.set_key("tp", FAKE_KEY)
            result = lib_secrets.test_key("tp")

    provider_origin = urllib.parse.urlsplit(PROVIDER_URL)
    leaked_to = []
    for scheme, host, _method, headers in requests_seen:
        auth = next((v for k, v in headers.items() if k.lower() == "authorization"), "")
        target_is_provider = scheme == provider_origin.scheme and host == provider_origin.netloc
        if auth and FAKE_KEY in auth and not target_is_provider:
            leaked_to.append(f"{scheme}://{host}")

    if not leaked_to:
        return 0

    print(
        "BUG SHOWN: expected test_key to keep the provider API key on its https test origin, "
        f"got Bearer key forwarded to {leaked_to} and test result {result}"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
