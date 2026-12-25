// Alerts are always logged. ALERT_URL is a Slack incoming webhook, or a Discord one ending in /slack.
export async function alert(env, text) {
  console.error(text);
  if (!env.ALERT_URL) return;
  const res = await fetch(env.ALERT_URL, {method: "POST", body: JSON.stringify({text}),
    headers: {"Content-Type": "application/json"}, signal: AbortSignal.timeout(10_000)});
  if (!res.ok) throw Error("Alert refused with " + res.status);
}

// Render answers with its own loading page while garmrr wakes, so read the body.
export async function ping(env) {
  try {
    const res = await fetch(new URL("/readyz", env.BACKEND_URL), {signal: AbortSignal.timeout(60_000)});
    return res.ok && (await res.json()).ok === true;
  } catch {
    return false;
  }
}

// One object remembers the last pings, so an outage sends one alert and its end sends another.
export class Health {
  constructor(ctx, env) { this.storage = ctx.storage; this.env = env; }

  async fetch(request) {
    const {up} = await request.json();
    const {misses = 0, told = false} = await this.storage.get("state") ?? {};
    const next = {misses: up ? 0 : misses + 1, told};
    // Save the miss first. If the alert fails, told stays as it was and the next ping tries again.
    await this.storage.put("state", next);
    // One miss can be a restart or a slow wake.
    if (up ? told : !told && next.misses >= 2) {
      await alert(this.env, up ? "Garmrr is back up." : "Garmrr is down: two health checks in a row failed. New reviews are retried for about an hour.");
      await this.storage.put("state", {...next, told: !up});
    }
    return new Response(null, {status: 204});
  }
}
