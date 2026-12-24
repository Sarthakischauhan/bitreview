import worker from "./worker.mjs";

// One SQLite-backed object per installation/repository/PR. Store receipts
// separately so later deliveries cannot overwrite an earlier completion.
export class ReviewOwner {
  constructor(ctx) { this.storage = ctx.storage; }

  async fetch(request) {
    const {action, delivery, owner, generation, reason} = await request.json();
    const now = Date.now();
    const result = await this.storage.transaction(async tx => {
      const key = "done:" + delivery;
      if (await tx.get(key)) return {state:"done"};
      const failures = async id => (await tx.get("failed:" + id))?.count ?? 0;
      const charge = async (id, why) => tx.put("failed:" + id,
        {count: why === "quota" ? 3 : await failures(id) + 1, at:now, ...(why && {reason:why})});
      const current = await tx.get("lease");
      const live = current && current.until > now;
      if (action === "claim") {
        if (live) return {state:"pending"};
        // finish and release zero the lease. Any other expiry means the run died
        // without reporting, so charge that delivery an attempt exactly once.
        if (current?.until) {
          await charge(current.delivery);
          await tx.put("lease", {...current, until:0});
        }
        if (await failures(delivery) >= 3) return {state:"failed", reason:(await tx.get("failed:" + delivery)).reason};
        const next = {owner, delivery, generation:(current?.generation ?? 0)+1, until:now+90000};
        await tx.put("lease", next);
        return {state:"claimed", generation:next.generation};
      }
      // An expired lease nobody reclaimed still belongs to its owner.
      if (!current?.until || current.owner !== owner || current.delivery !== delivery ||
          current.generation !== generation) return {state:"lost"};
      if (action === "renew") {
        await tx.put("lease", {...current, until:now+90000});
        return {state:"renewed"};
      }
      if (action === "finish") {
        await tx.put(key, now);
        await tx.delete("failed:" + delivery);
      } else {
        // Without quota another attempt can only fail, so it uses up all three.
        await charge(delivery, reason);
      }
      await tx.put("lease", {...current, until:0});
      return {state:action === "finish" ? "done" : "released"};
    });
    if (action !== "renew" && !(await this.storage.getAlarm()))
      await this.storage.setAlarm(now+86400000);
    return Response.json(result);
  }

  async alarm() {
    const now = Date.now();
    let after;
    let keep = false;
    for (;;) {
      const page = await this.storage.list({limit:128, ...(after && {startAfter:after})});
      const remove = [];
      for (const [key, at] of page) {
        if (key !== "lease") {
          if (now-(at.at ?? at) >= 7*86400000) remove.push(key);
          else keep = true;
        }
        after = key;
      }
      if (remove.length) await this.storage.delete(remove);
      if (page.size < 128) break;
    }
    if (keep) await this.storage.setAlarm(now+86400000);
  }
}

export default {
  queue: worker.queue,
  async fetch(request, env) {
    if (new URL(request.url).pathname !== "/lease") return worker.fetch(request, env);
    const sig = request.headers.get("X-Garmrr-Lease");
    if (!env.QUEUE_SECRET || request.method !== "POST" || !/^[0-9a-f]{64}$/.test(sig ?? ""))
      return new Response(null, {status:401});
    if (Number(request.headers.get("Content-Length")) > 2048) return new Response(null,{status:413});
    const body = await request.text();
    const enc = new TextEncoder();
    const key = await crypto.subtle.importKey("raw", enc.encode(env.QUEUE_SECRET),
      {name:"HMAC",hash:"SHA-256"},false,["verify"]);
    const mac = Uint8Array.from(sig.match(/../g), b=>parseInt(b,16));
    if (!await crypto.subtle.verify("HMAC", key, mac, enc.encode("lease:"+body)))
      return new Response(null,{status:401});
    const msg = JSON.parse(body);
    if (!Number.isInteger(msg.timestamp) || Math.abs(Date.now()/1000-msg.timestamp)>30 ||
        !["claim","renew","finish","release"].includes(msg.action))
      return new Response(null,{status:400});
    return env.OWNERS.getByName(msg.scope).fetch("https://owner.internal/", {method:"POST",body});
  }
};
