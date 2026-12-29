"""The evaltrack command line."""

import argparse
import importlib.metadata
import os
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from pydantic import ValidationError

from evaltrack.config import (
    DEFAULT_LOCAL_PATH,
    LOCAL_ENV,
    REMOTE_ENV,
    ConfiguredRemote,
    EvaltrackConfig,
    RepositoryRole,
    load_config,
    names_a_url,
    resolve_local,
    resolve_remote,
)
from evaltrack.core.errors import (
    CorruptRecordError,
    EvaltrackError,
    InvalidIdentifierError,
    RepositoryUnavailableError,
)
from evaltrack.core.refs import BASELINE_REF, Ref, RefKind, ReflogEntry
from evaltrack.core.run_record import (
    RunRecord,
    dump_run_json,
    parse_run_json,
)
from evaltrack.exporters import (
    ExportError,
    ExportResult,
    ExportSettingsError,
    RunSource,
    load_exporter,
)
from evaltrack.readback.mainline import NoRemote
from evaltrack.readback.run_view import INLINE_VALUE_BYTES
from evaltrack.report.page import collect_report_data, render_report
from evaltrack.repositories import (
    RunRepository,
    RunSummary,
    delete_unreferenced_files,
    open_repository,
    promote,
)
from evaltrack.repositories.files import (
    copy_run_files,
    files_directory_of,
    read_files_from_directory,
)
from evaltrack.repositories.views import read_views_file

# The dashboard is unauthenticated, so it binds loopback only.
_UI_HOST = "127.0.0.1"

# sysexits.h EX_SOFTWARE, clear of the command exit codes.
_EXIT_INTERNAL_ERROR = 70

DEFAULT_REPORT_PATH = "evaltrack-report.html"

_ISSUES_URL = "https://github.com/jesrav/evaltrack/issues"


# --- entry point ---


def main(argv: list[str] | None = None) -> int:
    """Run one invocation and return the exit code ([`docs/cli.md`][exit-codes] lists
    them)."""
    args = _build_parser().parse_args(argv)
    try:
        # Every subparser stores its handler, and the parser refuses a session
        # with none.
        code = args.func(args)
        # Flush here rather than at exit. A closed pipe raises at the flush,
        # and at exit nothing is left to catch it.
        sys.stdout.flush()
        return code
    except BrokenPipeError:
        return _end_on_broken_pipe()
    except (EvaltrackError, ValueError, ImportError, OSError) as exc:
        # User errors and environment problems get a clean message, no traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception:
        traceback.print_exc()
        print(
            "error: this is a bug in evaltrack. Please report it at "
            f"{_ISSUES_URL} with the traceback above.",
            file=sys.stderr,
        )
        return _EXIT_INTERNAL_ERROR


def _end_on_broken_pipe() -> int:
    """Point stdout at the null device, so the interpreter's shutdown flush cannot fail
    again."""
    try:
        stdout_fd = sys.stdout.fileno()
    except (OSError, ValueError):
        # Captured stdout has no descriptor.
        return 0
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, stdout_fd)
    finally:
        os.close(devnull_fd)
    return 0


# --- the parser ---


def _int_in_range(lo: int, hi: int | None, *, what: str) -> Callable[[str], int]:
    """Argparse type for an int of at least `lo` and, unless None, at most `hi`. A
    rejection names the value as `what`."""

    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid int value: {text!r}") from None
        if value < lo:
            raise argparse.ArgumentTypeError(f"{what} is at least {lo}, got {value}")
        if hi is not None and value > hi:
            raise argparse.ArgumentTypeError(f"{what} is at most {hi}, got {value}")
        return value

    return parse


def _add_repository_flags(
    command: argparse.ArgumentParser, *, required: bool, url_help: str
) -> None:
    """Add the mutually exclusive `--repository`, `--local` and `--remote` flags."""
    group = command.add_mutually_exclusive_group(required=required)
    group.add_argument(
        "--repository",
        default=None,
        dest="repository_url",
        help=url_help,
    )
    group.add_argument(
        "--local",
        action="store_true",
        default=False,
        help=f"The configured local repository: ${LOCAL_ENV}, then "
        f"[tool.evaltrack].local, else {DEFAULT_LOCAL_PATH} under the project.",
    )
    group.add_argument(
        "--remote",
        action="store_true",
        default=False,
        help=f"The configured remote repository: ${REMOTE_ENV}, then "
        "[tool.evaltrack].remote.",
    )


