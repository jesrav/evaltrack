"""Files in user values: bytes that are not text, and what stands in for them.

A run stores a file as a fingerprint, `{"$binary": {"sha256": ..., "size": ...}}`.
The fingerprint can also name the file's `media_type` and `name`. While a sink
collects files, the content of a file no larger than the sink's limit is handed
to it, and the fingerprint says `"stored": true`. The content is then kept
apart from the run, under its hash, so one file is kept once however many cases
and runs hold it.

The collecting sink is one per process, because a value is fingerprinted deep
inside validation, where nothing can be passed in.

Experimental: the fields of the fingerprint beyond `sha256` and `size` can
change between releases.
"""

import hashlib
import mimetypes
import os
import re
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

BINARY_KEY: Final = "$binary"

MAX_STORED_FILE_BYTES: Final = 1024 * 1024
"""The largest file whose content is stored. A larger one is a fingerprint only."""

INLINE_IMAGE_TYPES: Final = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp"}
)
"""The media types a page shows as an image. Every other file is a download,
since a page must never run what a file holds."""

_SHA256 = re.compile(r"[0-9a-f]{64}")

# The first bytes of the few formats a page shows or names.
_MAGIC: Final = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
)


def is_sha256(value: str) -> bool:
    """Whether `value` is a SHA-256 as a fingerprint writes it: 64 lowercase hex
    characters."""
    return _SHA256.fullmatch(value) is not None


def sniff_media_type(content: bytes | bytearray) -> str | None:
    """The media type the first bytes of `content` show, for the formats a page
    shows. None for anything else."""
    head = bytes(content[:16])
    for magic, media_type in _MAGIC:
        if head.startswith(magic):
            return media_type
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


class File:
    """A file in the inputs, the output or the metadata of a case, with the name
    and the media type to show it under.

    Bytes that are not text are stored as a file without this class. Use it to
    name a file, to give the type of one whose first bytes do not show it, or
    to store a file from a path.

    Args:
        source: The content, or the path of the file to read it from. A path
            is read here, so a file that cannot be read fails the test where
            it is built.
        name: The file's name. Defaults to the last part of the path.
        media_type: For example "image/png". Defaults to what the name's
            extension says, then to what the first bytes show.
    """

    def __init__(
        self,
        source: "bytes | bytearray | str | os.PathLike[str]",
        *,
        name: str | None = None,
        media_type: str | None = None,
    ) -> None:
        if isinstance(source, (bytes, bytearray)):
            self.data: bytes = bytes(source)
        else:
            path = Path(source)
            self.data = path.read_bytes()
            name = name or path.name
        self.name: str | None = name
        guessed = mimetypes.guess_type(name)[0] if name else None
        self.media_type: str | None = (
            media_type or guessed or sniff_media_type(self.data)
        )

    def __repr__(self) -> str:
        return (
            f"File(<{len(self.data)} bytes>, name={self.name!r}, "
            f"media_type={self.media_type!r})"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, File):
            return NotImplemented
        return (self.data, self.name, self.media_type) == (
            other.data,
            other.name,
            other.media_type,
        )

    def __hash__(self) -> int:
        return hash((self.data, self.name, self.media_type))


class FileSink(Protocol):
    """Where the content of fingerprinted files goes."""

    def put(self, content: bytes, *, sha256: str) -> None:
        """Keep `content` under its hash. Called again for the same hash when a
        file is in more than one value."""
        ...


@dataclass(frozen=True)
class _Collecting:
    sink: FileSink
    max_bytes: int


_collecting: _Collecting | None = None


@contextmanager
def collect_files(
    sink: FileSink, *, max_bytes: int = MAX_STORED_FILE_BYTES
) -> Generator[None]:
    """Hand the content of every file fingerprinted inside the block to `sink`,
    when it is no larger than `max_bytes`. The collecting that was on before
    comes back at the end, so one session can run inside another."""
    global _collecting  # noqa: PLW0603
    outer = _collecting
    _collecting = _Collecting(sink=sink, max_bytes=max_bytes)
    try:
        yield
    finally:
        _collecting = outer


def fingerprint(
    content: bytes | bytearray,
    *,
    name: str | None = None,
    media_type: str | None = None,
) -> dict[str, Any]:
    """The stand-in a run stores for `content`. The content goes to the
    collecting sink when one is on and the content is within its limit."""
    data = bytes(content)
    sha256 = hashlib.sha256(data).hexdigest()
    inner: dict[str, Any] = {"sha256": sha256, "size": len(data)}
    media_type = media_type or sniff_media_type(data)
    if media_type is not None:
        inner["media_type"] = media_type
    if name is not None:
        inner["name"] = name
    collecting = _collecting
    if collecting is not None and len(data) <= collecting.max_bytes:
        collecting.sink.put(data, sha256=sha256)
        inner["stored"] = True
    return {BINARY_KEY: inner}


def read_fingerprint(value: Any) -> dict[str, Any] | None:
    """The inside of the fingerprint that `value` is, or None for anything else.
    Only a dict whose one key is `$binary` counts, so user data that has such
    a key among others is never read as a file."""
    if not isinstance(value, dict) or len(value) != 1:  # pyright: ignore[reportUnknownArgumentType]
        return None
    inner: Any = value.get(BINARY_KEY)  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
    if not isinstance(inner, dict):
        return None
    sha256: Any = inner.get("sha256")  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
    size: Any = inner.get("size")  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
    if not isinstance(sha256, str) or not is_sha256(sha256):
        return None
    if not isinstance(size, int):
        return None
    return inner  # pyright: ignore[reportUnknownVariableType]


def iter_fingerprints(plain: Any) -> Iterator[dict[str, Any]]:
    """The inside of every fingerprint in `plain`, which is plain data such as a
    dumped run. A file in several values comes once per value."""
    inner = read_fingerprint(plain)
    if inner is not None:
        yield inner
    elif isinstance(plain, dict):
        for item in plain.values():  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
            yield from iter_fingerprints(item)
    elif isinstance(plain, (list, tuple)):
        for item in plain:  # pyright: ignore[reportUnknownVariableType]
            yield from iter_fingerprints(item)
