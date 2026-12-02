# 浏览器扩展

> 判定、打码、标签全在扩展里，**软件关着也能标记**。支持 **推特** 和 **B站评论区**。

![效果](screenshot-extension.png)

上面这张图是真的 X 页面：主楼 `8.7 建议拉黑 顺蛆 仇恨 不可忽略`（危险度 8.7），
引用那条单独一个 `安全` —— 各自挂在自己的作者行下面。

## 目录

```
extension/
├─ manifest.json     清单（MV3，版本号由 tools/install_extension.py 同步）
├─ content.js        主逻辑：词表 + 打分 + 打码 + 画胶囊（词表块由生成器写入）
├─ shim.js           先注入，补 GM_getValue / GM_setValue（存 localStorage）
├─ background.js     只干一件事：用 cookies 权限帮 content.js 读 x.com 的 cookie
└─ icon128.png       图标（tools/make_icon.py 生成）
```

## 装

1. 地址栏打开 `edge://extensions`（Chrome：`chrome://extensions`）
2. 打开 **「开发人员模式」**
3. 点 **「加载解压缩的扩展」**
4. 选中项目里的 `extension` 文件夹 → 确定

装好的标志：扩展列表里出现 **「蛆除打辱 · 推文标记」**。

> 加载的是**项目目录本身**，不是拷贝。改完代码点卡片上的 ↻ 刷新就生效。

## 它长什么样

每条推文的**作者名右边**紧跟一个小胶囊（不是另起一行压在正文上面）：

![B站评论区里的胶囊](../docs/bili-badge-name.png)

| 样子 | 含义 |
|---|---|
| `8.7 建议拉黑 顺蛆 仇恨` | 红色系：达到建议拉黑线 |
| `5.0 待复核 顺蛆` | 琥珀色：可疑但没到拉黑线 |
| `安全` | 绿色：没有命中任何词条 |
| 尾部 `不可忽略` | 黑话 + 辱骂同现，或黑话 + 攻击语气，强制进复核 |

命中的词会打码（`跨畜 就是该 阉了` → `跨* 就是该 阉*`），正文下面有 **「显示原文」** 按钮，
点一下还原，再点一下变回打码。打码只影响你看，不改服务端内容。

**引用推文单独算一条**：X 把引用块塞在主楼 `<article>` 里面（是个 `div[role="link"]`，
不是 `<article>`），扩展会把它标成独立单元——它有自己的胶囊、自己的打码、自己的「显示原文」，
主楼和引用互不串位。

**链接不脱敏**：打码只改文本节点，`<a>` 整段跳过。所以推文里的网址保持蓝色可点，
不会变成折行的纯文字，也不会被打成星号。

## 胶囊挂在哪儿——为什么是「作者那一行」

**不能按 `<time>` 定位**：帖子详情页里主楼的头部没有 `<time>`（时间是纯文本
「· 2026年12月1日 · 509 查看」），按时间找会抓到引用块里的那个，胶囊就贴到引用的推文上了。

所以按「**本条自己的 `User-Name` 所在行**」定位：`ownQuery()` 只认「最近的 `<article>`
祖先就是自己」的节点，引用块里的全部跳过。同理，`statusOf()` 优先用时间戳链接
（它永远指向这条推文自己），避免回复卡片拿到父帖 id 被当成已处理而漏标。

位置是「**昵称后面紧跟**」——`mountPoint()` 返回 `{ parent: name.parentElement,
before: name.nextSibling }`，所以胶囊贴在名字右边，不是另起一行，也不会被甩到整行最右端
（名字长短不影响它跟名字的距离）。B 站同理：插在 `#user-name` 后面
（`#info` 那一行里），而不是压在 `#content` 上面。

## B站评论区

B站评论区是 **Web Components + Shadow DOM**：

```
#commentapp > bili-comments(shadow) > #feed
  > bili-comment-thread-renderer(shadow)
    > bili-comment-renderer(shadow)              ← 顶层评论
        > #content > bili-rich-text(shadow) > #contents > p > span
    > div > bili-comment-replies-renderer(shadow) ← 楼中楼容器
        > div > bili-comment-reply-renderer(shadow)   ← 楼中楼单条（★ 另一个标签）
            > div > div[1] > bili-rich-text(shadow) > p > span
```

普通的 `document.querySelectorAll`、甚至 `textContent` / `innerText` 都穿不进去
（实测 Edge：外层 `#content` 的 `textContent` 和 `innerText` 都是空字符串），
所以扩展里自带 `deepQueryAll()`（递归进每个 `shadowRoot`）和
`rawText()`（按节点递归取文字，同时走 light DOM 和 shadow DOM）。

| 要什么 | 怎么找 |
|---|---|
| 顶层评论 | `bili-comment-renderer`（老版 UI：`.reply-item`） |
| **楼中楼** | `bili-comment-reply-renderer`（老版 UI：`.sub-reply-item`）—— 只收前一个的话楼中楼一条都进不来 |
| 正文 | `bili-rich-text` 的 `shadowRoot` 里（`#contents` 或 `p`），外面那层只当锚点 |
| 昵称 | `#user-name` / `.user-name` / `.sub-user-name` |
| 头像 | **只认 `/bfs/face/`** —— 同一块区域里还有等级图标（`/bfs/seed/.../level_6.svg`）、大会员（`/bfs/vip/`）、动态配图（`/bfs/new_dyn/`），旧版兜底写成「任何 `img`」，结果一堆账号的头像被存成了等级图标。认不出来就留空（界面显示占位符），绝不乱填。 |
| 时间 | `#pubdate` / `.pb-time` / `time` |
| 评论 id | **`card.__data.rpid`**（线上评论区是 Lit 组件，rpid 不在任何属性上，只在组件的响应式数据里），再退回 `data-id` / `data-rpid` / `#reply<数字>` |

