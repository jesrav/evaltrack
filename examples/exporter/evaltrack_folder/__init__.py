"""An example exporter plugin. It writes each run as one JSON file in a folder."""

import json
from collections.abc import Mapping
from pathlib import Path

from evaltrack import RunRecord, dump_run_json
from evaltrack.exporters import (
    ExportError,
    ExportResult,
    ExportSettingsError,
    RunSource,
)


class FolderExporter:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def export(self, run: RunRecord, source: RunSource) -> ExportResult:
        target = self._directory / f"{run.id}.json"
        if target.exists():
            # A file gets this name only when it is complete, so nothing is written.
            return ExportResult(platform_run_id=run.id, created=False)
        copy = {
            "ref": source.ref,
            "pr": source.pr,
            "run": json.loads(dump_run_json(run)),
        }
        partial = target.with_suffix(".partial")
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            partial.write_text(json.dumps(copy), encoding="utf-8")
            # The last step. An export that fails before it leaves no complete
            # copy, so the next export writes the run again.
            partial.replace(target)
        except OSError as exc:
            raise ExportError(
                f"folder export failed while writing {target.name}: {exc.strerror}"
            ) from None
        return ExportResult(
            platform_run_id=run.id, url=target.resolve().as_uri(), created=True
        )


def create(settings: Mapping[str, str]) -> FolderExporter:
    # evaltrack passes the settings unchecked, so the factory validates them.
    unknown = sorted(set(settings) - {"directory"})
    if unknown:
        raise ExportSettingsError(f"unknown setting {', '.join(unknown)}")
    if not settings.get("directory"):
        raise ExportSettingsError("the setting directory is missing")
    return FolderExporter(Path(settings["directory"]))