def _build_parser() -> argparse.ArgumentParser:
    # Subparsers do not inherit `allow_abbrev`, so every `add_parser` repeats it.
    parser = argparse.ArgumentParser(
        prog="evaltrack",
        description="Record, push, and promote evaltrack runs.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"evaltrack {importlib.metadata.version('evaltrack')}",
    )
    # Required, so a missing subcommand is a usage error rather than a silent
    # success. `evaltrack "$CMD"` with an empty variable must not exit 0.
    sub = parser.add_subparsers(dest="command", required=True)

    push = sub.add_parser(
        "push",
        help="Copy a run JSON file into a repository.",
        allow_abbrev=False,
    )
    push.set_defaults(func=_cmd_push)
    push.add_argument(
        "--run-file",
        required=True,
        type=Path,
        help="Path to a run JSON file (typically produced by "
        "`pytest --evaltrack-run-file`).",
    )
    _add_repository_flags(
        push,
        required=False,
        url_help="Repository path or URL. Defaults to the configured remote.",
    )
    push.add_argument(
        "--ref",
        default=None,
        help="If set, point this ref at the run after saving.",
    )
    push.add_argument(
        "--commit",
        default=None,
        help="Record this commit on the reflog entry written by --ref.",
    )
    push.add_argument(
        "--pr",
        type=_int_in_range(1, None, what="a PR number"),
        default=None,
        help="Record this PR number on the reflog entry written by --ref.",
    )
    push.add_argument(
        "--title",
        default=None,
        help="Record this PR title on the reflog entry written by --ref (needs --pr).",
    )

    promote = sub.add_parser(
        "promote",
        help="Move `baseline` to the run that <ref> targets and append a reflog entry.",
        allow_abbrev=False,
    )
    promote.set_defaults(func=_cmd_promote)
    promote.add_argument("ref", help="Source ref to promote (for example pr/123).")
    _add_repository_flags(
        promote,
        required=False,
        url_help="Repository path or URL. Defaults to the configured remote.",
    )
    promote.add_argument(
        "--commit",
        default=None,
        help="Squash-merge commit SHA to record on the baseline reflog. Not "
        "recorded if baseline already points at the run.",
    )
    promote.add_argument(
        "--cleanup",
        action="store_true",
        default=False,
        help="After the promote, delete the source ref and its superseded runs. "
        "The promoted run survives, because baseline still reaches it.",
    )

    runs = sub.add_parser(
        "runs",
        help="List recorded runs, newest first.",
        allow_abbrev=False,
    )
    runs.set_defaults(func=_cmd_runs)
    _add_repository_flags(runs, required=True, url_help="Repository path or URL.")
    runs.add_argument(
        "--limit",
        type=_int_in_range(1, None, what="the limit"),
        default=20,
        help="How many runs to list (default 20).",
    )

    refs = sub.add_parser(
        "refs",
        help="List refs and the runs they point at.",
        allow_abbrev=False,
    )
    refs.set_defaults(func=_cmd_refs)
    _add_repository_flags(refs, required=True, url_help="Repository path or URL.")

    prune_files = sub.add_parser(
        "prune-files",
        help="Delete the stored files that no run names.",
        allow_abbrev=False,
    )
    prune_files.set_defaults(func=_cmd_prune_files)
    _add_repository_flags(
        prune_files, required=True, url_help="Repository path or URL."
    )
    prune_files.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=False,
        help="Say how many files would be deleted, and delete nothing.",
    )

    export = sub.add_parser(
        "export",
        help="Print a recorded run as JSON, or copy it to another platform.",
        allow_abbrev=False,
        description=(
            "Print a recorded run as JSON. With --to, copy the run to another "
            "platform instead (experimental). The repository stays the source "
            "of truth, and the platform gets a copy that includes the inputs "
            "and outputs of every case. An exporter is a plugin, installed "
            "beside evaltrack. evaltrack does not ship any exporters."
        ),
    )
    # Which arguments are required depends on --to, and argparse cannot express
    # that. So they are all optional here, and the command checks them itself.
    # It reports a problem through `export.error`, so the output and the exit
    # code are the same as for argparse's own errors.
    export.set_defaults(func=_cmd_export, usage_error=export.error)
    export.add_argument(
        "run_id", nargs="?", default=None, help="The run id (ULID) to export."
    )
    _add_repository_flags(
        export, required=False, url_help="Repository path or URL the run lives in."
    )
    export.add_argument(
        "--to",
        dest="exporter",
        default=None,
        help="Copy the run to a platform instead of printing it, with the "
        "installed exporter plugin of this name.",
    )
    export.add_argument(
        "--ref",
        default=None,
        help="With --to: export the run this ref points at, for example pr/123.",
    )
    export.add_argument(
        "--run-file",
        type=Path,
        default=None,
        help="With --to: export the run in this run JSON file. No repository is read.",
    )
    export.add_argument(
        "--set",
        dest="settings",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="With --to: one setting of the exporter, such as project=evals. "
        "Repeat it for more. It wins over the same key in the "
        "[tool.evaltrack.export.<exporter>] table.",
    )

    report = sub.add_parser(
        "report",
        help="Write a single-file HTML report of a recorded run.",
        allow_abbrev=False,
        description=(
            "Write one HTML file that shows a recorded run as the dashboard "
            "does. The run is embedded, so the page opens anywhere with no "
            "server and no network. When the remote has a baseline, the page "
            "also holds the run's history over the mainline and the baseline "
            "run to compare against."
        ),
    )
    report.set_defaults(func=_cmd_report)
    subject = report.add_mutually_exclusive_group(required=True)
    subject.add_argument(
        "--run-id",
        dest="run_id",
        help="The run id (ULID) to report.",
    )
    subject.add_argument(
        "--ref",
        default=None,
        help="Report the run this ref points at, for example pr/123 or baseline.",
    )
    subject.add_argument(
        "--run-file",
        type=Path,
        default=None,
        help="Report the run in this run JSON file (typically produced by "
        "`pytest --evaltrack-run-file`). No repository is read for the run.",
    )
    _add_repository_flags(
        report,
        required=False,
        url_help="Repository path or URL. Defaults to the configured remote.",
    )
    report.add_argument(
        "--full",
        action="store_true",
        default=False,
        help="Embed every value whole. Without it, a value over 16 KB is left "
        "out of the page and its preview and size stand in, so the file "
        "stays small.",
    )
    report.add_argument(
        "--embed-files",
        dest="embed_files",
        action="store_true",
        default=False,
        help="Embed every stored file of the run in the page. Without it, the "
        "page embeds only images up to 256 KB, and shows any other file by "
        "its name and size.",
    )
    report.add_argument(
        "--output",
        default=DEFAULT_REPORT_PATH,
        help=f"The file to write, or - for stdout (default {DEFAULT_REPORT_PATH}).",
    )

    ui = sub.add_parser(
        "ui",
        help="Serve the dashboard over the configured repositories.",
        allow_abbrev=False,
        description=(
            "Serve the dashboard and print its URL. The repositories "
            "come from the configuration, not from flags. Local is "
            "$EVALTRACK_LOCAL, then [tool.evaltrack].local, else "
            "./.evaltrack under the project. The remote is "
            "$EVALTRACK_REMOTE, then [tool.evaltrack].remote, and is mounted "
            "only when one of them names it."
        ),
    )
    ui.set_defaults(func=_cmd_ui)
    ui.add_argument(
        "--port",
        type=_int_in_range(1, 65535, what="a port (1-65535)"),
        default=8765,
        help="Bind port, 1-65535 (default 8765).",
    )
    ui.add_argument(
        "--run-id",
        default=None,
        dest="run_id",
        help="Point the printed URL at this run.",
    )

    return parser


