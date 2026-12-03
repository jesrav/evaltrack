"""The pytest plugin. Records each test's eval and fails the test when a case fails.

A marked test that records no eval fails. At session end the run is saved to a
repository, or written as JSON with `--evaltrack-run-file`.

Under pytest-xdist each worker records the tests it runs and sends every one to
the controller on the test's own reports. Only the controller saves, so a
distributed session still makes one run.
"""

import dataclasses
import inspect
import os
import sys
import uuid
from collections.abc import Callable, Generator, Sequence
from difflib import get_close_matches
from pathlib import Path
from typing import Annotated, Any

import pytest
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictInt,
    ValidationError,
    model_validator,
)
from pydantic_core import PydanticCustomError

from evaltrack.config import load_config, resolve_local
from evaltrack.context import detect
from evaltrack.core.errors import RepositoryUnavailableError
from evaltrack.core.recorder import EvalRecorder, LargeOutput
from evaltrack.core.run_context import RunContext
from evaltrack.core.run_record import (
    MarkerSettings,
    RecordedTest,
    dump_plain,
    dump_plain_json,
    dump_run_json,
)
from evaltrack.marked_test import MarkedTest, bind_marked_test
from evaltrack.repositories import RunRepository, open_repository

# A test puts its own git runner and dirty check here, instead of running git.
_git_runner_key: pytest.StashKey[Callable[[list[str]], str | None]] = pytest.StashKey()
_dirty_check_key: pytest.StashKey[Callable[[], bool | None]] = pytest.StashKey()
_repository_opener_key: pytest.StashKey[Callable[[str], RunRepository]] = (
    pytest.StashKey()
)


def _in_xdist_worker(config: pytest.Config) -> bool:
    """`workerinput` is the attribute xdist sets on a worker's config. The
    `PYTEST_XDIST_WORKER` variable is not used, since a nested session started from
    a worker inherits it."""
    return hasattr(config, "workerinput")


# --- options and session state ---


@dataclasses.dataclass
class _SessionState:
    """Per-session state, held in `config.stash` so nested sessions never share it."""

    recorder: EvalRecorder
    output_file: str | None
    repository_url: str | None
    failed_run_id: str | None = None
    # Set on a worker, which cannot abort the session with a usage error, and on
    # the controller once a worker reports it.
    repository_problem: str | None = None


_state_key: pytest.StashKey[_SessionState] = pytest.StashKey()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("evaltrack", "evaltrack")

    group.addoption(
        "--evaltrack-repository",
        action="store",
        default=None,
        dest="evaltrack_repository",
        help="Where to save the run: a directory or a URL, e.g. ./.evaltrack, "
        "azure://account/container[/prefix] or s3://bucket[/prefix]. Overrides "
        "$EVALTRACK_LOCAL and [tool.evaltrack].local.",
    )

    group.addoption(
        "--evaltrack-run-file",
        action="store",
        default=None,
        dest="evaltrack_run_file",
        help="Write the recorded run as JSON to this path instead of saving to a "
        "repository. Used by CI before `evaltrack push`.",
    )


def _validate_output_path(output_file: str) -> None:
    """Reject a path the plugin cannot write. The nearest directory that already
    exists must be writable."""
    path = Path(output_file)
    if path.is_dir():
        raise pytest.UsageError(
            f"--evaltrack-run-file: {output_file} is a directory, expected a file path"
        )
    ancestor = path.parent
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    if not ancestor.is_dir():
        raise pytest.UsageError(
            f"--evaltrack-run-file: cannot create {output_file}: "
            f"{ancestor} is not a directory"
        )
    if not os.access(ancestor, os.W_OK):
        raise pytest.UsageError(
            f"--evaltrack-run-file: cannot create {output_file}: "
            f"{ancestor} is not writable"
        )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "evaltrack(score_bars=, repeats=, flake_reruns=, reliability_target=, "
        "eval_version=): record the eval this test runs and fail the test when "
        "a case fails or a task or evaluator raises. Each kwarg, with its "
        "default, is in https://github.com/jesrav/evaltrack/blob/main/docs/"
        "configuration.md#marker-keyword-arguments",
    )

    output_file = config.getoption("evaltrack_run_file", default=None)
    cli_repository = config.getoption("evaltrack_repository", default=None)

    if output_file and cli_repository:
        raise pytest.UsageError(
            "choose one of --evaltrack-run-file or --evaltrack-repository, not both"
        )
    if output_file:
        _validate_output_path(output_file)

    # A broken pyproject.toml is a user error, so no traceback.
    try:
        evaltrack_config = load_config(Path(config.rootpath))
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc

    recorder = EvalRecorder()

    # The default target is anchored to the project (nearest pyproject.toml),
    # not to the rootdir.
    repository_url = (
        None
        if output_file
        else resolve_local(
            evaltrack_config, override=cli_repository, start=Path(config.rootpath)
        )
    )
    state = _SessionState(
        recorder=recorder,
        output_file=output_file,
        repository_url=repository_url,
    )
    config.stash[_state_key] = state
    if not _in_xdist_worker(config):
        config.pluginmanager.register(_WorkerResults(state), "evaltrack-worker-results")


