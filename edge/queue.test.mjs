import assert from "node:assert/strict";
import {createHmac} from "node:crypto";
import test from "node:test";
import worker from "./worker.mjs";

const sign = (secret, body) => "sha256=" + createHmac("sha256", secret).update(body).digest("hex");

test("enqueue only verified routing metadata and confirm matching completion", async t => {
  const messages = [];
  const env = {WEBHOOK_SECRET: "github", QUEUE_SECRET: "queue", BACKEND_URL: "https://example.invalid",
               REVIEWS: {send: async msg => messages.push(msg)}};
  const body = JSON.stringify({action:"opened", installation:{id:1}, repository:{full_name:"o/r"},
                               pull_request:{number:2, body:"private"}});
  const receive = secret => worker.fetch(new Request("https://worker.invalid/webhook", {
    method: "POST", body, headers: {"X-Hub-Signature-256": sign(secret, body),
    "X-GitHub-Event":"pull_request", "X-GitHub-Delivery":"abc"}
  }), env);
  assert.equal((await receive("wrong")).status, 401);
  assert.equal((await receive("github")).status, 202);
  assert.equal(messages.length, 1);
  assert.ok(!JSON.stringify(messages).includes("private"));
  let ack = 0, retry = 0;
  const batch = {messages: [{body: messages[0], ack: () => ack++, retry: () => retry++}]};
  const replies = [new Response("warming"), new Response(null, {status:202}),
                   new Response(null, {headers:{"X-Garmrr-Done":"abc"}})];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url.pathname, "/jobs");
    assert.equal(init.headers["X-Garmrr-Signature"], sign("queue", init.body));
    return replies.shift();
  });
  for (let i=0; i<3; i++) await worker.queue(batch, env);
  assert.equal(ack, 1);
  assert.equal(retry, 2);
});

test("pending hands off to a delayed poll before ack, failed sends retain delivery", async t => {
  const events = [];
  const msg = {body:{delivery:"job"}, timestamp:new Date(), attempts:60,
               ack:()=>events.push("ack"), retry:()=>events.push("retry")};
  const env = {BACKEND_URL:"https://example.invalid", QUEUE_SECRET:"queue",
    REVIEWS:{send:async (body, options)=>events.push([body.delivery, options.delaySeconds])}};
  t.mock.method(globalThis, "fetch", async () => new Response(null,
    {status:202, headers:{"X-Garmrr-Pending":"job"}}));
  await worker.queue({messages:[msg]}, env);
  assert.deepEqual(events, [["job",60], "ack"]);
  env.REVIEWS.send = async () => { throw Error("offline"); };
  await worker.queue({messages:[msg]}, env);
  assert.equal(events.at(-1), "retry");
});

test("one PR owner, expiry, fencing, idempotent completion and bounded failures", async t => {
  const {ReviewOwner} = await import("./hosted.mjs");
  const rows = new Map();
  const storage = {transaction:fn=>fn(storage), get:key=>rows.get(key),
    put:(key,val)=>rows.set(key,val), delete:key=>rows.delete(key), getAlarm:()=>1};
  const object = new ReviewOwner({storage});
  const send = async (action, owner, generation, delivery="d") =>
    (await object.fetch({json:async()=>({action,owner,generation,delivery})})).json();
  assert.equal((await send("claim","a")).state,"claimed");
  assert.equal((await send("claim","b")).state,"pending");
  rows.get("lease").until = 0;
  assert.equal((await send("claim","b")).generation,2);
  assert.equal((await send("renew","a",1)).state,"lost");
  assert.equal((await send("finish","a",1)).state,"lost");
  assert.equal((await send("finish","b",2)).state,"done");
  assert.equal((await send("claim","c")).state,"done");
  for (let i=0;i<3;i++) {
    const lease = await send("claim","f",null,"other");
    await send("release","f",lease.generation,"other");
  }
  assert.equal((await send("claim","f",null,"other")).state,"failed");
});
