"""Generate a TEST RS256 key pair for Access JWT emulation (Lab/CI only).

Writes <dir>/jwt.pem (private, 0600) and <dir>/jwks.json (public). Never use these keys
outside an isolated test environment; production verifies Cloudflare's real JWKS URL.
"""
import json
import os
import sys
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def main(out: str, kid: str = "lab-kid") -> None:
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    p = d / "jwt.pem"
    p.write_bytes(pem)
    os.chmod(p, 0o600)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    (d / "jwks.json").write_text(json.dumps({"keys": [jwk]}))
    print(json.dumps({"private_key": str(p), "jwks": str(d / "jwks.json"), "kid": kid}))


if __name__ == "__main__":
    main(*sys.argv[1:])
