"""Fakes that tests inject in place of a real object."""

import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest

from evaltrack.core.run_record import RunRecord
from evaltrack.exporters import (
    ExportError,
    ExportResult,
    ExportSettingsError,
    RunSource,
)
from evaltrack.repositories import RunRepository
from evaltrack.repositories.store import ObjectNotFoundError, ObjectStore


class MemoryStore(ObjectStore):
    """In-memory `ObjectStore`, for tests that need a repository and no disk."""

    def __init__(self) -> None:
        self._files: dict[str, bytes] = {}
        self._append_lock = threading.Lock()

    def read(self, path: str) -> bytes:
        try:
            return self._files[path]
        except KeyError:
            raise ObjectNotFoundError(path) from None

    def write(self, content: bytes, path: str) -> None:
        self._files[path] = content

    def append(self, content: bytes, path: str) -> None:
        with self._append_lock:
            self._files[path] = self._files.get(path, b"") + content

    def delete(self, path: str) -> None:
        try:
            del self._files[path]
        except KeyError:
            raise ObjectNotFoundError(path) from None

    def list(self, prefix: str) -> Iterator[str]:
        return iter(sorted(p for p in self._files if p.startswith(prefix)))


class RaisingStore(ObjectStore):
    """Fake `ObjectStore` whose every operation raises the configured exception.

    Stands in for a backend that fails at run time, from bad credentials, a
    network outage, or an HTTP error.
    """

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def read(self, path: str) -> bytes:
        raise self._exc

    def write(self, content: bytes, path: str) -> None:
        raise self._exc

    def append(self, content: bytes, path: str) -> None:
        raise self._exc

    def delete(self, path: str) -> None:
        raise self._exc

    def list(self, prefix: str) -> Iterator[str]:
        raise self._exc


def mount_fake_azure(monkeypatch: pytest.MonkeyPatch, store: ObjectStore) -> str:
    """Serve a repository over `store` behind the `azure://` scheme, and return a
    URL on it. The real scheme dispatch runs, only the store is faked."""

    def open_from_url(url: str) -> RunRepository:
        return RunRepository(store)

    # pytester restores `sys.modules`, so the module must be re-imported here
    # rather than looked up by name, or a stale copy gets patched.
    import evaltrack.repositories.azure as azure

    monkeypatch.setattr(azure, "open_from_url", open_from_url)
    return "azure://x"


@dataclass
class FakeExporter:
    """An exporter that keeps what it was asked to export, and answers with
    `result` or raises `refusal`."""

    settings: dict[str, str] = field(default_factory=dict[str, str])
    exported: list[tuple[RunRecord, RunSource]] = field(
        default_factory=list[tuple[RunRecord, RunSource]]
    )
    result: ExportResult = ExportResult(
        platform_run_id="copy-1", created=True, attempts=1
    )
    refusal: ExportError | None = None
    settings_refusal: ExportSettingsError | None = None

    def create(self, settings: Mapping[str, str]) -> "FakeExporter":
        """The plugin's factory. It keeps the settings it was made from."""
        if self.settings_refusal is not None:
            raise self.settings_refusal
        self.settings = dict(settings)
        return self

    def export(self, run: RunRecord, *, source: RunSource) -> ExportResult:
        if self.refusal is not None:
            raise self.refusal
        self.exported.append((run, source))
        return self.result


@dataclass(frozen=True)
class FakeEntryPoint:
    """An entry point of the exporter group that loads `loads`, or raises it."""

    name: str
    loads: object
    value: str = "fake_plugin:create"

    def load(self) -> Any:
        if isinstance(self.loads, Exception):
            raise self.loads
        return self.loads


def plugins(**by_name: object) -> Callable[[], list[FakeEntryPoint]]:
    """The installed exporter plugins, as the registry reads them: what each
    name loads, or the exception its import raises."""
    return lambda: [FakeEntryPoint(name, loads) for name, loads in by_name.items()]
