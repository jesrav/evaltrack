"""`evaltrack prune-files`, which deletes the files that no run names."""

from pathlib import Path

from evaltrack.repositories import open_repository

from .helpers import run_cli, seed_run_in_repo

_ORPHAN = b"\x00\x01 held by no run"


def test_prune_files_deletes_the_files_no_run_names(tmp_path: Path) -> None:
    url = str(tmp_path / "repository")
    seed_run_in_repo(url)
    orphan = open_repository(url).save_file(_ORPHAN)

    result = run_cli(["prune-files", "--repository", url])

    assert result.code == 0, result.err
    assert result.out_lines == ["deleted 1 file(s) that no run names, and kept 0"]
    assert open_repository(url).load_file(orphan) is None


def test_a_dry_run_says_what_would_go_and_keeps_it(tmp_path: Path) -> None:
    url = str(tmp_path / "repository")
    orphan = open_repository(url).save_file(_ORPHAN)

    result = run_cli(["prune-files", "--repository", url, "--dry-run"])

    assert result.code == 0, result.err
    assert result.out_lines == ["would delete 1 file(s) that no run names, and kept 0"]
    assert open_repository(url).load_file(orphan) == _ORPHAN
