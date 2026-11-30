# 青岛海润自来水 Home Assistant 集成

把青岛海润自来水（微信公众号网上营业厅 `yxwx.qdwater.com.cn`）的水表数据接入 Home Assistant，定时拉取户总欠费、表读数、最近账单、本年累计用水与水费、当前阶梯单价，并暴露为传感器实体。每个绑定的户号会生成一个独立设备。

> 适用于在青岛海润自来水微信公众号里绑定了户号、能在公众号网页中查询账单的用户。

## 功能

- 支持一个微信账号下绑定的多个户号，每个户号一个设备。
- 传感器：

  | 传感器 | 单位 | 说明 |
  | --- | --- | --- |
  | 户总欠费 | CNY | 当前欠费金额，属性含户违约金、押金、缴费状态（押金 ≥ 欠费为「已结清」，否则「待缴费」） |
  | 表读数 | m³ | 最近一次抄表读数，`device_class: water` / `state_class: total_increasing`，可接入能源面板；属性含抄表日期 |
  | 最近账单金额 | CNY | 最近一期水费，属性含账期、本期水量、垃圾处理费，以及本年（本年无账单时为上一年）各期账单明细与费用项 |
  | 最近账单用水量 | m³ | 最近一期用水量 |
  | 本年用水量 | m³ | 本年 1 月至今累计用水量，`state_class: total_increasing` |
  | 本年水费 | CNY | 本年 1 月至今累计水费 |
  | 当前阶梯单价 | CNY/m³ | 当前所处阶梯的水价，属性含各阶梯单价、污水处理费单价、阶梯累计用水量、阶梯起始年月、当前阶梯、阶梯区间 |

- 更新间隔默认 2 小时，可在集成「选项」中设为 1–24 小时。人工抄表一般两个月一次，数据本身更新很慢，不需要更频繁的轮询。

## 安装

要求 Home Assistant 2025.2.0 或更高版本。

### 通过 HACS（推荐）

1. HACS → 右上角菜单 → Custom repositories，添加本仓库地址，类别选 `Integration`。
2. 在 HACS 中搜索「青岛海润自来水」并安装。
3. 重启 Home Assistant。

### 手动安装

把 `custom_components/hairun_water` 整个目录复制到你的 Home Assistant 配置目录下的 `custom_components/`，然后重启。

## 配置

1. 设置 → 设备与服务 → 添加集成 → 搜索「青岛海润自来水」。
2. 填入 **Cookie（__Host-DeepTry-WeChat-Bff）** 的值（见下方抓包教程）。也可以直接粘贴 `__Host-DeepTry-WeChat-Bff=xxx` 或整段 `Cookie` 请求头，集成会自动提取。
3. 提交后会自动发现该微信账号下所有绑定户号，并创建对应设备与传感器。

## 获取 Cookie：抓包教程

公众号网页通过微信 OAuth 登录。授权完成后，微信会访问回调地址：

```
GET https://yxwx.qdwater.com.cn/D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8/bff/wechat/callback?code=...&state=...
```

这个请求返回 **302**，并在响应头里下发登录凭证：

```
Set-Cookie: __Host-DeepTry-WeChat-Bff=<COOKIE>; expires=...; path=/; secure; samesite=lax; httponly
```

其中 `<COOKIE>`（43 个字符，由字母、数字、`-`、`_` 组成）就是本集成需要的凭证。同一个响应里还有一条值为空的 `__Host-DeepTry-WeChat-OAuth.xxxx=` Set-Cookie（清除 OAuth 临时状态），不要复制那一条。

> 这个 cookie 是 HttpOnly 的，网页里的 JavaScript 读不到，浏览器开发者工具的 `document.cookie` 也看不到，只能通过抓包取得。

Cookie 能在两个位置找到，任选其一：

1. **（推荐）** `GET /D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8/bff/wechat/callback` 请求的 **响应头 `Set-Cookie`**。
2. 之后任一 `POST /D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8/api/v1/...` 接口（如 `api/v1/account/getBindUser`、`api/v1/account/getUserInfo`）的 **请求头 `Cookie`**，取其中 `__Host-DeepTry-WeChat-Bff=` 后面到 `;` 之前的部分。

所有请求都走 HTTPS，抓包工具必须对 `yxwx.qdwater.com.cn` 开启 SSL 解密（HTTPS 代理），否则只能看到加密的 `CONNECT`。另外，接口的请求体和响应体本身是加密的（SM2 + SM4-GCM），抓包里看到的是一串密文，这是正常的；本集成只需要 Cookie。

> 如果抓包时没看到 `bff/wechat/callback` 请求，说明页面复用了已有的会话。彻底关闭公众号网页（或清理微信网页缓存）后重新进入即可；也可以直接用备选位置 2 的请求头 `Cookie`。

