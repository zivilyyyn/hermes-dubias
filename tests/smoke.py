"""Explicit external fixtures only. Never contact a provider or SDK data server."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from unittest.mock import Mock, patch

from dubias.dashboard import plugin_api as api


def wait_for(condition):
    for _ in range(150):
        if condition():
            return
        time.sleep(.05)
    raise AssertionError("worker cleanup or refresh timed out")


def smoke(python, reference, answers, root):
    samples = json.loads(answers.read_text())
    assert len(samples) == 3 and len({tuple(json.loads(s)) for s in samples}) == 3
    cache = root / "data.bin"
    offline_worker = Path(__file__).with_name("offline_worker.py").resolve()

    def run(replies):
        answer = Mock(side_effect=replies)
        result = api.sdk_round(answer)
        prompts = [call.args[0] for call in answer.call_args_list]
        assert len(prompts) == len(set(prompts)) == 3
        assert all(len(p) > 100 for p in prompts)
        assert all(reply not in json.dumps(result) for reply in samples)
        return result

    with patch.object(api, "runtime", return_value=root), patch.object(api, "WORKER", offline_worker), \
            patch.object(api, "interpreter", return_value=python.absolute()), \
            patch.dict(os.environ, TEST_PROVIDER_KEY="synthetic", PYTHONPATH="broken"):
        answer = Mock()
        try:
            api.sdk_round(answer)
        except ValueError:
            answer.assert_not_called()
        else:
            raise AssertionError("missing reference should fail offline")
        shutil.copyfile(reference, cache)
        checked = cache.stat().st_mtime
        full = run(samples)
        print(full["built_at"], full["decision"], full["candidates"][:3], full["probability"])
        assert full["decision"] == "scored" and full["used_outputs"] == 3
        assert full["probability"] is not None and full["candidates"]
        partial = run([samples[0], "1,2", "2,3"])
        assert partial["decision"] == "partial" and partial["used_outputs"] == 1
        assert partial["probability"] is None and partial["candidates"]
        patterned = run([",".join(str(i // 4 + 1) for i in range(332))] * 3)
        assert patterned["decision"] == "not_model" and not patterned["candidates"]
        assert cache.stat().st_mtime == checked
        cache.with_suffix(".stale").touch()
        old = time.time() - 86401
        os.utime(cache, (old, old))
        empty = run(["1,2"] * 3)
        assert empty["decision"] == "unscorable" and empty["status"] == "unranked"
        assert cache.stat().st_mtime < checked
        cache.with_suffix(".released").touch()
        wait_for(lambda: cache.stat().st_mtime >= checked)
        wait_for(lambda: not any(p.is_dir() for p in root.iterdir()))
        print("OK · offline load failure, scoring, partial, not_model, unscorable, delayed SDK refresh")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for flag in ("python", "reference", "answers"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        smoke(args.python, args.reference, args.answers, Path(tmp))
