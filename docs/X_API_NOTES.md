# X（推特）抓包的现状

这份文档是给"想自己动手"的那个你看的。结论先放这儿：

> **读很难，写没那么难。** 读（通知/回复/搜索）卡在每请求签名上；
> 写（block/mute）用 `ct0` 走 v1.1 还能用。

---

## 一、一个带 ck 的请求需要哪些头

| 头 | 从哪来 | 性质 |
|---|---|---|
| `authorization: Bearer AAAA…` | x.com 前端 JS 里硬编码 | **公开值**，每个页面 HTML 里都有，不是你的凭据 |
| `x-csrf-token` | cookie `ct0` | 必须和 cookie 里的 `ct0` 一致，否则 403 |
| `cookie` | `auth_token` + `ct0`（+ 一堆指纹 cookie） | 真正的会话 |
| `x-client-transaction-id` | 每次请求现算 | **这才是"防抓包"的核心** |

很多教程只说前三个，所以你会看到"我照做了还是 403/404"。

---

## 二、为什么把抓到的请求原样重放会失败

1. **`x-client-transaction-id` 是一次性的**。它掺了 `Date.now()` 和动画帧时间，两次请求的值不同。
   复制 cURL 得到的只是"那一次"的值，重放必失败。
2. **GraphQL 的 `queryId` 会轮换**。形如 `/i/api/graphql/<queryId>/NotificationsTimeline`
   里的 `queryId` 每次前端发版都可能变。
3. **`features` / `fieldToggles` 那坨 JSON 也会变**。少一个 flag，返回空数组而不报错——最难查的一种失败。
4. **`ct0` 与 cookie 必须配对**，不配对只给一句 `Forbidden`。
5. **TLS/JA3 指纹**：Python 默认的 TLS 栈和 Chrome 差得很远，这层不需要你伪造 transaction-id 也能被看出来。

---

## 三、`x-client-transaction-id` 大致是怎么算的

公开的逆向结论（不是我发明的，社区里几个库都实现了）：

1. 拉 `https://abs.twimg.com/responsive-web/client-web/ondemand.s.<hash>.js`
2. 从 bundle 里提取：若干组**三次贝塞尔控制点**、一个**动画时长**、以及默认的 key 字节
3. 用 `performance.now()` / `Date.now()` 落到曲线上得到一个插值位置
4. 把这个位置 + HTTP 方法 + 路径 做 **SHA-256**
5. 按一张字符映射表把哈希的每一位映射成字符（`0` 映射成空串，其余映射成 `8`/字母等）

**为什么会坏**：第 1 步的文件名和第 2 步的常量都在变。X 换一次 bundle，你的实现就得跟一次。
这就是我把它放进"不内置"那一栏的原因——不是做不到，是**它的维护成本比这个工具本身还高**。

要参考实现，去搜 `x-client-transaction-id generator`（有几个 Python/JS 版本），
或者直接读 `twikit` / `twscrape` 的源码。

---

## 四、端点现状（2026-11 实测，带网页 ck）

**关键：域名。** 网页 cookie 只能打 `https://x.com/i/api/...`。
`api.x.com` / `api.twitter.com` 是付费开发者 API 的域名，拿 cookie 打过去一律
`404 {"code":34, "message":"Sorry, that page does not exist"}`——这就是最初
`doctor --online` 全红的原因。

| 端点（前缀 `https://x.com/i/api`） | 结果 | 本工具用不用 |
|---|---|---|
| `GET /1.1/blocks/list.json` | ✅ 200，返回真实数据 | ✅ `doctor --online` / `--live` 前置校验 |
| `GET /1.1/mutes/users/list.json` | ✅ 200 | ✅ 同上 |
| `POST /1.1/blocks/create.json` | ✅ 端点活着（拿自己试回 `code 147 can't block yourself`） | ✅ 真执行 |
| `POST /1.1/mutes/users/create.json` | ✅ 端点活着（`code 271 can't mute yourself`） | ✅ 真执行 |
| `GET /1.1/account/verify_credentials.json` | ❌ 404 | ❌ 已改用本地 `twid` + 手动 handle |
| `GET /1.1/users/show.json` / `users/lookup` | ❌ 404 | ❌ |
| `GET /1.1/statuses/mentions_timeline.json` | ❌ 404 | ❌ 采集走 DOM |
| GraphQL `NotificationsTimeline` | 需 transaction-id | ❌ 不内置 |

两个推论：

1. **身份问不出来了**。`twid` cookie 里有 `u=<你的 numeric id>`，这个能本地解出来；
   handle 只能手动设（`fuck-maggot me`）或由采集器在页面侧读到后送来。
2. **写比读容易**。`block` 的写端点还活着，所以"批量拉黑"能真跑；
   而"读"全被关死，只能靠 DOM 采集。

---

## 五、四条路线怎么选

| 路线 | 稳定性 | 成本 | 封号风险 | 维护 |
|---|---|---|---|---|
| **A. 扩展抓 DOM**（本工具默认） | 中（X 改前端会坏） | 0 | 低（只读页面） | 改选择器即可 |
| B. 现成库（twikit / twscrape） | 中 | 0 | 中（大量 GraphQL） | 跟库更新 |
| C. 自己实现 transaction-id | 低 | 0 | 中 | **高**，X 发版就修 |
| D. 官方 API | 高 | $200/月起 | 无 | 低 |

本工具选 A 做采集、v1.1 做可选写操作、B 留作口子（`fetch` 抛 `CapabilityError` 时会提示你）。

---

## 六、速率与风控（观测层面，不是官方承诺）

- `blocks/create`、`mutes/users/create` 这类写端点的文档级上限大约在 **15 分钟 50 次**量级。
- 但**"低于上限"不等于安全**：风控看的是模式——短时间高密度、与浏览器指纹/IP 不一致、
  刚登录就大批量操作，都是更明显的信号。
- 429 会带 `x-rate-limit-reset`（epoch 秒）。本工具会把它包成 `RateLimited` 并停下，不硬重试。

真正会被盯上的行为，按严重程度排：

1. 自动举报（批量、且被驳回率高）——这已经是在滥用反滥用系统
2. 批量私信 / 自动回复
3. 高密度 block（几百人/小时）
4. 高密度 GraphQL 读取

本工具的默认配额（每天 40 次、每次间隔 6 秒）是往"第 3 条以下"压的。

---

## 七、本工具的取舍

- **不实现** transaction-id 签名生成器。宁可让 `fetch` 明确报 `CapabilityError`，也不给你一个
  三周后就静默返回空数组的黑盒。
- **不实现** 自动举报。
- **读取** 交给浏览器侧，代价是它只在页面开着时能收东西。
- **写入** 保留，但四道闸门 + 每次都要确认。

如果你后来真想研究签名（这确实是个有意思的逆向题），建议单独开一个实验目录，
把 generator 当插件挂进来，别让它污染判定逻辑。