# --- opening a repository ---


def _require_remote(config: EvaltrackConfig) -> ConfiguredRemote:
    """The configured remote, required."""
    remote = resolve_remote(config)
    if remote is None:
        raise ValueError(
            f"no remote configured. Set ${REMOTE_ENV} or add "
            "[tool.evaltrack].remote to pyproject.toml. You can also name a "
            "repository with --repository <path-or-url>, --local or --remote."
        )
    return remote


@dataclass(frozen=True)
class _OpenedRepository:
    """An open repository and the URL it was opened from."""

    repository: RunRepository
    url: str


def _open_target_repository(
    args: argparse.Namespace, *, config: EvaltrackConfig | None = None
) -> _OpenedRepository:
    """Open the repository the command acts on: the one the flags name, or the
    remote, echoed to stderr.
    `config` is read here only when it is needed and not given, so a named
    repository costs no read at all."""
    source: str | None = None
    if args.repository_url is not None:
        url = args.repository_url
        if not url.strip():
            # Not read as an absent flag. Falling back to the configured
            # remote would retarget the push without saying so.
            raise ValueError(
                "--repository is empty. Name a path or URL, or use --local or "
                "--remote for a configured repository. An unset shell variable "
                "expands to an empty string, so check the value you passed."
            )
    else:
        if config is None:
            config = load_config()
        if args.local:
            url = resolve_local(config)
        elif args.remote:
            url = _require_remote(config).url
        else:
            default = _require_remote(config)
            url = default.url
            source = default.source
    repository = open_repository(url)
    # Echoed after the open, so a URL the open rejects is never announced.
    if source is not None:
        print(f"using repository {url} (from {source})", file=sys.stderr)
    return _OpenedRepository(repository, url)


