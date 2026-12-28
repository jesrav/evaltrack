"""How evaltrack finds the exporter plugins that are installed."""

import pytest

from evaltrack.exporters import (
    ExporterUnavailableError,
    list_exporters,
    load_exporter,
    registry,
)

from ..fakes import FakeEntryPoint, FakeExporter, InstallPlugins


def test_the_installed_exporters_are_listed_by_name_without_being_loaded(
    install_plugins: InstallPlugins,
) -> None:
    install_plugins(zeta=FakeExporter().create, alpha=ImportError("no sdk"))

    assert list_exporters() == ["alpha", "zeta"], (
        "the names should be sorted, and a plugin that cannot be imported should "
        "still be listed"
    )


def test_an_exporter_is_loaded_by_its_name(install_plugins: InstallPlugins) -> None:
    fake = FakeExporter()
    install_plugins(fake=fake.create)

    assert load_exporter("fake") == fake.create, (
        "the factory that is loaded should be the one the plugin registered"
    )


def test_a_name_no_plugin_has_says_which_are_installed(
    install_plugins: InstallPlugins,
) -> None:
    install_plugins(fake=FakeExporter().create)

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("unavailable_exporter")

    message = str(excinfo.value)
    assert "'unavailable_exporter'" in message, (
        "the error should name the exporter asked for"
    )
    assert "Installed exporters: fake" in message, (
        "the error should list the exporters that are installed"
    )
    assert "plugin package" in message, (
        "the error should say that an exporter is a package to install"
    )


def test_with_no_plugin_installed_the_list_says_none(
    install_plugins: InstallPlugins,
) -> None:
    install_plugins()

    with pytest.raises(ExporterUnavailableError, match="Installed exporters: none"):
        load_exporter("fake")


def test_a_plugin_that_does_not_import_is_named_with_what_it_raised(
    install_plugins: InstallPlugins,
) -> None:
    """A plugin is someone else's package. Its import error has to point at
    it, or it reads as a bug in evaltrack."""
    install_plugins(broken=ModuleNotFoundError("No module named 'sdk'"))

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("broken")

    message = str(excinfo.value)
    assert "'broken'" in message and "fake_plugin:create" in message, (
        "the error should name the exporter and the entry point it came from"
    )
    assert "No module named 'sdk'" in message, (
        "the error should carry what the import raised"
    )


def test_a_plugin_that_fails_in_another_way_is_named_with_what_it_raised(
    install_plugins: InstallPlugins,
) -> None:
    install_plugins(broken=RuntimeError("bad plugin"))

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("broken")

    message = str(excinfo.value)
    assert "'broken'" in message and "RuntimeError: bad plugin" in message, (
        "the error should name the exporter and the exception it raised"
    )


def test_a_name_that_two_plugins_have_is_refused_and_names_both(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Loading the first one found would send a run to whichever platform
    happens to be listed first."""
    create = FakeExporter().create
    installed = [
        FakeEntryPoint("fake", create, value="first_plugin:create"),
        FakeEntryPoint("fake", create, value="second_plugin:create"),
    ]
    monkeypatch.setattr(registry, "_installed_entry_points", lambda: installed)

    with pytest.raises(ExporterUnavailableError) as excinfo:
        load_exporter("fake")

    message = str(excinfo.value)
    assert "more than one installed plugin" in message and "'fake'" in message, (
        "the error should say that the name is taken twice"
    )
    assert "first_plugin:create" in message and "second_plugin:create" in message, (
        "the error should name both plugins, so the user knows what to uninstall"
    )


def test_one_plugin_that_is_found_twice_is_no_clash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeExporter()
    installed = [FakeEntryPoint("fake", fake.create)] * 2
    monkeypatch.setattr(registry, "_installed_entry_points", lambda: installed)

    assert load_exporter("fake") == fake.create, (
        "the same entry point listed twice should load as one plugin"
    )
