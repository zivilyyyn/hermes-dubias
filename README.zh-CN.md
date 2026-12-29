# Hermes 模型指纹检测 · 2.0.0

[English](README.md) · [MIT 许可证](LICENSE)

这是面向 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 的独立社区插件。桌面侧栏的 **模型指纹检测**（`/dubias`）使用 [Dubias](https://lm.ikale.io/) 官方 [Python SDK](https://github.com/Ikaleio/dubias) 在本地分析回复。界面为中文。插件由社区维护。

## 首次安装

需要支持桌面插件与 Dashboard API 的 Hermes，以及带 venv 和 pip 的 Python 3.12。请在可信源码的仓库根目录执行以下 POSIX 命令。若当前配置目录与默认值不同，请将 `H` 设为 Hermes 的 `get_hermes_home()` 实际返回的路径。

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

只安装 **dubias/** 子目录。已有同名目录请按下文更新。重启 Hermes 后端和桌面端。打开页面只读取本地渠道与历史。选择目标、勾选须知并点击 **开始检测** 后才会加载参考库并发起检测。

**首次打开：**进入**能力 → 插件 → Dubias**，打开**桌面端**开关，再从侧栏进入**模型指纹检测**。命令行启用的是后端。远程连接时，SDK 和后端安装在服务器上；Electron 桌面应用还需在客户端新建 `$HERMES_HOME/desktop-plugins/dubias/`，将 `dubias/desktop/plugin.js` 复制进去，再执行 **Reload desktop plugins**。不要覆盖已有安装。浏览器版从服务器加载桌面插件。

**更新与回滚**　等批次结束后停止后端，将现有插件和运行目录备份到插件目录之外。在新版仓库根目录按上文设置 `H` 和 `R`，确认备份名称可用后执行以下命令。

```sh
hermes plugins validate ./dubias
"$R/venv/bin/python" -IB -m pip install -r requirements.txt
test ! -e "$H/dubias.previous" && mv "$H/plugins/dubias" "$H/dubias.previous" &&
  cp -R ./dubias "$H/plugins/dubias"
```

完成后重启。首次从旧版迁移需先创建上述虚拟环境，在数据库关闭后把原配置对应的 `history-<digest>.sqlite3` 原名复制到 `$R`。摘要由配置目录路径决定，请保持路径不变。回滚时停用后端，将备份的插件和运行目录恢复到原位置。插件代码和 SDK 均不会自行更新。

## 数据、费用与隐私

- 独立进程通过 `-IB` 运行 `lmfpd==0.4.0`，不接收渠道密钥。每轮先加载 `$R/data.bin`。缓存缺失或损坏时需访问 SDK 数据源 lm.ikale.io 或 cdn.jsdmirror.com 下载参考库。加载失败时该轮模型请求为零。
- 距上次检查满 24 小时后，下次加载先使用缓存，同时由 SDK 在后台尝试刷新。进程先返回评分结果，再为刷新保留最多 180 秒。更新成功后供后续加载使用，失败时可能继续使用旧数据。没有独立定时任务。
- Hermes 只向选中渠道逐条发送三道原始题目，渠道可能留存请求。数字回复按顺序连同各题要求的数量交给本地 SDK。SQLite 保存渠道、目标、时间、轮次、HTTP 尝试次数、分析结果及参考库版本或固定错误说明，不保存回复原文或密钥。页面显示最近 500 条。请妥善保管数据库和备份。
- 每批 1–20 项，每项 1–10 轮，每轮最多 3 次模型 HTTP 请求。发送前鉴权失败不计次。遇错结束本轮，不自动重试，继续后续轮次。关闭页面不会取消批次，重启后不恢复进度。失败也可能计费，以渠道账单为准。

## 结果与兼容性

排名完全由 SDK 产生。插件不将候选与目标模型比对。`scored` 和 `partial` 可给出排名，缺失的概率保持为空。`unscorable` 和 `not_model` 不提供排名。概率只适用于当前参考库。结果仅供研究，不能证明模型身份。

渠道列表合并选择器缓存与配置，列出不保证可调用。支持兼容的 HTTPS Chat Completions、Responses、Codex 流式请求和 Anthropic Messages。自定义端点须绑定自身凭据。不支持命令取密、额外认证头或 Codex App Server。渠道选择和鉴权依赖 Hermes 私有接口，校验时会有警告，升级后需复测。Windows 使用 `venv/Scripts/python.exe`，尚未验证 Windows 和真实渠道调用。

## 离线验证

准备带测试依赖的 Hermes Python 环境和对应版本的 Hermes 源码，将 `HERMES_PYTHON` 和 `HERMES_SOURCE` 设为两者的绝对路径。界面测试需要 Node、React 和 React DOM，已测 React 版本为 19.3.1。若缺依赖，可预先在干净仓库中执行 `npm install --no-save --package-lock=false react@19.3.1 react-dom@19.3.1`。

```sh
"$HERMES_PYTHON" -IB tests/verify.py --hermes "$HERMES_SOURCE"
node tests/ui.mjs
NODE_ENV=production node tests/render.mjs
```

测试在仓库内创建临时配置，模拟渠道请求并运行 Hermes 插件校验。验证真实 SDK 时，将 `FIXTURES` 设为仓库外的样本目录。该目录需包含兼容的 SDK 缓存 `reference.bin`，以及同一模型的三组不同公开数字回复 `public.json`，外层为数组，每项是数字数组的字符串。仓库不分发这两个文件。题目随机生成，测试验证评分与缓存行为，不要求固定概率。

```sh
"$HERMES_PYTHON" -IB tests/verify.py --hermes "$HERMES_SOURCE" \
  --python "$R/venv/bin/python" --reference "$FIXTURES/reference.bin" --answers "$FIXTURES/public.json"
```