def _same_location(one: str, other: str) -> bool:
    """Whether two repository locations name the same place. A directory is
    compared by its absolute path, a URL as written."""
    if names_a_url(one) or names_a_url(other):
        return one == other
    return os.path.abspath(os.path.expanduser(one)) == os.path.abspath(
        os.path.expanduser(other)
    )


def _refuse_baseline_in_local(
    target: _OpenedRepository, config: EvaltrackConfig
) -> bool:
    """If `target` is the local repository, print why `baseline` cannot be written there
    and return True. The role decides, so a remote that is a directory passes."""
    remote = resolve_remote(config)
    if remote is not None and _same_location(target.url, remote.url):
        return False
    if not _same_location(target.url, resolve_local(config)):
        return False
    print(
        f"error: {BASELINE_REF!r} lives on the remote, and {target.url} is the "
        "local repository. Add a remote to [tool.evaltrack] in pyproject.toml "
        "and write there:\n"
        '    remote = "<path-or-url>"',
        file=sys.stderr,
    )
    return True


# --- the commands ---


def _describe_run_errors(exc: ValidationError) -> str:
    """Render the rejected fields without their values, which are whatever file the
    caller named: a mistyped --run-file points at one holding secrets."""
    return "".join(
        f"\n  {'.'.join(str(part) for part in error['loc']) or 'file'}: {error['msg']}"
        for error in exc.errors(include_input=False)
    )


def _read_run_file(path: Path) -> RunRecord:
    """The run in the run file at `path`.

    Raises:
        ValueError: when the file is missing or does not parse as a run.
    """
    if not path.exists():
        raise ValueError(f"run file not found: {path}")
    if not path.is_file():
        raise ValueError(f"not a file: {path}")
    try:
        return parse_run_json(path.read_bytes())
    except ValidationError as exc:
        raise ValueError(
            f"{path} does not parse as a run file:{_describe_run_errors(exc)}"
        ) from None


def _cmd_push(args: argparse.Namespace) -> int:
    ref_metadata_given = (
        args.commit is not None or args.pr is not None or args.title is not None
    )
    if args.ref is None and ref_metadata_given:
        print(
            "error: --commit/--pr/--title only apply to the reflog entry written "
            "by --ref. Pass --ref or drop them.",
            file=sys.stderr,
        )
        return 2
    if args.title is not None and args.pr is None:
        print(
            "error: --title records a PR title, so it needs --pr.",
            file=sys.stderr,
        )
        return 2
    # Read before touching the repository, so an unreadable file fails before
    # anything is saved.
    run = _read_run_file(args.run_file)
    config = load_config()
    target = _open_target_repository(args, config=config)
    if args.ref == BASELINE_REF and _refuse_baseline_in_local(target, config):
        return 2
    if args.ref is not None:
        # Before the save, so an invalid name cannot leave an orphan run behind.
        target.repository.validate_ref_name(args.ref)
    views = read_views_file(run, run_file=args.run_file)
    # The files and the views first, so a pushed run never names a file that is
    # not there, and never lacks its views.
    files = copy_run_files(
        run,
        read=read_files_from_directory(files_directory_of(args.run_file)),
        destination=target.repository,
        views=views,
    )
    if views is not None:
        target.repository.save_views(views)
    target.repository.save_run(run)
    if files.copied:
        print(f"pushed {len(files.copied)} file(s) of the run")
    if files.missing:
        print(
            f"warning: {len(files.missing)} file(s) of the run are not in "
            f"{files_directory_of(args.run_file)}, so the run shows them by "
            "their fingerprint",
            file=sys.stderr,
        )

    if args.ref is not None:
        target.repository.move_ref(
            args.ref,
            run.id,
            commit=args.commit,
            pr=args.pr,
            title=args.title,
        )
        print(f"pushed run {run.id} to {target.url}. ref {args.ref} -> {run.id}")
    else:
        print(f"pushed run {run.id} to {target.url}")
    return 0


