"""Hermes dashboard routes. Only the backend ever sees provider configuration."""
import contextvars
from contextlib import closing
from copy import copy
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from hermes_cli.route_identity import normalize_route_base_url

router = APIRouter()
WORKER = Path(__file__).resolve().parents[1] / "worker.py"
LOCK = threading.Lock()
JOBS = {}


def runtime():
    from hermes_constants import get_hermes_home
    root = get_hermes_home() / "dubias-sdk"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def interpreter(root):
    return root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def finish_worker(proc, tmp):
    try:
        with proc:
            try:
                proc.wait(timeout=190)
            except subprocess.TimeoutExpired:
                proc.kill()
    finally:
        tmp.cleanup()


def sdk_round(answer):
    root = runtime()
    tmp = tempfile.TemporaryDirectory(dir=root)
    env = dict.fromkeys(("HOME", "USERPROFILE", "TMPDIR", "TMP", "TEMP", "CFFIXED_USER_HOME"), tmp.name)
    if os.name == "nt":
        env["SystemRoot"] = os.environ["SystemRoot"]
    args = [str(interpreter(root)), "-IB", str(WORKER), str(root / "data.bin")]
    try:
        proc = subprocess.Popen(args, env=env, cwd=tmp.name, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception:
        tmp.cleanup()
        raise
    timer = threading.Timer(420, proc.kill)
    timer.start()
    try:
        prompts = json.loads(proc.stdout.readline(650000))
        if not isinstance(prompts, list) or len(prompts) != 3 or not all(
                isinstance(x, str) and x.strip() and len(x) <= 32000 for x in prompts):
            raise ValueError
        replies = []
        for prompt in prompts:
            if proc.poll() is not None:
                raise ValueError
            replies.append(answer(prompt))
        proc.stdin.write(json.dumps(replies).encode() + b"\n")
        proc.stdin.flush()
        result = json.loads(proc.stdout.readline(1100000))
        if result["status"] not in ("ranked", "unranked"):
            raise ValueError
        return result
    finally:
        timer.cancel()
        # EOF also releases a worker waiting on an aborted provider round.
        try:
            proc.stdin.close()
        except OSError:
            pass
        threading.Thread(target=finish_worker, args=(proc, tmp), daemon=True).start()


def digest(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:24]


def database():
    from hermes_constants import get_hermes_home
    return runtime() / ("history-" + digest(str(get_hermes_home())) + ".sqlite3")


def picker_rows(cfg):
    import hermes_cli
    from hermes_constants import get_hermes_home
    host = Path(hermes_cli.__file__).resolve().parents[1]
    # Hermes can activate dependencies outside sys.executable's isolated path.
    packages = [path for path in sys.path if Path(path).is_absolute()
                and Path(path).name in ("site-packages", "dist-packages")]
    try:
        proc = subprocess.run(
            [sys.executable, "-IB", str(Path(__file__).with_name("picker.py")), str(host), *packages],
            env={**os.environ, "HERMES_HOME": str(get_hermes_home())},
            input=json.dumps(cfg), text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=12, check=True)
        return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []  # Explicitly configured routes remain usable without the cache.


def native_definition(name):
    from hermes_cli.auth import PROVIDER_REGISTRY
    from hermes_cli.providers import get_provider

    # The runtime registry owns the actual inference path (including /v1).
    # A cold models.dev cache can leave the picker overlay's URL empty.
    provider = identity(name)
    if provider == "openrouter":
        # Native picker provider with a dedicated resolver, outside PROVIDER_REGISTRY.
        from hermes_constants import OPENROUTER_BASE_URL
        return SimpleNamespace(id=provider, base_url=OPENROUTER_BASE_URL, auth_type="api_key",
                               transport="openai_chat", base_url_env_var="", api_key_env_vars=())
    registered = PROVIDER_REGISTRY.get(provider)
    if not registered or not registered.inference_base_url:
        return None
    definition = get_provider(provider, allow_network=False)
    mode = getattr(definition, "transport", "openai_chat")
    return SimpleNamespace(id=registered.id, base_url=registered.inference_base_url,
                           auth_type=registered.auth_type, transport=mode,
                           base_url_env_var=registered.base_url_env_var,
                           api_key_env_vars=registered.api_key_env_vars)


def entries():
    from hermes_cli.config import read_raw_config_readonly
    from agent.secret_scope import get_secret_str
    cfg = read_raw_config_readonly()
    choices = catalog(cfg, native_definition, lambda: get_secret_str("OPENAI_BASE_URL", ""), picker_rows(cfg))
    return {k: e for k, e in choices.items() if e[4] or any(e[3].get(f) for f in INLINE + KEY_ENV)}


def label(value):
    return (isinstance(value, str) and re.fullmatch(r"[\w./:+@ ()-]{1,160}", value)
            and "://" not in value and not re.search(r"(?i)\b(?:sk-|bearer |op://)", value))


INLINE = ("api_key", "apiKey")
KEY_ENV = ("key_env", "api_key_env", "keyEnv", "apiKeyEnv")


def declared_urls(block):
    # Compare route identities, but send the first configured spelling.
    urls = {}
    for key in ("base_url", "baseUrl", "url", "api", "api_url"):
        if block.get(key):
            url = str(block[key]).strip().rstrip("/")
            urls.setdefault(normalize_route_base_url(url), url)
    return urls


def endpoint(block):
    urls = declared_urls(block)
    if "" in urls or len(urls) > 1:
        return None
    return next(iter(urls.values()), "")


def same_route(left, right):
    return normalize_route_base_url(left) == normalize_route_base_url(right)


def enabled(block):
    # Mirror hermes_cli.config_providers.is_provider_enabled on raw YAML.
    flag = block.get("enabled", True)
    return flag.strip().lower() not in {"false", "0", "no", "off"} if isinstance(flag, str) else bool(flag)


def identity(name):
    return str(name).strip().lower().removeprefix("custom:").replace(" ", "-")


def direct_openai(override):
    url = override.strip().rstrip("/") if override.strip() else "https://api.openai.com/v1"
    return SimpleNamespace(base_url=url, transport="openai_chat", auth_type="api_key",
                           base_url_env_var="OPENAI_BASE_URL", api_key_env_vars=("OPENAI_API_KEY",))


CHAT = ("openai_chat", "chat_completions", "openai")
RESPONSES = ("codex_responses", "responses", "openai_responses")
SUPPORTED = CHAT + RESPONSES + ("anthropic_messages",)
KIMI_CODE_BASE_URL = "https://api.kimi.com/coding"
KIMI_PROVIDERS = ("kimi-coding", "kimi-coding-cn")


def references(section):
    if isinstance(section, list):
        for item in section:
            yield from references(item)
    elif isinstance(section, dict) and enabled(section):
        if section.get("provider") and section.get("model"):
            yield section
        for item in section.values():
            yield from references(item)


def catalog(cfg, builtin, openai_base=lambda: "", rows=()):
    model = cfg.get("model") or {}
    model = model if isinstance(model, dict) else {}
    active = str(model.get("provider", "")).removeprefix("custom:")
    model_url = endpoint(model)
    providers = cfg.get("providers")
    blocks = [(name, entry, False) for name, entry in providers.items()] if isinstance(providers, dict) else []
    blocks += [(e.get("provider_key") or e.get("name"), e, True)
               for e in cfg.get("custom_providers") or [] if isinstance(e, dict)]
    # Resolve the active model once. A disabled or competing declaration
    # must never reappear as an implicit built-in with different auth.
    owners = {}
    named_urls = set()
    for index, (name, block, _) in enumerate(blocks):
        aliases = {identity(name)}
        if isinstance(block, dict):
            # Even disabled or conflicting declarations block implicit fallback.
            named_urls.update(declared_urls(block))
            if block.get("name"):
                aliases.add(identity(block["name"]))
        for alias in aliases:
            owners.setdefault(alias, []).append(index)
    active_owners = owners.get(identity(active), [])
    if active and not active_owners:
        active_owners = [len(blocks)]
        blocks.append((active, model, str(model.get("provider")).startswith("custom")))
    result = {}
    auth_fields = INLINE + KEY_ENV + ("key_cmd",)
    excluded = {identity(n) for n in (cfg.get("model_catalog") or {}).get("excluded_providers") or []}
    extra = {}
    native_router = False
    for row in rows:
        slug = row.get("slug")
        if not label(slug):
            continue
        alias = identity(slug)
        if row.get("reauth_required") or row.get("authenticated") is False or not enabled(row):
            excluded.add(alias)
            continue
        if row.get("is_user_defined") or endpoint(row):
            # Picker URLs are never authorities. Match both owner and URL.
            indices = owners.get(alias, [])
            if len(indices) != 1 or not endpoint(row):
                continue
            name, owner, _ = blocks[indices[0]]
            if not isinstance(owner, dict) or not same_route(endpoint(owner), endpoint(row)):
                continue
            alias = identity(name)
        elif endpoint(row) is None or slug.startswith("custom:"):
            continue
        elif alias == identity(active) and model_url and (str(model.get("provider")).startswith("custom")
                                                        or any(model.get(k) for k in auth_fields)):
            continue
        elif any(endpoint(blocks[i][1]) for i in owners.get(alias, []) if isinstance(blocks[i][1], dict)):
            continue
        # Authenticated built-in rows normally omit the flag. Reauth rows were excluded above.
        if slug == "openrouter" and not row.get("is_user_defined") and endpoint(row) == "":
            native_router = True
        extra.setdefault(alias, []).extend(row.get("models") or [])
    for section in ("auxiliary", "delegation"):
        for ref in references(cfg.get(section)):
            name = ref["provider"]
            if (not label(name) or endpoint(ref) != "" or any(ref.get(k) for k in auth_fields)
                    or ref.get("api_mode") and ref["api_mode"] not in SUPPORTED):
                continue
            if name.startswith("custom:") and identity(name) not in owners:
                continue
            extra.setdefault(identity(name), []).append(ref["model"])
    for alias in extra:
        if alias not in owners and alias != identity(active) and alias not in ("auto", "custom", "default"):
            blocks.append((alias, {}, False))
    for index, (name, block, custom) in enumerate(blocks):
        if not label(name) or not isinstance(block, dict) or not enabled(block):
            continue
        if len(owners.get(identity(name), [])) > 1:
            continue
        if identity(name) in excluded or (block.get("name") and identity(block["name"]) in excluded):
            continue
        selected = active_owners == [index]
        if selected and not enabled(model):
            continue
        url = endpoint(block)
        if url is None or any(len({str(block[k]) for k in keys if block.get(k)}) > 1
                              for keys in (INLINE, KEY_ENV)):
            continue
        if block is model and not model_url and any(model.get(k) for k in auth_fields):
            # A provider default or environment override cannot bind a stale model key.
            continue
        if selected and block is not model:
            if model_url is None or (model_url and not same_route(model_url, url)):
                continue
            if any(model.get(k) and model[k] != block.get(k) for k in auth_fields):
                continue
        definition = None
        if not custom and identity(name) == "openai":
            # A named endpoint owns its credentials. Only the direct alias
            # may inherit OPENAI_API_KEY, bound to its effective base.
            if not url or block is model:
                direct = direct_openai(openai_base())
                if not url or same_route(url, direct.base_url):
                    definition = direct
        elif not custom and (not url or identity(name) == "openai-codex"
                             or (block is model and not any(block.get(k) for k in auth_fields))):
            if identity(name) == "openrouter" and (not native_router or any(block.get(k) for k in auth_fields)):
                continue
            definition = builtin(name)
            if definition and identity(getattr(definition, "id", name)) != identity(name):
                continue
            if definition and identity(name) in KIMI_PROVIDERS and KIMI_CODE_BASE_URL not in named_urls:
                # Only an unpinned registry route can switch at credential resolution.
                definition = copy(definition)
                if url and same_route(url, KIMI_CODE_BASE_URL):
                    definition.base_url = KIMI_CODE_BASE_URL
                definition.allow_kimi_code = not url
            if url and (not definition or not same_route(url, definition.base_url)):
                continue
        if identity(name) == "openai-codex" and (not definition or any(block.get(k) for k in auth_fields)):
            continue
        if definition and not url:
            url = definition.base_url.rstrip("/")
        # A URL match alone cannot authorize a different account or model.
        # Keep only explicitly named channels at a declared endpoint.
        if (block is model or definition) and normalize_route_base_url(url) in named_urls:
            continue
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().rstrip(".")
        except ValueError:
            continue
        if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
                or parsed.scheme != "https" or "\\" in url or "$" in url
                or "{" in url or "%" in parsed.netloc or
                any(host == source or host.endswith("." + source)
                    for source in ("lm.ikale.io", "cdn.jsdmirror.com"))):
            continue
        mode = block.get("api_mode") or block.get("apiMode") or block.get("transport") or getattr(definition, "transport", "openai_chat")
        if (mode not in SUPPORTED or block.get("key_cmd") or block.get("extra_headers")
                or (str(model.get("openai_runtime")).strip().lower() == "codex_app_server"
                    and (identity(name) in ("openai", "openai-codex") or not definition))
                or (definition and definition.auth_type != "api_key" and identity(name) != "openai-codex")
                or (identity(name) == "openai-codex" and mode not in RESPONSES)):
            continue
        models = block.get("models") or []
        ids = list(models) if isinstance(models, (dict, list)) else []
        if isinstance(models, dict):
            disabled = {mid for mid, spec in models.items() if isinstance(spec, dict) and not enabled(spec)}
        else:
            disabled = {item["id"] for item in ids if isinstance(item, dict)
                        and label(item.get("id")) and not enabled(item)}
        ids.extend([block.get(k) for k in ("model", "default_model", "default", "defaultModel")])
        if selected and enabled(model):
            ids.append(model.get("default"))
        ids.extend(extra.get(identity(name), []))
        for item in ids:
            if isinstance(item, dict) and not enabled(item):
                continue
            mid = item.get("id") if isinstance(item, dict) else item
            if not label(mid) or mid in disabled or mid.startswith("__"):
                continue
            key = digest(name, url, mid, mode)
            result[key] = ({"id": key, "provider": name, "model": mid}, url, mode, block, definition)
    return result


