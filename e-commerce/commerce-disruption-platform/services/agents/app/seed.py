# Author: Animesh Kumar Dubey
"""Optional seeding of synthetic sample playbooks so a demo tenant has evidence to cite."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Protocol

SAMPLE_PLAYBOOKS = Path(__file__).parent / "seed_data" / "playbooks.json"

logger = logging.getLogger("commerce.agents.seed")


class KnowledgeIngester(Protocol):
    def ingest(self, tenant_id: str, source_id: str, title: str, category: str, text: str) -> str:
        """Index one document chunk for the tenant; idempotent per tenant/source/text."""

    def has_newer(self, tenant_id: str, source_id: str, version: int) -> bool:
        """Whether an uploaded version already replaced the sample."""


def seed_sample_knowledge(
    retriever: KnowledgeIngester, tenant_id: str, path: Path = SAMPLE_PLAYBOOKS
) -> int:
    """Ingest the sample playbooks for one tenant and return how many were indexed.

    Seeding is best effort: an unreadable file or a failing document is logged and skipped.
    """
    try:
        documents = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Sample knowledge file could not be read: %s", path.name)
        return 0
    if not isinstance(documents, list):
        logger.warning("Sample knowledge file must hold a list of documents: %s", path.name)
        return 0
    indexed = 0
    for position, document in enumerate(documents):
        try:
            if retriever.has_newer(tenant_id, document["source_id"], 0):
                continue  # An editor uploaded their own version; a restart must not undo that.
            retriever.ingest(
                tenant_id,
                document["source_id"],
                document["title"],
                document["category"],
                document["text"],
            )
            indexed += 1
        except Exception as error:  # Seeding must never stop the service from starting.
            logger.warning(
                "Skipped sample document %d (%s): %s",
                position,
                document.get("source_id", "unknown") if isinstance(document, dict) else "unknown",
                type(error).__name__,
            )
    return indexed
