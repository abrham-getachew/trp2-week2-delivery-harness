"""Standard Webhooks signature checks (the contract's 'signature' rule)."""
import base64
import hashlib
import hmac
import time

import harness.server as server


def sign(secret_key: bytes, wid: str, ts: int, body: bytes) -> str:
    return "v1," + base64.b64encode(hmac.new(secret_key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()


def test_good_wrong_and_old(monkeypatch):
    key = b"supersecretkey123"
    monkeypatch.setattr(server, "SECRET", "whsec_" + base64.b64encode(key).decode())
    body, now = b'{"jsonrpc":"2.0"}', int(time.time())
    good = {"webhook-id": "m1", "webhook-timestamp": str(now), "webhook-signature": sign(key, "m1", now, body)}
    assert server.verify(good, body)
    assert not server.verify({**good, "webhook-signature": sign(b"wrong", "m1", now, body)}, body)
    old = now - 3600
    assert not server.verify({**good, "webhook-timestamp": str(old),
                              "webhook-signature": sign(key, "m1", old, body)}, body)
    assert not server.verify({}, body)
    # several signatures in one header (key rotation): any match is enough
    multi = {**good, "webhook-signature": sign(b"x", "m1", now, body) + " " + good["webhook-signature"]}
    assert server.verify(multi, body)
