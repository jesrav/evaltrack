"""The files a repository keeps for its runs, and copying a run's files into one."""

import hashlib
from pathlib import Path

import pytest

from evaltrack.core.errors import InvalidIdentifierError
from evaltrack.core.files import collect_files
from evaltrack.core.run_record import RecordedTest, RunRecord
from evaltrack.repositories import RunRepository
from evaltrack.repositories.files import (
    DirectorySink,
    copy_run_files,
    copy_run_files_to_directory,
    files_directory_of,
    read_files_from_directory,
    stored_files_of,
)

from ..factories import make_case_result, make_eval_run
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
