# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog], and this project adheres to [Semantic Versioning].

[keep a changelog]: https://keepachangelog.com/en/1.1.0/
[semantic versioning]: https://semver.org/spec/v2.0.0.html

## [Unreleased]

### Added

- Experimental: `evaltrack export --to <exporter>`, which copies a recorded run to another platform.
  The evaltrack repository stays the source of truth. An exporter is a plugin that evaltrack finds
  through the `evaltrack.exporters` entry point group, so a package of your own can add one. Its
  settings come from `[tool.evaltrack.export.<exporter>]` and from `--set KEY=VALUE`. See
  [Writing an exporter](https://evaltrack.jesravnbol.dk/latest/exporters/).
- Experimental: custom views. A renderer is a Python function that says how the dashboard and the
  report show a stored value: a summary for the table cell, and blocks (markdown, key-value pairs, a
  table, code, a conversation) for the pane. Register one for a type with
  `evaltrack.views.register`, or for one field of one test with the marker's new `views=` kwarg. The
  views of a run are stored beside the run, in `views/{run id}.json` in a repository and in
  `<run file>.views.json` beside a run file, and the run itself is stored as before. The block
  format is outside the compatibility promise and can change between releases. See
  [Custom views](https://evaltrack.jesravnbol.dk/latest/views/).
- A converter can return `evaltrack.converters.Converted` to store part of an output in the details
  of the attempt, apart from the output. The dashboard gets large details only when a pane needs
  them, as it does a large output.
- Experimental: a run keeps the content of the files in its values. `bytes` that are not text, and
  the new `evaltrack.File`, are stored once for each different file, apart from the run, and the run
  names each by its SHA-256. The dashboard and the report show a stored image, and offer any other
  file as a download. **A stored file is as confidential as the run, and it goes where the run goes,
  `evaltrack push` and a report included.** Set `store_files = false` under `[tool.evaltrack]` to
  keep the fingerprint only, as before. A file larger than 1 MB is never stored. With
  `--evaltrack-run-file`, the files are written beside the run file, in `<run file>.files`. See
  [Stored outputs › Files](https://evaltrack.jesravnbol.dk/latest/outputs/#files).
- `evaltrack prune-files`, which deletes the stored files that no run names. A deleted run leaves
  its files, since another run can hold them, so this is what removes them. `--dry-run` deletes
  nothing.
- Experimental: the `image` and `file` blocks, which show a file of the run in a custom view.
- Experimental: `evaltrack.views.register_evaluator`, which registers a renderer for the results of
  the evaluators it names. The renderer gets the result and the attempt it judges. The view is
  stored with the other views of the run and shown in the result's card. The card then keeps the
  reason folded, and the table shows the view's summary under the score in place of the reason.
- A table cell or a `key_value` value can be a badge, to colour a short status.
- A section of the case pane, such as the output, closes and opens with a click on its heading. The
  dashboard remembers the choice, and a section opened from a cell in the table stays open.
- `max_file_size_mb` under `[tool.evaltrack]` sets the largest file whose content a run keeps. The
  default stays 1 MB.
- `evaltrack.translators.pydantic_evals.add_result_details`, which lets a pydantic-evals evaluator
  give a result structured details. pydantic-evals itself keeps only the value and the reason.
- `evaltrack report --embed-files`, which embeds every stored file of the run in the page.
- `FAILING_OUTCOMES` and `dump_run_json` are exported from the package root, for code that reads a
  run, such as an exporter.

### Changed

- The case table drops the metadata column, and then narrows the input and output cells, by the
  width the table has and not by the window's. A table that fits beside the sidebar no longer
  scrolls with its last column under the fade.
- The fingerprint of a binary value can now carry `media_type`, `name` and `stored` beside `sha256`
  and `size`.

## [0.6.0] - 2026-12-03

### Added

- Support for pytest-xdist. A distributed session (`pytest -n 4`) records one run that holds every
  worker's tests, where it used to fail every marked test. `--dist each` is still refused. See
  [The evaltrack marker › Running in parallel](https://evaltrack.jesravnbol.dk/latest/marker/#running-in-parallel).

## [0.5.0] - 2026-10-25

### Added

- Support for Python 3.15.
- `evaltrack report --run-file`, which reports the run in a run file. CI can then report a run with
  no repository, and link the report on a pull request without a remote.

## [0.4.0] - 2026-10-08

### Added

- `evaltrack report`, which writes a recorded run as one HTML file with the run embedded. It shows
  the run as the dashboard does and opens anywhere with no server and no network, for CI artifacts
  and sharing results. The page also holds the run's history over the mainline and the `baseline`
  run, so **Compare to mainline** works in it. A value over 16 KB is left out of the page unless
  `--full` is passed, so a report of a large run stays small. See
  [CLI › report](https://evaltrack.jesravnbol.dk/latest/cli/#evaltrack-report).
- **Report** in the dashboard, on a run, which saves the same page for the run on screen, to share
  with someone without the dashboard.

### Changed

- The dashboard's history leaves out a promoted run whose body does not parse, and logs it, instead
  of failing the whole history. A damaged `baseline` reflog still fails it.
- `evaltrack.ui` no longer re-exports `create_app` and `MountedRepository`. Import them from
  `evaltrack.ui.app`.
- **Breaking:** the mainline is the configured `remote` and nothing else. A dashboard with only a
  local repository mounted no longer measures reliability history over the local `baseline`.
  `promote` and `push --ref baseline` into the local repository now exit `2`. To tell the local
  repository apart, both read `pyproject.toml`, so an invalid `[tool.evaltrack]` table now stops
  them with `--repository` too.

## [0.3.0] - 2026-09-26

### Added

- The documentation site at [evaltrack.jesravnbol.dk](https://evaltrack.jesravnbol.dk), versioned by
  minor release, with an API reference generated from the docstrings.
- `RunRepository`, `RunSummary` and `ReflogEntry` are exported from the package root. They are what
  `open_repository()`, `list_runs()` and `get_ref()` hand back, so a reader can now name every type
  on the repository read path.
- At the end of a pytest session, evaltrack reports each attempt whose stored output is larger than
  256 KB. The report names the test and the case, and says what to do. See
  [Stored outputs › Large outputs](https://evaltrack.jesravnbol.dk/latest/outputs/#large-outputs).
- `evaltrack.converters.register` registers a converter, which changes how evaltrack stores the
  values of one type, for example to keep the tool calls of an agent run. See
  [Stored outputs › Converters](https://evaltrack.jesravnbol.dk/latest/outputs/#converters).
- The dashboard stays responsive on a large run. It sends each value over 16 KB to the browser as a
  preview with its size and a hash, and sends the whole value when a pane needs it. This applies to
  inputs, expected outputs, metadata and attempt outputs. Two runs still diff. A large value is
  compared by a hash of the same part that is compared for a small value. The server still reads the
  whole stored run. It keeps the last few runs that it read, so the panes of an open run do not read
  the run again.
- While a run loads, the dashboard shows how much of it has arrived. The run list shows the stored
  size of each run, which the summary sidecar now records.

### Changed

- **Breaking:** evaltrack stores a dataclass without its private fields, the fields whose name
  starts with `_`. A library often keeps its internal state in such fields, for example the message
  history of an agent framework. When a task returned such an object, a run grew to hundreds of
  megabytes. See
  [Stored outputs › Private fields](https://evaltrack.jesravnbol.dk/latest/outputs/#private-fields).
- evaltrack writes a run as compact JSON, not indented. The saving is largest for deeply nested
  values. The run that prompted this change went from 221 MB to 79 MB. A run of mostly long text
  saves much less. evaltrack still reads indented runs, so the run schema version does not change.
  `evaltrack export` prints the compact form.

### Removed

- **Breaking:** the `keep_raw_results` setting. Remove it from `[tool.evaltrack]`, or evaltrack
  stops with an error that says so. A run no longer stores the eval runner's own result objects, and
  a recorded test has no `raw_results` field. These objects grew with every output, and a loaded run
  cannot give them back to the runner. If your eval runner records traces, use them for the full
  data. Runs recorded with raw results still load, and the download and `export` include them. The
  dashboard does not show them.

## [0.2.0] - 2026-09-15

### Added

- Amazon S3 as a remote repository backend, addressed as `s3://bucket[/prefix]` and installed with
  the `[s3]` extra. Authentication uses boto3's default credential chain. See
  [Repositories › Amazon S3](https://evaltrack.jesravnbol.dk/latest/repositories/#amazon-s3).

## [0.1.0] - 2026-09-11

The first public release. evaltrack is a pytest plugin that records, gates and tracks LLM evals. See
the [README](https://github.com/jesrav/evaltrack#readme) to get started.

[unreleased]: https://github.com/jesrav/evaltrack/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/jesrav/evaltrack/releases/tag/v0.6.0
[0.5.0]: https://github.com/jesrav/evaltrack/releases/tag/v0.5.0
[0.4.0]: https://github.com/jesrav/evaltrack/releases/tag/v0.4.0
[0.3.0]: https://github.com/jesrav/evaltrack/releases/tag/v0.3.0
[0.2.0]: https://github.com/jesrav/evaltrack/releases/tag/v0.2.0
[0.1.0]: https://github.com/jesrav/evaltrack/releases/tag/v0.1.0
