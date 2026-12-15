// Project Sovereign F8 Bug Drop-Box: public write-only /submit, private bearer-gated pull API.
const MAX_BYTES = 8 * 1024 * 1024;
const json = (o, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });

async function authStatus(req, env) {
  const auth = req.headers.get("Authorization") || "";
  if (!auth.startsWith("Bearer ")) return 401;
  if (!env.PULL_SECRET) return 403;
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(auth.slice(7))),
    crypto.subtle.digest("SHA-256", enc.encode(env.PULL_SECRET)),
  ]);
  const xa = new Uint8Array(a), xb = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < xa.length; i++) diff |= xa[i] ^ xb[i];
  return diff === 0 ? 0 : 403;
}

function safeInboxKey(raw) {
  try {
    const k = decodeURIComponent(raw);
    return k.startsWith("inbox/") && !k.includes("..") && !k.includes("\\") ? k : null;
  } catch { return null; }
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url), { pathname } = url;
    if (req.method === "POST" && pathname === "/submit") {
      if (env.DISABLED === "1") return json({ ok: false, error: "disabled" }, 503);
      if (Number(req.headers.get("Content-Length") || 0) > MAX_BYTES) return json({ ok: false, error: "too large" }, 413);
      const buf = await req.arrayBuffer();
      if (!buf.byteLength) return json({ ok: false, error: "empty" }, 400);
      if (buf.byteLength > MAX_BYTES) return json({ ok: false, error: "too large" }, 413);
      const b = new Uint8Array(buf, 0, Math.min(4, buf.byteLength));
      if (b.length < 4 || b[0] !== 0x50 || b[1] !== 0x4b || b[2] !== 0x03 || b[3] !== 0x04) {
        return json({ ok: false, error: "expected zip" }, 400);
      }
      const now = new Date(), id = `${now.getTime()}-${crypto.randomUUID()}`;
      const key = `inbox/${now.toISOString().slice(0, 10)}/${id}.zip`;
      const build = (req.headers.get("X-Sovereign-Build") || "").replace(/[\r\n]+/g, " ").slice(0, 120);
      // Zero submitter IP metadata stored — only the build header and zip payload.
      await env.BUGS_BUCKET.put(key, buf, {
        httpMetadata: { contentType: "application/zip" },
        customMetadata: build ? { build } : {},
      });
      return json({ ok: true, id }, 201);
    }
    if (pathname === "/list" || pathname.startsWith("/get/") || pathname.startsWith("/ack/")) {
      const denied = await authStatus(req, env);
      if (denied) return json({ ok: false, error: denied === 401 ? "unauthorized" : "forbidden" }, denied);
      if (req.method === "GET" && pathname === "/list") {
        const res = await env.BUGS_BUCKET.list({
          prefix: "inbox/", limit: 500, cursor: url.searchParams.get("cursor") || undefined, include: ["customMetadata"],
        });
        const items = res.objects.map((o) => ({ key: o.key, size: o.size, uploaded: o.uploaded, build: o.customMetadata?.build || "" }));
        return json({ ok: true, items, truncated: res.truncated, cursor: res.truncated ? res.cursor : null });
      }
      const isGet = req.method === "GET" && pathname.startsWith("/get/");
      const isAck = req.method === "POST" && pathname.startsWith("/ack/");
      if (isGet || isAck) {
        const key = safeInboxKey(pathname.slice(5));
        if (!key) return json({ ok: false, error: "invalid key" }, 400);
        const obj = await env.BUGS_BUCKET.get(key);
        if (!obj) return json({ ok: false, error: "not found" }, 404);
        if (isGet) return new Response(obj.body, { headers: { "Content-Type": "application/zip" } });
        const dest = "pulled/" + key.slice(6);
        await env.BUGS_BUCKET.put(dest, await obj.arrayBuffer(), { httpMetadata: obj.httpMetadata, customMetadata: obj.customMetadata });
        await env.BUGS_BUCKET.delete(key);
        return json({ ok: true, moved_to: dest });
      }
    }
    return json({ ok: false, error: "not found" }, 404);
  },
};
