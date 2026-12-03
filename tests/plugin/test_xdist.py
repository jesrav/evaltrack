"""Eval tests under pytest-xdist.

Each worker records the tests it runs, and the controller saves them as one
run. What an undistributed session refuses before its first test, a
distributed one refuses per test.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from evaltrack.pytest_plugin import (
    _in_xdist_worker,  # pyright: ignore[reportPrivateUsage]
)

from .helpers import (
    EVAL_TEST_SOURCE,
    FLAKY_ONCE_EVALUATOR,
    FLAKY_ONCE_PREAMBLE,
    SENTINEL_TEST_SOURCE,
    RecordedRun,
    find_nodeid,
    make_eval_source,
    read_run,
    run_eval_session,
    run_pytest,
)

pytest_plugins = ["pytester"]


# --- what counts as a worker ---


def test_a_process_xdist_did_not_start_is_no_worker(pytester: pytest.Pytester) -> None:
    assert not _in_xdist_worker(pytester.parseconfig())


def test_a_worker_is_recognized_by_its_worker_input(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = pytester.parseconfig()
    monkeypatch.setattr(config, "workerinput", {}, raising=False)
    assert _in_xdist_worker(config)


def test_a_nested_session_on_a_worker_is_no_worker(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker's environment reaches every pytest session it starts. Only the
    worker's own config carries `workerinput`, so a nested session still saves
    its own run."""
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    assert not _in_xdist_worker(pytester.parseconfig())


# --- sessions with nothing to record ---


def test_xdist_session_of_unmarked_tests_runs(pytester: pytest.Pytester) -> None:
    """The plugin auto-loads on install, so a distributed session that never
    asked for evaltrack must run untouched."""
    pytester.makepyfile(test_x="def test_a():\n    pass\n\ndef test_b():\n    pass\n")
    result = run_pytest(pytester, "-n", "2")
    result.assert_outcomes(passed=2)
    assert result.ret == pytest.ExitCode.OK, (
        "a session with no marked tests must exit as it does without the plugin"
    )


def test_xdist_session_survives_a_marker_typo_it_does_not_run(
    pytester: pytest.Pytester,
) -> None:
    """A worker cannot abort the session over a bad marker, so it reports one
    only on the test that carries it. A deselected test never reports."""
    pytester.makepyfile(
        test_plain="def test_a():\n    pass\n\ndef test_b():\n    pass\n",
        test_evals="import pytest\n\n"
        "@pytest.mark.evaltrack(score_barz={'quality': 0.8})\n"
        "def test_typo():\n    pass\n",
    )
    result = run_pytest(pytester, "-n", "2", "-m", "not evaltrack")
    result.assert_outcomes(passed=2)
    assert result.ret == pytest.ExitCode.OK, (
        "a bad marker on a deselected test must not fail the session"
    )
    assert "INTERNALERROR" not in result.stdout.str(), (
        "a worker must not raise the marker problem as a usage error"
    )


# --- one run from many workers ---

_WEIRD_OUTPUT_PREAMBLE = """\
class _Weird:
    def __repr__(self):
        return "<weird>"
"""

# Every outcome a marked test can reach, an output only `repr()` can store, and
# an unmarked test. The parametrized test gives each worker something to run.
_MIXED_SOURCE = (
    make_eval_source(name="test_passes", preamble=_WEIRD_OUTPUT_PREAMBLE)
    + """\

@pytest.mark.evaltrack
@pytest.mark.parametrize("n", range(4))
def test_many(n):
    '''Evaluates once per parameter.'''
    dataset = Dataset(
        name="d",
        cases=[Case(name=f"c{n}", inputs=n, expected_output=n)],
        evaluators=[_Evaluator()],
    )
    evaltrack.run(lambda: asyncio.run(dataset.evaluate(_task)))

async def _weird_task(x):
    return _Weird()

class _Fails(Evaluator):
    def evaluate(self, ctx):
        return False

@pytest.mark.evaltrack(repeats=2)
def test_repeats():
    dataset = Dataset(name="d", cases=[Case(name="c", inputs="x")], evaluators=[_Evaluator()])
    evaltrack.run(lambda: asyncio.run(dataset.evaluate(_weird_task)))

@pytest.mark.evaltrack
def test_fails():
    dataset = Dataset(name="d", cases=[Case(name="c", inputs="x")], evaluators=[_Fails()])
    evaltrack.run(lambda: asyncio.run(dataset.evaluate(_task)))

@pytest.mark.evaltrack
def test_evaluates_nothing():
    pass

@pytest.mark.evaltrack
@pytest.mark.skip(reason="not today")
def test_skips():
    pass

def test_plain():
    pass
"""
)