胶囊挂在正文块（`#content`，楼中楼退到「包住 `bili-rich-text` 的那个元素」）
**前面**；「显示原文」挂在它后面。注意这些元素常常是 `shadowRoot` 的**直接子节点**，
那时 `parentElement` 是 `null`，所以插入用的是 `parentNode`。

**链接**：只保留 `源 + 路径`，不要 `?spm_id_from=...&vd_source=...` 那一串跟踪参数，
末尾换成 `#reply<rpid>`，点开直接定位到那条评论：

```
https://www.bilibili.com/video/BV1v9ykzGEx2/#reply321942584897
```

**正文取不到就不收**：有些卡片（纯图片、已删除、折叠占位）根本没有 `bili-rich-text`，
旧版会退化成「整卡文本去掉昵称」，于是「2026-11-29 21:01 2 回复 复制评论链接 加入黑名单 举报」
被当成评论内容存进库。现在正文块找不到、或者文本里带 `复制评论链接 / 加入黑名单 / 举报`
的，一律按「这条没有正文」处理（`biliText()` 返回空 → 不采集）。

**删评论**：胶囊末尾会出现一个「删除」，**只在你有权限删的时候**出现 ——
`card.__data.member.mid` 是我自己（自己的评论），或者 `card.__upMid` 是我（我是这个视频的 UP 主）。
点它 → 确认框 → 后台 service worker 用 `SESSDATA` + `bili_jct` 调
`POST https://api.bilibili.com/x/v2/reply/del`。权限最终还是服务端说了算，
失败会把人话错误码写在面板上（`-101` 没登录、`-111` csrf 不对、`-403` 没权限）。
这也是整个扩展**唯一的写操作**，只有你点确认才会发。

**楼中楼默认是折叠的**（「共 N 条回复」），点开之后才会渲染出
`bili-comment-reply-renderer`，扩展会跟着画胶囊。

**登录态**：B站的 cookie 是 `SESSDATA`（+ `bili_jct` 用于写操作）。
软件里设置弹窗切到「B站」标签页粘进去，存到 `secrets/cookies_bilibili.json`。

**跨域**：扩展从 `bilibili.com` 往 `127.0.0.1` 发请求，服务端要按 `Origin` 放行。
白名单位于 `fuck_maggot/platforms.py` 每个平台的 `origins` ——
少写一个源，那个平台上就会「胶囊有、但一条都送不进软件」（浏览器的 CORS 直接拦掉）。

## 词表和软件怎么保持一致

判定逻辑 Python 和 JavaScript 各一份，但**词表只有一份**：

```
fuck_maggot/lexicon.py ──tools/gen_js_lexicon.py──▶ extension/content.js 里的 const LEXICON
```

改完词表：

```powershell
python tools\install_extension.py
```

它会重跑生成器、同步图标和 `manifest.json` 的版本号。忘了重跑会怎样：
`tests/test_js_lexicon.py` 逐条比对 id / pattern / 权重 / 标签，一漂移就红。

> 两份实现用同一批句子对过，分数完全一致。没搬的两项是「前科加成」和「机器号特征」——
> 那两个要查库和账号数据，浏览器里没有。

## 它在抓什么

| 字段 | 来源 |
|---|---|
| 推文 id / 链接 | 时间戳链接（最可靠的归属） |
| 作者 handle | 同上，链接里就是作者 |
| 显示名 / 头像 | `User-Name` / `profile_images` |
| 正文 | 本条自己的 `tweetText`（引用块里的不算） |
| 时间 | `time[datetime]` |
| 场景 | `socialContext`（「xxx 回复了你」） |

只在这些页面干活：`/notifications`、`/home`、`/status/<id>`、`/with_replies`。
别的页面不抓也不画。

## 面板

右下角黑色小面板：

- 按住**标题那行**拖动，位置会记住；双击标题回右下角
- `—` 收成小条，`▢` 展开
- `● 已连接 :8766` = 软件连上了（端口是软件自己选的，这台机器上是 8766）
- `采到 N · 送走 N · 待送 N · 标记 N`

**软件没开时**：胶囊照常显示（判定在浏览器里），只是不写台账。

## 排错

| 现象 | 原因 | 怎么办 |
|---|---|---|
| 页面上什么都没有 | 扩展没装/没刷新 | `edge://extensions` 看有没有「蛆除打辱 · 推文标记」，点 ↻ |
| 有胶囊，但位置在引用推文上 | 旧版（≤1.2） | 更新到 1.5 |
| 只有部分推文有胶囊 | 那条没有自己的正文（纯图片/纯视频） | 正常 |
| 面板显示「本页不收」 | 当前不是通知/时间线/推文页 | 换页面 |
| 胶囊不出现在 `安全` 上 | 旧版（≤1.1） | 更新到 1.5 |
| 想改判定阈值 | 改 `fuck_maggot/lexicon.py` 或 `lexicon.toml` | 跑 `python tools\install_extension.py` 再刷新 |

## 它不做什么

- 不发任何写请求：不拉黑、不举报、不点赞
- 不读 cookie 以外的东西，cookie 只在本地发给 `127.0.0.1` 的软件
- 不往任何第三方服务器上传数据