def credential(entry):
    from agent.secret_scope import get_secret_str
    from hermes_cli.runtime_provider import has_usable_secret
    from hermes_cli.runtime_provider_backends import current_env_binding
    _, url, _, block, definition = entry
    direct = definition and definition.base_url_env_var == "OPENAI_BASE_URL"
    if definition and definition.base_url_env_var:
        override = get_secret_str(definition.base_url_env_var, "")
        if direct:
            if not same_route(direct_openai(override).base_url, url):
                raise ValueError
        elif override and not same_route(override.rstrip("/"), url):
            raise ValueError
    if block.get("key_cmd"):
        raise ValueError
    inline = str(block.get("api_key") or block.get("apiKey") or "").strip()
    variable = block.get("key_env") or block.get("api_key_env") or block.get("keyEnv") or block.get("apiKeyEnv")
    ref = re.fullmatch(r"\$\{(\w+)\}", inline)
    if ref:
        if variable and variable != ref[1]:
            raise ValueError
        variable = ref[1]
    elif inline:
        if variable:
            raise ValueError
        if has_usable_secret(inline) and not inline.startswith(("op://", "$")):
            return inline
        raise ValueError
    if not variable and definition and definition.auth_type == "api_key":
        variable = next(iter(definition.api_key_env_vars), None)
    if not variable or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable):
        raise ValueError
    if direct and variable == "OPENROUTER_API_KEY":
        raise ValueError
    if variable == "OPENAI_API_KEY" and not direct:
        override = get_secret_str("OPENAI_BASE_URL", "")
        if not same_route(url, direct_openai(override).base_url):
            raise ValueError
    token = get_secret_str(variable, "")
    if not has_usable_secret(token) or token.startswith(("op://", "$")) or not current_env_binding(variable, token):
        raise ValueError
    return token


