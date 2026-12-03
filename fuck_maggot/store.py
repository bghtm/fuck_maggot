"""本地 SQLite 存储。所有原始言论只落在这里，不外传。

表：
  accounts  人（user_id 唯一）
  items     条（去重主键 = 推文 id，没 id 就用内容哈希）
  actions   做过什么（干跑也记，便于复盘）
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from .classify import Verdict
from .models import Author, Item
from .util import ensure_dir, iso, now_utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT
);

CREATE TABLE IF NOT EXISTS accounts (
    user_id        TEXT PRIMARY KEY,
    screen_name    TEXT DEFAULT '',
    name           TEXT DEFAULT '',
    avatar         TEXT DEFAULT '',
    followers      INTEGER DEFAULT 0,
    following      INTEGER DEFAULT 0,
    account_created TEXT DEFAULT '',
    status         TEXT DEFAULT 'new',
    first_seen     TEXT DEFAULT '',
    last_seen      TEXT DEFAULT '',
    note           TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS items (
    id          TEXT PRIMARY KEY,
    kind        TEXT DEFAULT 'reply',
    author_id   TEXT DEFAULT '',
    screen_name TEXT DEFAULT '',
    text        TEXT DEFAULT '',
    created_at  TEXT DEFAULT '',
    url         TEXT DEFAULT '',
    lang        TEXT DEFAULT '',
    platform    TEXT DEFAULT 'x',
    reply_to    TEXT DEFAULT '',
    imported_at TEXT DEFAULT '',
    score       REAL DEFAULT 0,
    harassment  REAL DEFAULT 0,
    opinion     REAL DEFAULT 0,
    categories  TEXT DEFAULT '',
    signals     TEXT DEFAULT '[]',
    labels      TEXT DEFAULT '',
    suggested   TEXT DEFAULT '',
    opinion_only INTEGER DEFAULT 0,
    locked      INTEGER DEFAULT 0,
    status      TEXT DEFAULT 'new',
    raw         TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_items_score  ON items(score DESC);
CREATE INDEX IF NOT EXISTS idx_items_author ON items(author_id);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);

CREATE TABLE IF NOT EXISTS actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT,
    screen_name TEXT DEFAULT '',
    action      TEXT,
    at          TEXT,
    dry_run     INTEGER DEFAULT 0,
    ok          INTEGER DEFAULT 1,
    detail      TEXT DEFAULT '',
    item_id     TEXT DEFAULT '',
    tweet_id    TEXT DEFAULT '',
    score       REAL DEFAULT 0,
    labels      TEXT DEFAULT '',
    reason      TEXT DEFAULT '',
    text        TEXT DEFAULT '',
    url         TEXT DEFAULT ''
);

-- 墓碑：手动忽略过的条目，采集器再送同样的 id 也不要复活
CREATE TABLE IF NOT EXISTS deleted (
    id TEXT PRIMARY KEY,
    at TEXT
);

-- 回收站：忽略掉的行整行搬到这里，"已处理"里可以恢复回待处理
CREATE TABLE IF NOT EXISTS archive (
    id         TEXT PRIMARY KEY,
    payload    TEXT,
    deleted_at TEXT
);
"""

SCHEMA_VERSION = "7"

# /xxx/status/123 —— 有它才是真推文；没有的条目作者多半是猜出来的
_STATUS_URL = re.compile(r"/status/\d+", re.IGNORECASE)