def _cmd_promote(args: argparse.Namespace) -> int:
    if args.ref == BASELINE_REF:
        print(
            f"error: cannot promote {BASELINE_REF!r}: promoting the baseline "
            "onto itself does nothing, and --cleanup would delete the "
            "baseline ref. Pass a source ref such as pr/123.",
            file=sys.stderr,
        )
        return 2
    config = load_config()
    target = _open_target_repository(args, config=config)
    if _refuse_baseline_in_local(target, config):
        return 2
    result = promote(
        target.repository, args.ref, commit=args.commit, cleanup=args.cleanup
    )
    baseline = result.baseline
    # Print the reflog's commit rather than the flag, since a re-promote keeps
    # the tip's stored commit.
    print(
        f"promoted {args.ref} -> baseline ({baseline.run_id})"
        + (f" at commit {_printable(baseline.commit)}" if baseline.commit else "")
    )
    if result.cleanup is not None:
        print(f"cleaned up {args.ref} and its superseded runs")
    return 0


def _cmd_runs(args: argparse.Namespace) -> int:
    target = _open_target_repository(args)
    listed = 0
    for listed, summary in enumerate(target.repository.list_runs(), start=1):
        print(_format_run(summary))
        if listed == args.limit:
            break
    if not listed:
        print(f"note: {target.url} holds no runs yet", file=sys.stderr)
    return 0


def _cmd_refs(args: argparse.Namespace) -> int:
    target = _open_target_repository(args)
    lines = _format_ref_lines(target.repository)
    for line in lines:
        print(line)
    if not lines:
        print(f"note: {target.url} holds no refs yet", file=sys.stderr)
    return 0


def _cmd_prune_files(args: argparse.Namespace) -> int:
    target = _open_target_repository(args)
    cleanup = delete_unreferenced_files(target.repository, dry_run=args.dry_run)
    verb = "would delete" if args.dry_run else "deleted"
    print(
        f"{verb} {len(cleanup.removed)} file(s) that no run names, "
        f"and kept {cleanup.kept}"
    )
    return 0


def _find_export_usage_problem(args: argparse.Namespace) -> str | None:
    """What is wrong with the way `export` was called, or None."""
    names_repository = args.repository_url is not None or args.local or args.remote
    needs_repository = "one of the arguments --repository --local --remote is required"
    if args.exporter is None:
        only_with_to = {
            "--ref": args.ref is not None,
            "--run-file": args.run_file is not None,
            "--set": bool(args.settings),
        }
        given = [flag for flag, is_given in only_with_to.items() if is_given]
        if given:
            verb, them = ("applies", "it") if len(given) == 1 else ("apply", "them")
            return (
                f"{', '.join(given)} only {verb} with --to. Pass --to or drop {them}."
            )
        if args.run_id is None:
            return "the following arguments are required: run_id"
        return None if names_repository else needs_repository
    named = [args.run_id is not None, args.ref is not None, args.run_file is not None]
    if sum(named) != 1:
        return "name one run to export: a run id, --ref or --run-file"
    if args.run_file is not None and names_repository:
        return (
            "--run-file reads the run from the file, so it takes no "
            "--repository, --local or --remote."
        )
    if args.run_file is None and not names_repository:
        return needs_repository
    for pair in args.settings:
        key, equals, _ = pair.partition("=")
        # Only the key is echoed: the value can be a URL with a credential.
        if not equals:
            return f"--set takes KEY=VALUE, and got {key!r} with no value"
        if not key.strip():
            return "--set takes KEY=VALUE, and got a value with no key"
    return None


def _refuse_usage(args: argparse.Namespace, message: str) -> NoReturn:
    """End the command as argparse ends one it refuses: usage, the message and
    exit code 2."""
    args.usage_error(message)
    raise AssertionError("the parser exits on an error")


def _collect_exporter_settings(
    args: argparse.Namespace, config: EvaltrackConfig
) -> dict[str, str]:
    """The exporter's table of the config, with the command's `--set` pairs on
    top."""
    settings = dict(config.export.get(args.exporter, {}))
    for pair in args.settings:
        key, _, value = pair.partition("=")
        settings[key.strip()] = value
    return settings


