"""Exercise the real worker with network blocked, simulating a delayed unchanged bundle."""
import os
from pathlib import Path
import runpy
import sys
import time


def offline(event, args):
    if event.startswith(("socket.connect", "socket.get", "socket.send")):
        raise PermissionError(event)


sys.addaudithook(offline)
assert sys.flags.isolated and sys.dont_write_bytecode
assert "PYTHONPATH" not in os.environ and "TEST_PROVIDER_KEY" not in os.environ
cache = Path(sys.argv[1])
if cache.with_suffix(".stale").exists():
    import httpx

    def unchanged(client, request, **kwargs):
        assert request.method == "GET" and str(request.url).endswith("/bundle.json")
        for _ in range(200):
            if cache.with_suffix(".released").exists():
                break
            time.sleep(.05)
        else:
            raise TimeoutError
        data = cache.read_bytes()
        bundle = data[4:4 + int.from_bytes(data[:4], "little")]
        return httpx.Response(200, content=bundle)

    httpx.Client.send = unchanged

runpy.run_path(str(Path(__file__).resolve().parents[1] / "dubias/worker.py"), run_name="__main__")
