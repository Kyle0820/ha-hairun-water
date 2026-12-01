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
  | 最近账单月份 | — | 最近一期账单覆盖的用水月份，如 `2026-10~2026-11`。账期是抄表所在月（账期 202612 于 12-01 抄表），用水截止到上个月，起始月取上一期账期，所以两月一抄时是两个月；属性含账期、起始/结束月份、上次/本次抄表日期 |
  | 本年用水量 | m³ | 本年 1 月至今累计用水量，`state_class: total_increasing` |
  | 本年水费 | CNY | 本年 1 月至今累计水费 |
  | 当前阶梯单价 | CNY/m³ | 当前所处阶梯的水价，属性含各阶梯单价、污水处理费单价、阶梯累计用水量、阶梯起始年月、当前阶梯、阶梯区间 |

- 更新间隔默认 2 小时，可在集成「选项」中设为 1–24 小时。人工抄表一般两个月一次，数据本身更新很慢，不需要更频繁的轮询。
- Cookie 过期后传感器**保留上次的数值**，不会变成「不可用」；Home Assistant 重启时 Cookie 已经过期也能恢复上次的数值（数据缓存在 HA 配置目录的 `.storage/hairun_water.<entry_id>`，删除集成时一并删除）。
- 提供 webhook 接收新 Cookie：配合仓库里的 Shadowrocket 脚本，在 iPhone 微信里打开一下公众号网页，就会把新 Cookie 推送给 HA 并立即刷新数据，不用再手动抓包、粘贴。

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
4. 首次配置之后，Cookie 过期时不必再抓包，按「[用 Shadowrocket 自动推送 Cookie](#用-shadowrocket-自动推送-cookie)」配置一次即可。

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

- 服务器下发的 `Set-Cookie` 有效期（Expires）为登录后 **8 小时**，而且**轮询不会续期**：实测每 20 分钟调用一次接口、连续跑满 8 小时，服务器一次也没有下发新 Cookie，到期后返回 401。
- 本集成**不能**自己重新登录：登录入口 `bff/wechat/login` 会 302 到 `open.weixin.qq.com`（`scope=snsapi_base`），新的 OAuth `code` 只能在微信客户端里取得，服务端无法自动刷新。
- Cookie 失效时，接口返回 HTTP 401（响应头 `WWW-Authenticate: DeepTry.WeChat.Bff`）。此时集成：
  - 传感器**保留上次的数值**，不会变成「不可用」，日志里记一条警告；
  - 继续按更新间隔尝试（每次只多一个很快失败的请求），拿到新 Cookie 后自动恢复；
  - **不再弹「需要重新认证」**。只有完全没有历史数据可保留时（例如刚升级到 1.1.0、重启时 Cookie 已过期、本地还没有缓存）才会弹一次重新认证，作为手动兜底；这时集成照常加载，webhook 可用，推送成功后会自动重新加载并创建传感器，重新认证提醒也会自动消失。
- 推荐用下面的 Shadowrocket 脚本推送新 Cookie。也可以按上面的抓包教程手动取得 Cookie，再用任意 HTTP 工具向 webhook 地址 POST `{"cookie": "<Cookie 值>"}`（`Content-Type: application/json`）。
- 如果服务器在接口响应中下发了新的 `__Host-DeepTry-WeChat-Bff`，集成会自动更新并保存到配置中（目前未观察到这种情况）。

## 用 Shadowrocket 自动推送 Cookie

原理：Shadowrocket 对 `yxwx.qdwater.com.cn` 做 HTTPS 解密，脚本挂在公众号网页调用的接口 `.../api/v1/*` 的响应上。只有服务器返回 **200 且是加密业务响应**（`Content-Type: application/vnd.deeptry.wechat-sm4-gcm-response+json`）时，才说明这次请求带的 Cookie 当前有效；脚本从这次请求的 `Cookie` 头取出 `__Host-DeepTry-WeChat-Bff`，POST 给 HA 的 webhook。HA 先用这个 Cookie 实际请求一次海润接口验证，通过后才写入集成配置并立即刷新数据。

脚本和模块在仓库的 `shadowrocket/` 目录：

- `shadowrocket/hairun_water.js`：脚本；
- `shadowrocket/hairun_water.sgmodule`：模块（脚本规则 + MITM 主机名），**只需要改其中 `argument=` 的两个值**。

### 1. 在 HA 里找到 webhook ID 和地址

设置 → 设备与服务 → 青岛海润自来水 → **配置**（选项）。表单说明里会显示：

- **webhook ID**：64 位十六进制字符串，每个集成条目一个，升级前已添加的集成在升级后首次加载时会自动生成；
- **地址**：形如 `http://<HA 地址>:8123/api/webhook/<webhook ID>`。如果 HA 没有设置访问地址，这里会显示 `http://<HA地址>:8123/...`，把 `<HA地址>` 换成手机能访问的地址即可。

webhook ID 相当于密码，不要发给别人，也不要把填好参数的模块分享出去。

### 2. 安装并信任 Shadowrocket 的证书，开启 HTTPS 解密

1. Shadowrocket → 底部「配置」→ 点当前使用的配置文件右侧的 ⓘ → **HTTPS 解密**，打开开关。
2. 点「证书」→「生成新的 CA 证书」→「安装证书」，按提示允许下载描述文件。
3. iOS「设置」→「已下载描述文件」→ 安装。
4. iOS「设置 → 通用 → 关于本机 → 证书信任设置」，对 Shadowrocket 的证书开启**完全信任**。

不同版本的 Shadowrocket 菜单名可能略有差别，以 App 内为准。没有完成第 4 步，微信里的公众号网页会打不开或脚本收不到响应。

### 3. 导入模块并填写参数

参数只在模块的这一处填写：

```
argument=ha_url=http://homeassistant.local:8123&webhook_id=在这里填webhook_id
```

- `ha_url`：**手机能访问到的** HA 地址，不带路径，末尾的 `/` 会自动去掉，例如 `http://192.168.1.10:8123` 或 `https://ha.example.com`；
- `webhook_id`：第 1 步看到的 webhook ID。

导入方式任选一种：

- **本地模块（推荐）**：下载 `shadowrocket/hairun_water.sgmodule`，用文本编辑改好 `argument=` 后，在「文件」App 里分享给 Shadowrocket（或在 Shadowrocket「配置 → 模块」里新建本地模块并粘贴内容）。
- **远程模块**：在「配置 → 模块」右上角 + 填 `https://raw.githubusercontent.com/Kyle0820/ha-hairun-water/main/shadowrocket/hairun_water.sgmodule`。远程模块的内容不能直接改参数，导入后需要另存为本地模块再改 `argument=`，所以一般直接用本地模块更省事。
- **不用模块**：把模块里 `[Script]` 下那一行加到当前配置的 `[Script]` 段，把 `yxwx.qdwater.com.cn` 加进 `[MITM]` 的 `hostname`。

模块里的 `script-path` 默认指向 GitHub 上本仓库的 `shadowrocket/hairun_water.js`。如果仓库是私有的或还没推送，把 `hairun_water.js` 放进 Shadowrocket 的本地脚本目录（「配置 → 脚本」），并把 `script-path=` 改成该文件名。

网络方面：脚本向 `ha_url` 发请求，Shadowrocket 规则要让这个地址**直连**。局域网地址一般已被默认的直连规则覆盖；用外网域名访问 HA 时，确认它没有被规则送到代理节点上。

### 4. 日常用法

1. 收到「该打开公众号」的提醒后，打开 Shadowrocket 连接；
2. 在微信里打开青岛海润自来水公众号的网页（首页即可，进个人资料页也可以）；
3. 看到「青岛海润自来水 · 推送成功」通知后，关闭 Shadowrocket。

通知含义：

| 通知 | 含义 |
| --- | --- |
| 推送成功：已更新 Cookie 并刷新数据 | HA 已换上新 Cookie，传感器已刷新 |
| 推送成功：已更新 Cookie，但刷新数据失败 | Cookie 已保存，但这次取数失败（如海润服务器暂时出错），看 HA 日志 |
| 推送成功：集成正在重新加载 | 之前没有任何数据，集成重新加载后会创建传感器 |
| 推送失败：HA 没有返回集成响应… | HA 地址或 webhook ID 不对、集成没加载，或开启了「仅允许局域网推送」而手机不在局域网 |
| 推送失败：无法连接 HA… | 手机连不上 `ha_url` |
| 推送失败：海润服务器不认这个 Cookie… | 这个 Cookie 已经过期，重新打开公众号网页再试 |
| 未配置 | 模块的 `argument=` 还没填好 |

同一个 Cookie 推送成功后不会再推送；推送失败或正在推送时，60 秒内不会重复推送（一个页面会同时调用多个接口，避免重复推送和通知刷屏）。HA 里已经是这个 Cookie 时不弹通知。

### 打开哪个页面就够？

**打开公众号里任意一个会调接口的网页就够，首页即可**，进个人资料页也可以。依据（来自抓包和网页前端代码）：

- 公众号网页首页一加载就会调用 `api/v1/account/getBindUser`（抓包中是页面打开后约 1 秒）；「个人中心」调用 `account/getUserCash`，「个人资料」调用 `account/getUserCash` 和 `account/getUserInfo`。抓包里这些请求都返回 200，请求头 `Cookie` 里都只带 `__Host-DeepTry-WeChat-Bff`，脚本在其中任何一个上都能触发。
- 如果微信里保存的 Cookie 已经过期，接口会返回 401，网页前端会自动跳转 `bff/wechat/login` 重新走微信授权，拿到新的 8 小时 Cookie 后再调用接口，脚本推送的就是新 Cookie。这一段依据来自网页前端代码；抓包里录到的是没有 Cookie 时的全新登录流程，没有录到「旧 Cookie 401 后自动重新登录」这一段。如果打开页面后没有推送成功，彻底关闭公众号网页再进一次。
- 如果微信里的 Cookie 还没过期，推送的是同一个 Cookie，它的剩余有效期**不会延长**（服务器不续期）。HA 里已经是这个 Cookie 时，脚本不会弹通知。

### webhook 安全与「仅允许局域网推送」

- 默认**允许从外网推送**：你可能在外面打开公众号；HA 没有外网地址时，外网请求本来就到不了 HA，限制没有意义；有外网地址时，限制会让在外面的推送失败。
- 想只允许局域网推送：设置 → 设备与服务 → 青岛海润自来水 → 配置，打开「仅允许局域网推送」并提交（集成会自动重新加载）。开启后，从外网发来的推送会被 HA 忽略（HA 返回 200 空响应），脚本会提示「HA 没有返回集成响应」。
- 其他防护：webhook ID 是随机生成的；只接受 POST；请求体不超过 1024 字节；Cookie 必须是 32–128 位的字母、数字、`-`、`_`；写入前会先用新 Cookie 请求海润接口验证，验证不通过就不写入。所以别人即使拿到了 webhook ID，也只能写入一个海润服务器认可的有效 Cookie（最坏情况是让集成显示另一个微信账号的数据），仍请保管好 webhook ID。
- HA 日志和通知里只出现 Cookie 的前 4 位和长度。

## 限制

- 物联网远传水表的实时读数接口（`query/getRemoteReadFlow`）暂不支持；人工抄表用户不受影响。
- 网关 SM2 公钥的 keyId 目前为 `gateway_sm2_2026_08`。如果官方轮换了密钥，需要更新 `custom_components/hairun_water/const.py` 中的 `KEY_ID` 与 `SM2_PUBLIC_KEY`。

## 免责声明

- 本项目为非官方第三方集成，与青岛海润自来水集团有限公司无任何关联。
- 接口与加密方式来自对自有账号的抓包分析，仅供个人学习与自用；请勿用于任何商业或侵犯他人隐私的用途。
- 使用本集成产生的任何风险由使用者自行承担。请妥善保管你的 Cookie，不要分享给他人或提交到公开仓库。