class AuthFailure(ValueError):
    pass


class InvalidDigits(ValueError):
    pass


def resolve(entry):
    info, url, mode, block, definition = entry
    provider = identity(info["provider"])
    if (not definition or provider == "openai" or any(block.get(k) for k in INLINE + KEY_ENV)):
        return credential(entry), mode, url
    from hermes_cli.runtime_provider import resolve_runtime_provider, has_usable_secret
    runtime = resolve_runtime_provider(requested=provider, target_model=info["model"])
    key = runtime.get("api_key")
    mode = runtime.get("api_mode")
    expected = url
    if (provider in KIMI_PROVIDERS and getattr(definition, "allow_kimi_code", False)
            and same_route(runtime.get("base_url"), KIMI_CODE_BASE_URL)):
        expected = url = KIMI_CODE_BASE_URL
    if provider in ("opencode-go", "opencode-zen") and mode == "anthropic_messages":
        expected = url.removesuffix("/v1")
    if (runtime.get("provider") != provider or runtime.get("auth_error")
            or runtime.get("requested_provider", provider) != provider or runtime.get("fallback")
            or "fallback" in str(runtime.get("source", "")).lower()
            or "#" in str(runtime.get("base_url")) or not same_route(runtime.get("base_url"), expected)
            or mode not in SUPPORTED
            or (provider == "openrouter" and mode not in CHAT)
            or (provider == "openai-codex" and mode != "codex_responses")
            or not isinstance(key, str) or not has_usable_secret(key)
            or key.startswith(("op://", "$")) or key == "no-key-required"):
        raise AuthFailure
    return key, mode, url


