import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dubias.dashboard import plugin_api as api


class Providers(unittest.TestCase):
    def setUp(self):
        self.env = {"OPENAI_API_KEY": "synthetic-direct", "OPENROUTER_API_KEY": "synthetic-router",
                    "NAMED": "synthetic-named"}
        self.model = {"provider": "OpenAI", "default": "fixture"}
        self.enterContext(patch.dict("sys.modules", {
            "agent": SimpleNamespace(), "agent.secret_scope": SimpleNamespace(get_secret_str=self.env.get),
            "hermes_cli.runtime_provider": SimpleNamespace(has_usable_secret=bool),
            "hermes_cli.runtime_provider_backends": SimpleNamespace(current_env_binding=lambda n, k: True)}))

    def choices(self, **extra):
        return api.catalog({"model": self.model, **extra}, lambda n: self.fail("builtin alias consulted"),
                           lambda: self.env.get("OPENAI_BASE_URL", ""))

    def test_direct_and_override(self):
        public, = self.choices().values()
        self.assertEqual(public[1], "https://api.openai.com/v1")
        self.assertEqual(api.credential(public), "synthetic-direct")
        self.env["OPENAI_BASE_URL"] = "https://gateway.example/v1/"
        with self.assertRaises(ValueError):
            api.credential(public)
        proxy, = self.choices(providers={"openai": {}}).values()
        self.assertEqual(proxy[1], "https://gateway.example/v1")
        self.assertEqual(api.credential(proxy), "synthetic-direct")
        del self.env["OPENAI_BASE_URL"]
        with self.assertRaises(ValueError):
            api.credential(proxy)
        del self.env["OPENAI_API_KEY"]
        with self.assertRaises(ValueError):
            api.credential(public)

    def test_wrong_binding_fails_before_http(self):
        for fields in ({"base_url": "https://api.openai.com/v1", "key_env": "OPENROUTER_API_KEY"},
                       {"base_url": "https://api.openai.com/v1", "api_key": "${OPENAI_API_KEY}", "key_env": "OTHER"},
                       {"base_url": "https://unrelated.example", "key_env": "OPENAI_API_KEY"}):
            entry, = self.choices(model=self.model | fields).values()
            with patch.object(api.httpx, "Client") as client, self.assertRaises(ValueError):
                api.ask(entry, "fixture")
            client.assert_not_called()

    def test_unbound_model_credentials(self):
        for override in ("", "https://gateway.example/v1/"):
            self.env["OPENAI_BASE_URL"] = override
            for fields in ({"key_env": "NAMED"}, {"apiKeyEnv": "NAMED"},
                           {"api_key": "synthetic-stale"}, {"apiKey": "${NAMED}"},
                           {"key_env": "OPENROUTER_API_KEY"},
                           {"api_key": "${OPENAI_API_KEY}", "key_env": "OTHER"}):
                with self.subTest(override=override, fields=fields), patch.object(api.httpx, "Client") as client:
                    self.assertFalse(self.choices(model=self.model | fields))
                    client.assert_not_called()

    def test_named_url_blocks_implicit_account(self):
        for override in ("", "https://gateway.example/v1/"):
            self.env["OPENAI_BASE_URL"] = override
            url = override.rstrip("/") or "https://api.openai.com/v1"
            owner = {"baseUrl": url + "/", "key_env": "NAMED", "models": ["fixture"]}
            for cfg in ({"providers": {"east": owner}},
                        {"custom_providers": [dict(owner, name="east")]},
                        {"providers": {"openai": {}, "east": owner}}):
                entry, = self.choices(**cfg).values()
                self.assertEqual(entry[0]["provider"], "east")
                self.assertEqual(api.credential(entry), "synthetic-named")
            with patch.object(api.httpx, "Client") as client:
                for extra in ({"enabled": False}, {"url": "https://other.example"}):
                    self.assertFalse(self.choices(providers={"east": owner | extra}))
                missing, = self.choices(providers={"east": owner | {"key_env": "MISSING"}}).values()
                with self.assertRaises(ValueError):
                    api.ask(missing, "fixture")
                client.assert_not_called()

    def test_route_ownership(self):
        base = "https://gateway.example/v1"
        for variant, shared in (("https://gateway.example:443/v1", True),
                                ("https://GATEWAY.example/v1", True),
                                ("https://gateway.example/V1", False),
                                ("https://gateway.example:8443/v1", False)):
            for named, implicit in ((variant, base), (base, variant)):
                with self.subTest(named=named, implicit=implicit):
                    self.env["OPENAI_BASE_URL"] = implicit
                    owner = {"url": named, "key_env": "NAMED", "models": ["fixture"]}
                    entries = self.choices(providers={"east": owner}).values()
                    expected = [("east", named, "synthetic-named")]
                    if not shared:
                        expected.append(("OpenAI", implicit, "synthetic-direct"))
                    self.assertCountEqual([(e[0]["provider"], e[1], api.credential(e)) for e in entries],
                                          expected)
                    if shared:
                        self.assertFalse(self.choices(providers={"east": owner | {"enabled": False}}))

    def test_equivalent_routes_keep_wire_url(self):
        wire = "https://Gateway.example:443/v1"
        base = "https://gateway.example/v1"
        self.env["OPENAI_BASE_URL"] = base
        direct, = self.choices(model=self.model | {"base_url": wire}).values()
        owner = {"base_url": wire, "url": base, "key_env": "OPENAI_API_KEY"}
        named, = self.choices(model=self.model | {"base_url": base}, providers={"openai": owner}).values()
        for entry in (direct, named):
            with self.subTest(direct=entry is direct), patch.object(api.httpx, "Client") as client:
                post = client.return_value.__enter__.return_value.post
                post.return_value.json.return_value = {"choices": [{"message": {"content": "1,2"}}]}
                api.ask(entry, "fixture")
                self.assertEqual(post.call_args.args[0], wire + "/chat/completions")
                self.env["OPENAI_BASE_URL"] = "https://gateway.example/V1"
                with self.assertRaises(ValueError):
                    api.credential(entry)
            self.env["OPENAI_BASE_URL"] = base

    def test_shared_url_requires_named_selection(self):
        url = "https://shared.example/v1"
        east = {"url": url, "key_env": "NAMED", "models": ["east-model"]}
        west = {"name": "west", "base_url": url + "/", "api_key": "synthetic-west", "model": "west-model"}
        model = self.model | {"base_url": url, "api_key": "synthetic-stale"}
        choices = self.choices(model=model, providers={"east": east}, custom_providers=[west])
        self.assertEqual({(e[0]["provider"], e[0]["model"], api.credential(e)) for e in choices.values()},
                         {("east", "east-model", "synthetic-named"), ("west", "west-model", "synthetic-west")})
        bound, = self.choices(model=model).values()
        self.assertEqual(api.credential(bound), "synthetic-stale")

    def test_named(self):
        self.env["OPENAI_BASE_URL"] = "https://gateway.example/v1"
        for source in ("providers", "custom_providers"):
            block = {"name": "openai", "url": "https://named.example", "key_env": "NAMED"}
            cfg = {source: [block] if source == "custom_providers" else {"openai": block}}
            entry, = self.choices(**cfg).values()
            self.assertEqual(entry[1], block["url"])
            self.assertEqual(api.credential(entry), "synthetic-named")
            for variable in ("", "OPENAI_API_KEY"):
                block["key_env"] = variable
                with self.assertRaises(ValueError):
                    api.credential(next(iter(self.choices(**cfg).values())))

    def test_disabled_no_resurrection(self):
        self.model.update(base_url="https://named.example", api_key="fixture")
        for flag in (False, 0, None, " False ", "NO", "off", "0"):
            self.assertFalse(self.choices(providers={"openai": dict(self.model, enabled=flag)}))
        self.assertTrue(self.choices(providers={"openai": dict(self.model, enabled="true")}))

    def test_ambiguous(self):
        block = {"base_url": "https://named.example", "key_env": "NAMED", "models": ["fixture"]}
        for conflict in ({"url": "https://elsewhere.example"}, {"api_key_env": "OTHER"}):
            self.assertFalse(self.choices(providers={"openai": block | conflict}))
        self.assertFalse(self.choices(providers={"openai": block}, custom_providers=[dict(block, name="OPENAI")]))
        for conflict in ({"base_url": "https://elsewhere.example"}, {"key_env": "OTHER"}):
            self.assertFalse(self.choices(providers={"openai": block}, model=self.model | conflict))
