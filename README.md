# aarose

面向《英雄联盟》国服的本地皮肤替换工具，基于 Rose 分支维护。提供客户端选皮界面、CSLOL 换肤、按需下载、代理设置、皮肤缓存和臻彩加载卡面覆盖。

- 源码与问题反馈：[nekox41/aarose](https://github.com/nekox41/aarose)
- 安装包：[GitHub Releases](https://github.com/nekox41/aarose/releases)
- 卡面资源：[Skin 目录](https://github.com/nekox41/aarose/tree/master/Skin)

## 安装与使用

1. 从 Releases 下载 `rose-setup.exe` 并安装，升级前退出旧程序。
2. 启动程序和国服客户端，在客户端内打开 aarose 设置，确认游戏目录。
3. 在选人阶段选择目标皮肤或炫彩。未缓存的皮肤按需下载，已下载的皮肤校验后直接复用。
4. 程序通过原始皮肤应用替换；若游戏提前启动，将在准备完成后按现有流程重新连接。

## 下载与缓存设置

客户端内的 aarose 设置提供：

- **皮肤下载目录**：支持选择其他本机磁盘的专用文件夹。
- **自动迁移**：变更目录时复制并校验已下载皮肤和卡面，成功切换后清理旧副本。失败保留原文件。目标必须为空或已有 aarose 皮肤目录。
- **缓存上限**：默认保留 100 个皮肤包，超出后清理最久未使用的包；正在准备的文件暂时保护。
- **下载等待上限**：默认 15 秒，可设置为 1–120 秒。超时不保证本次换肤成功。
- **空间统计**：显示已下载皮肤数量、皮肤包大小、卡面缓存及合计文件大小，设置面板打开时定期刷新。

选人、对局及下载过程中不能迁移目录。共享元数据和日志仍保存在用户数据目录。缓存数量针对 ZIP/fantome 皮肤包，臻彩卡面单独保存。

## 代理与测速

托盘的“代理设置”支持系统代理、直连和自定义 HTTP/SOCKS 代理，例如 `http://127.0.0.1:7890`。代理仅用于网络下载，不影响本机 LCU 通信。测速是当前网络下的估算，不能保证每个皮肤都在指定时间内完成。

## 臻彩加载卡面

`Skin/英雄ID/父皮肤ID/炫彩ID.jpg` 保存已取得的独立卡面，`Skin/manifest.json` 记录路径、大小及 SHA256。程序从本仓库增量获取并复用缓存，选人和对局期间暂停后台补齐。

当前资源集包含 642 张经过格式、尺寸及父图差异检查的卡面，来源目录版本为腾讯 16.23，不代表覆盖全部最新炫彩。加载图覆盖不改变模型、技能和音效；无独立卡面或不支持的纹理格式保留原有显示。

## 本地构建

需要 Windows x64、Python 3.13、Inno Setup，以及仓库随附的 CSLOL 和 Pengu 运行文件。

```powershell
python -m pip install -r requirements.txt
python -m PyInstaller --noconfirm Rose.spec
ISCC.exe installer.iss
```

安装包输出为 `installer/rose-setup.exe`。推送到 `master` 后，GitHub Actions 自动执行当前分支回归测试、构建并发布安装包及 SHA256 校验文件，也支持手动触发。

## 数据与排查

默认程序数据目录是 `%LOCALAPPDATA%\aarose`，日志位于其中的 `logs`。托盘可打开日志和启动诊断。反馈问题时提供版本、英雄、目标皮肤和相关日志；不要公开含代理凭据的配置文件。

## 致谢与许可

基于 [Rose](https://github.com/Alban1911/Rose)，使用 CSLOL、Pengu Loader 等组件。项目及第三方许可见 `LICENSE`、`CREDITS.txt` 和各组件说明；游戏图像版权归 Riot Games、腾讯及相应权利人，项目许可不授予图像版权。