### 方式一：手机本机抓包（HttpCanary / Reqable / Stream）

1. 在手机上安装抓包工具（安卓推荐 HttpCanary / Reqable，iOS 推荐 Stream / Reqable）。
2. 安装并信任抓包工具的 CA 证书（按工具内引导完成；iOS 还需在「设置 → 通用 → 关于本机 → 证书信任设置」中开启完全信任）。
3. 打开抓包工具开始抓包。
4. 打开微信 → 进入青岛海润自来水公众号 → 点进账单查询或缴费等网页入口，等待页面加载出户号信息。
5. 回到抓包工具，筛选域名 `yxwx.qdwater.com.cn`。
6. 找到 `GET .../bff/wechat/callback?...` 这条请求（状态码 302），查看**响应头**里的 `Set-Cookie`，复制 `__Host-DeepTry-WeChat-Bff=` 后面到第一个 `;` 之前的值。
   - 备选：打开之后任一 `POST .../api/v1/...` 请求，在**请求头** `Cookie` 中找到 `__Host-DeepTry-WeChat-Bff=` 的值。

### 方式二：电脑 + Charles / Fiddler（手机走电脑代理）

1. 电脑安装 Charles 或 Fiddler，开启 HTTP 代理（记下电脑 IP 和端口，如 8888）。
2. 在 Charles 中启用 SSL 代理：`Proxy → SSL Proxying Settings`，添加 `yxwx.qdwater.com.cn`。
3. 手机 Wi‑Fi 设置里把代理指向电脑 IP + 端口。
4. 手机浏览器访问 `chls.pro/ssl`（Charles）安装并信任证书。
5. 微信里打开青岛海润自来水公众号的网页入口。
6. 在 Charles 左侧展开 `https://yxwx.qdwater.com.cn` → `D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8` → `bff/wechat/callback`，切到 **Response → Headers**，找到 `Set-Cookie`，复制 `__Host-DeepTry-WeChat-Bff=` 后面的值（到 `;` 之前为止）。Fiddler 中同样选中该请求，在 Inspectors → Headers 的响应部分查看。
   - 备选：选中之后任一 `api/v1/...` 的 `POST` 请求，在 **Request → Headers** 里复制 `Cookie` 中的对应值。

### 方式三：Mac / Windows 版微信 + Proxyman / Charles

电脑版微信内置浏览器同样可以打开公众号网页，适合不方便给手机装证书的情况。

1. 安装 Proxyman（Mac）或 Charles，安装并信任其根证书，开启系统代理。
2. 对 `yxwx.qdwater.com.cn` 启用 SSL 解密（Proxyman：选中域名 → Enable SSL Proxying）。
3. 在电脑版微信里打开青岛海润自来水公众号，点进网页入口。
4. 按上面的方法找到 `bff/wechat/callback` 的响应头 `Set-Cookie`，或 `api/v1/...` 请求的请求头 `Cookie`。

### 填入集成

把复制到的值粘贴进集成配置的 Cookie 输入框即可。

## 关于 Cookie 有效期与重新认证

- 服务器下发的 `Set-Cookie` 有效期（Expires）为登录后 **8 小时**。
- 本集成**不能**自己重新登录：登录入口 `bff/wechat/login` 会 302 到 `open.weixin.qq.com`（`scope=snsapi_base`），新的 OAuth `code` 只能在微信客户端里取得，服务端无法自动刷新。
- Cookie 失效时，接口返回 HTTP 401（响应头 `WWW-Authenticate: DeepTry.WeChat.Bff`），集成会触发 Home Assistant 的**重新认证（reauth）**：设置页会出现「需要重新认证」的提醒，按提示重新抓一次包、填入新 Cookie 即可恢复。
- 如果服务器在接口响应中下发了新的 `__Host-DeepTry-WeChat-Bff`，集成会自动更新并保存到配置中。目前的实测中**未观察到**服务器在正常请求中续期 Cookie，所以请按 8 小时有效期预期，需要定期重新抓包认证。

## 限制

- 物联网远传水表的实时读数接口（`query/getRemoteReadFlow`）暂不支持；人工抄表用户不受影响。
- 网关 SM2 公钥的 keyId 目前为 `gateway_sm2_2026_08`。如果官方轮换了密钥，需要更新 `custom_components/hairun_water/const.py` 中的 `KEY_ID` 与 `SM2_PUBLIC_KEY`。

## 免责声明

- 本项目为非官方第三方集成，与青岛海润自来水集团有限公司无任何关联。
- 接口与加密方式来自对自有账号的抓包分析，仅供个人学习与自用；请勿用于任何商业或侵犯他人隐私的用途。
- 使用本集成产生的任何风险由使用者自行承担。请妥善保管你的 Cookie，不要分享给他人或提交到公开仓库。
