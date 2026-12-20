# Author: Animesh Kumar Dubey
"""Shared vocabularies for corridors, rails, partners and purposes.

The policy encodes every request with these fixed lists, so a model trained
on one version of the lists can only be served with the same version.
"""

from __future__ import annotations

CATALOG_VERSION = "2026-12-v1"

CORRIDORS: tuple[str, ...] = ("INR-EUR", "INR-USD", "INR-GBP", "INR-AED", "INR-SGD")
RAILS: tuple[str, ...] = ("SWIFT_GPI", "SEPA_INST", "LOCAL_RTP", "WALLET")
PARTNERS: tuple[str, ...] = (
    "atlas-bank",
    "meridian-pay",
    "harbor-fx",
    "orbit-wallet",
    "summit-rails",
)
PURPOSES: tuple[str, ...] = ("FAMILY", "SALARY", "TRADE", "EDUCATION", "OTHER")
MERCHANT_TIERS: tuple[str, ...] = ("STANDARD", "GOLD", "PLATINUM")
