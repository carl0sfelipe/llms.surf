#!/usr/bin/env python3
"""Proof: lib_freellmapi.py same_model accepts different models (gpt-4o vs gpt-4o-mini) as identical."""
from __future__ import annotations

import email.message
import http.client
import io
import json
import sys
import urllib.response
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_freellmapi  # noqa: E402  # loads real bin/lib_freellmapi.py


REAL_GET_CONTENT_LENGTH = http.client.HTTPConnection._get_content_length


def make_conn_class():
    class FakeHTTPConnection:
        debuglevel = 0
        _http_vsn = 11
        _get_content_length = staticmethod(REAL_GET_CONTENT_LENGTH)

        def __init__(self, host, timeout=None, **kwargs):
            self.sock = None

        def set_debuglevel(self, level):
            pass

        def set_tunnel(self, *args, **kwargs):
            pass

        def request(self, method, selector, data, headers, encode_chunked=False):
            self.last_model = json.loads(data.decode("utf-8")).get("model")

        def getresponse(self):
            body = json.dumps({"choices": [{"message": {"content": "reply from mini"}}]}).encode("utf-8")
            m = email.message.Message()
            m["Content-Type"] = "application/json"
            m["Content-Length"] = str(len(body))
            m["X-Routed-Via"] = "openai/gpt-4o-mini"
            resp = urllib.response.addinfourl(io.BytesIO(body), m, "http://127.0.0.1:3001/v1/chat/completions", 200)
            resp.reason = "OK"
            return resp

        def close(self):
            pass

    return FakeHTTPConnection


def main() -> int:
    gw = lib_freellmapi.Gateway("http://127.0.0.1:3001", "fake-gateway-key", timeout_s=5)
    with mock.patch.object(http.client, "HTTPConnection", make_conn_class()):
        result = gw.chat("gpt-4o", [{"role": "user", "content": "hello"}])

    prefix_same = lib_freellmapi.same_model("gpt-4o", "openai/gpt-4o-mini")
    # Keep the intended provider/quantization spelling tolerance from docstring / tests.
    quant_ok = lib_freellmapi.same_model("qwen-big", "ovh/Qwen-Big-A17B")

    if result.rerouted and not prefix_same and quant_ok:
        return 0

    print(
        "BUG SHOWN: expected X-Routed-Via openai/gpt-4o-mini for requested gpt-4o to be flagged rerouted=True, "
        f"got rerouted={result.rerouted} (same_model={prefix_same}, routed_via={result.routed_via!r})"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
