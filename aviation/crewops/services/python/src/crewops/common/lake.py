"""Files of the lake: a local folder, or object storage through fsspec (s3://, abfs://, gs://; the storage libraries
are in the `cloud` extra and sign in as the pod's own cloud identity)."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from pathlib import Path


def join(base: str | Path, *parts: str) -> str:
    return "/".join([str(base).rstrip("/"), *parts])


def write(path: str, data: bytes) -> None:
    """A reader never sees half a file: a local one is renamed into place, an object appears when it is complete."""
    if "://" not in path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return
    import fsspec

    with fsspec.open(path, "wb", auto_mkdir=False) as out:
        out.write(data)


def read(path: str) -> bytes:
    if "://" not in path:
        return Path(path).read_bytes()
    import fsspec

    with fsspec.open(path, "rb") as source:
        return source.read()