def _cmd_export(args: argparse.Namespace) -> int:
    problem = _find_export_usage_problem(args)
    if problem is not None:
        _refuse_usage(args, problem)
    if args.exporter is not None:
        return _export_to_platform(args)
    return _print_run_json(args)


def _print_run_json(args: argparse.Namespace) -> int:
    target = _open_target_repository(args)
    run = target.repository.load_run(args.run_id)
    if run is None:
        # A missing run is a defined outcome, so exit 1, not the usage error 2.
        print(f"export: run {args.run_id!r} not found in {target.url}", file=sys.stderr)
        return 1
    print(dump_run_json(run).decode())
    return 0


def _export_to_platform(args: argparse.Namespace) -> int:
    config = load_config()
    # Loaded here, so the other commands neither need a plugin nor pay for one.
    create = load_exporter(args.exporter)
    try:
        # Before the run is read, so invalid settings fail before any work is done.
        exporter = create(_collect_exporter_settings(args, config))
    except ExportSettingsError as exc:
        _refuse_usage(args, f"--to {args.exporter}: {_printable_lines(str(exc))}")
    except ExportError as exc:
        print(f"export: {_printable_lines(str(exc))}", file=sys.stderr)
        return 1
    except Exception:
        return _report_plugin_bug(args.exporter)
    pr = None
    if args.run_file is not None:
        run = _read_run_file(args.run_file)
    else:
        target = _open_target_repository(args, config=config)
        try:
            run, tip = _load_run(target, run_id=args.run_id, ref=args.ref)
        except _RunNotFound as exc:
            print(f"export: {exc}", file=sys.stderr)
            return 1
        pr = None if tip is None else tip.pr

    try:
        result = _require_export_result(
            exporter.export(run, source=RunSource(ref=args.ref, pr=pr))
        )
    except ExportError as exc:
        # The platform turning the run away is a defined outcome, so exit 1.
        print(f"export: {_printable_lines(str(exc))}", file=sys.stderr)
        return 1
    except Exception:
        return _report_plugin_bug(args.exporter)
    for warning in result.warnings:
        print(f"warning: {_printable_lines(warning)}", file=sys.stderr)
    print(_describe_export(run, exporter=args.exporter, result=result))
    return 0


def _require_export_result(returned: object) -> ExportResult:
    """What a plugin's `export` returned, once it is known to be a result. The
    type is checked because a plugin is not bound by the protocol at runtime."""
    if not isinstance(returned, ExportResult):
        raise TypeError(
            f"export returned {type(returned).__name__}, not an ExportResult"
        )
    return returned


def _report_plugin_bug(exporter: str) -> int:
    """Print the exception being handled as the plugin's failure, and give the
    exit code. A plugin is someone else's code, so what it raises unwrapped
    must not read as a bug in evaltrack or as a mistake in the call."""
    traceback.print_exc()
    print(
        f"export: the exporter {_printable(exporter)} failed with an unexpected "
        "error. This is a bug in the plugin, not in evaltrack.",
        file=sys.stderr,
    )
    return 1


def _describe_export(run: RunRecord, *, exporter: str, result: ExportResult) -> str:
    """One line on what the export did."""
    where = _printable(exporter)
    platform_run_id = _printable(result.platform_run_id)
    if result.created:
        line = f"exported run {run.id} to {where} as run {platform_run_id}"
    else:
        line = (
            f"run {run.id} is already in {where} as run {platform_run_id}, so "
            "nothing was written"
        )
    return line if result.url is None else f"{line}: {_printable(result.url)}"


class _RunNotFound(Exception):
    """The repository does not hold the run a name picks. The message says
    which name, and where it was looked for."""


def _load_run(
    target: _OpenedRepository, *, run_id: str | None, ref: str | None
) -> tuple[RunRecord, ReflogEntry | None]:
    """The run with `run_id`, or the run that `ref` points at. One of the two names
    the run, never both.

    Returns:
        The run, and the ref's latest move when a ref named the run.

    Raises:
        _RunNotFound: when the repository does not hold it.
    """
    if run_id is not None and ref is None:
        run = target.repository.load_run(run_id)
        if run is None:
            raise _RunNotFound(f"run {run_id!r} not found in {target.url}")
        return run, None
    if ref is not None and run_id is None:
        tip = target.repository.get_ref(ref)
        if tip is None:
            raise _RunNotFound(f"ref {ref!r} not found in {target.url}")
        run = target.repository.load_run(tip.run_id)
        if run is None:
            raise _RunNotFound(
                f"run {tip.run_id!r} (the tip of ref {ref!r}) not found in {target.url}"
            )
        return run, tip
    raise ValueError("a run is named by its id or by a ref, not both")


