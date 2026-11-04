"""The command line interface."""

import json

from mercury200.cli import main


def run_cli(capsys, *argv):
    code = main(["--simulate", *argv])
    captured = capsys.readouterr()
    return code, captured.out.strip(), captured.err.strip()


def test_info_human_readable(capsys):
    code, output, _ = run_cli(capsys, "info")
    assert code == 0
    assert "Серийный номер" in output
    assert "266608" in output


def test_instants_json(capsys):
    code, output, _ = run_cli(capsys, "--json", "instants")
    assert code == 0
    payload = json.loads(output)
    assert float(payload["Напряжение"].split()[0]) > 200
    assert payload["Мощность"].endswith("Вт")


def test_energy_json(capsys):
    code, output, _ = run_cli(capsys, "--json", "energy", "--month", "11")
    assert code == 0
    payload = json.loads(output)
    assert any(key.startswith("Показания") for key in payload)
    assert payload["T1"].endswith("кВт·ч")


def test_write_command_roundtrip(capsys):
    code, output, _ = run_cli(capsys, "--json", "set-power-limit", "5500")
    assert code == 0
    assert json.loads(output)["Лимит мощности"] == "5500 Вт"


def test_invalid_value_is_reported(capsys):
    code, _, err = run_cli(capsys, "set-tariffs", "9")
    assert code == 1
    assert "Ошибка" in err
