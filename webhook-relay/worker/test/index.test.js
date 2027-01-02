import { test } from "node:test";
import assert from "node:assert/strict";
import { extractEvent, handleEvents, handleWebhook, verifySignature }
  from "../src/index.js";

const SECRET = "test-secret";

async function sign(body) {
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(SECRET),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign(
    "HMAC", key, new TextEncoder().encode(body));
  return "sha256=" + [...new Uint8Array(mac)]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
}

function fakeDb({ failInsert = false } = {}) {
  const rows = [];
  return {
    rows,
    prepare(sql) {
      const stmt = {
        bind(...args) {
          return {
            async run() {
              if (failInsert) throw new Error("db down");
              if (sql.startsWith("INSERT")) {
                if (!rows.some((r) => r.delivery_id === args[0])) {
                  rows.push({ seq: rows.length + 1, delivery_id: args[0] });
                }
              }
            },
            async all() {
              return { results: rows.filter((r) => r.seq > args[0]) };
            },
          };
        },
        async first() {
          return { latest: rows.reduce((m, r) => Math.max(m, r.seq), 0) };
        },
      };
      return stmt;
    },
  };
}

async function webhookRequest(eventType, payload, { signature } = {}) {
  const body = JSON.stringify(payload);
  return new Request("https://example.test/webhook", {
    method: "POST",
    headers: {
      "x-github-event": eventType,
      "x-github-delivery": "delivery-1",
      "x-hub-signature-256": signature ?? await sign(body),
    },
    body,
  });
}

const reviewPayload = {
  action: "submitted",
  repository: { full_name: "owner/repo", private: false },
  pull_request: { number: 3 },
  review: { id: 10, state: "approved", body: "秘密の本文",
            user: { login: "reviewer" } },
};

test("正しい署名のレビューイベントは保存され200", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb() };
  const res = await handleWebhook(
    await webhookRequest("pull_request_review", reviewPayload), env);
  assert.equal(res.status, 200);
  assert.equal(env.DB.rows.length, 1);
});

test("不正な署名は401で保存されない", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb() };
  const res = await handleWebhook(
    await webhookRequest("pull_request_review", reviewPayload,
                         { signature: "sha256=deadbeef" }), env);
  assert.equal(res.status, 401);
  assert.equal(env.DB.rows.length, 0);
});

test("対象外イベントでも署名が不正なら401", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb() };
  const res = await handleWebhook(
    await webhookRequest("ping", { zen: "x" },
                         { signature: "sha256=deadbeef" }), env);
  assert.equal(res.status, 401);
});

test("pingと対象外イベントは保存されず200", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb() };
  for (const [type, payload] of [["ping", {}],
                                 ["issues", { action: "opened" }]]) {
    const res = await handleWebhook(
      await webhookRequest(type, payload), env);
    assert.equal(res.status, 200);
  }
  assert.equal(env.DB.rows.length, 0);
});

test("Privateリポジトリは保存されず200", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb() };
  const payload = structuredClone(reviewPayload);
  payload.repository.private = true;
  const res = await handleWebhook(
    await webhookRequest("pull_request_review", payload), env);
  assert.equal(res.status, 200);
  assert.equal(env.DB.rows.length, 0);
});

test("重複配信は1件だけ保存され200", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb() };
  for (let i = 0; i < 2; i++) {
    const res = await handleWebhook(
      await webhookRequest("pull_request_review", reviewPayload), env);
    assert.equal(res.status, 200);
  }
  assert.equal(env.DB.rows.length, 1);
});

test("保存失敗は500", async () => {
  const env = { WEBHOOK_SECRET: SECRET, DB: fakeDb({ failInsert: true }) };
  const res = await handleWebhook(
    await webhookRequest("pull_request_review", reviewPayload), env);
  assert.equal(res.status, 500);
});

test("extractEventは最小情報だけを返す", () => {
  const record = extractEvent(
    "pull_request_review", reviewPayload, "d1", "2027-01-02T00:00:00Z");
  assert.equal(record.actor, "reviewer");
  assert.equal(record.review_id, 10);
  assert.ok(!JSON.stringify(record).includes("秘密の本文"));
});

test("マージでないクローズは対象外", () => {
  const payload = {
    action: "closed",
    repository: { full_name: "owner/repo", private: false },
    pull_request: { number: 3, merged: false },
    sender: { login: "owner" },
  };
  assert.equal(extractEvent("pull_request", payload, "d1", "t"), null);
  payload.pull_request.merged = true;
  assert.equal(extractEvent("pull_request", payload, "d1", "t").merged, 1);
});

test("after不正は400、空の場合はlatestが0", async () => {
  const env = { DB: fakeDb() };
  for (const q of ["", "?after=", "?after=-1", "?after=abc"]) {
    const res = await handleEvents(
      new URL("https://example.test/events" + q), env);
    assert.equal(res.status, 400, q);
  }
  const res = await handleEvents(
    new URL("https://example.test/events?after=0"), env);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { events: [], latest: 0 });
});

test("verifySignatureは欠損でfalse", async () => {
  assert.equal(await verifySignature(SECRET, "{}", null), false);
  assert.equal(await verifySignature("", "{}", "sha256=x"), false);
});