def _open_remote(
    config: EvaltrackConfig, *, run_source: _OpenedRepository | None
) -> RunRepository | NoRemote:
    """The configured remote, which holds the mainline, whichever repository holds
    the run. A report can be written without a mainline, so a remote that does not
    open is a warning, not an error. The URL is printed only after the open
    succeeds, since a URL that is turned away can hold a credential."""
    remote = resolve_remote(config)
    if remote is None:
        return NoRemote.NOT_CONFIGURED
    if run_source is not None and _same_location(remote.url, run_source.url):
        return run_source.repository
    try:
        repository = open_repository(remote.url)
    except (ValueError, ImportError) as exc:
        # The detail can name a host or a path, so it stays on stderr and out
        # of the page.
        print(
            f"warning: the remote in {remote.source} did not open: {_first_line(exc)}",
            file=sys.stderr,
        )
        return NoRemote.DID_NOT_OPEN
    print(f"reading the mainline from {remote.url}", file=sys.stderr)
    return repository


def _cmd_report(args: argparse.Namespace) -> int:
    if args.run_file is not None:
        if args.repository_url is not None or args.local or args.remote:
            raise ValueError(
                "--run-file reads the run from the file, so it takes no "
                "--repository, --local or --remote."
            )
        subject = _read_run_file(args.run_file)
        config = load_config()
        target = None
        read_file = read_files_from_directory(files_directory_of(args.run_file))
        views = read_views_file(subject, run_file=args.run_file)
    else:
        config = load_config()
        target = _open_target_repository(args, config=config)
        try:
            subject, _ = _load_run(target, run_id=args.run_id, ref=args.ref)
        except _RunNotFound as exc:
            # A missing run is a defined outcome, so the exit code is 1.
            print(f"report: {exc}", file=sys.stderr)
            return 1
        read_file = target.repository.load_file
        # Read from the repository with the rest of the report's data.
        views = None
    data = collect_report_data(
        None if target is None else target.repository,
        subject,
        remote=_open_remote(config, run_source=target),
        via_ref=args.ref,
        pr_url_template=config.pr_url_template,
        views=views,
    )
    if data.mainline_error is not None:
        # The page carries the same reason, for a reader who never sees stderr.
        print(
            "warning: the report has no history and no comparison against the "
            f"mainline: {data.mainline_error}",
            file=sys.stderr,
        )
    html = render_report(
        data,
        inline_limit=None if args.full else INLINE_VALUE_BYTES,
        read_file=read_file,
        embed_all_files=args.embed_files,
    )
    if args.output == "-":
        sys.stdout.write(html)
        return 0
    Path(args.output).write_text(html, encoding="utf-8")
    what = f"run {subject.id}"
    if data.baseline is not None:
        what += f", with baseline run {data.baseline.id} to compare against,"
    print(f"wrote report of {what} to {args.output}")
    return 0


def _resolve_ui_mounts(config: EvaltrackConfig) -> list[tuple[str, RepositoryRole]]:
    """The (url, role) pairs `evaltrack ui` mounts, the remote only when configured."""
    mounts: list[tuple[str, RepositoryRole]] = [(resolve_local(config), "local")]
    remote = resolve_remote(config)
    if remote is not None:
        mounts.append((remote.url, "remote"))
    return mounts