# 老库升级：只加列，不动数据
MIGRATIONS: list[tuple[str, str, str]] = [
    ("items", "platform", "TEXT DEFAULT 'x'"),
    ("items", "reply_to", "TEXT DEFAULT ''"),
    ("items", "labels", "TEXT DEFAULT ''"),
    ("items", "locked", "INTEGER DEFAULT 0"),
    # 大模型判定单独存一列：只看结果、不改条目归属（用户要求「先别执行操作」）
    ("items", "llm_score", "REAL DEFAULT 0"),
    ("items", "llm_labels", "TEXT DEFAULT ''"),
    ("items", "llm_reason", "TEXT DEFAULT ''"),
    ("items", "llm_at", "TEXT DEFAULT ''"),
    ("accounts", "avatar", "TEXT DEFAULT ''"),
    # 处理记录要能独立复盘，即使原条目后来被删了也留得住
    ("actions", "item_id", "TEXT DEFAULT ''"),
    ("actions", "tweet_id", "TEXT DEFAULT ''"),
    ("actions", "score", "REAL DEFAULT 0"),
    ("actions", "labels", "TEXT DEFAULT ''"),
    ("actions", "reason", "TEXT DEFAULT ''"),
    ("actions", "text", "TEXT DEFAULT ''"),
    ("actions", "url", "TEXT DEFAULT ''"),
]


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        ensure_dir(self.path.parent)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.init()

    # —— 生命周期 ——
    def init(self) -> None:
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(k, v) VALUES ('schema_version', ?)", (SCHEMA_VERSION,)
        )
        self.conn.commit()

    def _migrate(self) -> None:
        for table, column, decl in MIGRATIONS:
            columns = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        # 索引要在补完列之后再建：老库先跑 SCHEMA 时还没有 platform 这一列
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_items_platform ON items(platform)"
        )
        # 清掉「把等级图标当头像」的脏数据（幂等，每次启动跑一遍很便宜）。
        # B 站评论区里同一个位置还有等级图标 / 大会员 / 动态配图这些 <img>，
        # 旧版扩展的兜底选择器是「任何 img」，于是这些被当成头像存进库了。
        self.conn.execute(
            """
            UPDATE accounts SET avatar = ''
             WHERE avatar <> ''
               AND (
                    avatar LIKE '%/bfs/seed/%'
                 OR avatar LIKE '%/level_%'
                 OR avatar LIKE '%/bfs/vip/%'
                 OR avatar LIKE '%/bfs/new_dyn/%'
               )
            """
        )
        # B 站链接规整（幂等）：
        #   1. 去掉 ?spm_id_from=...&vd_source=... 这类跟踪参数，**但要保住 #reply<rpid>**
        #      （# 在 ? 后面，直接截到 ? 会把锚点一起砍掉 —— 早期版本就是这么丢的）
        #   2. 主键就是 rpid 的，补上 #reply<rpid>，点开直接定位到那条评论
        self.conn.execute(
            """
            UPDATE items
               SET url = CASE
                     WHEN instr(url, '#') > 0
                       THEN substr(url, 1, instr(url, '?') - 1)
                            || substr(url, instr(url, '#'))
                     ELSE substr(url, 1, instr(url, '?') - 1)
                   END
             WHERE COALESCE(platform, 'x') = 'bilibili'
               AND instr(url, '?') > 0
            """
        )
        self.conn.execute(
            """
            UPDATE items
               SET url = url || '#reply' || substr(id, 10)
             WHERE COALESCE(platform, 'x') = 'bilibili'
               AND id LIKE 'bilibili:%'
               AND substr(id, 10) GLOB '[0-9]*'
               AND url NOT LIKE '%#reply%'
               AND url LIKE '%bilibili.com/video/%'
            """
        )
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.commit()
        finally:
            self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # —— meta ——
    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT v FROM meta WHERE k = ?", (key,)).fetchone()
        return str(row[0]) if row and row[0] is not None else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)", (key, str(value)))
        self.conn.commit()

    def me(self) -> str:
        """自己的主 handle（用来判断「回复的是不是我的帖子」）。"""
        return self.get_meta("me", "").lstrip("@")

    def my_handles(self) -> set[str]:
        """自己的所有 handle（小写）。多号的情况靠这个全挡掉。"""
        names = {self.me().casefold()} if self.me() else set()
        for piece in self.get_meta("my_handles", "").replace(";", ",").split(","):
            name = piece.strip().lstrip("@")
            if name:
                names.add(name.casefold())
        names.discard("")
        return names

    def add_my_handle(self, handle: str) -> bool:
        """把见过的自己账号记下来。返回是否新增。"""
        name = str(handle or "").strip().lstrip("@")
        if not name:
            return False
        current = self.my_handles()
        if name.casefold() in current:
            return False
        current.add(name.casefold())
        self.set_meta("my_handles", ",".join(sorted(current)))
        return True

    def set_my_handles(self, handles: list[str]) -> list[str]:
        names = []
        seen = set()
        for raw in handles:
            name = str(raw or "").strip().lstrip("@")
            if name and name.casefold() not in seen:
                seen.add(name.casefold())
                names.append(name)
        if names:
            self.set_meta("me", names[0])
            self.set_meta("my_handles", ",".join(n.casefold() for n in names))
        return names

    def delete_by_authors(self, handles: set[str]) -> int:
        """删掉这些作者的所有条目（搬进回收站，可恢复）。"""
        if not handles:
            return 0
        rows = self.conn.execute("SELECT id, author_id, screen_name FROM items").fetchall()
        count = 0
        for row in rows:
            who = (row["screen_name"] or row["author_id"] or "").casefold()
            if who in handles and self.delete_item(row["id"]):
                count += 1
        return count

    # —— 写入 ——
    def upsert_account(self, author: Author) -> str:
        user_id = author.id or author.screen_name
        if not user_id:
            return ""
        self.conn.execute(
            """
            INSERT INTO accounts (user_id, screen_name, name, avatar, followers, following,
                                  account_created, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                screen_name = CASE WHEN excluded.screen_name <> '' THEN excluded.screen_name
                                   ELSE accounts.screen_name END,
                name        = CASE WHEN excluded.name <> '' THEN excluded.name ELSE accounts.name END,
                avatar      = CASE WHEN excluded.avatar <> '' THEN excluded.avatar
                                   ELSE accounts.avatar END,
                followers   = MAX(accounts.followers, excluded.followers),
                following   = MAX(accounts.following, excluded.following),
                last_seen   = excluded.last_seen
            """,
            (
                user_id,
                author.screen_name,
                author.name,
                author.avatar,
                author.followers,
                author.following,
                iso(author.created_at),
                iso(now_utc()),
                iso(now_utc()),
            ),
        )
        return user_id

    def add_item(self, item: Item) -> bool:
        """返回 True = 新条目，False = 已存在（去重）或被手动忽略过（墓碑）。"""
        self.upsert_account(item.author)
        row = item.to_row()
        if self.is_deleted(row["id"]):
            return False
        if self._upgrade_hash_twin(item, row):
            # 老行已经就地升级成 rpid 主键（链接也补好了），这条不用再插一份
            return False
        cur = self.conn.execute(
            """
            INSERT OR IGNORE INTO items
                (id, kind, author_id, screen_name, text, created_at, url, lang, platform,
                 reply_to, imported_at, raw)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                row["kind"],
                row["author_id"],
                row["screen_name"],
                row["text"],
                row["created_at"],
                row["url"],
                row["lang"],
                row["platform"],
                row["reply_to"],
                iso(now_utc()),
                json.dumps(item.raw, ensure_ascii=False)[:8000],
            ),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def _upgrade_hash_twin(self, item: Item, row: dict) -> bool:
        """把「正文哈希当主键」的老行升级成真 rpid 主键。

        背景：以前的扩展拿不到 rpid，只能用正文哈希当 id，于是链接定位不到评论、
        也没法删。现在能拿到 rpid 了，如果再采到同一段正文，
        就地改主键 + 补链接（分数/状态/标签全都跟着走），而不是多出一条重复的。
        """
        if item.platform == "x":
            return False
        prefix = item.platform + ":"
        if not row["id"].startswith(prefix):
            return False
        tail = row["id"][len(prefix):]
        if not tail.isdigit():
            return False
        # 新主键已经存在（比如同一条被采了两次）就不用升级了
        if self.conn.execute("SELECT 1 FROM items WHERE id = ?", (row["id"],)).fetchone():
            return False
        # 老行按「同平台 + 同作者」捞出来，再按**去掉空白**的正文比对 ——
        # 同一条评论两次采到的正文可能差个空格/换行，SQL 直接比会漏。
        def norm(value: str) -> str:
            return "".join((value or "").split()).casefold()

        target = norm(item.text)
        for twin in self.conn.execute(
            "SELECT id, text FROM items WHERE COALESCE(platform,'x') = ? "
            "AND screen_name = ? AND id LIKE ?",
            (item.platform, item.author.screen_name, prefix + "h%"),
        ).fetchall():
            old_text = norm(twin["text"])
            # 完全一样，或者一边包含另一边（老版本会把「回复 @某人 :」这种前缀
            # 一起算进正文，新版本去掉了；也有的老版本被截断过）
            same = old_text == target
            if not same:
                short, long_ = sorted((old_text, target), key=len)
                same = len(short) >= 8 and short in long_
            if not same:
                continue
            old_id = twin["id"]
            if self.is_deleted(old_id):
                return False
            self.conn.execute(
                "UPDATE items SET id = ?, url = ? WHERE id = ?",
                (row["id"], item.url or "", old_id),
            )
            self.conn.execute(
                "UPDATE actions SET item_id = ? WHERE item_id = ?", (row["id"], old_id)
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO deleted (id, at) VALUES (?, ?)",
                (old_id, iso(now_utc())),
            )
            self.conn.commit()
            return True
        return False

    def save_verdict(self, verdict: Verdict) -> None:
        self.conn.execute(
            """
            UPDATE items SET
                score = ?, harassment = ?, opinion = ?,
                categories = ?, signals = ?, labels = ?, suggested = ?,
                opinion_only = ?, locked = ?
            WHERE id = ?
            """,
            (
                verdict.score,
                verdict.harassment,
                verdict.opinion,
                ",".join(verdict.categories),
                json.dumps([s.to_dict() for s in verdict.signals], ensure_ascii=False),
                ",".join(verdict.labels),
                verdict.suggested,
                1 if verdict.opinion_only else 0,
                1 if verdict.locked else 0,
                verdict.item_id,
            ),
        )
        self.conn.commit()

    # —— 读 ——
    _ITEM_JOIN = """
        SELECT i.*,
               COALESCE(a.followers, 0)      AS a_followers,
               COALESCE(a.following, 0)      AS a_following,
               COALESCE(a.account_created, '') AS a_created,
               COALESCE(a.name, '')          AS a_name,
               COALESCE(a.avatar, '')        AS a_avatar,
               COALESCE(a.status, 'new')     AS account_status
        FROM items i
        LEFT JOIN accounts a ON a.user_id = i.author_id
    """

    def classifiable(self, limit: int | None = None, redo: bool = False) -> list[sqlite3.Row]:
        """待判定（或 --all 时的全部）条目，并带上作者的号特征。"""
        sql = self._ITEM_JOIN
        if not redo:
            sql += " WHERE i.suggested = ''"
        sql += " ORDER BY i.created_at, i.id"
        args: tuple = ()
        if limit:
            sql += " LIMIT ?"
            args = (int(limit),)
        return list(self.conn.execute(sql, args))

    def prior_hostile(
        self, author_id: str, exclude: str | None = None, before: str | None = None
    ) -> int:
        """此人此前有几条劣迹。

        before 给了就只算时间更早的（含同时刻按 id 排），这样 `classify --all`
        重跑时不会把「后面那条」算成「前面那条」的前科，结果可复现。
        """
        sql = "SELECT COUNT(*) FROM items WHERE author_id = ? AND harassment >= 2.0"
        args: list = [author_id or ""]
        if exclude:
            sql += " AND id <> ?"
            args.append(exclude)
        if before:
            sql += " AND (created_at < ? OR (created_at = ? AND id < ?))"
            args.extend([before, before, exclude or ""])
        return int(self.conn.execute(sql, args).fetchone()[0])

    def queue(self, min_score: float = 0.0, limit: int | None = None) -> list[sqlite3.Row]:
        sql = self._ITEM_JOIN + """
            WHERE i.status IN ('new', 'kept') AND i.score >= ?
            ORDER BY i.score DESC, i.created_at DESC, i.id
        """
        args: list = [float(min_score)]
        if limit:
            sql += " LIMIT ?"
            args.append(int(limit))
        return list(self.conn.execute(sql, args))

    def browse(
        self,
        *,
        statuses: tuple[str, ...] = ("new", "kept"),
        min_score: float = 0.0,
        limit: int = 300,
        platform: str = "",
    ) -> list[sqlite3.Row]:
        """给界面用的宽查询：按状态取，分数降序。platform 空 = 全部平台。"""
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        sql = (
            self._ITEM_JOIN
            + f" WHERE i.status IN ({placeholders}) AND i.score >= ?"
            + " ORDER BY i.score DESC, i.created_at DESC, i.id LIMIT ?"
        )
        args: list = [*statuses, float(min_score), int(limit)]
        if platform:
            sql = sql.replace(" ORDER BY", " AND COALESCE(i.platform, 'x') = ? ORDER BY")
            args = [*statuses, float(min_score), platform, int(limit)]
        return list(self.conn.execute(sql, args))

    def item(self, item_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()

    def best_item(self, author_id: str) -> sqlite3.Row | None:
        """这个人最严重的一条，用来给「指定 id 处理」找依据。"""
        return self.conn.execute(
            "SELECT * FROM items WHERE author_id = ? ORDER BY harassment DESC, score DESC LIMIT 1",
            (author_id,),
        ).fetchone()

    def account(self, user_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM accounts WHERE user_id = ?", (user_id,)).fetchone()

    def find_account(self, needle: str) -> sqlite3.Row | None:
        needle = (needle or "").lstrip("@")
        return self.conn.execute(
            "SELECT * FROM accounts WHERE user_id = ? OR screen_name = ? COLLATE NOCASE LIMIT 1",
            (needle, needle),
        ).fetchone()

    # —— 状态 ——
    def set_item_status(self, item_id: str, status: str) -> None:
        self.conn.execute("UPDATE items SET status = ? WHERE id = ?", (status, item_id))
        self.conn.commit()

    def set_account_status(self, user_id: str, status: str, note: str = "") -> None:
        self.conn.execute(
            "UPDATE accounts SET status = ?, note = COALESCE(NULLIF(?, ''), note) WHERE user_id = ?",
            (status, note, user_id),
        )
        self.conn.commit()

    def mark_actioned(self, user_id: str) -> int:
        cur = self.conn.execute(
            "UPDATE items SET status = 'actioned' WHERE author_id = ? AND status = 'new'", (user_id,)
        )
        self.conn.commit()
        return cur.rowcount

    # —— 清理 ——
    def is_deleted(self, item_id: str) -> bool:
        return (
            self.conn.execute("SELECT 1 FROM deleted WHERE id = ?", (item_id,)).fetchone()
            is not None
        )

    def _columns(self) -> list[str]:
        return [row[1] for row in self.conn.execute("PRAGMA table_info(items)")]

    def _archived_payload(self, item_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT payload FROM archive WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["payload"] or "{}")
        except (json.JSONDecodeError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def item_text_any(self, item_id: str) -> str | None:
        """取正文：待处理里查表，已处理的查回收站。没有这条返回 None。"""
        row = self.conn.execute("SELECT text FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is not None:
            return row["text"] or ""
        data = self._archived_payload(item_id)
        if data is not None:
            return str(data.get("text") or "")
        return None

    def save_llm_verdict(
        self, item_id: str, score: float, labels: list[str], reason: str = ""
    ) -> str:
        """只存大模型给的分数/标签，**不动** score/suggested/status。

        用户要的是「先看看 AI 怎么说」，所以它不该把条目从待处理挪到
        待复核/建议拉黑，也不该覆盖规则引擎的判定。
        已处理的条目（在回收站里）也支持 —— 写回它那份 payload。
        返回 "item" / "archive" / ""（没这条）。
        """
        stamp = iso(now_utc())
        payload_labels = ",".join(str(x) for x in (labels or []))
        cur = self.conn.execute(
            "UPDATE items SET llm_score = ?, llm_labels = ?, llm_reason = ?, llm_at = ? "
            "WHERE id = ?",
            (float(score or 0), payload_labels, str(reason or "")[:300], stamp, item_id),
        )
        if cur.rowcount:
            self.conn.commit()
            return "item"
        data = self._archived_payload(item_id)
        if data is None:
            return ""
        data["llm_score"] = float(score or 0)
        data["llm_labels"] = payload_labels
        data["llm_reason"] = str(reason or "")[:300]
        data["llm_at"] = stamp
        self.conn.execute(
            "UPDATE archive SET payload = ? WHERE id = ?",
            (json.dumps(data, ensure_ascii=False), item_id),
        )
        self.conn.commit()
        return "archive"

    def delete_item(self, item_id: str, *, tombstone: bool = True) -> bool:
        """删一条：整行搬进 archive（可恢复），并记墓碑（采集器不会再送回来）。"""
        row = self.conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            return False
        payload = json.dumps({key: row[key] for key in row.keys()}, ensure_ascii=False)
        self.conn.execute(
            "INSERT OR REPLACE INTO archive (id, payload, deleted_at) VALUES (?, ?, ?)",
            (item_id, payload, iso(now_utc())),
        )
        if tombstone:
            self.conn.execute(
                "INSERT OR IGNORE INTO deleted (id, at) VALUES (?, ?)",
                (item_id, iso(now_utc())),
            )
        self.conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        self.conn.commit()
        return True

    def _no_permalink(self, platform: str, item_id: str, url: str) -> bool:
        """这条有没有「能定位到原帖的链接」。

        推特看 /status/<id>；B 站看 #reply<rpid>（缺了它点开只能到视频页，
        定位不到是哪条评论 —— 早期扩展拿不到 rpid，只能用正文哈希当主键）。
        """
        if platform == "x":
            return not _STATUS_URL.search(url or "")
        if platform == "bilibili":
            return "#reply" not in (url or "")
        # 以后新增的平台：有链接就算有
        return not (url or "").strip()

    def count_nolink(self) -> int:
        """有多少条拿不到原帖定位链接（推特没有推文 ID / B 站没有 #reply）。"""
        rows = self.conn.execute(
            "SELECT id, url, COALESCE(platform,'x') AS p FROM items"
        ).fetchall()
        return sum(1 for r in rows if self._no_permalink(r["p"], r["id"], r["url"]))

    def delete_nolink(self) -> int:
        rows = self.conn.execute(
            "SELECT id, url, COALESCE(platform,'x') AS p FROM items"
        ).fetchall()
        count = 0
        for row in rows:
            if self._no_permalink(row["p"], row["id"], row["url"]) and self.delete_item(
                row["id"]
            ):
                count += 1
        return count

    def restore_item(self, item_id: str) -> bool:
        """回到待处理：回收站里的搬回来，已拉黑/已忽略的直接改状态。"""
        row = self.conn.execute(
            "SELECT payload FROM archive WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            # 不在回收站：可能是拉黑过、或已在库里被标成已处理
            cur = self.conn.execute(
                "UPDATE items SET status = 'new' "
                "WHERE id = ? AND status IN ('actioned', 'ignored', 'false_positive')",
                (item_id,),
            )
            self.conn.commit()
            return cur.rowcount > 0
        data = json.loads(row[0])
        known = set(self._columns())
        if "status" in known:
            data["status"] = "new"
        cols = [c for c in data if c in known]
        placeholders = ",".join("?" for _ in cols)
        self.conn.execute(
            f"INSERT OR REPLACE INTO items ({','.join(cols)}) VALUES ({placeholders})",
            tuple(data[c] for c in cols),
        )
        self.conn.execute("DELETE FROM archive WHERE id = ?", (item_id,))
        self.conn.execute("DELETE FROM deleted WHERE id = ?", (item_id,))
        self.conn.commit()
        return True

    def archived_list(self, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, payload, deleted_at FROM archive ORDER BY deleted_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        out: list[dict] = []
        for row in rows:
            try:
                data = json.loads(row["payload"])
            except (json.JSONDecodeError, TypeError):
                continue
            data["archived_at"] = row["deleted_at"]
            out.append(data)
        return out

    def ignore_safe(self) -> int:
        """一键忽略：把「建议忽略」的条目搬进回收站（锁定的不动）。"""
        rows = self.conn.execute(
            "SELECT id FROM items WHERE suggested = 'ignore' AND COALESCE(locked, 0) = 0"
        ).fetchall()
        count = 0
        for row in rows:
            if self.delete_item(row[0]):
                count += 1
        return count

    def count_ignorable(self) -> int:
        """「安全内容」= 判定为建议忽略、且没被锁定的。"""
        return int(
            self.conn.execute(
                "SELECT COUNT(*) FROM items "
                "WHERE suggested = 'ignore' AND COALESCE(locked, 0) = 0"
            ).fetchone()[0]
        )

    def clear(self, scope: str = "safe") -> int:
        """清空数据。scope=safe 只删建议忽略的；all 全删（词表与设置不动）。"""
        if scope == "safe":
            cur = self.conn.execute(
                "DELETE FROM items WHERE suggested = 'ignore' AND COALESCE(locked, 0) = 0"
            )
        elif scope == "all":
            cur = self.conn.execute("DELETE FROM items")
            self.conn.execute(
                "DELETE FROM accounts WHERE user_id NOT IN "
                "(SELECT DISTINCT author_id FROM items)"
            )
            # 全部清空 = 从头来过，墓碑和回收站也一起清掉
            self.conn.execute("DELETE FROM deleted")
            self.conn.execute("DELETE FROM archive")
        else:
            raise ValueError(f"不认识的清空范围：{scope}")
        self.conn.commit()
        return cur.rowcount

    # —— 动作台账 ——
    def record_action(
        self,
        user_id: str,
        action: str,
        *,
        screen_name: str = "",
        dry_run: bool = True,
        ok: bool = True,
        detail: str = "",
        item_id: str = "",
        tweet_id: str = "",
        score: float = 0.0,
        labels: str = "",
        reason: str = "",
        text: str = "",
        url: str = "",
    ) -> None:
        self.conn.execute(
            "INSERT INTO actions (user_id, screen_name, action, at, dry_run, ok, detail, "
            "item_id, tweet_id, score, labels, reason, text, url) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                screen_name,
                action,
                iso(now_utc()),
                1 if dry_run else 0,
                1 if ok else 0,
                detail,
                item_id,
                tweet_id,
                float(score or 0),
                labels,
                reason,
                text,
                url,
            ),
        )
        self.conn.commit()

    def action_log(self, limit: int = 300) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM actions ORDER BY at DESC, id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [{k: row[k] for k in row.keys()} for row in rows]

    def action_stats(self) -> dict:
        def one(sql: str, params: tuple = ()) -> int:
            return int(self.conn.execute(sql, params).fetchone()[0])

        return {
            "blocked_people": one(
                "SELECT COUNT(DISTINCT user_id) FROM actions "
                "WHERE action='block' AND dry_run=0 AND ok=1"
            ),
            "blocked_times": one(
                "SELECT COUNT(*) FROM actions WHERE action='block' AND dry_run=0 AND ok=1"
            ),
            "dry_runs": one("SELECT COUNT(*) FROM actions WHERE dry_run=1"),
            "failed": one("SELECT COUNT(*) FROM actions WHERE dry_run=0 AND ok=0"),
        }

    def real_actions_since(self, since_iso: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM actions WHERE dry_run = 0 AND ok = 1 AND at >= ?", (since_iso,)
        ).fetchone()
        return int(row[0])

    # —— 统计 ——
    def stats(self) -> dict:
        def one(sql: str, params: tuple = ()) -> int:
            return int(self.conn.execute(sql, params).fetchone()[0])

        return {
            "items": one("SELECT COUNT(*) FROM items"),
            "classified": one("SELECT COUNT(*) FROM items WHERE suggested <> ''"),
            "block": one("SELECT COUNT(*) FROM items WHERE suggested = 'block'"),
            "review": one("SELECT COUNT(*) FROM items WHERE suggested = 'review'"),
            "ignore": one("SELECT COUNT(*) FROM items WHERE suggested = 'ignore'"),
            "handled": one(
                "SELECT COUNT(*) FROM items WHERE status IN ('ignored', 'false_positive', 'actioned')"
            ),
            "accounts": one("SELECT COUNT(*) FROM accounts"),
            "actions_dry": one("SELECT COUNT(*) FROM actions WHERE dry_run = 1"),
            "actions_real": one("SELECT COUNT(*) FROM actions WHERE dry_run = 0 AND ok = 1"),
            "actions_failed": one("SELECT COUNT(*) FROM actions WHERE dry_run = 0 AND ok = 0"),
            "db": str(self.path),
        }
