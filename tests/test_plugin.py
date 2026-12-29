import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dubias.dashboard import plugin_api as api

CFG = {"model": {"provider": "native", "default": "first"},
       "providers": {"east": {"base_url": "https://east.example/v1", "api_key": "SECRET",
                               "models": [{"id": "model-one"}, "model-two"]}},
       "custom_providers": [{"name": "west", "base_url": "https://west.example", "model": "other",
                             "key_env": "WEST_KEY"}]}


class Plugin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.sqlite"
        self.channels = api.catalog(CFG, lambda n: SimpleNamespace(base_url="https://native.example/v1",
                                    transport="openai_chat", api_key_env_vars=("NATIVE_KEY",),
                                    base_url_env_var="", auth_type="api_key"))
        self.ids = list(self.channels)
        self.enterContext(patch.object(api, "database", return_value=self.db))
        self.enterContext(patch.object(api, "entries", return_value=self.channels))
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)
        self.body = {"ids": self.ids[:2], "rounds": 2, "accepted": True}

    def test_discovery_and_rejections(self):
        with patch.object(api, "credential", side_effect=AssertionError) as auth:
            res = self.client.get("/state")
            self.assertEqual(len(res.json()["channels"]), 4)
            for private in ("SECRET", "WEST_KEY", "example"):
                self.assertNotIn(private, res.text)
            for bad in ({"ids": ["https://bad"]}, {"url": "x"}, {"accepted": False}, {"rounds": True},
                        {"ids": self.ids*2}, {"rounds": 0}, {"rounds": 11}):
                self.assertEqual(self.client.post("/run", json=self.body | bad).status_code, 400)
            auth.assert_not_called()

    def test_batch(self):
        def sdk_round(answer):
            for prompt in ["one", "two", "three"]:
                answer(prompt)
            return dict(status="ranked", candidates=["first", "second"], probability=0.75)
        def ask(entry, prompt, attempt):
            attempt()
            if entry[0]["model"] == "model-two":
                raise RuntimeError("SECRET")
            return "[2,1]"
        with patch.object(api, "sdk_round", sdk_round), patch.object(api, "ask", ask):
            self.assertEqual(self.client.post("/run", json=self.body).json(), {"total": 4})
            for _ in range(100):
                state = self.client.get("/state").json()
                if not state["job"]["running"]:
                    break
                time.sleep(.01)
        self.assertFalse(state["job"]["running"])
        self.assertEqual(state["job"]["requests"], 8)
        self.assertEqual([x["status"] for x in state["history"]], ["failed", "ranked"]*2)
        for row in state["history"]:
            if row["status"] == "ranked":
                self.assertEqual(row["model"], "model-one")
                self.assertEqual(row["candidates"], ["first", "second"])
                self.assertEqual(row["probability"], 0.75)
        self.assertNotIn("SECRET", json.dumps(state))
        self.assertNotIn(b"SECRET", self.db.read_bytes())
        self.assertNotIn(b"[2,1]", self.db.read_bytes())
        api.JOBS.pop(self.db)
        self.assertEqual(self.client.get("/state").json()["history"], state["history"])

    def test_auth(self):
        mocks = {"agent": SimpleNamespace(), "agent.secret_scope": SimpleNamespace(
            get_secret_str=lambda name, default: {"NATIVE_KEY": "native"}.get(name, default)),
            "hermes_cli": SimpleNamespace(), "hermes_cli.runtime_provider": SimpleNamespace(has_usable_secret=bool),
            "hermes_cli.runtime_provider_backends": SimpleNamespace(current_env_binding=lambda n, k: True)}
        with patch.dict("sys.modules", mocks):
            self.assertEqual(api.credential(self.channels[self.ids[0]]), "SECRET")
            self.assertEqual(api.credential(self.channels[self.ids[-1]]), "native")
            with self.assertRaises(ValueError):
                api.credential(self.channels[self.ids[2]])

    def test_endpoint_ownership(self):
        config = {"providers": {"east": {"api": "https://east.example/v1", "models": ["m"]}}}
        choices = api.catalog(config, lambda _: self.fail("custom endpoint used builtin auth"))
        entry = next(iter(choices.values()))
        self.assertEqual(entry[1], "https://east.example/v1")
        self.assertIsNone(entry[-1])
        config["custom_providers"] = [{"name": "east", "url": entry[1], "model": "m", "api_key": "other"}]
        self.assertFalse(api.catalog(config, lambda _: None))
        for url in ("https://lm.ikale.io", "https://cdn.jsdmirror.com", "http://insecure",
                     "https://key@east.example", "https://east.example/?key=x"):
            self.assertFalse(api.catalog({"model": {"provider": "custom", "base_url": url, "default": "m"}}, lambda _: None))

    def test_duplicate_launch(self):
        api.JOBS[self.db] = {"running": True}
        self.assertEqual(self.client.post("/run", json=self.body).status_code, 409)
        api.JOBS.pop(self.db)

    def test_request(self):
        entry = self.channels[self.ids[0]]
        seen = []
        def handler(request):
            seen.append(request)
            self.assertEqual(str(request.url), "https://east.example/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer SECRET")
            self.assertEqual(json.loads(request.content), {"model": "model-one",
                "messages": [{"role": "user", "content": "challenge"}]})
            if len(seen) == 1:
                return httpx.Response(302, headers={"Location": "https://other.example"})
            text = "SECRET" if len(seen) == 2 else " 1, 3, 2 "
            return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})
        client = httpx.Client
        with patch.object(api, "credential", return_value="SECRET"), patch.object(api.httpx, "Client",
                side_effect=lambda **kw: client(transport=httpx.MockTransport(handler), **kw)):
            with self.assertRaises(httpx.HTTPStatusError):
                api.ask(entry, "challenge")
            with self.assertRaises(ValueError):
                api.ask(entry, "challenge")
            self.assertEqual(api.ask(entry, "challenge"), " 1, 3, 2 ")
        self.assertEqual(len(seen), 3)
