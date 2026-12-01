// Shadowrocket 脚本离线测试：node --test tests/shadowrocket/*.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const here = new URL(".", import.meta.url);
const SOURCE = readFileSync(new URL("../../shadowrocket/hairun_water.js", here), "utf8");
const FX = JSON.parse(readFileSync(new URL("fixtures/hairun_water.json", here), "utf8"));
const COOKIE = FX.cookie;
const WEBHOOK_ID = "0".repeat(64);
const ARG = `ha_url=http://192.168.1.10:8123/&webhook_id=${WEBHOOK_ID}`;
const STORE_KEY = "hairun_water_push_state";

/**
 * 运行脚本一次。
 * reply: (opts) => [error, response, data]，模拟 HA 的回应。
 */
function runScript({ fixture = FX.api_ok, argument = ARG, store = {}, reply, now } = {}) {
  const posts = [];
  const notes = [];
  const dones = [];
  let resolve;
  const finished = new Promise((r) => (resolve = r));
  const RealDate = Date;
  const FakeDate = class extends RealDate {
    static now() {
      return now ?? RealDate.now();
    }
  };
  const ctx = {
    $request: structuredClone(fixture.request),
    $response: structuredClone(fixture.response),
    $argument: argument,
    $persistentStore: {
      read: (k) => store[k] ?? null,
      write: (v, k) => {
        store[k] = v;
        return true;
      },
    },
    $notification: { post: (title, subtitle, body) => notes.push({ title, subtitle, body }) },
    $httpClient: {
      post: (opts, cb) => {
        posts.push(opts);
        const [error, response, data] = reply
          ? reply(opts)
          : [null, { status: 200 }, JSON.stringify({ ok: true, result: "updated", refreshed: true })];
        setImmediate(() => cb(error, response, data));
      },
    },
    $done: (v) => {
      dones.push(v);
      setImmediate(resolve);
    },
    console: { log: () => {} },
    Date: FakeDate,
  };
  if (argument === null) delete ctx.$argument; // null 表示没有 $argument
  vm.runInNewContext(SOURCE, ctx);
  return finished.then(() => new Promise((r) => setImmediate(r))).then(() => ({ posts, notes, dones, store }));
}

// $done 恰好调用一次且参数为 {}（对象来自 vm 上下文，按 JSON 比较）
function assertDoneOnce(dones) {
  assert.equal(JSON.stringify(dones), "[{}]");
}

function state(store) {
  return JSON.parse(store[STORE_KEY]);
}

test("成功的业务响应：推送一次并通知成功", async () => {
  const { posts, notes, dones, store } = await runScript();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].url, `http://192.168.1.10:8123/api/webhook/${WEBHOOK_ID}`);
  assert.equal(posts[0].headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(posts[0].body), { cookie: COOKIE });
  assert.equal(posts[0].timeout, 5);
  assert.equal(notes.length, 1);
  assert.equal(notes[0].subtitle, "推送成功");
  assert.match(notes[0].body, /刷新/);
  assert.equal(state(store).state, "ok");
  assert.equal(state(store).value, COOKIE);
  assertDoneOnce(dones);
});

test("ha_url 末尾多个 / 被去掉", async () => {
  const { posts } = await runScript({ argument: `ha_url=https://ha.example.com//&webhook_id=${WEBHOOK_ID}` });
  assert.equal(posts[0].url, `https://ha.example.com/api/webhook/${WEBHOOK_ID}`);
});

test("小写头名、Cookie 头里有其他 cookie 时也能提取", async () => {
  const { posts } = await runScript({ fixture: FX.api_ok_extra_cookies });
  assert.deepEqual(JSON.parse(posts[0].body), { cookie: "U".repeat(43) });
});

for (const [name, fixture] of [
  ["401 过期响应", FX.api_expired],
  ["非加密业务响应", FX.api_plain_json],
  ["请求里没有凭证 cookie", FX.api_no_cookie],
]) {
  test(`${name}：不推送`, async () => {
    const { posts, notes, dones } = await runScript({ fixture });
    assert.equal(posts.length, 0);
    assert.equal(notes.length, 0);
    assertDoneOnce(dones);
  });
}

test("statusCode 字段也能识别", async () => {
  const fixture = structuredClone(FX.api_ok);
  delete fixture.response.status;
  fixture.response.statusCode = 200;
  const { posts } = await runScript({ fixture });
  assert.equal(posts.length, 1);
});

test("同一 cookie 已推送成功：不再推送", async () => {
  const store = { [STORE_KEY]: JSON.stringify({ value: COOKIE, state: "ok", ts: 0 }) };
  const { posts, notes, dones } = await runScript({ store });
  assert.equal(posts.length, 0);
  assert.equal(notes.length, 0);
  assertDoneOnce(dones);
});

