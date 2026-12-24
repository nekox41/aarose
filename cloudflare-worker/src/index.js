/**
 * aarose Party Mode Signaling & Lightweight Relay Worker
 * Uses SQLite-backed Durable Objects + WebSocket Hibernation API (free tier friendly).
 *
 * Route: GET /room?key=<32-hex>&v=<version>
 * Messages:
 *   - "ping" -> auto-responded "pong" without waking the DO
 *   - {"type": "join", "summoner_id", "summoner_name", "direct_endpoints", "direct_pub", "skin"}
 *   - {"type": "signal", "direct_endpoints", "direct_pub", "punch", "target_id", ...}
 *   - {"type": "skin", "skin": {...}}  (small JSON only, no large files)
 *   - {"type": "leave"}
 */

const ROOM_KEY_RE = /^[0-9a-f]{32}$/;
const MAX_MEMBERS = 10;
const MAX_SKIN_JSON_BYTES = 2048;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/room") {
      return new Response("aarose party relay", { status: 200 });
    }

    const key = url.searchParams.get("key") || "";
    if (!ROOM_KEY_RE.test(key)) {
      return new Response("Invalid room key", { status: 400 });
    }

    if (request.headers.get("Upgrade") !== "websocket") {
      return new Response("Expected Upgrade: websocket", { status: 426 });
    }

    const id = env.PARTY_ROOM.idFromName(key);
    const stub = env.PARTY_ROOM.get(id);
    return stub.fetch(request);
  },
};

export class PartyRoom {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    // 零唤醒保活：客户端发 "ping" 时直接回复 "pong"，不唤醒 Durable Object
    this.ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  async fetch(request) {
    const sockets = this.ctx.getWebSockets();
    if (sockets.length >= MAX_MEMBERS) {
      return new Response("Party room is full (max 10 players)", { status: 409 });
    }

    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    this.ctx.acceptWebSocket(server);
    server.serializeAttachment({
      summoner_id: null,
      summoner_name: "Unknown",
      skin: null,
      direct_endpoints: [],
      direct_pub: null,
    });

    return new Response(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, rawMessage) {
    if (typeof rawMessage !== "string") {
      return;
    }
    if (rawMessage === "ping") {
      ws.send("pong");
      return;
    }

    let msg;
    try {
      msg = JSON.parse(rawMessage);
    } catch {
      return;
    }
    if (!msg || typeof msg !== "object") {
      return;
    }

    const attachment = ws.deserializeAttachment() || {};
    const type = msg.type;

    if (type === "join") {
      const summonerId = Number(msg.summoner_id);
      if (!Number.isInteger(summonerId) || summonerId <= 0) {
        return;
      }

      // 同一 summoner_id 重复连接时，通知旧连接被顶替并关闭
      for (const other of this.ctx.getWebSockets()) {
        if (other === ws) continue;
        const otherData = other.deserializeAttachment() || {};
        if (otherData.summoner_id === summonerId) {
          try {
            other.send(JSON.stringify({ type: "replaced" }));
          } catch {}
          try {
            other.close(4001, "replaced");
          } catch {}
        }
      }

      const next = {
        summoner_id: summonerId,
        summoner_name: String(msg.summoner_name || "Unknown").slice(0, 64),
        skin: this._sanitizeSkin(msg.skin),
        direct_endpoints: Array.isArray(msg.direct_endpoints) ? msg.direct_endpoints.slice(0, 10) : [],
        direct_pub: typeof msg.direct_pub === "string" ? msg.direct_pub.slice(0, 128) : null,
      };
      ws.serializeAttachment(next);
      this._broadcastMembers();
      return;
    }

    if (type === "signal") {
      if (!attachment.summoner_id) return;
      if (Array.isArray(msg.direct_endpoints)) {
        attachment.direct_endpoints = msg.direct_endpoints.slice(0, 10);
      }
      if (typeof msg.direct_pub === "string") {
        attachment.direct_pub = msg.direct_pub.slice(0, 128);
      }
      ws.serializeAttachment(attachment);

      const outbound = JSON.stringify({
        type: "signal",
        summoner_id: attachment.summoner_id,
        summoner_name: attachment.summoner_name,
        direct_endpoints: attachment.direct_endpoints,
        direct_pub: attachment.direct_pub,
        punch: Boolean(msg.punch),
        target_id: msg.target_id ? Number(msg.target_id) : null,
      });

      const targetId = msg.target_id ? Number(msg.target_id) : null;
      for (const other of this.ctx.getWebSockets()) {
        if (other === ws) continue;
        if (targetId) {
          const otherData = other.deserializeAttachment() || {};
          if (otherData.summoner_id !== targetId) continue;
        }
        try {
          other.send(outbound);
        } catch {}
      }
      return;
    }

    if (type === "skin") {
      if (!attachment.summoner_id) return;
      const skin = this._sanitizeSkin(msg.skin);
      attachment.skin = skin;
      ws.serializeAttachment(attachment);
      this._broadcastMembers();
      return;
    }

    if (type === "leave") {
      try {
        ws.close(1000, "leave");
      } catch {}
      this._broadcastMembers(ws);
    }
  }

  async webSocketClose(ws) {
    this._broadcastMembers(ws);
  }

  async webSocketError(ws) {
    this._broadcastMembers(ws);
  }

  _sanitizeSkin(skin) {
    if (!skin || typeof skin !== "object") return null;
    try {
      const encoded = JSON.stringify(skin);
      if (encoded.length > MAX_SKIN_JSON_BYTES) return null;
      return JSON.parse(encoded);
    } catch {
      return null;
    }
  }

  _broadcastMembers(excludeWs = null) {
    const members = [];
    const activeSockets = [];

    for (const sock of this.ctx.getWebSockets()) {
      if (sock === excludeWs) continue;
      const data = sock.deserializeAttachment();
      if (data && data.summoner_id) {
        members.push({
          summoner_id: data.summoner_id,
          summoner_name: data.summoner_name || "Unknown",
          skin: data.skin || null,
          direct_endpoints: data.direct_endpoints || [],
          direct_pub: data.direct_pub || null,
        });
      }
      activeSockets.push(sock);
    }

    const payload = JSON.stringify({ type: "members", members });
    for (const sock of activeSockets) {
      try {
        sock.send(payload);
      } catch {}
    }
  }
}
