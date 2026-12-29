"""Records each test's rounds during a pytest session and produces a
`RunRecord`. The run's id is a ULID assigned at construction."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ulid import ULID

from evaltrack.core.errors import EvalDefinitionError
from evaltrack.core.eval_round import EvalRound
from evaltrack.core.projection import build_case_records, build_case_views
from evaltrack.core.run_context import RunContext
from evaltrack.core.run_record import (
    FAILING_OUTCOMES,
    RUN_SCHEMA_VERSION,
    MarkerSettings,
    RecordedBy,
    RecordedTest,
    RunRecord,
    TestOutcome,
    dump_output_json,
)
from evaltrack.core.run_views import RunViews, TestViews

LARGE_OUTPUT_BYTES: int = 256 * 1024
"""The stored size above which an attempt's output is reported as large."""


@dataclass(frozen=True)
class LargeOutput:
    """One attempt whose stored output is larger than the recorder's limit.

    Attributes:
        nodeid: The test that recorded it.
        case_id: The case the attempt belongs to.
        size: The output's stored size in bytes.
    """

    nodeid: str
    case_id: str
    size: int


@dataclass
class _TestAccumulator:
    """What the recorder accumulates for one test. A marked test that was
    collected but never evaluated, because it skipped or died in setup, has an
    entry here with no rounds."""

    rounds: list[EvalRound] = field(default_factory=list)
    settings: MarkerSettings | None = None
    outcome: TestOutcome | None = None
    docstring: str | None = None
    test_file: str | None = None


def _second_eval_error(nodeid: str) -> EvalDefinitionError:
    """The refusal for a second top-level eval, whether the test body evaluated
    twice or the whole test ran again."""
    return EvalDefinitionError(
        f"test {nodeid!r} already recorded an eval, and a test records one: "
        "the test's verdict is that eval's. Put a second eval in a test of its "
        "own. For repetition, use the marker's repeats= or flake_reruns=, "
        "which add rounds to the eval already recorded. If a plugin that "
        "re-runs failed tests ran this test again, keep that plugin off your "
        "eval tests. See "
        "https://github.com/jesrav/evaltrack/blob/main/docs/flakiness.md"
        "#rerun-on-failure-flake_reruns"
    )


