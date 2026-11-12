# aarose 项目说明

本文介绍本仓库的用途、结构和常用开发入口。修改代码时，先检查目标目录是否已有更具体的 `AGENTS.md`；如有，遵循该文件中的局部约定。

## 项目概览

aarose 是 aameow 维护的 Rose 1.5.5 国服分支。Python 后端监测客户端和对局状态，通过随安装包提供的 CSLOL 生成并重定向皮肤 WAD。Pengu Loader 插件扩展客户端界面，通过本地 WebSocket 与后端通信。Party Mode 使用 Cloudflare Worker 中继在房间内广播选择状态。

项目要求 64 位 Windows 和已验证的国服游戏版本。已验证的游戏程序及 CSLOL 工具哈希位于 `injection/overlay/cslol_backend.py`。上游版权与组件署名见 `LICENSE` 和 `CREDITS.txt`。

## 技术栈

- 主程序：Python 3.11 或更高版本，依赖见 `requirements.txt`。
- League Client 插件和界面：JavaScript/TypeScript，基于 Pengu Loader。
- 实时通信：本地 WebSocket；Party Mode 中继位于 `relay-worker/`，使用 Cloudflare Workers、Durable Objects 和 Wrangler。
- 原生集成：`native/` 中含启动器及 LTK Manager 桥接组件；`vendor/` 中包含第三方 Pengu Loader 代码。
- 桌面发行：PyInstaller 与 Inno Setup 配置。

## 主要目录

- `main.py`、`main/`：应用入口及主程序功能。
- `lcu/`：League Client Update API 集成。
- `injection/`：皮肤应用和游戏加载过程相关逻辑。
- `launcher/`、`native/`：外部程序启动和原生桥接。
- `pengu/`、`ui/`：客户端插件及界面资源。
- `party/`、`threads/`、`state/`、`utils/`：派对模式、后台任务、应用状态和通用工具。
- `relay-worker/`：Party Mode 的 Cloudflare WebSocket 中继服务。
- `assets/`、`docs/`：应用资源、诊断脚本及项目文档。
- `test/`：自动化测试。
- `vendor/`：随项目提供的第三方依赖代码，修改前确认其上游和许可证边界。

## 常用开发入口

- 安装 Python 依赖：`python -m pip install -r requirements.txt`。
- 启动应用：`python main.py`。
- 运行测试：`python -m pytest`。
- 本地启动中继 Worker：在 `relay-worker/` 下运行 `npm run dev`。
- 部署中继 Worker：在 `relay-worker/` 下运行 `npm run deploy`。部署属于外部变更，仅在任务明确要求时执行。
- 国服发行使用 `python -m PyInstaller --noconfirm Rose.spec`，再执行 `ISCC.exe installer.iss`，输出 `installer/rose-setup.exe`。本次发行使用 Python 3.13、PyInstaller 6.16.0 和 Inno Setup 6.7.4。打包前确认 `injection/tools/` 内两个 CSLOL 文件的哈希，并备齐 `Pengu Loader/` 的当前运行时。
- 桌面程序的安装名和数据目录为 `aarose`。签名版 Pengu 原生组件从旧的 `%LOCALAPPDATA%\Rose\config.ini` 读取 `[General]` 下的 `disabled` 和 `loaderpath`，激活代码应只更新这两个键。

## 修改指引

- 先阅读 `README.md` 和目标模块附近的文档、测试，确认跨 Python、客户端插件和 Worker 的调用关系。
- Python 依赖版本在 `requirements.txt` 中固定；改依赖时同步维护该清单。
- 排查客户端和注入问题时，优先使用仓库已有日志与 `assets/diagnostics/` 诊断脚本。诊断报告可能含本机环境信息，分享前检查内容。
- 触及分析上报时，保持现有隐私设置和禁用选项有效，不要将密钥或个人数据写入仓库。
- 修改 `vendor/`、`native/` 或打包脚本时，核对上游许可、目标架构和发行流程。
- 不要提交或推送，除非任务明确要求。

