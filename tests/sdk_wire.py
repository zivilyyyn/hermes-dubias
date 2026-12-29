"""Run separately with Hermes' SDK environment, synthetic HOME and no network."""
import json
import os
import unittest
from unittest.mock import patch

import httpx
from agent import anthropic_adapter
from hermes_cli import runtime_provider
from dubias.dashboard import plugin_api as api


class Wire(unittest.TestCase):
    def send(self, provider, base, key, mode="anthropic_messages", cfg=None, **changes):
        model = "gpt-6.3-astra-900k" if provider == "openai-codex" else "fixture"
        rows = [dict(slug=provider, is_user_defined=False, models=[model])]
        choices = api.catalog(cfg or {}, api.native_definition, rows=rows)
        entry, = [e for e in choices.values() if e[0]["provider"] == provider]
        runtime = dict(provider=provider, requested_provider=provider, api_key=key,
                       base_url=base, api_mode=mode) | changes
        seen = []

        def respond(request):
            seen.append(request)
            if mode == "codex_responses":
                item = dict(type="message", role="assistant", id="msg_1", status="completed",
                            content=[dict(type="output_text", text="1,2", annotations=[])])
                events = [dict(type="response.output_item.done", item=item, output_index=0, sequence_number=1),
                          dict(type="response.completed", response=dict(id="resp_1", output=[item],
                               status="completed"), sequence_number=2)]
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                    text="".join("data: " + json.dumps(event) + "\n\n" for event in events))
            return httpx.Response(200, json=dict(content=[dict(type="text", text="1,2")],
                                  choices=[dict(message=dict(content="1,2"))]))

        transport = httpx.MockTransport(respond)
        with patch.object(runtime_provider, "resolve_runtime_provider", return_value=runtime) as resolve, \
                patch.object(httpx.HTTPTransport, "handle_request", transport.handle_request):
            self.assertEqual(api.ask(entry, "unchanged"), "1,2")
        resolve.assert_called_once_with(requested=provider, target_model=model)
        request, = seen
        return request

    def test_codex(self):
        env = dict(OPENAI_CUSTOM_HEADERS="Authorization: Bearer inherited\nx-api-key: inherited\n"
                   "Cookie: inherited\nOriginator: inherited\nX-Other: inherited\nChatGPT-Account-ID: inherited",
                   OPENAI_PROJECT_ID="inherited", OPENAI_ORG_ID="inherited", OPENAI_ADMIN_KEY="inherited")
        base = "https://chatgpt.com/backend-api/codex"
        with patch.dict(os.environ, env):
            req = self.send("openai-codex", base, "synthetic", "codex_responses")
            self.assertTrue(env.items() <= os.environ.items())
        self.assertEqual(req.headers.get_list("authorization"), ["Bearer synthetic"])
        self.assertNotIn("inherited", str(req.headers.raw))
        self.assertEqual(req.headers["originator"], "hermes-agent")
        self.assertEqual(str(req.url), base + "/responses")
        body = json.loads(req.content)
        self.assertEqual(body["model"], "gpt-6.3-astra")
        self.assertTrue(body["stream"])
        self.assertFalse(body["store"])
        self.assertFalse(body.get("tools"))

    def test_kimi(self):
        base = "https://api.kimi.com/coding"
        req = self.send("kimi-coding", base, "sk-kimi-synthetic")
        self.assertEqual(str(req.url), base + "/v1/messages")
        self.assertTrue(req.headers["user-agent"].startswith("HermesAgent/"))
        self.assertEqual(req.headers["x-api-key"], "sk-kimi-synthetic")
        for url in (base + "/other", base + "#x", "https://api.kimi.com.evil/coding"):
            with self.assertRaises(api.AuthFailure):
                self.send("kimi-coding", url, "sk-kimi-synthetic")
        with self.assertRaises(api.AuthFailure):
            self.send("kimi-coding", base, "sk-kimi-synthetic",
                      cfg={"providers": {"owned": {"url": base, "enabled": False}}})
        req = self.send("kimi-coding", "https://api.moonshot.ai/v1", "synthetic", "chat_completions")
        self.assertEqual(str(req.url), "https://api.moonshot.ai/v1/chat/completions")

    def test_kimi_pinned(self):
        coding = "https://api.kimi.com/coding"
        moonshot = "https://api.moonshot.ai/v1"
        for pinned, other in ((coding, moonshot), (moonshot, coding)):
            cfg = dict(model=dict(provider="kimi-coding", default="fixture", base_url=pinned))
            with self.assertRaises(api.AuthFailure):
                self.send("kimi-coding", other, "sk-kimi-synthetic", cfg=cfg)
        req = self.send("kimi-coding-cn", coding, "sk-kimi-synthetic")
        self.assertEqual(str(req.url), coding + "/v1/messages")

    def test_messages(self):
        for provider, base, key, bearer in (
                ("minimax", "https://api.minimax.io/anthropic", "synthetic", True),
                ("anthropic", "https://api.anthropic.com", "sk-ant-oat-synthetic", True),
                ("anthropic", "https://api.anthropic.com", "sk-ant-api-synthetic", False)):
            with self.subTest(provider=provider, bearer=bearer), \
                    patch.object(anthropic_adapter, "_get_claude_code_version", return_value="2.1.280"):
                req = self.send(provider, base, key)
                self.assertEqual(str(req.url), base + "/v1/messages")
                self.assertEqual(req.headers.get("authorization"), "Bearer " + key if bearer else None)
                self.assertEqual(req.headers.get("x-api-key"), None if bearer else key)
                if key.startswith("sk-ant-oat"):
                    self.assertEqual(req.headers["x-app"], "cli")
                    self.assertIn("oauth-", req.headers["anthropic-beta"])
                    self.assertTrue(req.headers["user-agent"].startswith("claude-code/"))

    def test_router(self):
        base = "https://openrouter.ai/api/v1"
        req = self.send("openrouter", base, "synthetic", "chat_completions")
        self.assertEqual(str(req.url), base + "/chat/completions")
        for change in (dict(requested_provider="auto"), dict(fallback=True), dict(source="fallback")):
            with self.assertRaises(api.AuthFailure):
                self.send("openrouter", base, "synthetic", "chat_completions", **change)
        with self.assertRaises(api.AuthFailure):
            self.send("openrouter", base + "/other", "synthetic", "chat_completions")

    def test_router_requires_native_picker(self):
        cfg = dict(model=dict(provider="openrouter", default="fixture"))
        row = dict(slug="openrouter", models=["fixture"], authenticated=True)
        for rows in ([], [dict(row, authenticated=False)], [dict(row, reauth_required=True)],
                     [dict(row, is_user_defined=True)], [dict(row, api_url="https://other.example")]):
            self.assertFalse(api.catalog(cfg, api.native_definition, rows=rows))
        self.assertEqual(len(api.catalog(cfg, api.native_definition, rows=[row])), 1)
        cfg["providers"] = {"openrouter": {"enabled": False}}
        self.assertFalse(api.catalog(cfg, api.native_definition, rows=[row]))
