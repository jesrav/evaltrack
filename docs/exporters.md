# Writing an exporter

!!! warning "Experimental"

    The plugin API on this page can change in any release.

An exporter copies a recorded run to another platform.
[`evaltrack export --to <myexporter>`][export] runs the exporter with the name `myexporter`. An
exporter is a plugin: a Python package that evaltrack finds when it is installed. evaltrack does not
ship any exporters, so you need to write one for the platform you use.

## The parts

A plugin has three parts:

1. An exporter: an object with an `export` method, which writes one run to the platform and returns
   an `ExportResult`.
2. A factory: a function that makes the exporter from its settings (set in `pyproject.toml` or
   passed with `--set`).
3. An entry point in the group `evaltrack.exporters`, which names the factory. Its name is what a
   user gives to `--to`.

The example below writes each run as a JSON file into a folder, so it does not need a platform and
you can run it as it is. A real exporter would call the platform's SDK in the same places. The two
files are the package in
[`examples/exporter`](https://github.com/jesrav/evaltrack/tree/main/examples/exporter).

```toml title="pyproject.toml"
--8<-- "examples/exporter/pyproject.toml"
```

```python title="evaltrack_folder/__init__.py"
--8<-- "examples/exporter/evaltrack_folder/__init__.py"
```

With the package installed, you can run:

```bash
evaltrack export --to folder --run-file run.json --set directory=./exported
```

## The exporter

`export` gets the run and a `RunSource`, which contains the ref that named the run and that ref's PR
number. Each can be `None`.

- If the platform already has a complete copy of the run, don't write anything and return
  `created=False`. An export is then safe to repeat.
- A copy from an export that failed half way is not complete. Finish or replace it on the next
  export. If you skip it, every retry skips the run and the copy stays partial.
- Raise `ExportError` when the operation is refused by the platform. The command prints the message
  and exits `1`.
- Wrap what the platform's SDK raises in `ExportError`. The command reports any other exception as a
  bug in the plugin: it prints the traceback and exits `1`. This also applies to the factory.
- Keep credentials out of every message and out of `url`. The command prints both.
- If you cut or renamed a value to fit the platform, say so in `warnings`.

Import only from `evaltrack` and `evaltrack.exporters`. The modules under them can change without
notice.

## The factory

A user sets the settings in `pyproject.toml`, under `[tool.evaltrack.export.<name>]`, or on the
command line with `--set KEY=VALUE`. The command line wins. Every value is a string.

- Raise `ExportSettingsError` for a missing, unknown or invalid setting. The command exits `2`.
- Don't take credentials as settings, because `pyproject.toml` is committed. Read them from the
  environment, or let the platform's SDK find them.
- Don't write to the platform in the factory. Do that in `export`.

## Reference

::: evaltrack.exporters.ExporterFactory

::: evaltrack.exporters.Exporter

::: evaltrack.exporters.RunSource

::: evaltrack.exporters.ExportResult

::: evaltrack.exporters.ExportError

::: evaltrack.exporters.ExportSettingsError

::: evaltrack.exporters.ExporterUnavailableError

---

**Related:** [CLI](./cli.md#evaltrack-export) · [Reading runs from Python]

[export]: ./cli.md#evaltrack-export
[reading runs from python]: ./repositories.md#reading-runs-from-python
