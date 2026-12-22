# -*- coding: utf-8 -*-
"""Zero-dependency authenticated local vault encryption (PBKDF2-HMAC-SHA256 + SHA256-CTR + HMAC-SHA256).

Protects sensitive profile fields (password, twofa_secret, proxy_server credentials) at rest in profiles.json.
- Key derivation: PBKDF2-HMAC-SHA256 (200,000 iterations, random 16-byte salt).
- Encryption: Encrypt-then-MAC using keyed SHA-256 counter-mode keystream (unique 16-byte nonce per value)
  + HMAC-SHA256 integrity tag (constant-time verification).
- Master password is NEVER written to disk; only salt + verifier hash live in data/vault.meta.json.
"""

import base64
import hashlib
import hmac
import json
import os
import struct
from pathlib import Path
from typing import Dict, Optional, Tuple

ENC_PREFIX = "enc:v1:"
PBKDF2_ITERS = 200_000
MIN_MASTER_PASSWORD_LEN = 8


def _derive_keys(master_password: str, salt: bytes) -> Tuple[bytes, bytes, bytes]:
    """Derive 96 bytes -> (enc_key[32], mac_key[32], verifier[32])."""
    material = hashlib.pbkdf2_hmac(
        "sha256",
        master_password.encode("utf-8"),
        salt,
        PBKDF2_ITERS,
        dklen=96,
    )
    return material[:32], material[32:64], material[64:96]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + struct.pack(">Q", counter), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_value(plaintext: str, enc_key: bytes, mac_key: bytes) -> str:
    if not plaintext:
        return ""
    if plaintext.startswith(ENC_PREFIX):
        return plaintext
    raw = plaintext.encode("utf-8")
    nonce = os.urandom(16)
    ks = _keystream(enc_key, nonce, len(raw))
    ct = bytes(a ^ b for a, b in zip(raw, ks))
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(nonce + ct + tag).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_value(ciphertext: str, enc_key: bytes, mac_key: bytes) -> str:
    if not ciphertext:
        return ""
    if not ciphertext.startswith(ENC_PREFIX):
        return ciphertext
    blob = base64.urlsafe_b64decode(ciphertext[len(ENC_PREFIX) :].encode("ascii"))
    if len(blob) < 48:
        raise ValueError("Corrupted encrypted payload")
    nonce = blob[:16]
    tag = blob[-32:]
    ct = blob[16:-32]
    expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Vault authentication tag mismatch (wrong key or tampered data)")
    ks = _keystream(enc_key, nonce, len(ct))
    raw = bytes(a ^ b for a, b in zip(ct, ks))
    return raw.decode("utf-8")


SENSITIVE_FIELDS = ("password", "twofa_secret", "proxy_server")


class LocalVault:
    """Manages optional master-password encryption for profiles.json."""

    def __init__(self, meta_file: Path):
        self.meta_file = meta_file
        self._enc_key: Optional[bytes] = None
        self._mac_key: Optional[bytes] = None

    def is_enabled(self) -> bool:
        return self.meta_file.exists()

    def is_unlocked(self) -> bool:
        return (not self.is_enabled()) or (self._enc_key is not None and self._mac_key is not None)

    def status(self) -> Dict[str, bool]:
        return {
            "enabled": self.is_enabled(),
            "unlocked": self.is_unlocked(),
            "locked": self.is_enabled() and not self.is_unlocked(),
        }

    def setup(self, master_password: str):
        if len(master_password) < MIN_MASTER_PASSWORD_LEN:
            raise ValueError(f"主密码长度至少需要 {MIN_MASTER_PASSWORD_LEN} 个字符")
        salt = os.urandom(16)
        enc_key, mac_key, verifier = _derive_keys(master_password, salt)
        meta = {
            "version": 1,
            "kdf": "pbkdf2-hmac-sha256",
            "iterations": PBKDF2_ITERS,
            "salt": base64.b64encode(salt).decode("ascii"),
            "verifier": base64.b64encode(verifier).decode("ascii"),
        }
        self.meta_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.meta_file.with_name(self.meta_file.name + ".tmp")
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(meta, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.meta_file)
        self._enc_key = enc_key
        self._mac_key = mac_key

    def unlock(self, master_password: str) -> bool:
        if not self.is_enabled():
            return True
        meta = json.loads(self.meta_file.read_text(encoding="utf-8"))
        salt = base64.b64decode(meta["salt"])
        expected_verifier = base64.b64decode(meta["verifier"])
        enc_key, mac_key, verifier = _derive_keys(master_password, salt)
        if not hmac.compare_digest(verifier, expected_verifier):
            return False
        self._enc_key = enc_key
        self._mac_key = mac_key
        return True

    def lock(self):
        self._enc_key = None
        self._mac_key = None

    def disable(self):
        self._enc_key = None
        self._mac_key = None
        if self.meta_file.exists():
            self.meta_file.unlink()

    def verify_password(self, master_password: str) -> bool:
        if not self.is_enabled():
            return False
        meta = json.loads(self.meta_file.read_text(encoding="utf-8"))
        salt = base64.b64decode(meta["salt"])
        expected_verifier = base64.b64decode(meta["verifier"])
        _, _, verifier = _derive_keys(master_password, salt)
        return hmac.compare_digest(verifier, expected_verifier)

    def encrypt_profile(self, prof: dict) -> dict:
        if not self.is_enabled() or not self.is_unlocked():
            return prof
        assert self._enc_key and self._mac_key
        out = dict(prof)
        for field in SENSITIVE_FIELDS:
            val = out.get(field)
            if isinstance(val, str) and val:
                out[field] = encrypt_value(val, self._enc_key, self._mac_key)
        return out

    def decrypt_profile(self, prof: dict) -> dict:
        out = dict(prof)
        if not self.is_enabled():
            return out
        if not self.is_unlocked():
            for field in SENSITIVE_FIELDS:
                val = out.get(field)
                if isinstance(val, str) and val.startswith(ENC_PREFIX):
                    out[field] = ""
                    out[f"_{field}_locked"] = True
            return out
        assert self._enc_key and self._mac_key
        for field in SENSITIVE_FIELDS:
            val = out.get(field)
            if isinstance(val, str) and val.startswith(ENC_PREFIX):
                try:
                    out[field] = decrypt_value(val, self._enc_key, self._mac_key)
                except Exception:
                    out[field] = ""
        return out
