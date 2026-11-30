# 导入格式

`fuck-maggot import <file>` 认下面这些。用 `-` 表示从 stdin 读（方便管道 / 剪贴板）。

## 1. 油猴脚本导出的 JSON（推荐）

```json
{
  "source": "userscript",
  "page": "https://x.com/notifications",
  "exported_at": "2026-11-29T15:00:00.000Z",
  "count": 2,
  "items": [
    {
      "id": "1900000000000000001",
      "kind": "mention",
      "author": {
        "screen_name": "someone",
        "name": "某人",
        "followers_count": 12,
        "friends_count": 800,
        "statuses_count": 3,
        "created_at": "2026-11-22T00:00:00Z",
        "default_profile_image": true
      },
      "text": "回复正文",
      "created_at": "2026-11-29T12:01:00Z",
      "url": "https://x.com/someone/status/1900000000000000001"
    }
  ]
}
```

顶层也可以是裸数组 `[ {...}, {...} ]`，或者 `{"data": [...]}` / `{"tweets": [...]}`。

### 字段

只有 `text` 是必须的。其余能省：

| 字段 | 作用 | 缺了会怎样 |
|---|---|---|
| `id` | 去重主键 | 用 `作者+正文` 的哈希，仍可去重 |
| `kind` | `reply` / `mention` / `quote` / `dm` | 默认 `reply` |
| `author.screen_name` | 报告里的显示名、`--ids` 匹配 | 显示成 `(id:…)` |
| `author.followers_count` 等 | 机器人特征判定 | 该项不加分（不猜） |
| `created_at` | 时间排序、前科"只看更早的" | 排在最后 |
| `url` | 报告里可点 | 有 id + handle 时自动拼 |
| `author.created_at` | 判断新号 | 不加分 |
| `author.default_profile_image` | 默认头像 | 不加分 |

### 也认 v1.1 的推文原始结构

`id_str` / `full_text` / `user.screen_name` / `user.followers_count` 这些字段会自动映射，
把现成工具吐出来的 `statuses` 直接丢进来通常也能用。

## 2. JSONL / NDJSON

每行一个对象，字段同上：

```jsonl
{"id":"1","screen_name":"bob","text":"你好"}
{"id":"2","screen_name":"amy","text":"确实"}
```

## 3. TSV / CSV

带表头时认 `id, text, screen_name, created_at, url`（`author` / `username` / `handle` 也算）：

```
screen_name	text	created_at
bob	你好	2026-11-01
amy	hi	2026-11-02
```

## 4. 纯文本

一行一条，`@handle<TAB>正文` 或 `@handle: 正文`：

```
@bob	你说得对
@amy: 确实
```

空行和 `#` 开头的行会被跳过。

---

## 去重规则

- 有 `id` → 用 id
- 没有 `id` → `sha1(作者id | 作者名 | 正文)` 前 16 位

同一个文件里重复的会被合并；跟库里已有的重复会显示成「重复 N」。

---

## 常见问题

**一条都没解析出来？**
先看文件头是不是 JSON（`{` / `[`）。JSON 里有多余逗号会整体失败，报错会指出位置。

**解析出来了但作者全是空的？**
你的字段名不在我认的列表里。最省事的做法是把作者名搬到顶层的 `screen_name`。

**想手动塞几条试试？**

```bash
echo '@testuser	跨畜 就是该 阉了' | python -m fuck_maggot import -
```

**`--kind` 要不要给？**
给了会覆盖每条的 `kind`。一般不用给，文件里的 `kind` 更准。
