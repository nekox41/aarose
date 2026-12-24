# aarose Cloudflare Worker 组队信令中继

基于 **Cloudflare Workers + SQLite-backed Durable Objects + WebSocket Hibernation API** 实现，兼容 Workers 免费版。

- 仅负责房间成员列表同步、P2P UDP 打洞信令透传（`signal`），以及打洞失败降级时的轻量皮肤选择 JSON（`champion_id` / `skin_id` / `chroma_id`）。
- 禁止通过 Worker 转发任何皮肤 `.zip` 大文件。
- 已配置 `setWebSocketAutoResponse("ping", "pong")`，保活不唤醒 Durable Object。

## 部署步骤

1. 登录 Cloudflare：
   ```bash
   cd cloudflare-worker
   npx wrangler login
   ```
2. 部署 Worker：
   ```bash
   npx wrangler deploy
   ```
3. 在 Cloudflare 控制台绑定自定义子域名（如 `party.yourdomain.com`）：
   - 进入 **Workers & Pages** → 选择 `aarose-party-relay` → **Settings** → **Domains & Routes** → 添加自定义域。
4. 在客户端配置域名：
   - 修改 `party/network/relay_config.py` 中的 `RELAY_URL = "wss://party.yourdomain.com"`，或设置环境变量 `AAROSE_RELAY_URL` / `ROSE_RELAY_URL`。