# --- the marker ---


def _reject_bool(value: object) -> object:
    """Refuse a bool where a score bar belongs. `FiniteFloat` takes an int and a
    bool is an int, so `score_bars={"q": True}` would be a bar of 1.0. The counts
    need no guard, since `StrictInt` refuses a bool already."""
    if isinstance(value, bool):
        raise PydanticCustomError("float_type", "Input should be a valid number")
    return value


_ScoreBarValue = Annotated[FiniteFloat, BeforeValidator(_reject_bool)]


class MarkerKwargs(BaseModel):
    """What `@pytest.mark.evaltrack(...)` accepts.

    An unknown kwarg, a bool where a number belongs, and a count that is not an
    integer are all refused.
    """

    model_config = ConfigDict(extra="forbid")

    score_bars: dict[str, _ScoreBarValue] = Field(default_factory=dict)
    repeats: StrictInt = Field(default=1, ge=1)
    flake_reruns: StrictInt = Field(default=0, ge=0)
    reliability_target: FiniteFloat | None = Field(default=None, gt=0, le=1)
    eval_version: str | None = None

    @model_validator(mode="after")
    def _one_direction(self) -> "MarkerKwargs":
        if self.repeats > 1 and self.flake_reruns > 0:
            raise ValueError(
                "repeats= demands consistency and flake_reruns= absorbs "
                "flakiness. A test sets one or the other, not both"
            )
        return self


def _resolve_marker_kwargs(node: pytest.Item) -> dict[str, Any]:
    """Merge the marker chain. Each kwarg comes from the closest marker that sets
    it, `score_bars` as a whole dict."""
    merged: dict[str, Any] = {}
    # `iter_markers` yields closest first.
    for marker in node.iter_markers("evaltrack"):
        for key, value in marker.kwargs.items():
            merged.setdefault(key, value)
    return merged


def _describe_marker_problems(exc: ValidationError) -> str:
    """Every problem in one marker, each as `<kwarg>: <message>`. A typo in a kwarg
    is the common mistake, so an unknown one gets a suggestion."""
    allowed = list(MarkerKwargs.model_fields)
    described: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error["loc"])
        if error["type"] == "extra_forbidden":
            match = get_close_matches(loc, allowed, n=1)
            hint = f" Did you mean {match[0]!r}?" if match else ""
            described.append(
                f"unknown kwarg {loc!r} (allowed: {', '.join(allowed)}).{hint}"
            )
        else:
            described.append(f"{loc}: {error['msg']}" if loc else error["msg"])
    return "; ".join(described)


# --- collection ---


def _find_repository_problem(config: pytest.Config) -> str | None:
    """Why the repository cannot take the run, or None when it can."""
    url = config.stash[_state_key].repository_url
    if url is None:
        return None
    opener = config.stash.get(_repository_opener_key, open_repository)
    try:
        repository = opener(url)
        repository.verify_available()
        repository.verify_writable()
    except (ValueError, ImportError, RepositoryUnavailableError) as exc:
        return f"evaltrack repository: {exc}"
    return None


def _find_marker_problem(item: pytest.Item) -> str | None:
    """What is wrong with the item's merged marker chain, or None. The merge
    keeps every marker's kwargs, so a typo in a shadowed module-level marker is
    still found."""
    markers = list(item.iter_markers("evaltrack"))
    if any(marker.args for marker in markers):
        return (
            f"{item.nodeid}: @pytest.mark.evaltrack takes no positional "
            "arguments, only keywords"
        )
    if not markers:
        return None
    try:
        MarkerKwargs(**_resolve_marker_kwargs(item))
    except ValidationError as exc:
        return (
            f"{item.nodeid}: invalid @pytest.mark.evaltrack marker: "
            f"{_describe_marker_problems(exc)}"
        )
    return None