class EvalRecorder:
    """Records the rounds of every eval in one session. It can also hold tests
    that another recorder built, which become part of the same run.

    Args:
        context: Run metadata. Only `to_run_record` reads it, so it can be
            assigned later.
        run_id: Defaults to a fresh ULID.
        created_at: Defaults to the current UTC time.
        large_output_bytes: The stored size above which an attempt's output is
            listed in `large_outputs`.
    """

    def __init__(
        self,
        context: RunContext | None = None,
        *,
        run_id: str | None = None,
        created_at: datetime | None = None,
        large_output_bytes: int = LARGE_OUTPUT_BYTES,
    ) -> None:
        self.id: str = run_id or str(ULID())
        self.created_at: datetime = created_at or datetime.now(UTC)
        self.context: RunContext = context or RunContext()
        self.large_output_bytes: int = large_output_bytes
        self.large_outputs: list[LargeOutput] = []
        # The run is the union of two stores. `_accumulators` holds the tests this
        # recorder records itself, as rounds. `_received` holds the tests that
        # arrived already built. A test in both is stored as received.
        self._accumulators: dict[str, _TestAccumulator] = {}
        self._received: dict[str, RecordedTest] = {}
        self._received_views: dict[str, TestViews] = {}
        # Only reorders the stored tests. It never drops one.
        self._test_order: dict[str, int] | None = None

    def _get_accumulator(self, nodeid: str) -> _TestAccumulator:
        return self._accumulators.setdefault(nodeid, _TestAccumulator())

    @property
    def has_rounds(self) -> bool:
        # A received test has a marker exactly when it recorded a round.
        return any(rec.rounds for rec in self._accumulators.values()) or any(
            test.marker is not None for test in self._received.values()
        )

    @property
    def has_failures(self) -> bool:
        outcomes = [rec.outcome for rec in self._accumulators.values()]
        outcomes += [test.outcome for test in self._received.values()]
        return any(outcome in FAILING_OUTCOMES for outcome in outcomes)

    def has_evaluated(self, nodeid: str) -> bool:
        """Whether the test recorded a top-level eval."""
        rec = self._accumulators.get(nodeid)
        return rec is not None and bool(rec.rounds)

    def add_round(
        self,
        nodeid: str,
        eval_round: EvalRound,
        *,
        continuing: bool = False,
        settings: MarkerSettings | None = None,
    ) -> None:
        """Record one round for a test. The first round's `settings` is kept.

        Args:
            continuing: True for every round after the test's first, whichever
                marker setting asked for it.

        Raises:
            EvalDefinitionError: when the test has already started an eval and this
                is not another round of it. A test records one eval.
        """
        rec = self._get_accumulator(nodeid)
        if not continuing and rec.rounds:
            raise _second_eval_error(nodeid)
        rec.rounds.append(eval_round)
        if rec.settings is None:
            rec.settings = settings or MarkerSettings()
        self._note_large_outputs(nodeid, eval_round)

    def _note_large_outputs(self, nodeid: str, eval_round: EvalRound) -> None:
        """Measured per attempt, so that the report can name the case."""
        for attempt in eval_round.attempts:
            if attempt.output is None:
                continue
            size = len(dump_output_json(attempt))
            if size > self.large_output_bytes:
                self.large_outputs.append(LargeOutput(nodeid, attempt.case_id, size))

    def set_test_outcome(self, nodeid: str, outcome: TestOutcome) -> None:
        """Record a test's pytest outcome, the authoritative pass/fail for the test."""
        self._get_accumulator(nodeid).outcome = outcome

    def get_test_outcome(self, nodeid: str) -> TestOutcome | None:
        """The outcome recorded so far, or None while the test has none."""
        rec = self._accumulators.get(nodeid)
        return rec.outcome if rec is not None else None

    def set_test_file(self, nodeid: str, test_file: str | None) -> None:
        self._get_accumulator(nodeid).test_file = test_file

    def set_test_docstring(self, nodeid: str, docstring: str | None) -> None:
        """Record the test's docstring. An empty one is ignored."""
        if docstring:
            self._get_accumulator(nodeid).docstring = docstring

    def build_recorded_test(self, nodeid: str) -> RecordedTest:
        """The `RecordedTest` for one test, from what this recorder has recorded
        of it so far. A test it has not seen gives one with no cases and no
        outcome.

        This is for a session that several recorders share, where only one of
        them saves the run. Each of the others builds its tests one at a time,
        and the saving one takes them with `add_recorded_test`.
        """
        return self._build_from_accumulator(
            self._accumulators.get(nodeid, _TestAccumulator())
        )

    def build_test_views(self, nodeid: str) -> TestViews | None:
        """The views of one test, for the cases `build_recorded_test` gives it.
        None when the test has no view."""
        rec = self._accumulators.get(nodeid)
        cases = build_case_views(rec.rounds) if rec is not None else {}
        return TestViews(cases=cases) if cases else None

    def add_recorded_test(
        self,
        nodeid: str,
        recorded: RecordedTest,
        *,
        large_outputs: Iterable[LargeOutput] = (),
        views: TestViews | None = None,
    ) -> None:
        """Add a test that another recorder built to this run. A test added again
        replaces the earlier one, its large outputs and its views included.

        Args:
            large_outputs: The test's entries for `large_outputs`.
            views: The test's views, from `build_test_views`.
        """
        self._received[nodeid] = recorded
        if views is None:
            self._received_views.pop(nodeid, None)
        else:
            self._received_views[nodeid] = views
        kept = [large for large in self.large_outputs if large.nodeid != nodeid]
        self.large_outputs = [*kept, *large_outputs]

    def set_test_order(self, nodeids: Sequence[str]) -> None:
        """Store the run's tests in this order instead of the order they were
        recorded in. A test not named here sorts last."""
        self._test_order = {nodeid: rank for rank, nodeid in enumerate(nodeids)}

    def to_run_record(self) -> RunRecord:
        """Build the recorded state into a `RunRecord`, with each test's rounds merged
        into multi-attempt cases."""
        tests = {
            nodeid: self._build_from_accumulator(rec)
            for nodeid, rec in self._accumulators.items()
        }
        tests.update(self._received)
        if self._test_order is not None:
            order = self._test_order
            # The sort is stable, so unnamed tests keep their recorded order.
            tests = dict(
                sorted(tests.items(), key=lambda kv: order.get(kv[0], len(order)))
            )
        return RunRecord(
            run_schema_version=RUN_SCHEMA_VERSION,
            id=self.id,
            created_at=self.created_at,
            recorded_by=RecordedBy.from_installed(),
            commit=self.context.commit,
            worktree_dirty=self.context.worktree_dirty,
            labels=self.context.labels,
            tests=tests,
        )

    def to_run_views(self) -> RunViews | None:
        """The views of the run `to_run_record` builds, which are stored beside
        it. None when no test has a view."""
        tests = {
            nodeid: views
            for nodeid in self._accumulators
            if nodeid not in self._received
            and (views := self.build_test_views(nodeid)) is not None
        }
        tests.update(self._received_views)
        return RunViews(run_id=self.id, tests=tests) if tests else None

    def _build_from_accumulator(self, rec: _TestAccumulator) -> RecordedTest:
        """Details come from the first round. Round-level failures come from every
        round, since a rerun is another attempt at the same eval and each round
        failed for its own reason."""
        # The fallback only satisfies the type checker.
        settings = (rec.settings or MarkerSettings()) if rec.rounds else None
        first = rec.rounds[0] if rec.rounds else None
        return RecordedTest(
            cases=build_case_records(rec.rounds, repeats=settings.repeats)
            if settings
            else {},
            errors=[error for round_ in rec.rounds for error in round_.errors],
            marker=settings,
            runner=first.runner if first else None,
            outcome=rec.outcome,
            docstring=rec.docstring,
            test_file=rec.test_file,
            details=first.details if first else {},
        )