def codex(client, url, key, model, messages):
    from agent.auxiliary_client import CodexAuxiliaryClient
    from agent.codex_headers import apply_required_codex_headers
    from openai import OpenAI

    options = {}
    apply_required_codex_headers(options, access_token=key, base_url=url)
    sdk = OpenAI(api_key=key, base_url=url, max_retries=0, http_client=client, **options)
    # SDK 2.54 merges OPENAI_CUSTOM_HEADERS even with explicit default_headers.
    # Replace the entire per-instance map, including case variants of Authorization.
    sdk._custom_headers = dict(options.get("default_headers", {}))
    sdk.organization = sdk.project = sdk.admin_api_key = sdk.webhook_secret = None
    wire = model.removesuffix("-900k")
    # The Hermes adapter owns stream=True, store=False and output_item.done assembly.
    adapter = CodexAuxiliaryClient(sdk, wire)
    reply = adapter.chat.completions.create(model=wire, messages=messages, timeout=75)
    return reply.choices[0].message.content


def messages_headers(provider, url, key):
    from agent import anthropic_adapter as native

    base = url.removesuffix("/v1")
    style = native._auth_style(key, url, base, provider)
    betas = native._common_betas_for_base_url(base)
    headers = {"anthropic-version": "2023-06-01"}
    if style in ("bearer", "oauth"):
        headers["Authorization"] = "Bearer " + key
    elif style in ("api_key", "kimi"):
        headers["x-api-key"] = key
    else:
        raise AuthFailure
    if style == "oauth":
        betas += native._OAUTH_ONLY_BETAS
        headers["user-agent"] = f"claude-code/{native._get_claude_code_version()} (external, cli)"
        headers["x-app"] = "cli"
    if style == "kimi" or native._is_opencode_endpoint(url):
        headers.update(native._attribution_headers())
    return {**headers, **native._beta_header(betas)}