def _without_timings(value: Any) -> Any:
    """A stored value with every task duration dropped, since two sessions never
    time alike."""
    if isinstance(value, dict):
        return {
            key: _without_timings(inner)
            for key, inner in value.items()
            if key != "task_duration"
        }
    if isinstance(value, list):
        return [_without_timings(inner) for inner in value]
    return value


def test_a_distributed_session_records_what_an_undistributed_one_does(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """The tests, their order, and everything stored under each."""
    pytester.makepyfile(test_x=_MIXED_SOURCE)
    serial_file, distributed_file = tmp_path / "serial.json", tmp_path / "dist.json"

    serial = run_pytest(pytester, f"--evaltrack-run-file={serial_file}")
    distributed = run_pytest(
        pytester, "-n", "3", f"--evaltrack-run-file={distributed_file}"
    )

    serial.assert_outcomes(passed=7, failed=2, skipped=1)
    distributed.assert_outcomes(passed=7, failed=2, skipped=1)
    assert distributed.ret == pytest.ExitCode.TESTS_FAILED, (
        "the two failing tests decide the exit code, as they do undistributed"
    )
    recorded = read_run(distributed_file)["tests"]
    expected = read_run(serial_file)["tests"]
    assert list(recorded) == list(expected), (
        "the run must be in collection order, not the order the workers finished in"
    )
    assert _without_timings(recorded) == _without_timings(expected)


def test_a_distributed_session_saves_one_run_to_a_repository(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    repository_dir = tmp_path / "repository"
    pytester.makepyfile(test_x=_MIXED_SOURCE)
    result = run_pytest(pytester, "-n", "3", f"--evaltrack-repository={repository_dir}")
    saved = list((repository_dir / "runs").iterdir())
    assert len(saved) == 1, "one session is one run, however many workers ran it"
    run = json.loads(saved[0].read_text())
    assert len(run["tests"]) == 9, "the run must hold the marked tests of all workers"
    assert f"evaltrack ui --run-id {run['id']}" in result.stdout.str(), (
        "the run had failures, so the controller must point at it"
    )


def test_a_session_named_by_its_transports_records_too(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """`-n` is only the shorthand. A session that names its transports is
    distributed just the same, and it never sets `numprocesses`."""
    result, run = run_eval_session(
        pytester, tmp_path, EVAL_TEST_SOURCE, "--dist", "load", "--tx", "2*popen"
    )
    result.assert_outcomes(passed=1)
    assert run.test("test_records_eval")["outcome"] == "passed"


@pytest.mark.parametrize("dist", ["loadscope", "loadfile", "loadgroup", "worksteal"])
def test_every_other_scheduler_records_the_whole_session(
    pytester: pytest.Pytester, tmp_path: Path, dist: str
) -> None:
    result, run = run_eval_session(
        pytester, tmp_path, _MIXED_SOURCE, "-n", "2", "--dist", dist
    )
    result.assert_outcomes(passed=7, failed=2, skipped=1)
    assert len(run.data["tests"]) == 9, "every marked test must be in the run"


def test_stopping_at_the_first_failure_saves_what_ran(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    result, run = run_eval_session(
        pytester, tmp_path, make_eval_source(evaluator="return False"), "-n", "2", "-x"
    )
    result.assert_outcomes(failed=1)
    assert run.test("test_eval")["outcome"] == "failed"


def test_zero_workers_is_unaffected(pytester: pytest.Pytester, tmp_path: Path) -> None:
    """`-n 0` asks xdist for no distribution, a common way to switch it off in a
    shared config. No worker starts, so the session records as usual."""
    out = tmp_path / "run.json"
    pytester.makepyfile(test_x=EVAL_TEST_SOURCE)
    result = run_pytest(pytester, "-n", "0", f"--evaltrack-run-file={out}")
    result.assert_outcomes(passed=1)
    assert find_nodeid(read_run(out), "test_records_eval")


def test_a_flake_rerun_stays_on_the_worker_that_ran_the_test(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    result, run = run_eval_session(
        pytester,
        tmp_path,
        make_eval_source(
            marker="@pytest.mark.evaltrack(flake_reruns=1)",
            preamble=FLAKY_ONCE_PREAMBLE,
            evaluator=FLAKY_ONCE_EVALUATOR,
        ),
        "-n",
        "2",
    )
    result.assert_outcomes(passed=1)
    outcomes = [attempt["outcome"] for attempt in run.case("test_eval")["attempts"]]
    assert outcomes == ["failed", "passed"], (
        "both rounds must reach the controller as one test"
    )


def test_a_large_output_on_a_worker_is_reported(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    result, _ = run_eval_session(
        pytester, tmp_path, make_eval_source(task="return x * 300_000"), "-n", "2"
    )
    result.assert_outcomes(passed=1)
    out = result.stdout.str()
    assert "1 attempt(s) recorded an output larger than 256 KB" in out
    assert "test_x.py::test_eval, case 'c'" in out


def test_a_test_whose_worker_dies_is_recorded_as_errored(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """The worker never sends the test's final record. Leaving the test out
    would make the run look like one that never had it."""
    source = EVAL_TEST_SOURCE + (
        "\n@pytest.mark.evaltrack\ndef test_dies():\n    import os\n    os._exit(1)\n"
    )
    result, run = run_eval_session(pytester, tmp_path, source, "-n", "2")
    result.assert_outcomes(passed=1, failed=1)
    assert run.test("test_dies")["outcome"] == "errored"
    assert run.test("test_dies")["cases"] == {}
    assert run.test("test_records_eval")["outcome"] == "passed", (
        "the test of the worker that lived must still be saved"
    )


def test_a_worker_that_dies_in_setup_leaves_its_test_in_the_run(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """No report of the test reaches the controller before the worker dies."""
    source = EVAL_TEST_SOURCE + (
        "\n@pytest.fixture\ndef dies():\n    import os\n    os._exit(1)\n"
        "\n@pytest.mark.evaltrack\ndef test_dies(dies):\n    pass\n"
    )
    result, run = run_eval_session(pytester, tmp_path, source, "-n", "2")
    result.assert_outcomes(passed=1, failed=1)
    assert run.test("test_dies")["outcome"] == "errored"
    assert run.test("test_dies")["cases"] == {}
    assert run.test("test_dies")["test_file"] == "test_x.py", (
        "the file comes with a test's first report, which this test never sent"
    )
    assert list(run.data["tests"]) == [
        "test_x.py::test_records_eval",
        "test_x.py::test_dies",
    ], "a test with no report must still be stored in collection order"


def test_a_grouped_test_is_recorded_under_its_undistributed_nodeid(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """Under `loadgroup`, xdist adds the group to the nodeid of a grouped test."""
    grouped = '@pytest.mark.xdist_group("gpu")\n@pytest.mark.evaltrack'
    source = make_eval_source(marker=grouped) + (
        f"\n{grouped}\ndef test_evaluates_nothing():\n    pass\n"
    )
    result, run = run_eval_session(
        pytester, tmp_path, source, "-n", "2", "--dist", "loadgroup"
    )
    result.assert_outcomes(passed=1, failed=1)
    assert list(run.data["tests"]) == [
        "test_x.py::test_eval",
        "test_x.py::test_evaluates_nothing",
    ], "the group xdist adds to a nodeid must not reach the run"
    assert run.case("test_eval")["outcome"] == "passed", (
        "the eval must be stored with the test, not under another nodeid"
    )


def test_a_value_that_cannot_be_dumped_fails_only_its_own_test(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    source = make_eval_source(task="return {frozenset([1]): x}")
    source += """
async def _plain_task(x):
    return x

@pytest.mark.evaltrack
def test_other():
    dataset = Dataset(name="d", cases=[Case(name="c", inputs="x")], evaluators=[_Evaluator()])
    evaltrack.run(lambda: asyncio.run(dataset.evaluate(_plain_task)))
"""
    result, run = run_eval_session(pytester, tmp_path, source, "-n", "2")
    # The test fails in its body, and again where its record is sent.
    result.assert_outcomes(passed=1, failed=1, errors=1)
    out = result.stdout.str()
    assert "INTERNALERROR" not in out, "the worker's session must go on"
    assert "could not serialize what test_x.py::test_eval recorded" in out
    assert run.test("test_eval")["outcome"] == "errored"
    assert run.test("test_eval")["cases"] == {}
    assert run.test("test_other")["outcome"] == "passed", (
        "the rest of the run must still be saved"
    )


_REPORT_SPY_CONFTEST = """\
import os
import pathlib

def pytest_runtest_logreport(report):
    # A worker's own reports carry the record to the controller.
    if "PYTEST_XDIST_WORKER" in os.environ:
        return
    if any(name.startswith("evaltrack") for name in vars(report)):
        pathlib.Path("LEAKED").write_text(report.nodeid)
"""


def test_the_controller_shows_no_other_plugin_the_recorded_test(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """A plugin that dumps whole reports would write the outputs where the run
    file's permissions do not protect them."""
    pytester.makeconftest(_REPORT_SPY_CONFTEST)
    result, run = run_eval_session(pytester, tmp_path, EVAL_TEST_SOURCE, "-n", "2")
    result.assert_outcomes(passed=1)
    assert run.test("test_records_eval")["outcome"] == "passed", (
        "the controller itself must still take the record"
    )
    assert not (pytester.path / "LEAKED").exists(), (
        "another plugin saw a report that still carried the record"
    )


# --- refused per test, since a worker cannot abort the session ---


def _assert_refused_without_running(
    result: pytest.RunResult, pytester: pytest.Pytester, run: RecordedRun
) -> None:
    """The session must use `SENTINEL_TEST_SOURCE`, whose two marked tests are
    the ones refused."""
    result.assert_outcomes(errors=2)
    assert result.ret == pytest.ExitCode.TESTS_FAILED, (
        "a worker refuses by failing its tests, which is not a usage error"
    )
    assert "INTERNALERROR" not in result.stdout.str(), (
        "the refusal must not crash the controller"
    )
    assert not (pytester.path / "SENTINEL").exists(), (
        "the refusal must come before any eval body runs"
    )
    assert not run.path.exists(), "a session that evaluated nothing saves no run"


def test_a_bad_marker_fails_its_test_on_a_worker(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    source = make_eval_source(
        marker="@pytest.mark.evaltrack(score_barz={'quality': 0.8})"
    )
    source += "\ndef test_plain():\n    pass\n"
    result, run = run_eval_session(pytester, tmp_path, source, "-n", "2")
    result.assert_outcomes(passed=1, errors=1)
    out = result.stdout.str()
    assert "unknown kwarg 'score_barz'" in out
    assert "Did you mean 'score_bars'?" in out
    assert "INTERNALERROR" not in out, "the refusal must not crash the controller"
    assert not run.path.exists(), "a session that evaluated nothing saves no run"


def test_an_unusable_repository_fails_every_marked_test_before_it_evaluates(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    pytester.makepyfile(test_x=SENTINEL_TEST_SOURCE)
    result = run_pytest(pytester, "-n", "2", f"--evaltrack-repository={blocker}/repo")
    _assert_refused_without_running(result, pytester, RecordedRun(tmp_path / "none"))
    assert "evaltrack repository: cannot create" in result.stdout.str()


def test_an_unusable_repository_spares_unmarked_tests(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    pytester.makepyfile(test_x=EVAL_TEST_SOURCE + "\ndef test_plain():\n    pass\n")
    result = run_pytest(pytester, "-n", "2", f"--evaltrack-repository={blocker}/repo")
    result.assert_outcomes(passed=1, errors=1)


def test_dist_each_is_refused(pytester: pytest.Pytester, tmp_path: Path) -> None:
    """`--dist each` runs every test on every worker, and a test records one
    eval per run. Each of the two workers refuses both marked tests."""
    out = tmp_path / "run.json"
    pytester.makepyfile(test_x=SENTINEL_TEST_SOURCE)
    result = run_pytest(
        pytester, "-n", "2", "--dist", "each", f"--evaltrack-run-file={out}"
    )
    result.assert_outcomes(errors=4)
    assert "does not support `--dist each`" in result.stdout.str()
    assert not (pytester.path / "SENTINEL").exists(), (
        "the refusal must come before any eval body runs"
    )
    assert not out.exists(), "a session that evaluated nothing saves no run"


_ONE_WORKER_REFUSED_CONFTEST = """\
import os

from evaltrack.core.errors import RepositoryUnavailableError
from evaltrack.pytest_plugin import _repository_opener_key

def _refuse(url):
    raise RepositoryUnavailableError("gw0 cannot reach it")

def pytest_configure(config):
    if os.environ.get("PYTEST_XDIST_WORKER") == "gw0":
        config.stash[_repository_opener_key] = _refuse
"""


def test_a_repository_one_worker_cannot_use_saves_no_run(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """The other worker's tests evaluate, so there is a partial run to refuse."""
    repository_dir = tmp_path / "repository"
    pytester.makeconftest(_ONE_WORKER_REFUSED_CONFTEST)
    pytester.makepyfile(test_x=_MIXED_SOURCE)
    result = run_pytest(pytester, "-n", "2", f"--evaltrack-repository={repository_dir}")
    outcomes = result.parseoutcomes()
    assert outcomes.get("errors", 0) > 0, "gw0 must have refused its marked tests"
    assert outcomes.get("passed", 0) > 1, "the other worker must have evaluated"
    assert not list(repository_dir.glob("runs/*")), (
        "a run that lacks one worker's evals must not be saved"
    )
    err = result.stderr.str()
    assert "did not save run" in err
    assert "evaltrack repository: gw0 cannot reach it" in err
