# Dubias for Hermes · 2.0.0

[简体中文](README.zh-CN.md) · [MIT](LICENSE)

A community plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent). Open **模型指纹检测** in the desktop sidebar (`/dubias`) to run the official [Dubias](https://lm.ikale.io/) [Python SDK](https://github.com/Ikaleio/dubias) locally. The interface is in Chinese. This project is independent of both upstream projects.

## Install

Use a trusted checkout and a Hermes installation with desktop plugins and dashboard API support. Run these POSIX commands from the repository root. Set `H` to the active profile directory returned by Hermes’ `get_hermes_home()` if it differs from the default. Use Python 3.12 with venv and pip for the separate SDK environment.

```sh
H="${HERMES_HOME:-$HOME/.hermes}"
R="$H/dubias-sdk"
python3.12 -m venv "$R/venv"
"$R/venv/bin/python" -IB -m pip install -r requirements.txt
hermes plugins validate ./dubias
mkdir -p "$H/plugins"
test ! -e "$H/plugins/dubias" && cp -R ./dubias "$H/plugins/dubias"
hermes plugins enable dubias
```

Install only the **dubias/** subdirectory. If it already exists, follow Update below. Restart the Hermes backend and desktop app. Opening the page reads local inventory and history. No test or data download starts until you select targets, accept the disclosure and click **开始检测**.

**First launch:** Open **Capabilities → Plugins → Dubias** and turn on **Desktop**. The CLI enables the backend, not the sidebar. Open **模型指纹检测** in the sidebar. For a remote backend, install the SDK and backend there. The Electron app also needs the desktop half on the client: copy `dubias/desktop/plugin.js` to a new `$HERMES_HOME/desktop-plugins/dubias/plugin.js` on that client, then run **Reload desktop plugins**. Do not overwrite an existing installation. The browser version loads the desktop half from the server.

**Update or roll back.** Stop the backend after active jobs finish. Back up the installed plugin and runtime outside the plugins directory. From the new checkout, set `H` and `R` as above, then run the following with an unused backup name.

```sh
hermes plugins validate ./dubias
"$R/venv/bin/python" -IB -m pip install -r requirements.txt
test ! -e "$H/dubias.previous" && mv "$H/plugins/dubias" "$H/dubias.previous" &&
  cp -R ./dubias "$H/plugins/dubias"
```

Restart as above. For a first migration, create the venv first and copy the closed profile database into `$R` with its original `history-<digest>.sqlite3` name. Preserve the profile path, which determines the digest. To roll back, restore the saved plugin and runtime to their original paths while stopped. Plugin code and SDK packages never self-update.

## What leaves the machine

- The isolated worker runs `lmfpd==0.4.0` with `-IB` and receives no provider credentials. It loads `$R/data.bin` before model requests. A missing or damaged cache requires a download from the SDK sources (lm.ikale.io or cdn.jsdmirror.com). Load failure means zero model requests for that round.
- At least 24 hours after the last check, the next load uses cached data immediately and starts the SDK’s background refresh. The worker returns results before waiting up to 180 seconds for refresh. Later loads use a successful update. Failures can leave old data in use. There is no scheduled polling.
- Hermes sends each of three original prompts separately to the selected route. The provider sees those requests and may retain them. Numeric replies go in order to local SDK analysis with each challenge’s requested count. The plugin stores route labels, target, time, round, HTTP attempts, SDK results and data build or sanitized errors in local SQLite, without raw replies or keys. The UI shows the latest 500 rows. Protect the database and backups.
- Choose 1–20 targets and 1–10 rounds each. Each round makes up to three model HTTP attempts. Authentication failures before dispatch do not count. Errors end that round without retry. Remaining rounds continue even if the page closes. Restarting loses in-memory progress. Failures may cost money. Check the provider bill.

## Reading results and compatibility

Only the SDK ranks candidates. The plugin never compares a candidate with the selected model. `scored` and `partial` can return rankings. Missing probabilities stay unavailable. `unscorable` and `not_model` have no ranking. Probabilities apply only within the reference bank. Results are research signals and cannot prove model identity.

Discovery combines cached picker rows and configured models. Listing does not guarantee access. Supported routes include compatible HTTPS Chat Completions, Responses, Codex streaming and Anthropic Messages. Custom endpoints need their own bound credentials. No command-based secrets, extra authentication headers or Codex App Server. Private Hermes picker and authentication imports can break across releases and trigger a validation warning. The Windows worker looks for `venv/Scripts/python.exe`. Windows and live providers are unverified.

## Offline verification

Use a Hermes Python environment with its test dependencies, the matching Hermes source tree and Node with React and React DOM (tested with 19.3.1). If needed, prepare JS dependencies separately with `npm install --no-save --package-lock=false react@19.3.1 react-dom@19.3.1` in a clean checkout. Set `HERMES_PYTHON` and `HERMES_SOURCE` to absolute paths.

```sh
"$HERMES_PYTHON" -IB tests/verify.py --hermes "$HERMES_SOURCE"
node tests/ui.mjs
NODE_ENV=production node tests/render.mjs
```

The runner creates a temporary profile in the checkout, uses synthetic provider traffic and runs Hermes validation. For the real SDK smoke test, set `FIXTURES` to an external directory with a compatible SDK cache named `reference.bin` and `public.json` containing three distinct public numeric arrays encoded as strings from one model. Neither file is distributed. Challenges are randomized. This checks scoring and cache behavior, not a fixed probability.

```sh
"$HERMES_PYTHON" -IB tests/verify.py --hermes "$HERMES_SOURCE" \
  --python "$R/venv/bin/python" --reference "$FIXTURES/reference.bin" --answers "$FIXTURES/public.json"
```
