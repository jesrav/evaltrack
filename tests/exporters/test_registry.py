"""How evaltrack finds the exporter plugins that are installed."""

import pytest

from evaltrack.exporters import (
    ExporterUnavailableError,
    list_exporters,
    load_exporter,
)

from ..fakes import FakeExporter, plugins


def test_the_installed_exporters_are_listed_by_name_without_being_loaded() -> None:
    installed = plugins(zeta=FakeExporter().create, alpha=ImportError("no sdk"))

    assert list_exporters(entry_points=installed) == ["alpha", "zeta"]


def test_an_exporter_is_loaded_by_its_name() -> None:
    fake = FakeExporter()

    create = load_exporter("fake", entry_points=plugins(fake=fake.create))

    assert create({"key": "value"}) is fake
    assert fake.settings == {"key": "value"}


def test_a_name_no_plugin_has_says_which_are_installed() -> None:
    installed = plugins(fake=FakeExporter().create)

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("datadog", entry_points=installed)

    message = str(excinfo.value)
    assert "'datadog'" in message
    assert "Installed exporters: fake" in message
    assert "plugin package" in message


def test_with_no_plugin_installed_the_list_says_none() -> None:
    with pytest.raises(ExporterUnavailableError, match="Installed exporters: none"):
        load_exporter("fake", entry_points=plugins())


def test_a_plugin_that_does_not_import_is_named_with_what_it_raised() -> None:
    """A plugin is someone else's package. Its import error has to point at
    it, or it reads as a bug in evaltrack."""
    installed = plugins(broken=ModuleNotFoundError("No module named 'sdk'"))

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("broken", entry_points=installed)

    message = str(excinfo.value)
    assert "'broken'" in message and "fake_plugin:create" in message
    assert "No module named 'sdk'" in message


def test_a_plugin_that_fails_in_another_way_is_named_with_what_it_raised() -> None:
    installed = plugins(broken=RuntimeError("bad plugin"))

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("broken", entry_points=installed)

    message = str(excinfo.value)
    assert "'broken'" in message and "RuntimeError: bad plugin" in message
