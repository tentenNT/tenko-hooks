// GitHub Webhook中継Worker。仕様は ../SPEC.md を参照。
// 受信: 署名検証 -> 対象判定 -> 最小情報だけをD1へ保存 -> 200
// 読み取り: GET /events?after=<連番> で最大100件とlatestを返す。
// 認証なし公開は仕様どおり（対象はPublicリポジトリのみ、最小情報だけ）。
// URLを知る第三者が読み取り枠を消費できる点は許容リスクとする。

const TARGET_ACTIONS = {
  pull_request_review: new Set(["submitted", "edited", "dismissed"]),
  pull_request: new Set(["closed"]),
  workflow_run: new Set(["completed"]),
};

export function timingSafeEqual(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export async function verifySignature(secret, bodyText, signatureHeader) {
  if (!secret || !signatureHeader || !signatureHeader.startsWith("sha256=")) {
    return false;
  }
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign(
    "HMAC", key, new TextEncoder().encode(bodyText));
  const hex = [...new Uint8Array(mac)]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
  return timingSafeEqual(hex, signatureHeader.slice("sha256=".length));
}

// 保存対象なら最小情報のレコードを、対象外ならnullを返す
export function extractEvent(eventType, payload, deliveryId, receivedAt) {
  const actions = TARGET_ACTIONS[eventType];
  if (!actions || !actions.has(payload.action)) return null;
  if (payload.repository?.private) return null;
  const repo = payload.repository?.full_name;
  if (!repo || !deliveryId) return null;

  const record = {
    delivery_id: deliveryId,
    event_type: eventType,
    action: payload.action,
    repo,
    pr_number: null,
    review_id: null,
    review_state: null,
    actor: null,
    merged: null,
    conclusion: null,
    received_at: receivedAt,
  };
  if (eventType === "pull_request_review") {
    record.pr_number = payload.pull_request?.number ?? null;
    record.review_id = payload.review?.id ?? null;
    record.review_state = payload.review?.state ?? null;
    record.actor = payload.review?.user?.login ?? null;
  } else if (eventType === "pull_request") {
    if (!payload.pull_request?.merged) return null;
    record.pr_number = payload.pull_request.number ?? null;
    record.merged = 1;
    record.actor = payload.sender?.login ?? null;
  } else if (eventType === "workflow_run") {
    record.pr_number =
      payload.workflow_run?.pull_requests?.[0]?.number ?? null;
    record.conclusion = payload.workflow_run?.conclusion ?? null;
    record.actor = payload.sender?.login ?? null;
  }
  return record;
}

const INSERT_SQL = `INSERT OR IGNORE INTO events
  (delivery_id, event_type, action, repo, pr_number, review_id,
   review_state, actor, merged, conclusion, received_at)
  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`;

export async function handleWebhook(request, env) {
  const bodyText = await request.text();
  const ok = await verifySignature(
    env.WEBHOOK_SECRET, bodyText,
    request.headers.get("x-hub-signature-256"));
  if (!ok) return new Response("invalid signature", { status: 401 });

  let payload;
  try {
    payload = JSON.parse(bodyText);
  } catch {
    return new Response("invalid json", { status: 400 });
  }
  if (typeof payload !== "object" || payload === null
      || Array.isArray(payload)) {
    return new Response("invalid payload", { status: 400 });
  }
  const record = extractEvent(
    request.headers.get("x-github-event"), payload,
    request.headers.get("x-github-delivery"),
    new Date().toISOString());
  if (!record) return new Response("ignored", { status: 200 });

  try {
    await env.DB.prepare(INSERT_SQL).bind(
      record.delivery_id, record.event_type, record.action, record.repo,
      record.pr_number, record.review_id, record.review_state,
      record.actor, record.merged, record.conclusion,
      record.received_at).run();
  } catch {
    // 保存失敗は500で失敗配信として記録させる。自動再送は無いため
    // 回収は手動再送かポーリング保険に頼る（SPEC.md参照）。
    return new Response("storage error", { status: 500 });
  }
  return new Response("stored", { status: 200 });
}

export async function handleEvents(url, env) {
  const afterRaw = url.searchParams.get("after");
  if (afterRaw === null || !/^\d+$/.test(afterRaw)) {
    return Response.json({ error: "invalid after" }, { status: 400 });
  }
  const after = Number(afterRaw);
  const { results } = await env.DB.prepare(
    "SELECT * FROM events WHERE seq > ? ORDER BY seq ASC LIMIT 100")
    .bind(after).all();
  const latestRow = await env.DB.prepare(
    "SELECT COALESCE(MAX(seq), 0) AS latest FROM events").first();
  return Response.json({ events: results, latest: latestRow.latest });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "POST" && url.pathname === "/webhook") {
      return handleWebhook(request, env);
    }
    if (request.method === "GET" && url.pathname === "/events") {
      return handleEvents(url, env);
    }
    return new Response("not found", { status: 404 });
  },
  async scheduled(_event, env) {
    const cutoff = new Date(Date.now() - 7 * 24 * 3600 * 1000).toISOString();
    await env.DB.prepare("DELETE FROM events WHERE received_at < ?")
      .bind(cutoff).run();
  },
};
