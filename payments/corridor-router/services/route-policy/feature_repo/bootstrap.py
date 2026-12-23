# Author: Animesh Kumar Dubey
"""Write the empty offline history file that `feast apply` checks for.

Route health reaches the online store by push; the offline file only needs to
exist with the right columns. In a cloud deployment the offline source would be
a warehouse table instead.
"""

from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA = pa.schema(
    [
        ("route_id", pa.string()),
        ("success_ewma", pa.float64()),
        ("cusum", pa.float64()),
        ("state_code", pa.int64()),
        ("observations", pa.int64()),
        ("updated_at", pa.float64()),
        ("event_timestamp", pa.timestamp("us", tz="UTC")),
    ]
)


def write(path: Path = Path("data/route_health.parquet")) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        pq.write_table(SCHEMA.empty_table(), path)
    return path


if __name__ == "__main__":
    print(write())
