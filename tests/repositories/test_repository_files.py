"""The files a repository keeps for its runs, and copying a run's files into one."""

import hashlib
from pathlib import Path

import pytest

from evaltrack.core.errors import CorruptRecordError, InvalidIdentifierError
from evaltrack.core.files import collect_files
from evaltrack.core.run_record import RecordedTest, RunRecord
from evaltrack.repositories import RunRepository, delete_unreferenced_files
from evaltrack.repositories.files import (
    DirectorySink,
    copy_run_files,
    copy_run_files_to_directory,
    files_directory_of,
    read_files_from_directory,
    stored_files_of,
)

from ..factories import make_case_result, make_eval_run, make_run_id
from ..fakes import MemoryStore

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 12
_PDF = b"%PDF-1.7\n\xff\xfe"


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _record_run_with_files(directory: Path) -> RunRecord:
    """A run that holds the PNG twice and the PDF once, with their content in
    `directory`."""
    with collect_files(DirectorySink(directory)):
        case = make_case_result(
            "P", inputs={"a": _PNG, "again": _PNG}, metadata={"doc": _PDF}
        )
    return make_eval_run(tests={"t": RecordedTest(cases={"c": case})})


def test_a_saved_file_is_loaded_by_its_hash() -> None:
    repo = RunRepository(MemoryStore())
    assert repo.save_file(_PNG) == _sha(_PNG)
    assert repo.load_file(_sha(_PNG)) == _PNG
    assert list(repo.list_files()) == [_sha(_PNG)]


def test_a_file_that_is_not_stored_loads_as_none() -> None:
    assert RunRepository(MemoryStore()).load_file(_sha(_PNG)) is None


def test_a_name_that_is_no_hash_is_refused() -> None:
    with pytest.raises(InvalidIdentifierError):
        RunRepository(MemoryStore()).load_file("../runs/x")


def test_the_stored_files_of_a_run_come_once_each(tmp_path: Path) -> None:
    run = _record_run_with_files(tmp_path)
    assert [file.sha256 for file in stored_files_of(run)] == [_sha(_PNG), _sha(_PDF)]


def test_copying_a_runs_files_writes_each_once(tmp_path: Path) -> None:
    run = _record_run_with_files(tmp_path)
    repo = RunRepository(MemoryStore())
    copied = copy_run_files(
        run, read=read_files_from_directory(tmp_path), destination=repo
    )
    assert len(copied.copied) == 2
    assert repo.load_file(_sha(_PDF)) == _PDF

    again = copy_run_files(
        run, read=read_files_from_directory(tmp_path), destination=repo
    )
    assert (len(again.copied), len(again.already_there)) == (0, 2)


def test_a_file_the_source_lacks_is_reported_and_the_rest_is_copied(
    tmp_path: Path,
) -> None:
    run = _record_run_with_files(tmp_path)
    (tmp_path / _sha(_PNG)).unlink()
    repo = RunRepository(MemoryStore())
    copied = copy_run_files(
        run, read=read_files_from_directory(tmp_path), destination=repo
    )
    assert [file.sha256 for file in copied.missing] == [_sha(_PNG)]
    assert list(repo.list_files()) == [_sha(_PDF)]


def test_content_that_does_not_match_its_hash_is_not_stored_under_it(
    tmp_path: Path,
) -> None:
    run = _record_run_with_files(tmp_path)
    (tmp_path / _sha(_PNG)).write_bytes(b"something else")
    repo = RunRepository(MemoryStore())
    copied = copy_run_files(
        run, read=read_files_from_directory(tmp_path), destination=repo
    )
    assert [file.sha256 for file in copied.missing] == [_sha(_PNG)]
    assert repo.load_file(_sha(_PNG)) is None


def test_a_run_file_keeps_its_files_in_a_directory_beside_it(tmp_path: Path) -> None:
    spool = tmp_path / "spool"
    run = _record_run_with_files(spool)
    beside = files_directory_of(tmp_path / "run.json")
    copy_run_files_to_directory(
        run, read=read_files_from_directory(spool), directory=beside
    )
    assert beside == tmp_path / "run.json.files"
    assert (beside / _sha(_PNG)).read_bytes() == _PNG
    assert (beside / _sha(_PDF)).read_bytes() == _PDF


# --- removing files ---

_ORPHAN = b"\x00\x01 held by no run"


def _save_run_with_files(repo: RunRepository, directory: Path) -> RunRecord:
    run = _record_run_with_files(directory)
    copy_run_files(run, read=read_files_from_directory(directory), destination=repo)
    repo.save_run(run)
    return run


def test_cleanup_deletes_only_the_files_no_run_names(tmp_path: Path) -> None:
    repo = RunRepository(MemoryStore())
    _save_run_with_files(repo, tmp_path)
    orphan = repo.save_file(_ORPHAN)

    cleanup = delete_unreferenced_files(repo)

    assert (cleanup.removed, cleanup.kept) == ([orphan], 2)
    assert sorted(repo.list_files()) == sorted([_sha(_PNG), _sha(_PDF)])


def test_a_dry_run_names_the_files_and_deletes_none() -> None:
    repo = RunRepository(MemoryStore())
    orphan = repo.save_file(_ORPHAN)

    cleanup = delete_unreferenced_files(repo, dry_run=True)

    assert cleanup.removed == [orphan]
    assert repo.load_file(orphan) == _ORPHAN


def test_the_files_of_a_deleted_run_go_unless_another_run_holds_them(
    tmp_path: Path,
) -> None:
    repo = RunRepository(MemoryStore())
    deleted = _save_run_with_files(repo, tmp_path)
    with collect_files(DirectorySink(tmp_path)):
        shared = make_case_result("P", inputs={"a": _PNG})
    repo.save_run(make_eval_run(tests={"t": RecordedTest(cases={"c": shared})}))
    repo.delete_run_unchecked(deleted.id)

    cleanup = delete_unreferenced_files(repo)

    assert cleanup.removed == [_sha(_PDF)]
    assert list(repo.list_files()) == [_sha(_PNG)]


def test_a_run_of_another_schema_keeps_its_files() -> None:
    store = MemoryStore()
    repo = RunRepository(store)
    held = repo.save_file(_PNG)
    newer = (
        '{"schema_version": 999, "shape": "unknown", "values": '
        f'[{{"$binary": {{"sha256": "{held}", "size": {len(_PNG)}}}}}]}}'
    )
    store.write(newer.encode(), f"runs/{make_run_id('newer')}.json")

    assert delete_unreferenced_files(repo).removed == []
    assert repo.load_file(held) == _PNG


def test_cleanup_deletes_nothing_when_a_run_cannot_be_read() -> None:
    store = MemoryStore()
    repo = RunRepository(store)
    orphan = repo.save_file(_ORPHAN)
    store.write(b"{ torn", f"runs/{make_run_id('torn')}.json")

    with pytest.raises(CorruptRecordError):
        delete_unreferenced_files(repo)
    assert repo.load_file(orphan) == _ORPHAN


def test_deleting_a_file_that_is_not_stored_does_nothing() -> None:
    RunRepository(MemoryStore()).delete_file(_sha(_PNG))


def test_deleting_under_a_name_that_is_no_hash_is_refused() -> None:
    with pytest.raises(InvalidIdentifierError):
        RunRepository(MemoryStore()).delete_file("../runs/x")
