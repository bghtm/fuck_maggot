"""B 站这边只有一件事：**删评论**。

页面上的删除按钮走扩展；软件里的删除按钮走这里 —— 用你在设置里存的
`secrets/cookies_bilibili.json`（需要 `SESSDATA` + `bili_jct`）直接调
`POST https://api.bilibili.com/x/v2/reply/del`。

删评论要的是稿件的 `aid`（不是 BV 号），所以先查一次
`/x/web-interface/view?bvid=...`，同一次操作里按 bvid 缓存。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .cookies import load_cookies, parse_cookie_text

DEL_URL = "https://api.bilibili.com/x/v2/reply/del"
REPORT_URL = "https://api.bilibili.com/x/v2/reply/report"
RELATION_URL = "https://api.bilibili.com/x/relation/modify"
VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
NAV_URL = "https://api.bilibili.com/x/web-interface/nav"

# 举报理由（B 站网页版那套）：
#   1 垃圾广告 2 色情 3 引战 4 人身攻击/辱骂 5 剧透 6 政治敏感 7 内容不实 8 其他
REPORT_REASONS = {
    1: "垃圾广告",
    2: "色情低俗",
    3: "引战",
    4: "人身攻击",
    5: "剧透",
    6: "政治敏感",
    7: "内容不实",
    8: "其他",
}
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0"
)

_BVID = re.compile(r"/video/(BV[0-9A-Za-z]{10})", re.IGNORECASE)
# items.id 形如 "bilibili:321942584897"，尾巴才是 rpid
_RPID = re.compile(r"^(?:bilibili:)?(\d{3,})$")

ERRORS = {
    -101: "没登录（cookie 过期了）",
    -111: "csrf 校验失败（bili_jct 不对）",
    -400: "参数不对",
    -403: "没有权限删这条",
    -404: "评论不存在",
    12002: "评论不存在或已删除",
    12061: "评论已被删除",
}


class BiliError(RuntimeError):
    pass


def _cookies_path(cfg) -> Path:
    if hasattr(cfg, "cookies_path_for"):
        return Path(cfg.cookies_path_for("bilibili"))
    return Path(cfg.cookies_path).with_name("cookies_bilibili.json")


def load_bili_cookies(cfg) -> dict[str, str]:
    path = _cookies_path(cfg)
    if path.exists():
        jar = load_cookies(path)
    else:
        # 老配置里可能只有一份 cookies.json（推特用的），B 站的那份单独存
        jar = {}
    if not jar.get("SESSDATA"):
        # 允许把整行 Cookie 粘在同一个文件里（用户经常这么干）
        alt = Path(getattr(cfg, "cookies_path", path))
        if alt.exists():
            jar = {**parse_cookie_text(alt.read_text(encoding="utf-8-sig")), **jar}
    return jar


def _request(url: str, jar: dict[str, str], *, data: bytes | None = None) -> dict:
    headers = {
        "user-agent": UA,
        "referer": "https://www.bilibili.com/",
        "origin": "https://www.bilibili.com",
        "accept": "application/json, text/plain, */*",
    }
    if jar:
        headers["cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
    if data is not None:
        headers["content-type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:200]
        raise BiliError(f"HTTP {exc.code} {body}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise BiliError(f"连不上 B 站：{exc}") from exc


def nav_profile(cfg) -> dict:
    """我自己的 B 站账号（界面右上角要显示）。没登录/没 cookie 就返回空。"""
    jar = load_bili_cookies(cfg)
    if not jar.get("SESSDATA"):
        return {}
    try:
        data = _request(NAV_URL, jar)
    except BiliError:
        return {}
    d = data.get("data") or {}
    if not d.get("isLogin"):
        return {}
    face = str(d.get("face") or "")
    if face.startswith("//"):
        face = "https:" + face
    return {
        "id": str(d.get("mid") or ""),
        "name": str(d.get("uname") or ""),
        "avatar": face,
    }


def bvid_of(url: str) -> str:
    m = _BVID.search(url or "")
    return m.group(1) if m else ""


def aid_of(bvid: str, jar: dict[str, str]) -> int:
    data = _request(f"{VIEW_URL}?bvid={urllib.parse.quote(bvid)}", jar)
    if data.get("code") != 0:
        raise BiliError(data.get("message") or f"查不到稿件 {bvid}")
    return int((data.get("data") or {}).get("aid") or 0)


def delete_one(item_id: str, url: str, jar: dict[str, str], aid_cache: dict[str, int]) -> dict:
    """删一条。item_id 是我们库里的主键（bilibili:<rpid>）。"""
    m = _RPID.match(item_id or "")
    if not m:
        return {
            "id": item_id,
            "ok": False,
            "message": "这条没有 rpid（早期采集只存了正文哈希），换个入口重采一次才能删",
        }
    rpid = m.group(1)
    bvid = bvid_of(url)
    if not bvid:
        return {"id": item_id, "ok": False, "message": "链接里没有 BV 号"}
    if bvid not in aid_cache:
        try:
            aid_cache[bvid] = aid_of(bvid, jar)
        except BiliError as exc:
            return {"id": item_id, "ok": False, "message": str(exc)}
    aid = aid_cache[bvid]

    body = urllib.parse.urlencode(
        {"oid": aid, "type": 1, "rpid": rpid, "csrf": jar.get("bili_jct", "")}
    ).encode()
    try:
        data = _request(DEL_URL, jar, data=body)
    except BiliError as exc:
        return {"id": item_id, "ok": False, "message": str(exc)}
    code = data.get("code")
    if code == 0:
        return {"id": item_id, "ok": True, "message": "已删除", "rpid": rpid, "aid": aid}
    return {
        "id": item_id,
        "ok": False,
        "message": ERRORS.get(code) or data.get("message") or f"失败（{code}）",
        "code": code,
    }


def block_many(cfg, mids: list[str]) -> dict:
    """批量拉黑（B 站的「加入黑名单」= 修改关系到 act=5）。

    ★ 以前软件对 B 站条目也走推特那个拉黑接口，于是拿 B 站 uid 去 x.com 查人，
      直接 404 User not found —— 这就是用户看到的那条报错。
    """
    jar = load_bili_cookies(cfg)
    if not jar.get("SESSDATA"):
        return {"ok": False, "message": "没找到 B 站 cookie：先在「设置 cookie → B站」里存", "results": []}
    if not jar.get("bili_jct"):
        return {"ok": False, "message": "B 站 cookie 里缺 bili_jct（拉黑要它做 csrf 校验）", "results": []}

    results = []
    for mid in mids:
        mid = str(mid or "").strip()
        if not mid.isdigit():
            results.append({"id": mid, "ok": False, "message": "不是有效的 B 站 uid"})
            continue
        body = urllib.parse.urlencode(
            {"fid": mid, "act": 5, "re_src": 11, "csrf": jar.get("bili_jct", "")}
        ).encode()
        try:
            data = _request(RELATION_URL, jar, data=body)
        except BiliError as exc:
            results.append({"id": mid, "ok": False, "message": str(exc)})
            continue
        code = data.get("code")
        if code == 0:
            results.append({"id": mid, "ok": True, "message": "已拉黑"})
        else:
            results.append(
                {
                    "id": mid,
                    "ok": False,
                    "code": code,
                    "message": ERRORS.get(code) or data.get("message") or f"失败（{code}）",
                }
            )
    ok = sum(1 for r in results if r["ok"])
    failed = [r for r in results if not r["ok"]]
    if not results:
        message = "没有要拉黑的"
    elif not failed:
        message = f"已拉黑 {ok} 个"
    elif ok:
        message = f"拉黑 {ok} 个，{len(failed)} 个失败：{failed[0]['message']}"
    else:
        message = f"全部失败：{failed[0]['message']}"
    return {"ok": bool(ok), "ok_count": ok, "failed": len(failed),
            "message": message, "results": results}


REPLY_URL = "https://api.bilibili.com/x/v2/reply/add"


def reply_to(cfg, item_id: str, url: str, content: str) -> dict:
    """回复一条评论（楼中楼）。root/parent 都指向被回复的那条。"""
    content = (content or "").strip()
    if not content:
        return {"ok": False, "message": "内容是空的"}
    m = _RPID.match(item_id or "")
    if not m:
        return {"ok": False, "message": "这条没有 rpid，回不了"}
    rpid = m.group(1)
    bvid = bvid_of(url)
    if not bvid:
        return {"ok": False, "message": "链接里没有 BV 号"}
    jar = load_bili_cookies(cfg)
    if not jar.get("SESSDATA"):
        return {"ok": False, "message": "没找到 B 站 cookie：先在「设置 cookie → B站」里存"}
    if not jar.get("bili_jct"):
        return {"ok": False, "message": "B 站 cookie 里缺 bili_jct（发送要它做 csrf）"}
    try:
        aid = aid_of(bvid, jar)
    except BiliError as exc:
        return {"ok": False, "message": str(exc)}
    body = urllib.parse.urlencode(
        {
            "oid": aid,
            "type": 1,
            "root": rpid,
            "parent": rpid,
            "message": content,
            "plat": 1,
            "gaia_source": "main_web",
            "csrf": jar.get("bili_jct", ""),
        }
    ).encode()
    try:
        data = _request(REPLY_URL, jar, data=body)
    except BiliError as exc:
        return {"ok": False, "message": str(exc)}
    code = data.get("code")
    if code == 0:
        new = (data.get("data") or {}).get("rpid_str") or (data.get("data") or {}).get("rpid") or ""
        return {"ok": True, "message": "已发送", "rpid": str(new)}
    return {
        "ok": False,
        "code": code,
        "message": ERRORS.get(code) or data.get("message") or f"失败（{code}）",
    }


def report_one(
    item_id: str, url: str, jar: dict[str, str], aid_cache: dict[str, int], reason: int = 4
) -> dict:
    """举报一条评论。reason 默认 4 = 人身攻击（本工具的场景就是辱骂/骚扰）。"""
    m = _RPID.match(item_id or "")
    if not m:
        return {"id": item_id, "ok": False, "message": "这条没有 rpid，举报不了"}
    rpid = m.group(1)
    bvid = bvid_of(url)
    if not bvid:
        return {"id": item_id, "ok": False, "message": "链接里没有 BV 号"}
    if bvid not in aid_cache:
        try:
            aid_cache[bvid] = aid_of(bvid, jar)
        except BiliError as exc:
            return {"id": item_id, "ok": False, "message": str(exc)}
    aid = aid_cache[bvid]

    # 网页版举报就是这几个字段；两个 x-bili-* 是前端埋点，一起带上更接近真实请求
    query = urllib.parse.urlencode(
        {
            "x-bili-locale-json": '{"c_locale":{"language":"zh","script":"Hans"},"always_translate":false}',
            "x-bili-device-req-json": '{"platform":"web","device":"pc","spmid":"333.788","mobi_app":"web_cn"}',
        }
    )
    payload = {
        "type": 1,
        "oid": aid,
        "rpid": rpid,
        "reason": reason,
        "content": "",
        "add_blacklist": "false",
        "delete": "false",
        "ordering": "heat",
        "statistics": '{"appId":100,"platform":5}',
        "gaia_source": "main_web",
        "csrf": jar.get("bili_jct", ""),
    }
    try:
        data = _request(f"{REPORT_URL}?{query}", jar, data=urllib.parse.urlencode(payload).encode())
    except BiliError as exc:
        return {"id": item_id, "ok": False, "message": str(exc)}
    code = data.get("code")
    if code == 0:
        toast = ((data.get("data") or {}).get("toast") or "").strip()
        return {"id": item_id, "ok": True, "message": toast or "举报已受理", "rpid": rpid, "aid": aid}
    return {
        "id": item_id,
        "ok": False,
        "code": code,
        "message": ERRORS.get(code) or data.get("message") or f"失败（{code}）",
    }


def report_many(cfg, items: list[tuple[str, str]], reason: int = 4) -> dict:
    jar = load_bili_cookies(cfg)
    if not jar.get("SESSDATA"):
        return {
            "ok": False,
            "message": "没找到 B 站 cookie：先在「设置 cookie → B站」里存 SESSDATA 和 bili_jct",
            "results": [],
        }
    if not jar.get("bili_jct"):
        return {"ok": False, "message": "B 站 cookie 里缺 bili_jct（举报要它做 csrf）", "results": []}
    aid_cache: dict[str, int] = {}
    results = [report_one(item_id, url, jar, aid_cache, reason) for item_id, url in items]
    ok = sum(1 for r in results if r["ok"])
    failed = [r for r in results if not r["ok"]]
    if not results:
        message = "没有要举报的"
    elif not failed:
        message = f"已举报 {ok} 条" + (f"：{results[0]['message']}" if results[0].get("message") else "")
    elif ok:
        message = f"举报 {ok} 条，{len(failed)} 条失败：{failed[0]['message']}"
    else:
        message = f"全部失败：{failed[0]['message']}"
    return {"ok": bool(ok), "reported": ok, "failed": len(failed),
            "message": message, "results": results}


def delete_many(cfg, items: list[tuple[str, str]]) -> dict:
    """items = [(item_id, url), ...]。返回汇总 + 每条的明细。"""
    jar = load_bili_cookies(cfg)
    if not jar.get("SESSDATA"):
        return {
            "ok": False,
            "message": "没找到 B 站 cookie：先在「设置 cookie → B站」里存 SESSDATA 和 bili_jct",
            "results": [],
        }
    if not jar.get("bili_jct"):
        return {
            "ok": False,
            "message": "B 站 cookie 里缺 bili_jct（删除要它做 csrf 校验）",
            "results": [],
        }
    aid_cache: dict[str, int] = {}
    results = []
    for item_id, url in items:
        results.append(delete_one(item_id, url, jar, aid_cache))
    ok = sum(1 for r in results if r["ok"])
    failed = [r for r in results if not r["ok"]]
    if not results:
        message = "没有要删的"
    elif not failed:
        message = f"已删除 {ok} 条"
    elif ok:
        message = f"删掉 {ok} 条，{len(failed)} 条失败：{failed[0]['message']}"
    else:
        message = f"全部失败：{failed[0]['message']}"
    return {
        "ok": bool(ok),
        "deleted": ok,
        "failed": len(failed),
        "message": message,
        "results": results,
    }
