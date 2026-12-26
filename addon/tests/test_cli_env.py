"""`PETKIT_*` variables as defaults for the command line's flags.

A flag beats its variable, the variable beats the built-in default, and
`--ha-addon` reads none of them.
"""
import os

import pytest

from petkit_local.main.cli import _build_parser, build_config, parse_args


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in [n for n in os.environ if n.startswith("PETKIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)


def test_every_flag_has_a_variable(monkeypatch):
    """Including the next flag somebody adds: nothing is listed by hand."""
    flags = [a for a in _build_parser()._actions if a.dest not in ("help", "ha_addon")]
    assert len(flags) > 20
    for a in flags:
        monkeypatch.setenv(f"PETKIT_{a.dest.upper()}",
                           "true" if a.nargs == 0 else "4321" if a.type is int else "text")
    args = parse_args([])
    for a in flags:
        want = True if a.nargs == 0 else 4321 if a.type is int else "text"
        assert getattr(args, a.dest) == want, a.dest


def test_the_flag_wins(monkeypatch):
    monkeypatch.setenv("PETKIT_API_URL", "http://env/6/")
    monkeypatch.setenv("PETKIT_PORT", "not-a-port")
    args = parse_args(["--api-url", "http://flag/6/", "--port", "81"])
    assert (args.api_url, args.port) == ("http://flag/6/", 81)


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_variable_is_unset(monkeypatch, blank):
    monkeypatch.setenv("PETKIT_API_URL", blank)
    monkeypatch.setenv("PETKIT_NO_HA", blank)
    args = parse_args([])
    assert args.api_url is None and args.no_ha is False


@pytest.mark.parametrize("value,want", [
    ("1", True), ("TRUE", True), ("Yes", True), ("on", True),
    ("0", False), ("False", False), ("no", False), ("off", False)])
def test_switch_values(monkeypatch, value, want):
    monkeypatch.setenv("PETKIT_NO_HA", value)
    assert parse_args([]).no_ha is want


@pytest.mark.parametrize("name,value", [("PETKIT_NO_HA", "maybe"), ("PETKIT_PORT", "http")])
def test_a_bad_value_stops_the_start_and_is_named(monkeypatch, capsys, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit):
        parse_args([])
    assert value in capsys.readouterr().err


def test_the_values_reach_the_config(monkeypatch, tmp_path):
    for name, value in {"CONFIG": str(tmp_path / "absent.json"), "DATA_DIR": str(tmp_path),
                        "API_URL": "http://192.0.2.1/6/", "PORT": "8080", "MQTT_TLS": "1",
                        "DEBUG": "yes"}.items():
        monkeypatch.setenv(f"PETKIT_{name}", value)
    config = build_config(parse_args([]))
    assert config.api_url == "http://192.0.2.1/6/"
    assert (config.http_port, config.mqtt_tls, config.log_level) == (8080, True, "DEBUG")


def test_the_addon_reads_none_of_them(monkeypatch):
    """`no_ha` and `no_mqtt` are read off the arguments, not the config, so
    ignoring the variables in `build_config` alone would not be enough."""
    monkeypatch.setenv("PETKIT_NO_HA", "true")
    monkeypatch.setenv("PETKIT_NO_MQTT", "maybe")
    monkeypatch.setenv("PETKIT_API_URL", "http://env/6/")
    args = parse_args(["--ha-addon"])
    assert args.no_ha is False and args.no_mqtt is False and args.api_url is None
