# Author: Animesh Kumar Dubey
"""What each simulated partner did with every payment message.

The rules are the same as in the Java SimulatedPartnerAdapter. The same message id is always the
same payment, however often it arrives, and a cancelled id is refused for ever.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

BASE_SUCCESS = {
    "atlas-bank": 0.93,
    "harbor-fx": 0.90,
    "summit-rails": 0.95,
    "meridian-pay": 0.91,
    "orbit-wallet": 0.88,
}
LARGE = Decimal(5000)
ALWAYS = 10**9


@dataclass
class Entry:
    status: str  # ACSC (paid), RJCT (refused) or CANC (cancelled)
    code: str | None = None
    text: str | None = None
    reference: str | None = None
    silent_for: int = 0  # status requests that get no answer first


class Ledger:
    def __init__(self, seed: int = 42) -> None:
        self.seed = seed
        self.entries: dict[tuple[str, str], Entry] = {}
        self.received = Counter()

    def receive(self, partner: str, message_id: str, account: str, amount: Decimal) -> Entry | None:
        """Returns the result, or None when the partner should stay silent."""
        self.received[message_id] += 1
        key = (partner, message_id)
        if key in self.entries:
            known = self.entries[key]
            return None if known.silent_for else known
        first = message_id.endswith("-1")
        rng = random.Random(f"{self.seed}{partner}{message_id}")
        if first and account.startswith("TEST-LOST"):
            return None
        if first and account.startswith(("TEST-SILENT", "TEST-HELD")):
            entry = self._paid(partner, rng)
            entry.silent_for = 1 if account.startswith("TEST-SILENT") else ALWAYS
            self.entries[key] = entry
            return None
        self.entries[key] = self._decide(partner, account, amount, first, rng)
        return self.entries[key]

    def _decide(
        self, partner: str, account: str, amount: Decimal, first: bool, rng: random.Random
    ) -> Entry:
        if account.startswith("TEST-CLOSED"):
            return Entry("RJCT", "AC04", "Beneficiary account closed")
        if first and account.startswith("TEST-SOFT-FIRST"):
            return Entry("RJCT", "TM01", "Correspondent unavailable, try later")
        success = BASE_SUCCESS[partner]
        if amount > LARGE and partner in ("harbor-fx", "orbit-wallet"):
            success -= 0.3
        if rng.random() < success:
            return self._paid(partner, rng)
        if rng.random() < 0.7:
            return Entry("RJCT", "TM01", "Scheme unavailable, try later")
        return Entry("RJCT", "AC01", "Account number does not exist")

    @staticmethod
    def _paid(partner: str, rng: random.Random) -> Entry:
        return Entry("ACSC", reference=f"{partner.upper()}-{rng.getrandbits(40):010x}")

    def status(self, partner: str, message_id: str) -> Entry | None:
        """Returns the entry; raises KeyError when unknown and TimeoutError when silent."""
        entry = self.entries[(partner, message_id)]
        if entry.silent_for:
            entry.silent_for -= 1
            raise TimeoutError
        return entry

    def cancel(self, partner: str, message_id: str) -> Entry:
        """Too late when it was already handled; otherwise the id is refused from now on."""
        key = (partner, message_id)
        if key not in self.entries:
            self.entries[key] = Entry("CANC", text="Cancelled before it was received")
        entry = self.entries[key]
        if entry.silent_for:
            raise TimeoutError
        return entry

    def summary(self) -> dict:
        """For load and failure tests: was any payout paid more than once?"""
        paid = Counter(mid.rsplit("-", 1)[0] for (_, mid), e in self.entries.items() if e.reference)
        return {
            "messages": sum(self.received.values()),
            "message_ids": len(self.received),
            "sent_again": sum(1 for n in self.received.values() if n > 1),
            "payouts_paid": len(paid),
            "payouts_paid_twice": sorted(p for p, n in paid.items() if n > 1),
        }
