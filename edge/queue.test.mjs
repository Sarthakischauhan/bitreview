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
