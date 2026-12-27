import hashlib
import json
import os
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def load_key(directory: Path) -> Ed25519PrivateKey:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "identity.key"
    if not path.exists():
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(key.private_bytes_raw())
    return Ed25519PrivateKey.from_private_bytes(path.read_bytes())


def fingerprint(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()


def message(protocol: str, *fields: str) -> bytes:
    return json.dumps(["agenttrust", 1, protocol, *fields], ensure_ascii=True,
                      separators=(",", ":")).encode("ascii")


def sign(key: Ed25519PrivateKey, protocol: str, *fields: str) -> str:
    return key.sign(message(protocol, *fields)).hex()


def verify(key: bytes, signature: str, protocol: str, *fields: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(signature), message(protocol, *fields))
        return True
    except (InvalidSignature, ValueError):
        return False
