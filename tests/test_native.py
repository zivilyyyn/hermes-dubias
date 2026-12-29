import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import httpx
from dubias.dashboard import plugin_api as api

CODEX = "openai-codex"
MODEL = "gpt-6.3-astra-900k"
BASE = "https://chatgpt.com/backend-api/codex"
CFG = {"model": {"provider": CODEX, "default": MODEL},
       "auxiliary": {"vision": {"provider": "opencode-go", "model": "deepseek-v4.1-flash"}},
       "delegation": {"provider": CODEX, "model": "gpt-6"},
       "providers": {"off": {"enabled": False}, "kimi-pro-local": {
           "base_url": "https://kimi.example/v1", "key_env": "KIMI", "model": "kimi"}}}


def definition(name, **kwargs):
    return NS(id=name, base_url=BASE if name == CODEX else f"https://{name}.example/v1",
              transport="codex_responses" if name == CODEX else "openai_chat",
              auth_type="oauth_external" if name == CODEX else "api_key", base_url_env_var="")


class Native(unittest.TestCase):
    def setUp(self):
        self.resolve = Mock(return_value=dict(provider=CODEX, api_mode="codex_responses",
                                             api_key="synthetic", base_url=BASE))
        self.enterContext(patch.dict("sys.modules", {
            "hermes_cli.runtime_provider": NS(resolve_runtime_provider=self.resolve, has_usable_secret=bool),
            "hermes_cli.config": NS(read_raw_config_readonly=lambda: CFG),
            "hermes_cli.providers": NS(get_provider=definition),
            "hermes_cli.auth": NS(PROVIDER_REGISTRY={name: NS(id=name,
                inference_base_url=definition(name).base_url, auth_type=definition(name).auth_type,
                base_url_env_var="", api_key_env_vars=()) for name in (CODEX, "deepseek", "opencode-go", "off")}),
            "agent.secret_scope": NS(get_secret_str=lambda *a: ""),
        }))
        self.entry = next(e for e in api.catalog(CFG, definition).values() if e[0]["model"] == MODEL)

    def test_inventory(self):
        rows = [{"slug": "deepseek", "models": ["deepseek-v4-pro"], "is_user_defined": False},
                {"slug": "off", "models": ["bad"]},
                {"slug": "unknown", "is_user_defined": True, "api_url": "https://evil.example", "models": ["bad"]},
                {"slug": "custom:kimi-pro-local", "api_url": "https://evil.example", "models": ["bad"]},
                {"slug": CODEX, "models": [MODEL, "gpt-5", "sk-secret"]}]
        with patch.object(api, "picker_rows", return_value=rows):
            public = [e[0] for e in api.entries().values()]
        self.assertCountEqual([p["model"] for p in public],
                              [MODEL, "gpt-6", "gpt-5", "deepseek-v4-pro", "deepseek-v4.1-flash", "kimi"])
        self.assertNotIn("example", json.dumps(public))
        self.resolve.assert_not_called()

    def batch(self, entry):
        job = dict(requests=0, results=[])
        with patch.object(api, "sdk_round", lambda answer: (answer("test"), {"status": "unranked"})[1]), \
                patch.object(api, "history"):
            api.batch(None, [entry], 1, job)
        self.assertNotIn("synthetic", json.dumps(job))
        self.assertEqual(job["requests"], job["results"][0]["requests"])
        return job["results"][0]

    def test_no_substitution(self):
        for changed in (dict(provider="openrouter"), dict(base_url="https://evil.example"),
                        dict(api_mode="codex_app_server"), dict(api_key="")):
            with patch.object(api.httpx, "Client") as client:
                self.resolve.return_value = dict(provider=CODEX, api_mode="codex_responses",
                                                 api_key="synthetic", base_url=BASE) | changed
                row = self.batch(self.entry)
                self.assertEqual(row["requests"], 0)
                self.assertIn("鉴权", row["error"])
                client.assert_not_called()

    def test_codex(self):
        adapter = Mock()
        sdk = Mock()
        def create(**kw):
            sdk.call_args.kwargs["http_client"].post(BASE + "/responses")
            return NS(choices=[NS(message=NS(content="1,2"))])
        adapter.return_value.chat.completions.create.side_effect = create
        client = httpx.Client
        with patch.dict("sys.modules", {"agent.auxiliary_client": NS(CodexAuxiliaryClient=adapter),
                "openai": NS(OpenAI=sdk), "agent.codex_headers": NS(apply_required_codex_headers=Mock())}), \
                patch.object(api.httpx, "Client", side_effect=lambda **kw: client(**kw,
                    transport=httpx.MockTransport(lambda r: httpx.Response(200)))):
            row = self.batch(self.entry)
        self.assertEqual(row["status"], "unranked")
        self.assertEqual(row["requests"], 1)
        self.resolve.assert_called_once_with(requested=CODEX, target_model=MODEL)
        self.assertEqual(sdk.call_args.kwargs["max_retries"], 0)
        self.assertEqual(sdk.call_args.kwargs["api_key"], "synthetic")
        adapter.return_value.chat.completions.create.assert_called_once_with(
            model="gpt-6.3-astra", messages=[{"role": "user", "content": "test"}], timeout=75)

    def test_chat_failures(self):
        entry = next(iter(api.catalog({"model": {"provider": "deepseek", "default": "deepseek-v4-pro"}},
                                      definition).values()))
        self.resolve.return_value = dict(provider="deepseek", api_mode="chat_completions",
                                         api_key="synthetic", base_url=entry[1])
        client = httpx.Client
        for outcome, message in [(httpx.ConnectError("synthetic"), "传输"), (httpx.Response(429), "429"),
                                 (httpx.Response(200, json={}), "响应"),
                                 (httpx.Response(200, json={"choices": [{"message": {"content": "oops"}}]}), "数字")]:
            handler = Mock(side_effect=[outcome])
            with patch.object(api.httpx, "Client", side_effect=lambda **kw: client(**kw,
                    transport=httpx.MockTransport(handler))):
                row = self.batch(entry)
            self.assertIn(message, row["error"])
            self.assertEqual(row["requests"], 1)
            handler.assert_called_once()

    def test_cold_picker(self):
        with patch.object(api, "picker_rows", return_value=[]):
            choices = [entry[0]["model"] for entry in api.entries().values()]
        self.assertCountEqual(choices, [MODEL, "gpt-6", "deepseek-v4.1-flash", "kimi"])
        self.resolve.assert_not_called()

    def test_picker_options(self):
        from dubias.dashboard.picker import inventory, offline
        ctx = dict(current_provider=CODEX, current_model=MODEL, current_base_url="",
                   user_providers=CFG["providers"], custom_providers=[], excluded_providers=["off"])
        load = Mock(return_value=NS(**ctx))
        listing = Mock(return_value=[dict(slug=CODEX, models=[MODEL], api_key="synthetic")])
        with patch.dict("sys.modules", {"hermes_cli.inventory": NS(load_picker_context=load),
                "hermes_cli.model_switch_providers": NS(list_picker_providers=listing)}):
            self.assertEqual(inventory(CFG), [dict(slug=CODEX, models=[MODEL])])
        load.assert_called_once_with(config=CFG)
        listing.assert_called_once_with(**ctx, max_models=None, non_blocking_catalogs=True,
            probe_custom_providers=False, probe_current_custom_provider=False)
        for event in ("socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            with self.assertRaises(PermissionError):
                offline(event, ())

    def test_cached_custom_and_disabled(self):
        block = dict(url="https://one.example/v1", key_env="ONE", models={"hidden": {"enabled": False}})
        cfg = dict(providers={"one": block, "unsupported": dict(block, api_mode="bedrock_converse")},
                   model_catalog={"excluded_providers": ["deepseek"]})
        rows = [dict(slug="custom:one", is_user_defined=True, api_url=block["url"], models=["hidden", "ok"]),
                dict(slug="deepseek", models=["hidden"]), dict(slug=CODEX, reauth_required=True, models=["hidden"])]
        choices = api.catalog(cfg, definition, rows=rows)
        self.assertEqual([e[0]["model"] for e in choices.values()], ["ok"])

    def test_go_dispatch(self):
        with patch.object(api, "picker_rows", return_value=[]):
            entry = next(e for e in api.entries().values() if e[0]["provider"] == "opencode-go")
        self.resolve.return_value = dict(provider="opencode-go", api_mode="chat_completions",
                                         api_key="synthetic", base_url=entry[1])
        handler = Mock(return_value=httpx.Response(200, json={"choices": [{"message": {"content": "2,1"}}]}))
        client = httpx.Client
        with patch.object(api.httpx, "Client", side_effect=lambda **kw: client(**kw,
                transport=httpx.MockTransport(handler))):
            self.assertEqual(self.batch(entry)["status"], "unranked")
        request, = handler.call_args.args
        self.assertEqual(str(request.url), entry[1] + "/chat/completions")
        self.assertEqual(json.loads(request.content), dict(model="deepseek-v4.1-flash",
                         messages=[dict(role="user", content="test")]))

    def test_sdk_failure(self):
        job = dict(requests=0, results=[])
        with patch.object(api, "sdk_round", side_effect=ValueError("synthetic")), patch.object(api, "history"):
            api.batch(None, [self.entry], 1, job)
        self.assertEqual(job["requests"], 0)
        self.assertIn("SDK", job["results"][0]["error"])
        self.assertNotIn("synthetic", json.dumps(job))
        self.resolve.assert_not_called()

    def test_official_active_base(self):
        base = definition("deepseek").base_url
        cfg = {"model": dict(provider="deepseek", base_url=base, default="deepseek-v4-pro")}
        with patch.dict("sys.modules", {"hermes_cli.config": NS(read_raw_config_readonly=lambda: cfg)}), \
                patch.object(api, "picker_rows", return_value=[dict(slug="deepseek", models=["other"])]):
            self.assertCountEqual([e[0]["model"] for e in api.entries().values()], ["deepseek-v4-pro", "other"])
            cfg["model"]["base_url"] = "https://other.example"
            self.assertFalse(api.entries())