def request_text(client, info, url, mode, key, prompt):
    messages = [{"role": "user", "content": prompt}]
    if identity(info["provider"]) == "openai-codex":
        return codex(client, url, key, info["model"], messages)
    model = info["model"]
    if info["provider"] in ("opencode-go", "opencode-zen"):
        model = model.removeprefix(info["provider"] + "/")
    body = {"model": model, "messages": messages}
    headers = {"Authorization": "Bearer " + key}
    if mode == "anthropic_messages":
        path = "/messages" if url.endswith("/v1") else "/v1/messages"
        headers = messages_headers(identity(info["provider"]), url, key)
        body["max_tokens"] = 4096
    elif mode in RESPONSES:
        path = "/responses"
        body["input"] = body.pop("messages")
        body["store"] = False
    elif mode in CHAT:
        path = "/chat/completions"
    else:
        raise ValueError
    response = client.post(url + path, headers=headers, json=body)
    response.raise_for_status()
    data = response.json()
    if path.endswith("/messages"):
        return "".join(x["text"] for x in data["content"] if x["type"] == "text")
    if path == "/responses":
        return "".join(x["text"] for m in data["output"] if m["type"] == "message"
                       for x in m["content"] if x["type"] == "output_text")
    return data["choices"][0]["message"]["content"]