test("同一 cookie pending 60 秒内不重推，超时后可重推", async () => {
  const t0 = 1_700_000_000_000;
  const store = { [STORE_KEY]: JSON.stringify({ value: COOKIE, state: "pending", ts: t0 }) };
  let r = await runScript({ store, now: t0 + 59_000 });
  assert.equal(r.posts.length, 0);
  r = await runScript({ store, now: t0 + 61_000 });
  assert.equal(r.posts.length, 1);
  assert.equal(state(store).state, "ok");
});

test("同一 cookie 失败后 60 秒内不重推（避免通知刷屏）", async () => {
  const t0 = 1_700_000_000_000;
  const store = { [STORE_KEY]: JSON.stringify({ value: COOKIE, state: "fail", ts: t0 }) };
  const r = await runScript({ store, now: t0 + 10_000 });
  assert.equal(r.posts.length, 0);
  assert.equal(r.notes.length, 0);
});

test("新 cookie 不受旧 cookie 状态影响", async () => {
  const store = { [STORE_KEY]: JSON.stringify({ value: "X".repeat(43), state: "ok", ts: Date.now() }) };
  const { posts } = await runScript({ store });
  assert.equal(posts.length, 1);
});

test("同一页面连续多个接口：只推送一次", async () => {
  const store = {};
  const [a, b] = await Promise.all([runScript({ store }), runScript({ store })]);
  assert.equal(a.posts.length + b.posts.length, 1);
  assert.equal(a.notes.length + b.notes.length, 1);
});

test("HA 回 200 空 body：失败通知提示检查 webhook ID", async () => {
  const { notes, store, dones } = await runScript({ reply: () => [null, { status: 200 }, ""] });
  assert.equal(notes.length, 1);
  assert.equal(notes[0].subtitle, "推送失败");
  assert.match(notes[0].body, /webhook ID/);
  assert.equal(state(store).state, "fail");
  assertDoneOnce(dones);
});

test("HA 回非 JSON：失败通知", async () => {
  const { notes } = await runScript({ reply: () => [null, { status: 404 }, "404: Not Found"] });
  assert.equal(notes[0].subtitle, "推送失败");
  assert.match(notes[0].body, /HTTP 404/);
});

test("HA 回 invalid_auth：失败通知", async () => {
  const { notes, store } = await runScript({
    reply: () => [null, { status: 401 }, JSON.stringify({ ok: false, error: "invalid_auth" })],
  });
  assert.equal(notes[0].subtitle, "推送失败");
  assert.match(notes[0].body, /过期/);
  assert.equal(state(store).state, "fail");
});

test("网络错误：失败通知", async () => {
  const { notes, dones } = await runScript({ reply: () => ["The request timed out.", null, null] });
  assert.equal(notes[0].subtitle, "推送失败");
  assert.match(notes[0].body, /无法连接 HA/);
  assertDoneOnce(dones);
});

test("unchanged：记为成功、不弹通知", async () => {
  const { notes, store } = await runScript({
    reply: () => [null, { status: 200 }, JSON.stringify({ ok: true, result: "unchanged" })],
  });
  assert.equal(notes.length, 0);
  assert.equal(state(store).state, "ok");
});

test("reloading：成功通知", async () => {
  const { notes } = await runScript({
    reply: () => [null, { status: 200 }, JSON.stringify({ ok: true, result: "reloading" })],
  });
  assert.equal(notes[0].subtitle, "推送成功");
  assert.match(notes[0].body, /重新加载/);
});

test("updated 但刷新失败：成功通知并提示看日志", async () => {
  const { notes } = await runScript({
    reply: () => [null, { status: 200 }, JSON.stringify({ ok: true, result: "updated", refreshed: false })],
  });
  assert.equal(notes[0].subtitle, "推送成功");
  assert.match(notes[0].body, /日志/);
});

for (const [name, argument] of [
  ["缺少 argument", null],
  ["argument 为空", ""],
  ["webhook_id 还是占位文字", "ha_url=http://homeassistant.local:8123&webhook_id=在这里填webhook_id"],
  ["ha_url 缺协议", `ha_url=homeassistant.local:8123&webhook_id=${WEBHOOK_ID}`],
]) {
  test(`${name}：「未配置」通知且不推送`, async () => {
    const store = {};
    const { posts, notes, dones } = await runScript({ argument, store });
    assert.equal(posts.length, 0);
    assert.equal(notes.length, 1);
    assert.equal(notes[0].subtitle, "未配置");
    assertDoneOnce(dones);
    // 60 秒内不重复提醒
    const again = await runScript({ argument, store });
    assert.equal(again.notes.length, 0);
  });
}

test("argument 支持 URL 编码", async () => {
  const { posts } = await runScript({
    argument: `ha_url=${encodeURIComponent("https://ha.example.com:8443")}&webhook_id=${WEBHOOK_ID}`,
  });
  assert.equal(posts[0].url, `https://ha.example.com:8443/api/webhook/${WEBHOOK_ID}`);
});
