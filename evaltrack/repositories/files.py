"""Copying the files a run holds into a repository."""

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from evaltrack.core.files import is_sha256, iter_fingerprints
from evaltrack.core.run_record import RunRecord, dump_plain
from evaltrack.core.run_views import RunViews
from evaltrack.repositories.repository import RunRepository

FileReader = Callable[[str], bytes | None]
"""Gives the content of the file with a hash, or None when it has none."""


@dataclass(frozen=True)
class StoredFile:
    """A file a run says is stored.

    Attributes:
        sha256: The hash that names the content.
        size: The content's size in bytes.
    """

    sha256: str
    size: int


@dataclass(frozen=True)
class FilesCopied:
    """What `copy_run_files` did.

    Attributes:
        copied: The files it wrote.
        already_there: The files the destination held before.
        missing: The files the run says are stored and the source does not
            have. A page shows such a file by its fingerprint.
    """

    copied: tuple[StoredFile, ...] = ()
    already_there: tuple[StoredFile, ...] = ()
    missing: tuple[StoredFile, ...] = ()


def stored_files_of(
    run: RunRecord, *, views: RunViews | None = None
) -> list[StoredFile]:
    """The files `run` and its `views` say are stored, each once, in the order
    they are first named. A view can name a file that no value of the run holds,
    such as an image its renderer made."""
    seen: dict[str, StoredFile] = {}
    plain = [dump_plain(run), dump_plain(views) if views is not None else None]
    for inner in iter_fingerprints(plain):
        if inner.get("stored") is True and inner["sha256"] not in seen:
            seen[inner["sha256"]] = StoredFile(inner["sha256"], inner["size"])
    return list(seen.values())


class DirectorySink:
    """Keeps files in a directory, each named by its hash. Several processes
    can write to one directory, since a file is staged and then renamed."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def put(self, content: bytes, *, sha256: str) -> None:
        target = self.directory / sha256
        if target.exists():
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{sha256}.{uuid.uuid4().hex}.tmp")
        try:
            # A file can hold what a prompt holds, so it is owner-only.
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as staged:
                staged.write(content)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)


def copy_run_files_to_directory(
    run: RunRecord,
    *,
    read: FileReader,
    directory: Path,
    views: RunViews | None = None,
) -> FilesCopied:
    """Write the files `run` and its `views` say are stored into `directory`, each
    named by its hash. This is how the files travel beside a run file."""
    sink = DirectorySink(directory)
    copied: list[StoredFile] = []
    missing: list[StoredFile] = []
    for stored in stored_files_of(run, views=views):
        content = read(stored.sha256)
        if content is None:
            missing.append(stored)
            continue
        sink.put(content, sha256=stored.sha256)
        copied.append(stored)
    return FilesCopied(copied=tuple(copied), missing=tuple(missing))


def files_directory_of(run_file: Path) -> Path:
    """Where the files of the run in `run_file` are kept: a directory beside it."""
    return run_file.with_name(run_file.name + ".files")


def read_files_from_directory(directory: Path) -> FileReader:
    """A reader of the files in `directory`, where each is named by its hash."""

    def read(sha256: str) -> bytes | None:
        # The name comes out of a run file, which anyone can have written.
        if not is_sha256(sha256):
            return None
        try:
            return (directory / sha256).read_bytes()
        except FileNotFoundError:
            return None

    return read


def copy_run_files(
    run: RunRecord,
    *,
    read: FileReader,
    destination: RunRepository,
    views: RunViews | None = None,
) -> FilesCopied:
    """Copy the files `run` and its `views` say are stored into `destination`,
    except those it already holds. A file the source does not have is skipped and reported.

    Raises:
        RepositoryUnavailableError: when the destination cannot serve a request.
    """
    wanted = stored_files_of(run, views=views)
    if not wanted:
        return FilesCopied()
    held = set(destination.list_files())
    copied: list[StoredFile] = []
    already_there: list[StoredFile] = []
    missing: list[StoredFile] = []
    for stored in wanted:
        if stored.sha256 in held:
            already_there.append(stored)
            continue
        content = read(stored.sha256)
        # A source that hands back other content must not be stored under
        # this name, so the hash the save computes has to agree.
        if content is None or destination.save_file(content) != stored.sha256:
            missing.append(stored)
            continue
        copied.append(stored)
    return FilesCopied(
        copied=tuple(copied),
        already_there=tuple(already_there),
        missing=tuple(missing),
    )