def ask(entry, prompt, attempt=lambda: None):
    info = entry[0]
    try:
        key, mode, url = resolve(entry)
    except Exception:
        raise AuthFailure from None
    sent = False

    def dispatch(request):
        nonlocal sent
        if sent:
            raise ValueError
        sent = True
        attempt()

    with httpx.Client(trust_env=False, follow_redirects=False, timeout=75,
                      event_hooks={"request": [dispatch]}) as client:
        raw = request_text(client, info, url, mode, key, prompt)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError
    if (len(raw) > 65536 or key in raw or
            not re.fullmatch(r"\s*\[?\s*[0-9]{1,6}(?:(?:\s*[,，、]\s*|\s+)[0-9]{1,6})+\s*\]?\s*", raw)):
        raise InvalidDigits
    return raw


def failure(exc):
    if isinstance(exc, AuthFailure):
        return "渠道鉴权或路由解析失败"
    if isinstance(exc, InvalidDigits):
        return "模型回复不是纯数字序列"
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if type(status) is int and 100 <= status <= 599:
        return f"模型请求失败（HTTP {status}）"
    if isinstance(exc, (httpx.RequestError, OSError)) or isinstance(exc.__cause__, httpx.RequestError):
        return "模型请求传输失败或超时"
    return "模型响应为空或无法解析"


def history(db, row=None):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS results (data TEXT NOT NULL)")
        if row:
            conn.execute("INSERT INTO results VALUES (?)", (json.dumps(row),))
        else:
            return [json.loads(x[0]) for x in conn.execute("SELECT data FROM results ORDER BY rowid DESC LIMIT 500")]


def batch(db, targets, rounds, job):
    try:
        for number in range(1, rounds + 1):
            for entry in targets:
                row = {**entry[0], "round": number, "time": int(time.time()), "requests": 0}
                job["current"] = row

                def attempt():
                    if row["requests"] >= 3:
                        raise ValueError
                    row["requests"] += 1
                    job["requests"] += 1

                def answer(prompt):
                    try:
                        return ask(entry, prompt, attempt)
                    except Exception as exc:
                        row["error"] = failure(exc)
                        raise
                try:
                    row.update(sdk_round(answer))
                except Exception:
                    row["status"] = "failed"
                    row.setdefault("error", "Dubias SDK 启动、参考库加载或分析失败")
                try:
                    history(db, row)
                except Exception:
                    job["warning"] = "历史写入失败，本批结果仅临时可用"
                job["results"].append(row)
    finally:
        job.update(running=False, current=None)


@router.get("/state")
def state():
    try:
        db = database()
        with LOCK:
            job = JOBS.get(db)
            snapshot = json.loads(json.dumps(job))
        return {"channels": [e[0] for e in entries().values()], "job": snapshot, "history": history(db)}
    except Exception:
        raise HTTPException(503, "无法读取渠道或历史") from None


@router.post("/run")
async def run(request: Request):
    try:
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise ValueError
        body = await request.json()
        if set(body) != {"ids", "rounds", "accepted"} or body["accepted"] is not True:
            raise ValueError
        ids, rounds = body["ids"], body["rounds"]
        if (type(rounds) is not int or not 1 <= rounds <= 10 or not isinstance(ids, list)
                or not 1 <= len(ids) <= 20 or len(set(ids)) != len(ids)):
            raise ValueError
        db = database()
        choices = entries()
        targets = [choices[i] for i in ids]
    except Exception:
        raise HTTPException(400, "请选择有效渠道、轮数并接受运行须知") from None
    with LOCK:
        if JOBS.get(db, {}).get("running"):
            raise HTTPException(409, "正在检测")
        job = dict(running=True, requests=0, total=rounds * len(ids), results=[], current=None)
        JOBS[db] = job
        threading.Thread(target=contextvars.copy_context().run, args=(batch, db, targets, rounds, job),
                         daemon=True).start()
    return {"total": job["total"]}
