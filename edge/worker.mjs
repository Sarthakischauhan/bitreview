const events = new Set(["pull_request", "issue_comment", "pull_request_review_comment"]);

export default {
  async queue(batch, env) {
    for (const msg of batch.messages) {
      try {
        const origin = new URL(env.BACKEND_URL);
        // Plain HTTP only for a bare name such as garmrr, as between containers.
        if ((origin.protocol !== "https:" && !/^[a-z][a-z0-9_-]*$/.test(origin.hostname)) || !env.QUEUE_SECRET) throw Error("missing configuration");
        const enc = new TextEncoder();
        const key = await crypto.subtle.importKey("raw", enc.encode(env.QUEUE_SECRET),
          {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
        const body = JSON.stringify({...msg.body, timestamp: Math.floor(Date.now() / 1000)});
        const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(body)));
        const signature = Array.from(mac, b => b.toString(16).padStart(2, "0")).join("");
        const res = await fetch(new URL("/jobs", origin), {
          method: "POST", body, redirect: "manual",
          headers: {"Content-Type": "application/json", "X-Garmrr-Signature": "sha256=" + signature}
        });
        if (res.status === 200 && res.headers.get("X-Garmrr-Done") === msg.body.delivery) {
          msg.ack();
          continue;
        }
        // A healthy but unfinished review is not a delivery failure. Hand off
        // the next poll durably before acknowledging the current message.
        if (res.status === 202 && res.headers.get("X-Garmrr-Pending") === msg.body.delivery) {
          const first = msg.body.queuedAt ?? msg.timestamp?.getTime() ?? Date.now();
          if (Date.now() - first < 23 * 3600_000) {
            await env.REVIEWS.send({...msg.body, queuedAt: first}, {delaySeconds: 60});
            msg.ack();
            continue;
          }
        }
        if (res.status !== 202) console.warn("Review delivery pending", res.status);
      } catch {
        console.warn("Review service unavailable");
      }
      msg.retry({delaySeconds: 60});
    }
  },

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
    if (env.REVIEWS) {
      if (!env.QUEUE_SECRET || env.QUEUE_SECRET === env.WEBHOOK_SECRET) return reply(503);
      const delivery = request.headers.get("X-GitHub-Delivery");
      if (!delivery) return reply(400);
      let data;
      try { data = JSON.parse(new TextDecoder().decode(body)); } catch { return reply(400); }
      if (!data?.installation?.id || !data?.repository?.full_name) return reply(204);
      const c = data.comment;
      if (c?.user?.type === "Bot") return reply(204);
      // Preserve only routing fields. Garmrr fetches the current PR from GitHub.
      const payload = {
        action: data.action, repository: {full_name: data.repository.full_name},
        installation: {id: data.installation.id},
        pull_request: data.pull_request && {number: data.pull_request.number, head: {sha: data.pull_request.head?.sha}},
        issue: data.issue && {number: data.issue.number, ...(data.issue.pull_request ? {pull_request: {}} : {})},
        comment: c && {user: {type: c.user?.type}, author_association: c.author_association,
          in_reply_to_id: c.in_reply_to_id, body: (c.body || "").trim().slice(0, 24)}
      };
      await env.REVIEWS.send({delivery, event, payload}, {delaySeconds: event === "pull_request" ? 10 : 0});
      return reply(202);
    }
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
