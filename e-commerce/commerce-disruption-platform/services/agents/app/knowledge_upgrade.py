# Author: Animesh Kumar Dubey
"""One-time step after the upgrade to versioned knowledge documents.

Before that upgrade, replacing a document left its old text searchable. The API's database knows
which text is the newest, so this command gives every old point its version, switches the replaced
ones off, and leaves the rest alone. Running it again changes nothing.

    python -m app.knowledge_upgrade
"""

from __future__ import annotations

import os
import sys
from typing import Any

import psycopg
from qdrant_client import QdrantClient, models

QUERY = """
    SELECT tenant_id, source_id, chunk_id, version, status = 'ACTIVE'
    FROM commerce.knowledge_document
    WHERE body IS NULL AND chunk_id IS NOT NULL
    ORDER BY tenant_id, source_id, version  -- the same text can come back in a later version
"""


def upgrade(connection: Any, client: QdrantClient, collection: str) -> tuple[int, int]:
    """Return how many points stay in use and how many were switched off."""
    kept = replaced = 0
    for tenant_id, source_id, chunk_id, version, active in connection.execute(QUERY).fetchall():
        conditions = {"tenant_id": tenant_id, "source_id": source_id, "chunk_id": chunk_id}
        client.set_payload(
            collection_name=collection,
            payload={"version": version, "active": active},
            points=models.Filter(
                must=[
                    models.FieldCondition(key=key, match=models.MatchValue(value=value))
                    for key, value in conditions.items()
                ]
            ),
            wait=True,
        )
        kept, replaced = kept + active, replaced + (not active)
    return kept, replaced


def main() -> int:
    client = QdrantClient(url=os.getenv("QDRANT_URL", "http://localhost:6333"), timeout=10)
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        kept, replaced = upgrade(
            connection, client, os.getenv("QDRANT_COLLECTION", "commerce_knowledge")
        )
    print(f"{kept} documents in use, {replaced} replaced texts switched off")
    return 0


if __name__ == "__main__":
    sys.exit(main())
