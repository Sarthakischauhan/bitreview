const events = new Set(["pull_request", "issue_comment", "pull_request_review_comment"]);

export default {
  async fetch(request, env) {
    const reply = status => new Response(null, { status });
    if (new URL(request.url).pathname !== "/webhook") return reply(404);
    if (request.method !== "POST") return reply(405);
    if (!env.WEBHOOK_SECRET || !env.BACKEND_URL) return reply(503);
    const signature = request.headers.get("X-Hub-Signature-256") || "";
    if (!/^sha256=[a-f0-9]{64}$/.test(signature)) return reply(401);
    if (Number(request.headers.get("content-length")) > 26_000_000) return reply(413);
    const body = await request.arrayBuffer();
    if (body.byteLength > 26_000_000) return reply(413);
    const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(env.WEBHOOK_SECRET),
      {name: "HMAC", hash: "SHA-256"}, false, ["verify"]);
    const mac = Uint8Array.from(signature.slice(7).match(/../g), h => parseInt(h, 16));
    if (!await crypto.subtle.verify("HMAC", key, mac, body)) return reply(401);
    const event = request.headers.get("X-GitHub-Event");
    if (!events.has(event)) return reply(204);
    try {
      const response = await fetch(new URL("/webhook", env.BACKEND_URL), {
        method: "POST", redirect: "manual", body,
        headers: {
          "Content-Type": "application/json",
          "X-GitHub-Event": event,
          "X-GitHub-Delivery": request.headers.get("X-GitHub-Delivery") || "",
          "X-Hub-Signature-256": signature,
        },
      });
      return reply(response.status >= 300 && response.status < 400 ? 502 : response.status);
    } catch {
      return reply(502);
    }
  },
};
