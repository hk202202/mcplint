import json
import os
import subprocess
import sys
from pathlib import Path

from mcplint import __version__
from mcplint.rules import RULES
from tests.helpers import alarm, clean_tool, run_cli

ROOT = Path(__file__).resolve().parents[1]


def test_version_and_rules_command() -> None:
    code, out, err = run_cli(["--version"])
    assert code == 0
    assert __version__ in out
    assert err == ""
    code, out, err = run_cli(["rules"])
    assert code == 0
    for rule in RULES:
        assert rule.id in out
        assert rule.severity in out
    code, out, _ = run_cli(["rules", "--format", "json"])
    payload = json.loads(out)
    assert [item["id"] for item in payload] == [rule.id for rule in RULES]
    assert payload[0]["fix"]


def test_manifest_scan_exit_codes(tmp_path: Path) -> None:
    flawed = ROOT / "examples" / "flawed.manifest.json"
    code, out, err = run_cli(["scan", "--manifest", str(flawed)])
    assert code == 1
    assert "description-empty" in out
    assert "findings:" in out
    assert err == ""
    code, out, _ = run_cli(["scan", "--manifest", str(flawed), "--fail-on", "none"])
    assert code == 0
    assert "description-empty" in out
    clean = tmp_path / "clean.json"
    clean.write_text(json.dumps({"tools": [clean_tool()]}), encoding="utf-8")
    code, out, _ = run_cli(["scan", "--manifest", str(clean), "--fail-on", "warning"])
    assert code == 0
    assert "findings: none" in out


def test_fail_on_warning_and_ignore(tmp_path: Path) -> None:
    path = tmp_path / "short.json"
    path.write_text(
        json.dumps({"tools": [clean_tool(description="Too short.")]}),
        encoding="utf-8",
    )
    assert run_cli(["scan", "--manifest", str(path), "--fail-on", "error"])[0] == 0
    assert run_cli(["scan", "--manifest", str(path), "--fail-on", "warning"])[0] == 1
    code, out, _ = run_cli(
        ["scan", "--manifest", str(path), "--ignore", "description-too-short"]
    )
    assert code == 0
    assert "findings: none" in out
    code, _, err = run_cli(["scan", "--manifest", str(path), "--ignore", "not-a-rule"])
    assert code == 2
    assert "unknown rule" in err


def test_json_and_sarif_output(tmp_path: Path) -> None:
    flawed = ROOT / "examples" / "flawed.manifest.json"
    code, out, _ = run_cli(["scan", "--manifest", str(flawed), "--format", "json", "--fail-on", "none"])
    payload = json.loads(out)
    assert payload["version"] == "0.1.0"
    assert payload["summary"]["total"] == len(payload["findings"])
    assert payload["context"]["estimatedTokens"] > 0
    sarif_path = tmp_path / "mcplint.sarif"
    code, out, err = run_cli(
        [
            "scan",
            "--manifest",
            str(flawed),
            "--format",
            "sarif",
            "--output",
            str(sarif_path),
            "--fail-on",
            "none",
        ]
    )
    assert code == 0
    assert out == ""
    assert "wrote" in err
    document = json.loads(sarif_path.read_text(encoding="utf-8"))
    assert document["version"] == "2.1.0"
    assert document["runs"][0]["results"]
    assert document["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"] >= 1


def test_stdio_scan_of_the_example() -> None:
    command = f"{sys.executable} {ROOT / 'examples' / 'flawed_server.py'}"
    with alarm():
        code, out, err = run_cli(
            ["scan", "--stdio", command, "--fail-on", "none", "--timeout", "5"]
        )
    assert code == 0, err
    assert "flawed-example" in out
    assert "description-injection" in out
    assert "tokens estimated" in out
    assert err == ""


def test_usage_errors(tmp_path: Path) -> None:
    code, _, err = run_cli(["scan"])
    assert code == 2
    assert err
    code, _, err = run_cli(
        ["scan", "--manifest", str(tmp_path / "missing.json"), "--stdio", "python server.py"]
    )
    assert code == 2
    code, _, err = run_cli(
        ["scan", "--manifest", str(tmp_path / "missing.json"), "--timeout", "0"]
    )
    assert code == 2
    assert "timeout" in err
    code, _, err = run_cli(["scan", "--manifest", str(tmp_path / "nope.json")])
    assert code == 2
    assert "could not read" in err


def test_module_entrypoint() -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["NO_COLOR"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "mcplint", "rules"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    assert proc.returncode == 0
    assert "description-empty" in proc.stdout
