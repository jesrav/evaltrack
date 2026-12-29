# CLI reference

`evaltrack --help` lists the commands and `evaltrack <command> --help` documents every flag. This
page covers what the help output cannot: what a command's output means, and what the exit codes
promise.

## evaltrack push

Re-pushing under an existing run id replaces the stored run, so re-pushing the same file is safe.
The ref is separate. A re-push does not update the `--commit`, `--pr` or `--title` on a ref that
already points at the run. See
[Moving a ref is idempotent](./repositories.md#moving-a-ref-is-idempotent).

The [files](./outputs.md#files) of the run are pushed with it, from the directory beside the run
file. If that directory is gone, the run is still pushed, and a warning says how many files are
missing. The [views](./views.md#where-a-view-is-stored) of the run are pushed with it too, from
`<run file>.views.json`. If that file is gone, the run is pushed without views.

## evaltrack promote

`promote` writes `baseline` to the remote. If the target is the local repository, the command exits
`2`. See [Repositories › Promote](./repositories.md#promote) and
[Cleaning up runs](./repositories.md#cleaning-up-runs).

## evaltrack runs

Lists recorded runs, newest first, one per line: the run id, the recording time in UTC, the short
commit, the test counts, and the `branch` label when the run recorded one. A commit carries `-dirty`
when the working tree had uncommitted changes at eval time.

```text
$ evaltrack runs --local
01KZ5HPEFPMGTMCXB288BVGECV  2026-08-04T04:49:46Z  9b8c7d6e-dirty  2/14 failed  (feature/better-prompt)
01KZ5HPEFMEBFBF39RT2SAJSJV  2026-08-04T04:49:46Z  3f9c1a2b        12 tests, none failed  (main)
```

## evaltrack refs

Lists refs and the runs they point at. [`baseline`][baseline] comes first, then the PR refs, then
the rest. A line holds the ref name, the run it targets, when it last moved (UTC), and the PR number
and title when the move recorded them.

```text
$ evaltrack refs --remote
baseline  01KZ5HPEFMEBFBF39RT2SAJSJV  2026-08-04T04:49:47Z
pr/482    01KZ5HPEFPMGTMCXB288BVGECV  2026-08-04T04:49:47Z  #482 Rework the summarizer prompt
```

Both listings are for reading. The fields and their order can change in any release. Don't script
against them.

## evaltrack prune-files

Deletes the content of every [stored file](./outputs.md#files) that no run in the repository names.
A deleted run leaves its files, because another run can hold the same file, so this is what removes
them. `--dry-run` says how many files would be deleted, and deletes nothing.

```text
$ evaltrack prune-files --remote
deleted 14 file(s) that no run names, and kept 203
```

The command reads every run, so it is slow on a large repository. Do not run it while a test session
or an `evaltrack push` saves to the same repository. See
[Cleaning up files](./repositories.md#cleaning-up-files).

## evaltrack export

Prints a recorded run as JSON. Use it to inspect a run or archive one outside the repository. The
same data is available in Python. See [Reading runs from Python].

With `--to <exporter>`, the command copies the run to another platform and prints one line with the
result. This is experimental. The run comes from a repository by its id or by `--ref`, or from a run
file with `--run-file`.

`--to` takes the name of an exporter. evaltrack does not ship any exporters. An exporter is a
plugin, a package you install beside evaltrack. [Writing an exporter](./exporters.md) covers making
your own.

The exporter's settings come from its table in `pyproject.toml`,
`[tool.evaltrack.export.<exporter>]`. `--set KEY=VALUE` sets one for this call and wins over the
table. Each exporter decides which settings it takes.

```bash
evaltrack export --to myplatform --run-file run.json --set project=evals
```

**Exit codes:**

| Code | When                                                                                                                                                    |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`  | The run was printed or exported, or the platform already holds it.                                                                                      |
| `1`  | The repository does not hold the run. With `--to`: the platform refused the run, or the exporter failed with an error of its own (a bug in the plugin). |
| `2`  | No repository is named, the flags or the exporter's settings are invalid, or no installed exporter has the name, or more than one has it.               |

## evaltrack report

Writes a recorded run as one HTML file that opens from disk, with no server and no network.

```bash
evaltrack report --ref pr/482 --output evaltrack-report.html
```

To report a run that is not in a repository, name its run file with `--run-file`. For example, CI
can report the file that `pytest --evaltrack-run-file` wrote. The page then does not list any refs.
It shows the [views](./views.md#where-a-view-is-stored) and the [files](./outputs.md#files) that are
beside the run file.

The page also shows the run's history over the remote's [`baseline`][baseline], and **Compare to
mainline** against the run that `baseline` points at. Both come from the remote, whichever
repository holds the run. Without a remote, the page shows the run alone and says why.

The page holds the inputs and outputs that the run recorded. Share it with the same care as the run.
A value over 16 KB is left out, so a report of a large run stays small. Pass `--full` to embed every
value whole.

The page embeds each stored image of the run up to 256 KB. Any other [file](./outputs.md#files) is
shown by its name and size. Pass `--embed-files` to embed every stored file, which makes each one a
download from the page.

**Exit codes:**

| Code | When                                                                  |
| ---- | --------------------------------------------------------------------- |
| `0`  | The report was written.                                               |
| `1`  | The repository does not hold the run or the ref. Nothing is written.  |
| `2`  | No repository is named, or the run file is missing or does not parse. |

## evaltrack ui

The remote is not contacted at startup, so the dashboard comes up at once even when the remote is
out of reach, for example without network or with an expired login. Its runs and refs then fail as
you browse them, and the dashboard shows the storage error while your local runs stay usable.

The server always listens on your own machine, and no flag changes that. The [dashboard trust model]
has why. The command hands the terminal to the server, so a server that cannot start exits with the
server's own code rather than the codes below.

## Exit codes

The four codes mean the same thing for every command. Where a command has more to say about one, it
carries an **Exit codes** table.

| Code | Meaning                                                                |
| ---- | ---------------------------------------------------------------------- |
| `0`  | The command did what you asked                                         |
| `1`  | A defined outcome that is not success, documented per command          |
| `2`  | You or the environment has something to fix, and the message says what |
| `70` | A bug in evaltrack, printed with its traceback                         |

Only [`export`](#evaltrack-export) and [`report`](#evaltrack-report) exit `1` today. Each command's
**Exit codes** table says when.

A `70` is a bug in evaltrack. Please [report it](https://github.com/jesrav/evaltrack/issues) with
the traceback.

---

**Related:** [CI/CD](./ci-cd.md) · [Repositories and storage](./repositories.md)

[baseline]: ./repositories.md#baseline-and-mainline
[reading runs from python]: ./repositories.md#reading-runs-from-python
[dashboard trust model]:
  https://github.com/jesrav/evaltrack/blob/main/SECURITY.md#dashboard-trust-model
