# Author: Animesh Kumar Dubey
"""Checks detached JSON Web Signatures (RFC 7515, RS256) on incoming messages."""

from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SignatureCheck:
    """Without a certificate every message is accepted, for runs without keys."""

    def __init__(self, certificate: Path | None) -> None:
        self.key = None
        if certificate is not None:
            self.key = x509.load_pem_x509_certificate(certificate.read_bytes()).public_key()

    def valid(self, body: bytes, signature: str | None) -> bool:
        if self.key is None:
            return True
        parts = (signature or "").split(".")
        if len(parts) != 3 or parts[1]:
            return False
        try:
            if json.loads(_unb64(parts[0])).get("alg") != "RS256":
                return False
            signed = f"{parts[0]}.{_b64(body)}".encode()
            self.key.verify(_unb64(parts[2]), signed, PKCS1v15(), hashes.SHA256())
            return True
        except (InvalidSignature, ValueError, binascii.Error, AttributeError):
            return False
