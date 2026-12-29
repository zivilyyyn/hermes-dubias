"""Run from the checkout using Hermes Python. No live configuration required."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check_host():
    from hermes_constants import get_hermes_home
    from dubias.dashboard import plugin_api as api
    from hermes_cli.plugin_validate import validate_plugin_dir

    home = get_hermes_home()
    assert home == Path(os.environ["HOME"]) and home.parent == Path.cwd()
    config = {"providers": {"fixture": {"base_url": "https://fixture.example/v1",
                                        "key_env": "FIXTURE_KEY", "models": ["demo"]}}}
    (home / "config.yaml").write_text(json.dumps(config))
    db = home / "dubias-sdk" / ("history-" + api.digest(str(home)) + ".sqlite3")
    assert api.database() == db
    api.history(db, {"status": "unranked"})
    state = api.state()
    assert state["job"] is None and state["history"] == [{"status": "unranked"}]
    assert any(c["provider"] == "fixture" and c["model"] == "demo" for c in state["channels"])
    assert not (db.parent / "data.bin").exists()
    print("OK · synthetic Hermes config and history")
    report = validate_plugin_dir(Path("dubias"))
    print("Hermes validation:", "passed" if not report.exit_code else report.to_dict())
    for warning in report.warnings:
        print(warning)
    sys.exit(report.exit_code)


def verify():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes", type=Path, required=True, help="Hermes source directory")
    parser.add_argument("--python", type=Path, help="SDK interpreter")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--answers", type=Path)
    args = parser.parse_args()
    fixtures = (args.python, args.reference, args.answers)
    if any(fixtures) and not all(fixtures):
        parser.error("provide --python, --reference and --answers together")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        env = dict.fromkeys(("HOME", "HERMES_HOME", "TMPDIR", "TEMP", "TMP", "USERPROFILE"), tmp)
        env.update(PYTHONPATH=str(args.hermes.absolute()), PYTHONDONTWRITEBYTECODE="1", PATH=os.defpath)
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]

        def run(*argv):
            subprocess.run([sys.executable, "-B", "-m", *argv], env=env, check=True)

        run("unittest", "discover", "-s", "tests")
        run("unittest", "tests.sdk_wire")
        run("tests.verify", "--isolated-host")
        if all(fixtures):
            run("tests.smoke", "--python", args.python, "--reference", args.reference, "--answers", args.answers)


if __name__ == "__main__":
    if sys.argv[1:] == ["--isolated-host"]:
        check_host()
    else:
        verify()
