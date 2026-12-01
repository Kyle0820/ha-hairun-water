/*
 * 青岛海润自来水：把公众号网页当前有效的 Cookie 推送到 Home Assistant。
 *
 * 用法见仓库 README「用 Shadowrocket 自动推送 Cookie」。
 * 类型：http-response，挂在 https://yxwx.qdwater.com.cn/<前缀>/api/v1/ 的响应上。
 * 参数（模块 argument）：ha_url=<HA 地址>&webhook_id=<webhook ID>
 *
 * 只有「服务器返回 200 + 加密业务响应」的请求才说明 Cookie 当前有效，
 * 此时从该请求的 Cookie 头取出 __Host-DeepTry-WeChat-Bff 推送。
 * 同一个 Cookie 推送成功后不再重推；失败或进行中的 60 秒内不重推。
 */

const TITLE = "青岛海润自来水";
const STORE_KEY = "hairun_water_push_state";
const CONFIG_WARN_KEY = "hairun_water_config_warn";
const THROTTLE_MS = 60 * 1000;
const RESPONSE_TYPE = "application/vnd.deeptry.wechat-sm4-gcm-response+json";
const COOKIE_RE = /(?:^|;\s*)__Host-DeepTry-WeChat-Bff=([A-Za-z0-9_-]{32,128})(?:;|$)/;

const ERRORS = {
  invalid_payload: "Cookie 格式不符合要求",
  payload_too_large: "请求体过大",
  invalid_auth: "海润服务器不认这个 Cookie（可能已过期），请重新打开公众号网页",
  no_users: "该微信账号下没有绑定户号",
  cannot_connect: "HA 连不上海润服务器，稍后再试",
  not_ready: "集成还没加载完成，稍后再试",
  unknown: "HA 内部错误，请查看 HA 日志",
};
const NO_INTEGRATION =
  "HA 没有返回集成响应：检查 HA 地址、webhook ID、集成是否已加载、是否开启了仅局域网";

let finished = false;
function finish() {
  if (finished) return;
  finished = true;
  $done({});
}

function header(headers, name) {
  if (!headers) return undefined;
  const lower = name.toLowerCase();
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === lower) return headers[key];
  }
  return undefined;
}

function parseArgs(text) {
  const args = {};
  if (typeof text !== "string") return args;
  for (const part of text.split("&")) {
    const idx = part.indexOf("=");
    if (idx <= 0) continue;
    const key = decodeURIComponent(part.slice(0, idx).trim());
    args[key] = decodeURIComponent(part.slice(idx + 1).trim());
  }
  return args;
}

function mask(value) {
  return value.slice(0, 4) + "…(len=" + value.length + ")";
}

function readJson(key) {
  try {
    const raw = $persistentStore.read(key);
    return raw ? JSON.parse(raw) : null;
  } catch (e) {
    return null;
  }
}

function writeState(value, state) {
  $persistentStore.write(JSON.stringify({ value: value, state: state, ts: Date.now() }), STORE_KEY);
}

/** 从成功的业务请求中取出 cookie，不满足条件返回 null。 */
function extractCookie() {
  if (typeof $response === "undefined" || typeof $request === "undefined") return null;
  const status = $response.status !== undefined ? $response.status : $response.statusCode;
  if (Number(status) !== 200) return null;
  const type = header($response.headers, "Content-Type") || "";
  if (type.indexOf(RESPONSE_TYPE) !== 0) return null;
  const cookieHeader = header($request.headers, "Cookie") || "";
  const m = COOKIE_RE.exec(cookieHeader);
  return m ? m[1] : null;
}

function shouldPush(value) {
  const last = readJson(STORE_KEY);
  if (!last || last.value !== value) return true;
  if (last.state === "ok") return false;
  return Date.now() - Number(last.ts || 0) >= THROTTLE_MS;
}

function warnNotConfigured() {
  const last = readJson(CONFIG_WARN_KEY);
  if (last && Date.now() - Number(last.ts || 0) < THROTTLE_MS) return;
  $persistentStore.write(JSON.stringify({ ts: Date.now() }), CONFIG_WARN_KEY);
  $notification.post(TITLE, "未配置", "请在模块 argument 中填写 ha_url 和 webhook_id");
}

function handleResult(value, error, response, data) {
  if (error) {
    writeState(value, "fail");
    $notification.post(TITLE, "推送失败", "无法连接 HA：" + error + "。检查 ha_url，以及手机能否访问 HA");
    return;
  }
  const status = response ? (response.status !== undefined ? response.status : response.statusCode) : "";
  let body = null;
  try {
    body = data ? JSON.parse(data) : null;
  } catch (e) {
    body = null;
  }
  if (!body || typeof body !== "object" || typeof body.ok !== "boolean") {
    writeState(value, "fail");
    $notification.post(TITLE, "推送失败", NO_INTEGRATION + "（HTTP " + status + "）");
    return;
  }
  if (!body.ok) {
    writeState(value, "fail");
    $notification.post(TITLE, "推送失败", ERRORS[body.error] || "错误：" + body.error);
    return;
  }
  writeState(value, "ok");
  if (body.result === "unchanged") {
    console.log("[hairun_water] HA 中已是该 Cookie，无需更新");
  } else if (body.result === "reloading") {
    $notification.post(TITLE, "推送成功", "已保存新 Cookie，集成正在重新加载");
  } else if (body.refreshed) {
    $notification.post(TITLE, "推送成功", "已更新 Cookie 并刷新数据");
  } else {
    $notification.post(TITLE, "推送成功", "已更新 Cookie，但刷新数据失败，请查看 HA 日志");
  }
}

function main() {
  const value = extractCookie();
  if (!value) return finish();
  if (!shouldPush(value)) return finish();

  const args = parseArgs(typeof $argument === "undefined" ? "" : $argument);
  const haUrl = (args.ha_url || "").replace(/\/+$/, "");
  const webhookId = args.webhook_id || "";
  if (!/^https?:\/\/[^/]/.test(haUrl) || !/^[A-Za-z0-9_-]+$/.test(webhookId)) {
    warnNotConfigured();
    return finish();
  }

  writeState(value, "pending");
  console.log("[hairun_water] 推送 Cookie " + mask(value));
  $httpClient.post(
    {
      url: haUrl + "/api/webhook/" + webhookId,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cookie: value }),
      timeout: 5,
    },
    function (error, response, data) {
      try {
        handleResult(value, error, response, data);
      } catch (e) {
        console.log("[hairun_water] 处理 HA 响应出错: " + e);
      }
      finish();
    }
  );
}

try {
  main();
} catch (e) {
  console.log("[hairun_water] 脚本出错: " + e);
  finish();
}