_nodeid_key: pytest.StashKey[str] = pytest.StashKey()


def pytest_itemcollected(item: pytest.Item) -> None:
    item.stash[_nodeid_key] = item.nodeid


def _recorded_nodeid(item: pytest.Item) -> str:
    """The nodeid a test is recorded under, which is the one it was collected
    with. xdist's `loadgroup` renames a grouped test on a worker, and a test
    must be stored under one name however the session is distributed."""
    return item.stash.get(_nodeid_key, item.nodeid)


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Check the marker of every marked test, deselected tests included, before
    any test runs."""
    if _in_xdist_worker(config):
        # A usage error raised here would crash the controller with an
        # INTERNALERROR naming nothing. A worker checks each test at its setup
        # instead.
        return
    for item in items:
        problem = _find_marker_problem(item)
        if problem is not None:
            raise pytest.UsageError(problem)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Check the repository once the final selection is known. A session with no
    marked tests does not contact it."""
    config = session.config
    if config.getoption("collectonly"):
        return
    marked = [item for item in session.items if item.get_closest_marker("evaltrack")]
    if not marked:
        return
    if _in_xdist_worker(config):
        workeroutput: dict[str, Any] = config.workeroutput  # pyright: ignore[reportAttributeAccessIssue]
        workeroutput[_MARKED_TESTS_KEY] = {
            item.nodeid: _recorded_nodeid(item) for item in marked
        }
    problem = _find_repository_problem(config)
    if problem is None:
        return
    if _in_xdist_worker(config):
        # The controller collects no items, so it cannot make this check
        # itself. Every marked test fails at its setup instead.
        config.stash[_state_key].repository_problem = problem
        return
    raise pytest.UsageError(problem)


# --- one test ---


# xdist resets `dist` on a worker's config, so the controller passes it on.
_DIST_EACH_KEY = "evaltrack_dist_each"

# Where a worker's output names its marked tests: the nodeid each is recorded
# under, by the nodeid xdist reports it with.
_MARKED_TESTS_KEY = "evaltrack_marked_tests"

_DIST_EACH_REFUSAL = (
    "evaltrack does not support `--dist each`: every worker runs every test, "
    "and a test records one eval per run. Use another --dist mode, or run the "
    "marked tests in a session of their own."
)


def pytest_runtest_setup(item: pytest.Item) -> None:
    """On a pytest-xdist worker, fail a marked test for what would have ended an
    undistributed session before its first test."""
    if item.get_closest_marker("evaltrack") is None:
        return
    config = item.config
    if not _in_xdist_worker(config):
        return
    workerinput: dict[str, Any] = getattr(config, "workerinput", {})
    problem = (
        (_DIST_EACH_REFUSAL if workerinput.get(_DIST_EACH_KEY) else None)
        or _find_marker_problem(item)
        or config.stash[_state_key].repository_problem
    )
    if problem is not None:
        pytest.fail(problem, pytrace=False)


@pytest.fixture(autouse=True)
def _evaltrack_context(  # pyright: ignore[reportUnusedFunction]
    request: pytest.FixtureRequest,
) -> Generator[None]:
    """Bind a `MarkedTest` to a test carrying the marker. The binding covers one
    test, from its setup to its teardown, so an eval belongs to the test that ran
    it."""
    node = request.node
    if node.get_closest_marker("evaltrack") is None:
        yield
        return

    state = request.config.stash[_state_key]
    recorder = state.recorder

    kwargs = MarkerKwargs(**_resolve_marker_kwargs(node))
    marked_test = MarkedTest(
        _recorded_nodeid(node),
        recorder=recorder,
        settings=MarkerSettings(
            score_bars=kwargs.score_bars,
            repeats=kwargs.repeats,
            flake_reruns=kwargs.flake_reruns,
            reliability_target=kwargs.reliability_target,
            eval_version=kwargs.eval_version,
        ),
    )

    with bind_marked_test(marked_test):
        yield


