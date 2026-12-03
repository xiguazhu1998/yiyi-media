#!/usr/bin/env python3
"""YiYi Media 本地授权中心（纯标准库实现，无需 pip 依赖）。

Ed25519 签名按 RFC 8032 实现；私钥从 keys/lic_priv.pem（PKCS#8）读取。
对外接口与原厂客户端契约一致：
  GET  /api/v1/public-keys
  POST /api/v2/activations
  POST /api/v2/challenge
  POST /api/v2/leases/renew
"""
import base64
import hashlib
import json
import os
import sys
import time
import uuid
import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ── Ed25519（RFC 8032 参考实现）────────────────────────────────────────────
_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493


def _h(m):
    return hashlib.sha512(m).digest()


def _inv(x):
    return pow(x, _P - 2, _P)


_D = -121665 * _inv(121666) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _xrecover(y):
    xx = (y * y - 1) * _inv(_D * y * y + 1)
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = 4 * _inv(5) % _P
_B = (_xrecover(_BY) % _P, _BY % _P)


def _add(P, Q):
    x1, y1 = P
    x2, y2 = Q
    k = _D * x1 * x2 * y1 * y2 % _P
    x3 = (x1 * y2 + x2 * y1) * _inv(1 + k)
    y3 = (y1 * y2 + x1 * x2) * _inv(1 - k)
    return (x3 % _P, y3 % _P)


def _mul(P, e):
    R = (0, 1)
    while e > 0:
        if e & 1:
            R = _add(R, P)
        P = _add(P, P)
        e >>= 1
    return R


def _encode_point(P):
    x, y = P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def ed25519_public(seed):
    h = _h(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return _encode_point(_mul(_B, a))


def ed25519_sign(seed, msg):
    h = _h(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    A = _encode_point(_mul(_B, a))
    r = int.from_bytes(_h(h[32:] + msg), "little") % _Q
    R = _encode_point(_mul(_B, r))
    S = (r + int.from_bytes(_h(R + A + msg), "little") * a) % _Q
    return R + S.to_bytes(32, "little")


def _load_seed_from_pem(path):
    """从 PKCS#8 PEM 里取出 32 字节私钥种子。"""
    raw = open(path, "rb").read()
    body = b"".join(line for line in raw.splitlines() if not line.startswith(b"-----"))
    der = base64.b64decode(body)
    # Ed25519 的 PKCS#8 结构里，私钥是最后一个 32 字节 OCTET STRING
    if der[-1:] == b"\x20" or len(der) < 32:
        raise ValueError("unexpected PEM layout")
    seed = der[-32:]
    if len(seed) != 32:
        raise ValueError("seed must be 32 bytes")
    return seed


def _b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


# ── 配置 ────────────────────────────────────────────────────────────────────
PORT = int(os.environ.get("PORT", "19443"))
KEYFILE = os.environ.get("KEYFILE", "/keys/lic_priv.pem")
KID = os.environ.get("KID", "prf_961cc485c4cd0c34634a60f8")
EDITION = os.environ.get("EDITION", "STANDALONE")
AUD = json.loads(os.environ.get("AUD", json.dumps(
    ["YiYi-control-config", "YiYi-control-user", "YiYi-control-media",
     "YiYi-control-storage", "YiYi-control-gateway", "YiYi-control-frontend",
     "YiYi-play-agent", "config", "media", "user", "storage", "gateway",
     "frontend", "play-agent"])))

SEED = _load_seed_from_pem(KEYFILE)
PUB_X = _b64u(ed25519_public(SEED))


def _now():
    return int(time.time())


def _iso(ts):
    return datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%SZ")


def sign_jwt(payload):
    header = {"alg": "EdDSA", "kid": KID, "typ": "JWT"}
    msg = (_b64u(json.dumps(header, separators=(",", ":")).encode()) + "." +
           _b64u(json.dumps(payload, separators=(",", ":")).encode()))
    return msg + "." + _b64u(ed25519_sign(SEED, msg.encode()))


def build_claims(deployment_id=None):
    t = _now()
    return {
        "iss": "YiYi-license/v2",
        "sub": "lic-local-0001",
        "license_id": "lic-local-0001",
        "customer_id": "local",
        "deployment_id": deployment_id or str(uuid.uuid4()),
        "lease_id": str(uuid.uuid4()),
        "license_status": "ACTIVE",
        "edition": EDITION,
        "aud": AUD,
        "features": ["*"],
        "max_storage_nodes": 2147483647,
        "max_play_agent_nodes": 2147483647,
        "iat": t,
        "nbf": t - 300,
        "exp": t + 86400 * 3650,
        "grace_until": t + 86400 * 3650,
        "license_not_after": t + 86400 * 3650,
        "lease_version": 1,
        "protection_policy": {"schema": 1, "policy_revision": 1,
                              "minimum_generation": 1, "denied_profile_ids": []},
        "push_policy": {"schema": 1, "policy_revision": 1, "minimum_generation": 1},
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stdout.write("[%s] %s\n" % (time.strftime("%F %T"), fmt % args))
        sys.stdout.flush()

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/v1/public-keys"):
            return self._send(200, {"keys": [{
                "kty": "OKP", "crv": "Ed25519", "kid": KID,
                "x": PUB_X, "alg": "EdDSA", "use": "sig"}]})
        return self._send(200, {"ok": True})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        dep = None
        try:
            body = json.loads(raw or b"{}")
            dep = (body.get("deployment_id") or body.get("deploymentId")
                   or body.get("installation_id"))
        except Exception:
            pass
        if ("/activations" in self.path or "/challenge" in self.path
                or "/renew" in self.path):
            lease = sign_jwt(build_claims(dep))
            nonce = os.urandom(16).hex()
            return self._send(200, {
                "schema": 1,
                "policy_revision": 1,
                "minimum_generation": 1,
                "nonce": nonce,
                "request_id": nonce,
                "created_at": _iso(_now()),
                "scope": "DEPLOYMENT",
                "service": "YiYi-control-config",
                "features": ["*"],
                "denied_profile_ids": [],
                "state": "ACTIVE",
                "code": "LICENSE_ACTIVE",
                "message": "ok",
                "status": "ACTIVE",
                "lease": lease,
                "transferCodeExpiresAt": _iso(_now() + 86400),
            })
        return self._send(200, {"ok": True})


if __name__ == "__main__":
    print(f"license-center :{PORT} edition={EDITION} kid={KID} x={PUB_X}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