def _cmd_ui(args: argparse.Namespace) -> int:
    # Imported late, so the other commands do not pay the FastAPI/uvicorn cost.
    try:
        import uvicorn

        from evaltrack.ui.app import MountedRepository, create_app
    except ImportError as exc:  # pragma: no cover - exercised only when extras missing
        print(
            f"error: the dashboard requires the `evaltrack[ui]` extra ({exc}).",
            file=sys.stderr,
        )
        return 2

    config = load_config()
    ui_url = _build_ui_url(args.port, args.run_id)

    # The role is the slug, since there is at most one mount per role.
    # A URL that carries a credential is rejected when it is opened, so an
    # opened URL is safe to print and an unopened one is not.
    repositories: dict[str, MountedRepository] = {}
    for url, role in _resolve_ui_mounts(config):
        try:
            repository = open_repository(url)
            if role == "local":
                # A network remote can take a minute to fail, and the dashboard
                # should be serving local runs before then. An unreachable remote
                # fails per request.
                repository.verify_available()
        except (ValueError, ImportError, RepositoryUnavailableError) as exc:
            if role == "local":
                raise
            print(
                f"warning: skipping the configured remote: {_first_line(exc)}. "
                "Serving the local repository only.",
                file=sys.stderr,
            )
            continue
        # Naming the repository shows a plugin and a dashboard that landed on
        # different pyproject.toml files.
        print(f"mounted {role} repository {url}", file=sys.stderr)
        repositories[role] = MountedRepository(
            url=url, repository=repository, role=role
        )

    app = create_app(repositories, pr_url_template=config.pr_url_template)

    # Printed before the server takes over the process, so the link is on
    # screen whether or not uvicorn binds.
    print(f"dashboard: {ui_url}", file=sys.stderr)
    uvicorn.run(app, host=_UI_HOST, port=args.port)
    return 0


# --- formatting output ---


def _format_run(run: RunSummary) -> str:
    """One line: run id, time, the checkout it ran on, its outcome, its branch."""
    commit = _printable(run.commit[:8]) if run.commit else "no-commit"
    if run.worktree_dirty:
        commit += "-dirty"
    if run.tests_total == 0:
        outcome = "no tests"
    elif run.tests_failed:
        outcome = f"{run.tests_failed}/{run.tests_total} failed"
    else:
        # The summary counts failures only. Skipped and expected-failure
        # tests are in the total, so the line cannot claim they all passed.
        outcome = f"{run.tests_total} tests, none failed"
    # 14 is the widest commit column, eight characters plus the dirty marker.
    fields = [run.id, _format_time(run.created_at), commit.ljust(14), outcome]
    if branch := run.labels.get("branch"):
        fields.append(f"({_printable(branch)})")
    return "  ".join(fields)


# Baseline first, since the mainline is what a reader looks for.
_REF_ORDER = {RefKind.BASELINE: 0, RefKind.PR: 1, RefKind.OTHER: 2}


def _format_ref_lines(repository: RunRepository) -> list[str]:
    """One ref per line, ordered by kind then name. An unreadable ref is listed
    without a target."""
    rows: list[tuple[Ref, str]] = []
    for name in repository.list_refs():
        try:
            tip = repository.get_ref(name)
        except (CorruptRecordError, InvalidIdentifierError):
            rows.append((Ref(name=name), "unreadable history"))
            continue
        rows.append((Ref(name=name, tip=tip), _format_ref_target(tip)))
    rows.sort(key=lambda row: (_REF_ORDER[row[0].kind], row[0].name))
    width = max((len(ref.name) for ref, _ in rows), default=0)
    return [f"{_printable(ref.name).ljust(width)}  {target}" for ref, target in rows]


def _format_ref_target(tip: ReflogEntry | None) -> str:
    """The run a ref points at, when it moved there, and the PR when the move recorded
    one."""
    if tip is None:
        return "no target"
    fields = [tip.run_id, _format_time(tip.moved_at)]
    if tip.pr is not None:
        fields.append(
            f"#{tip.pr}" if tip.title is None else f"#{tip.pr} {_printable(tip.title)}"
        )
    return "  ".join(fields)


def _printable_lines(text: str) -> str:
    """`text` with every line made printable and its line breaks kept, for a
    message that can span lines."""
    return "\n".join(_printable(line) for line in text.splitlines())


def _printable(text: str) -> str:
    # A commit, a branch and a PR title all come from outside, so keep escape
    # sequences out of the terminal.
    return "".join(char if char.isprintable() else "?" for char in text)


def _format_time(when: datetime) -> str:
    """Timestamps in UTC, so runs recorded on different machines line up."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first_line(exc: BaseException) -> str:
    """A storage SDK can raise a multi-line message. One line is enough for a warning."""
    text = str(exc).strip()
    return text.splitlines()[0].rstrip(".") if text else type(exc).__name__


def _build_ui_url(port: int, run_id: str | None) -> str:
    base = f"http://{_UI_HOST}:{port}/"
    return base if run_id is None else f"{base}?run={run_id}"