def _describe_missing_eval(nodeid: str) -> str:
    """The failure text for a marked test that passed without evaluating."""
    return (
        f"evaltrack: {nodeid} is marked @pytest.mark.evaltrack but recorded no "
        "eval, so any score bars on the marker were never checked and nothing "
        "was saved for this test.\n"
        "Run the eval from the test body itself with evaltrack.run(), or drop "
        "the marker if this test is not an eval.\n"
        "evaltrack is bound to a test from the start of its setup to the end of "
        "the test. An eval run from a fixture shared with other tests, or from a "
        "thread the test starts, happens outside that and does not count."
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Record a marked test's pytest outcome, and fail one that evaluated nothing.

    Runs after every phase, including a setup that failed, so a test that never
    reached its body is still recorded.
    """
    report = yield
    if item.get_closest_marker("evaltrack") is None:
        return report
    _record_outcome(item, call=call, report=report)
    if _in_xdist_worker(item.config):
        _attach_recorded_test(report, item=item)
    return report


def _test_file_of(nodeid: str) -> str:
    return nodeid.split("::", 1)[0]


def _record_outcome(
    item: pytest.Item, *, call: pytest.CallInfo[None], report: pytest.TestReport
) -> None:
    recorder = item.config.stash[_state_key].recorder

    # The nodeid keys the recorder, so two same-named tests in different
    # modules do not collide.
    nodeid = _recorded_nodeid(item)
    recorder.set_test_file(nodeid, _test_file_of(nodeid))
    test_fn = getattr(item, "obj", None)
    if test_fn is not None:
        recorder.set_test_docstring(nodeid, inspect.getdoc(test_fn))

    # Setup records an outcome too, so a broken fixture gets an outcome.
    if call.when == "setup":
        if report.skipped:
            recorder.set_test_outcome(nodeid, "skipped")
        elif report.failed:
            recorder.set_test_outcome(nodeid, "errored")
        return

    if call.when == "teardown":
        # Only a pass is changed: any other outcome came from the test itself,
        # so a failing teardown must not overwrite it.
        if report.failed and recorder.get_test_outcome(nodeid) == "passed":
            recorder.set_test_outcome(nodeid, "errored")
        return

    if call.when != "call":
        return

    # pytest files an xfailed test under `skipped` and a non-strict xpass under
    # `passed`. A strict xpass has no `wasxfail` and falls through to `failed`.
    if hasattr(report, "wasxfail"):
        recorder.set_test_outcome(nodeid, "xpassed" if report.passed else "xfailed")
    elif report.passed:
        if recorder.has_evaluated(nodeid):
            recorder.set_test_outcome(nodeid, "passed")
        else:
            report.outcome = "failed"
            report.longrepr = _describe_missing_eval(nodeid)
            # `errored` rather than `failed`, since no eval reached a verdict.
            recorder.set_test_outcome(nodeid, "errored")
    elif report.skipped:
        recorder.set_test_outcome(nodeid, "skipped")
    # `pytest.fail()` raises `Failed`, not `AssertionError`. Any other exception
    # is a crash.
    elif call.excinfo is not None and not isinstance(
        call.excinfo.value, (AssertionError, pytest.fail.Exception)
    ):
        recorder.set_test_outcome(nodeid, "errored")
    else:
        recorder.set_test_outcome(nodeid, "failed")


# --- pytest-xdist: from the worker that ran a test to the controller ---

# The report attribute a worker's recorded test travels on. pytest serializes a
# report's extra attributes along with it, so no channel of its own is needed.
_RECORDED_TEST_ATTR = "evaltrack_recorded_test"


class _WorkerRecordedTest(BaseModel):
    """One test as its worker recorded it."""

    nodeid: str
    test: RecordedTest
    large_outputs: list[LargeOutput] = []
    repository_problem: str | None = None


def _encode(sent: _WorkerRecordedTest) -> str:
    return dump_plain_json(dump_plain(sent)).decode()


def _attach_recorded_test(report: pytest.TestReport, *, item: pytest.Item) -> None:
    """Put the test, as recorded so far, on its setup and teardown reports.

    The setup report tells the controller the test is marked before its body
    runs, so that a worker crash mid-test still leaves the test in the run. The
    teardown report carries the final record. The call report carries none,
    since the record would cross the wire twice.
    """
    if report.when == "call":
        return
    state = item.config.stash[_state_key]
    recorder = state.recorder
    nodeid = _recorded_nodeid(item)
    final = report.when == "teardown"
    sent = _WorkerRecordedTest(
        nodeid=nodeid,
        test=recorder.build_recorded_test(nodeid),
        large_outputs=[
            large
            for large in recorder.large_outputs
            if final and large.nodeid == nodeid
        ],
        repository_problem=state.repository_problem,
    )
    try:
        encoded = _encode(sent)
    except Exception as exc:
        # An exception here would end the worker's session. The test fails
        # instead, and the run stores it without what could not be dumped.
        stand_in = RecordedTest(
            outcome="errored",
            docstring=sent.test.docstring,
            test_file=sent.test.test_file,
        )
        encoded = _encode(
            sent.model_copy(update={"test": stand_in, "large_outputs": []})
        )
        report.outcome = "failed"
        report.longrepr = (
            f"evaltrack: could not serialize what {nodeid} recorded, so the run "
            "stores the test as errored, with no cases. "
            f"{type(exc).__name__}: {exc}"
        )
    setattr(report, _RECORDED_TEST_ATTR, encoded)


class _WorkerResults:
    """Collects into the session's recorder what pytest-xdist workers recorded.
    Registered on every session that is not itself a worker, and idle in one
    that distributes nothing."""

    def __init__(self, state: _SessionState) -> None:
        self._state = state
        self._recorder = state.recorder
        self._collected: Sequence[str] = ()
        # Both map the nodeid xdist reports a marked test with to the nodeid it
        # is recorded under. `_reported` holds the tests a report arrived for.
        # `_marked` holds every marked test, once some worker has finished.
        self._reported: dict[str, str] = {}
        self._marked: dict[str, str] = {}
        self._crashed: list[str] = []

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(
        self, node: object, ids: Sequence[str]
    ) -> None:  # noqa: ARG002
        # Every worker collects the same tests, so the first answer is enough.
        if not self._collected:
            self._collected = ids

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node: Any) -> None:
        node.workerinput[_DIST_EACH_KEY] = node.config.getoption("dist") == "each"

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any, error: object) -> None:  # noqa: ARG002
        # A worker that died sends no output.
        workeroutput: dict[str, Any] = getattr(node, "workeroutput", {})
        self._marked.update(workeroutput.get(_MARKED_TESTS_KEY, {}))

    # First, so that no other plugin sees the record on the report.
    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        encoded = getattr(report, _RECORDED_TEST_ATTR, None)
        if encoded is not None:
            # pytest keeps every report until the session ends.
            delattr(report, _RECORDED_TEST_ATTR)
            sent = _WorkerRecordedTest.model_validate_json(encoded)
            self._recorder.add_recorded_test(
                sent.nodeid, sent.test, large_outputs=sent.large_outputs
            )
            self._reported[report.nodeid] = sent.nodeid
            if sent.repository_problem is not None:
                self._state.repository_problem = sent.repository_problem
            return
        # xdist reports a test whose worker died under a phase of its own,
        # in place of the reports the worker never sent.
        if report.failed and report.when not in ("setup", "call", "teardown"):
            self._crashed.append(report.nodeid)

    # First, so that the run is complete and in order before it is saved.
    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self) -> None:
        recorded_nodeids = self._marked | self._reported
        for crashed in self._crashed:
            nodeid = recorded_nodeids.get(crashed)
            if nodeid is None:
                continue
            if crashed not in self._reported:
                # The worker died before the test's first report, which would
                # have carried the file.
                self._recorder.set_test_file(nodeid, _test_file_of(nodeid))
            self._recorder.set_test_outcome(nodeid, "errored")
        # Reports arrive in whatever order the workers finish.
        if self._collected:
            self._recorder.set_test_order(
                [recorded_nodeids.get(nodeid, nodeid) for nodeid in self._collected]
            )


# --- saving the run ---


def _detect_run_context(config: pytest.Config) -> RunContext:
    """Detect the context from git and the environment. It is rooted at the tested
    project, not at the directory pytest ran from."""
    return detect(
        git_runner=config.stash.get(_git_runner_key, None),
        dirty_check=config.stash.get(_dirty_check_key, None),
        cwd=config.rootpath,
    )


def _write_run_file(recorder: EvalRecorder, path: Path) -> None:
    """Write to a uniquely named sibling file, then rename it. A crash then cannot
    leave torn JSON, and a planted symlink cannot redirect the write."""
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # A run holds prompts and model output, so it is owner-only, like a
        # run the plugin saves to a file repository.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as staged:
            staged.write(dump_run_json(recorder.to_run_record()))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _save_recorded_run(config: pytest.Config) -> bool:
    """Save the recorded run. Returns False when a run was recorded and could not
    be saved."""
    state = config.stash[_state_key]
    recorder = state.recorder
    if not recorder.has_rounds:
        return True

    if state.repository_problem is not None:
        # The tests of the worker that reported it did not evaluate, so the run
        # is partial. An undistributed session would have saved none.
        print(
            f"\nevaltrack: did not save run {recorder.id}, because a worker "
            f"could not use the repository. {state.repository_problem}",
            file=sys.stderr,
        )
        return False

    # Only now, with an eval to save, is the git context worth a subprocess.
    recorder.context = _detect_run_context(config)

    if state.output_file:
        run_path = Path(state.output_file)
        try:
            _write_run_file(recorder, run_path)
        except Exception as exc:
            print(
                f"\nevaltrack: could not write run {recorder.id} to {run_path}. "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return False
        print(f"\nevaltrack: wrote run to {run_path}")
        return True

    url = state.repository_url
    if url is None:
        return True
    # Reported, because a silent fallback hides a broken CI setup.
    try:
        repository = open_repository(url)
        repository.save_run(recorder.to_run_record())
    except Exception as exc:
        print(
            f"\nevaltrack: could not save run {recorder.id} to {url}. "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return False
    print(f"\nevaltrack: saved run {recorder.id} to {url}")

    # Stashed rather than printed, because a print here lands above the traceback.
    if recorder.has_failures:
        state.failed_run_id = recorder.id
    return True


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:  # noqa: ARG001
    if _in_xdist_worker(session.config):
        # The controller holds every worker's tests and saves the one run.
        return
    if not _save_recorded_run(session.config):
        # Reported rather than raised, because an exception here loses the
        # FAILURES section.
        # An already-failing status stands.
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.INTERNAL_ERROR


_LARGE_OUTPUT_HINT = (
    "A large output makes the run slow to open. Return only what the "
    "evaluators need from the task, or register a converter for the type of "
    "the output. See https://github.com/jesrav/evaltrack/blob/main/docs/"
    "outputs.md#large-outputs"
)


def _format_size(size: int) -> str:
    return f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1024**2:.1f} MB"


def describe_large_outputs(
    large_outputs: list[LargeOutput], *, limit: int
) -> list[str]:
    """One line per test, which names the case with the largest output."""
    by_test: dict[str, list[LargeOutput]] = {}
    for large in large_outputs:
        by_test.setdefault(large.nodeid, []).append(large)
    lines = [
        f"{len(large_outputs)} attempt(s) recorded an output larger than "
        f"{_format_size(limit)}:"
    ]
    for nodeid, in_test in by_test.items():
        largest = max(in_test, key=lambda large: large.size)
        others = len(in_test) - 1
        more = f" (and {others} more in this test)" if others else ""
        lines.append(
            f"    {nodeid}, case {largest.case_id!r}: {_format_size(largest.size)}{more}"
        )
    lines.append(_LARGE_OUTPUT_HINT)
    return lines


# pluggy passes hook arguments positionally, so they cannot be keyword-only.
def pytest_terminal_summary(  # noqa: PLR0917
    terminalreporter: pytest.TerminalReporter,
    exitstatus: int,  # noqa: ARG001
    config: pytest.Config,
) -> None:
    """Show the dashboard hint and the large outputs in their own section near the
    failure list."""
    state = config.stash[_state_key]
    run_id = state.failed_run_id
    large_outputs = state.recorder.large_outputs
    if run_id is None and not large_outputs:
        return
    terminalreporter.write_sep("=", "evaltrack", cyan=True, bold=True)
    if run_id is not None:
        terminalreporter.write_line(
            f"Run {run_id} had failures. Inspect it in the dashboard:"
        )
        terminalreporter.write_line(
            f"    evaltrack ui --run-id {run_id}", cyan=True, bold=True
        )
    if large_outputs:
        for line in describe_large_outputs(
            large_outputs, limit=state.recorder.large_output_bytes
        ):
            terminalreporter.write_line(line, yellow=True)
