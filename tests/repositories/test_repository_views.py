"""A repository keeps the views of a run beside the run, under the run's id."""

import hashlib
from pathlib import Path

import pytest

from evaltrack.core.errors import CorruptRecordError, UnsupportedSchemaError
from evaltrack.core.files import collect_files
from evaltrack.core.run_record import dump_run_json
from evaltrack.core.run_views import RunViews, dump_run_views_json
from evaltrack.repositories import (
    RunRepository,
    delete_run_if_unreferenced,
    delete_unreferenced_files,
)
from evaltrack.repositories.files import (
    DirectorySink,
    copy_run_files,
    copy_run_files_to_directory,
    read_files_from_directory,
    stored_files_of,
)
from evaltrack.repositories.store import ObjectNotFoundError
from evaltrack.repositories.views import (
    load_readable_views,
    read_views_file,
    views_file_of,
    write_views_file,
)
from evaltrack.views import View, blocks

from ..factories import make_run_views
from ..fakes import MemoryStore
from .helpers import RepositoryFactory, StoreFactory, make_run

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x03" * 12
_SHA = hashlib.sha256(_PNG).hexdigest()


def _views_of(run_id: str, view: View | None = None) -> RunViews:
    return make_run_views(run_id, views={"inputs": view or View(summary="shown")})


def test_saved_views_are_loaded_by_the_id_of_their_run(
    repository_factory: RepositoryFactory,
) -> None:
    repo = repository_factory()
    run = make_run()
    views = _views_of(run.id)
    repo.save_views(views)
    repo.save_run(run)
    assert repo.load_views(run.id) == views


def test_a_run_saved_without_views_has_none(
    repository_factory: RepositoryFactory,
) -> None:
    repo = repository_factory()
    run = make_run()
    repo.save_run(run)
    assert repo.load_views(run.id) is None


def test_the_views_are_not_listed_as_a_run(
    repository_factory: RepositoryFactory,
) -> None:
    repo = repository_factory()
    run = make_run()
    repo.save_views(_views_of(run.id))
    repo.save_run(run)
    assert [summary.id for summary in repo.list_runs()] == [run.id]


def test_a_deleted_run_takes_its_views_with_it(store_factory: StoreFactory) -> None:
    store = store_factory()
    repo = RunRepository(store)
    run = make_run()
    repo.save_views(_views_of(run.id))
    repo.save_run(run)

    assert delete_run_if_unreferenced(repo, run.id) == run.id

    assert repo.load_views(run.id) is None
    with pytest.raises(ObjectNotFoundError):
        store.read(f"views/{run.id}.json")


def test_views_that_do_not_parse_are_reported_as_corrupt() -> None:
    store = MemoryStore()
    repo = RunRepository(store)
    run = make_run()
    store.write(b"{not json", f"views/{run.id}.json")
    with pytest.raises(CorruptRecordError, match="unreadable views"):
        repo.load_views(run.id)


def test_views_of_a_newer_schema_are_reported_as_skew() -> None:
    store = MemoryStore()
    repo = RunRepository(store)
    run = make_run()
    newer = _views_of(run.id).model_copy(update={"views_schema_version": 999})
    store.write(dump_run_views_json(newer), f"views/{run.id}.json")
    with pytest.raises(UnsupportedSchemaError):
        repo.load_views(run.id)


@pytest.mark.parametrize("stored", [b"{not json", b'{"views_schema_version": 999}'])
def test_a_page_gets_no_views_when_they_cannot_be_read(
    stored: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    store = MemoryStore()
    repo = RunRepository(store)
    run = make_run()
    repo.save_run(run)
    store.write(stored, f"views/{run.id}.json")
    assert load_readable_views(repo, run) is None
    assert f"run {run.id} is shown without its views" in caplog.text


# --- the files a view names ---


def _views_with_an_image(run_id: str, directory: Path) -> RunViews:
    """Views that hold the PNG, with its content in `directory`."""
    with collect_files(DirectorySink(directory)):
        view = View(blocks=[blocks.image(_PNG)])
    return _views_of(run_id, view)


def test_a_file_that_only_a_view_names_is_one_of_the_stored_files(
    tmp_path: Path,
) -> None:
    run = make_run()
    views = _views_with_an_image(run.id, tmp_path)
    assert _SHA not in dump_run_json(run).decode()
    assert stored_files_of(run) == []
    assert [stored.sha256 for stored in stored_files_of(run, views=views)] == [_SHA]


def test_copying_the_files_of_a_run_takes_those_of_its_views(tmp_path: Path) -> None:
    run = make_run()
    views = _views_with_an_image(run.id, tmp_path / "source")
    read = read_files_from_directory(tmp_path / "source")
    repo = RunRepository(MemoryStore())

    copied = copy_run_files(run, read=read, destination=repo, views=views)
    beside = copy_run_files_to_directory(
        run, read=read, directory=tmp_path / "beside", views=views
    )

    assert [stored.sha256 for stored in copied.copied] == [_SHA]
    assert [stored.sha256 for stored in beside.copied] == [_SHA]
    assert repo.load_file(_SHA) == _PNG
    assert (tmp_path / "beside" / _SHA).read_bytes() == _PNG


def test_cleanup_keeps_a_file_that_only_a_view_names(tmp_path: Path) -> None:
    run = make_run()
    views = _views_with_an_image(run.id, tmp_path)
    repo = RunRepository(MemoryStore())
    copy_run_files(
        run, read=read_files_from_directory(tmp_path), destination=repo, views=views
    )
    repo.save_views(views)
    repo.save_run(run)

    assert delete_unreferenced_files(repo).removed == []
    repo.delete_run_unchecked(run.id)
    assert delete_unreferenced_files(repo).removed == [_SHA]


# --- beside a run file ---


def test_views_written_beside_a_run_file_are_read_back(tmp_path: Path) -> None:
    run = make_run()
    run_file = tmp_path / "run.json"
    views = _views_of(run.id)
    write_views_file(views, run_file=run_file)
    assert views_file_of(run_file) == tmp_path / "run.json.views.json"
    assert read_views_file(run, run_file=run_file) == views


def test_a_run_file_with_no_views_beside_it_has_none(tmp_path: Path) -> None:
    assert read_views_file(make_run(), run_file=tmp_path / "run.json") is None


def test_writing_no_views_removes_those_of_an_earlier_run(tmp_path: Path) -> None:
    run_file = tmp_path / "run.json"
    write_views_file(_views_of(make_run().id), run_file=run_file)
    write_views_file(None, run_file=run_file)
    assert not views_file_of(run_file).exists()


def test_views_of_another_run_beside_a_run_file_are_not_read(tmp_path: Path) -> None:
    """A run file copied alone, to beside the views of an earlier run."""
    run_file = tmp_path / "run.json"
    write_views_file(_views_of(make_run().id), run_file=run_file)
    assert read_views_file(make_run(), run_file=run_file) is None


def test_views_beside_a_run_file_that_do_not_parse_are_not_read(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    run_file = tmp_path / "run.json"
    views_file_of(run_file).write_bytes(b"{not json")
    assert read_views_file(make_run(), run_file=run_file) is None
    assert "shown without its views" in caplog.text
