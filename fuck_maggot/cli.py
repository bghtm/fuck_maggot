"""命令行入口。

    fuck-maggot doctor                  环境/配置/词表/闸门体检
    fuck-maggot whoami                  看自己的 user_id（本地读 cookie）
    fuck-maggot me <handle...>          设置/查看自己的 handle（可多个小号）
    fuck-maggot purge-self              删掉库里自己的发言（被误记成别人的）
    fuck-maggot import <file|->         导入采集结果
    fuck-maggot classify                打分
    fuck-maggot review                  看队列（--interactive 逐条过）
    fuck-maggot apply                   执行拉黑（--yes 真跑 / --dry-run 干跑）
    fuck-maggot report                  出报告
    fuck-maggot gui                     打开本地界面
    fuck-maggot lexicon                 词表 list / check / custom / reset
    fuck-maggot stats                   台账统计
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .act import ActionRefused, Executor
from .config import load_config
from .cookies import load_cookies, masked, missing_required
from .http import AuthError, CapabilityError, RateLimited, Session, XError
from .importer import fix_author_from_url, load_items, parse_text
from .lexicon import load_custom, load_for, save_lexicon
from .mask import mask_evidence, mask_text
from .pipeline import classifier_for, classify_pending
from .report import evidence, render_blocklist, render_jsonl, render_markdown
from .report import write as write_file
from .store import Store
from .util import clip, display_width, now_utc, pad, parse_dt
from .xapi import XApi


# ———————————————————————— 小工具 ————————————————————————
def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - Windows 上可能没有 tzdata，退回系统时区
        return datetime.now().astimezone().tzinfo


def _get(row, key: str, default=""):
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def _fmt_time(value, tz) -> str:
    dt = parse_dt(value)
    return dt.astimezone(tz).strftime("%m-%d %H:%M") if dt else "-"


def _print_table(headers: list[str], rows: list[list[str]], widths: list[int]) -> None:
    print("  ".join(pad(h, widths[i]) for i, h in enumerate(headers)))
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        cells = [clip(str(c), widths[i]) for i, c in enumerate(row)]
        print("  ".join(pad(c, widths[i]) for i, c in enumerate(cells)))


def _signals_text(row, limit: int = 3) -> str:
    return evidence(row, limit)


def _api(cfg) -> XApi:
    jar = load_cookies(cfg.cookies_path)
    missing = missing_required(jar)
    if missing:
        raise SystemExit(f"[!] cookie 缺关键项：{', '.join(missing)}")
    return XApi(Session(jar))


def _entries(cfg):
    entries, warnings = load_for(cfg)
    for warning in warnings:
        print(f"[词表] {warning}")
    if not entries:
        raise SystemExit("[!] 词表是空的，先跑 `fuck-maggot lexicon reset`")
    return entries


def _setup_stdout() -> None:
    """Windows 控制台默认 GBK，中文在管道/重定向里会被解成乱码。统一吐 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


# ———————————————————————— doctor ————————————————————————
def cmd_doctor(args, cfg) -> int:
    print(f"蛆除打辱 v{__version__}  ·  Python {sys.version.split()[0]}")
    print(f"  {'[ok]' if sys.version_info >= (3, 11) else '[!]'} Python >= 3.11")
    print(f"  [ok] 根目录 {cfg.root}")
    source = cfg.source_path or "未找到 config.toml，用内置默认"
    print(f"  {'[ok]' if cfg.source_path else '[--]'} 配置 {source}")

    print("\n[cookie]")
    if not cfg.cookies_path.exists():
        print(f"  [!] 缺 {cfg.cookies_path}")
        print("      浏览器扩展导出的 JSON 存到这个路径即可（这里只显示脱敏值）")
    else:
        try:
            jar = load_cookies(cfg.cookies_path)
        except SystemExit as exc:
            print(f"  [!] {exc}")
        else:
            miss = missing_required(jar)
            print(f"  {'[ok]' if not miss else '[!]'} {cfg.cookies_path.name}：{len(jar)} 个字段")
            for key in ("auth_token", "ct0", "twid", "kdt"):
                if jar.get(key):
                    print(f"       {key} = {masked({key: jar[key]})[key]}")
            if miss:
                print(f"  [!] 缺 {', '.join(miss)}")

    print("\n[词表]")
    entries, warnings = load_for(cfg)
    for warning in warnings:
        print(f"  [--] {warning}")
    custom, _ = load_custom(cfg.lexicon_custom)
    harassment = sum(1 for e in entries if e.tier == "harassment")
    opinion = len(entries) - harassment
    print(
        f"  {'[ok]' if entries else '[!]'} {len(entries)} 条"
        f"（harassment {harassment} / opinion {opinion}）"
        f" · 其中自定义 {len(custom)} 条"
    )

    print("\n[数据库]")
    with Store(cfg.db_path) as store:
        stats = store.stats()
        me = store.me()
    print(f"  [ok] {cfg.db_path}")
    print(
        f"       条目 {stats['items']}（未判定 {stats['items'] - stats['classified']}）"
        f" · 建议拉黑 {stats['block']} · 待复核 {stats['review']} · 已处理 {stats['handled']}"
    )
    print(f"       动作台账：干跑 {stats['actions_dry']} / 真实 {stats['actions_real']}")
    print(f"       handle：@{me}" if me else "       handle：未设置（fuck-maggot me 你的handle）")

    print("\n[行为闸门]")
    print(f"  dry_run = {cfg.actions.dry_run}（true = 不会动账号）")
    print(
        f"  允许动作：mute={cfg.actions.allow_mute} block={cfg.actions.allow_block} "
        f"report={cfg.actions.allow_report}（report 无实现，永远为假）"
    )
    print(f"  频控：每 {cfg.actions.rate_limit_seconds:g}s 一次，每天上限 {cfg.actions.daily_cap}")
    print(
        f"  阈值：进队列 {cfg.rules.min_score_review:g} 分 / "
        f"建议拉黑 {cfg.rules.min_score_block:g} 分"
    )
    print(f"  采集器：端口 {cfg.bridge_port}，口令 {cfg.bridge_token}")

    if args.online:
        print("\n[在线探测]（会给 X 发只读请求）")
        try:
            probe = _api(cfg).probe()
        except SystemExit as exc:
            print(f"  [!] {exc}")
        else:
            for name, result in probe.items():
                print(f"  {name}: {result}")
    else:
        print("\n（加 --online 才真的发请求验证 ck）")
    return 0


# ———————————————————————— whoami / me ————————————————————————
def cmd_whoami(args, cfg) -> int:
    api = _api(cfg)
    uid = api.own_user_id()
    print(f"[ok] user_id {uid or '（cookie 里没有 twid）'}（本地读 cookie，没发请求）")
    with Store(cfg.db_path) as store:
        me = store.me()
    if me:
        print(f"[ok] handle @{me}")
    else:
        print("[--] handle 还没设置。X 已下线 verify_credentials，所以问不到。两种办法：")
        print("       fuck-maggot me 你的handle     ← 手动设置")
        print("       或者让油猴采集器上报一次，它会在页面侧读到并送来")
    return 0


def cmd_me(args, cfg) -> int:
    with Store(cfg.db_path) as store:
        if args.handles:
            names = []
            for raw in args.handles:
                handle = raw.strip().lstrip("@")
                if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle):
                    print(f"[!] handle 不合法：{raw}")
                    return 1
                names.append(handle)
            saved = store.set_my_handles(names)
            print(f"[ok] 已记住 {len(saved)} 个自己的号：{' '.join('@' + n for n in saved)}")
            print("     这些号发的东西都会被过滤掉（采集、粘贴、导入三条路都算）")
            return 0
        me = store.me()
        handles = sorted(store.my_handles())
    if me:
        print(f"@{me}" + (f"（另有 {len(handles) - 1} 个小号）" if len(handles) > 1 else ""))
        if len(handles) > 1:
            print("  全部：" + " ".join("@" + h for h in handles))
    else:
        print("未设置。用 `fuck-maggot me 你的handle [@小号 ...]`，或让油猴采集器上报一次。")
    return 0


def cmd_purge_self(args, cfg) -> int:
    """把「把自己记成别人」的历史条目清掉。"""
    with Store(cfg.db_path) as store:
        mine = store.my_handles()
        if not mine:
            print("[!] 还不知道你自己有哪些号，先 `fuck-maggot me 你的handle [@小号 ...]`")
            return 1
        if not args.yes:
            print(f"将要删除这些作者的所有条目：{' '.join('@' + h for h in sorted(mine))}")
            print("确认请加 --yes")
            return 2
        removed = store.delete_by_authors(mine)
        left = store.stats()["items"]
    print(f"[ok] 删掉 {removed} 条自己的发言（搬进「已处理」的回收站，可恢复），还剩 {left} 条")
    return 0


# ———————————————————————— import ————————————————————————
def cmd_import(args, cfg) -> int:
    if args.path == "-":
        raw = sys.stdin.buffer.read()
        text = ""
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", "replace")
        items = parse_text(text, suffix="", kind=args.kind)
        source = "<stdin>"
    else:
        items = load_items(args.path, kind=args.kind)
        source = args.path

    if not items:
        print("[!] 一条都没解析出来。检查格式（见 docs/IMPORT.md）")
        return 1

    with Store(cfg.db_path) as store:
        me = store.me().casefold()
        skipped = 0
        added = 0
        for item in items:
            fix_author_from_url(item)
            if me and (item.author.screen_name or "").casefold() == me:
                skipped += 1
                continue
            if store.add_item(item):
                added += 1

    print(f"[ok] {source}：解析 {len(items)} 条 → 新增 {added}，重复 {len(items) - added - skipped}")
    if skipped:
        print(f"     跳过 {skipped} 条自己的发言")
    print("     下一步：fuck-maggot classify")
    return 0


# ———————————————————————— classify ————————————————————————
def cmd_classify(args, cfg) -> int:
    entries = _entries(cfg)
    classifier = classifier_for(cfg, entries)
    with Store(cfg.db_path) as store:
        counts = classify_pending(cfg, classifier, store, redo=args.all, limit=args.limit)
    if not counts["total"]:
        print("没有待判定的条目。先 import，或加 --all 全部重算。")
        return 0
    print(
        f"[ok] 判定 {counts['total']} 条：建议拉黑 {counts['block']} / "
        f"待复核 {counts['review']} / 忽略 {counts['ignore']}"
    )
    print("     下一步：fuck-maggot review 或 启动界面.bat")
    return 0


# ———————————————————————— review ————————————————————————
def _interactive(store: Store, rows: list) -> None:
    print("\n逐条过：k=保留  i=忽略  f=误报  s=跳过  q=退出")
    for index, row in enumerate(rows, 1):
        print("\n" + "─" * 72)
        print(
            f"[{index}/{len(rows)}] {float(_get(row, 'score', 0)):.1f} 分"
            f"  @{_get(row, 'screen_name')}  {_get(row, 'url')}"
        )
        print((_get(row, "text") or "").strip()[:500])
        print("证据：" + _signals_text(row))
        try:
            answer = input("k/i/f/s/q > ").strip().lower()
        except EOFError:
            break
        if answer == "q":
            break
        if answer == "i":
            store.set_item_status(_get(row, "id"), "ignored")
        elif answer == "f":
            store.set_item_status(_get(row, "id"), "false_positive")
        elif answer == "k":
            store.set_item_status(_get(row, "id"), "kept")
    print("\n[ok] 已更新状态")


def cmd_review(args, cfg) -> int:
    tz = _tz(cfg.timezone)
    threshold = cfg.rules.min_score_review if args.min_score is None else args.min_score
    entries, _ = load_for(cfg)
    with Store(cfg.db_path) as store:
        rows = store.queue(threshold, args.limit)
        if args.only != "all":
            rows = [r for r in rows if _get(r, "suggested") == args.only]
        if not rows:
            print(f"（队列是空的；阈值 {threshold:g} 分）")
            return 0
        print(f"共 {len(rows)} 条，按分数降序（阈值 {threshold:g} 分）\n")
        table = []
        for index, row in enumerate(rows, 1):
            text = _get(row, "text")
            evidence_text = _signals_text(row)
            if not args.no_mask:
                text = mask_text(text, entries)
                evidence_text = mask_evidence(evidence_text, entries)
            table.append(
                [
                    str(index),
                    f"{float(_get(row, 'score', 0)):.1f}",
                    _get(row, "suggested"),
                    "@" + (_get(row, "screen_name") or _get(row, "author_id")),
                    _fmt_time(_get(row, "created_at"), tz),
                    text,
                    evidence_text,
                ]
            )
        _print_table(
            ["#", "分数", "建议", "账号", "时间", "内容", "证据"],
            table,
            [4, 4, 6, 20, 11, 44, 30],
        )
        if args.interactive:
            _interactive(store, rows)
        else:
            suffix = "" if args.no_mask else "（敏感词已打码，加 --no-mask 看原文）"
            print(f"\n（加 --interactive 逐条过；加 --only block 只看拉黑候选）{suffix}")
    return 0


# ———————————————————————— apply ————————————————————————
def cmd_apply(args, cfg) -> int:
    live = not args.dry_run
    if live and not args.yes:
        print("[!] 默认就是真执行。确认无误请加 --yes；只想看计划请加 --dry-run。")
        return 2
    effective = cfg.with_actions(dry_run=not live)
    api = None
    if live:
        api = _api(cfg)
        uid = api.own_user_id()
        with Store(cfg.db_path) as store_me:
            handle = store_me.me()
        label = f"@{handle}" if handle else "（handle 未设置）"
        print(f"[ok] 身份：user_id {uid} {label}")
        api.preflight()
        print("[ok] ck 可用（blocks/list 只读探过）")

    with Store(cfg.db_path) as store:
        executor = Executor(effective, store, api)
        plan = executor.plan(
            args.action,
            user_ids=args.ids,
            min_score=args.min_score,
            limit=args.limit,
        )
        for note in plan.notes:
            print(f"[i] {note}")
        if plan.skipped:
            print(f"[i] 跳过 {len(plan.skipped)} 个：")
            for skipped in plan.skipped[:10]:
                print(f"     {skipped['who']} — {skipped['why']}")
        if not plan.rows:
            print("没有可执行的对象。")
            return 0

        label = "拉黑"
        print(
            f"\n计划：{label} {len(plan.rows)} 人"
            f"（{'干跑，不动账号' if plan.dry_run else '真实执行'}）\n"
        )
        _print_table(
            ["分数", "账号", "内容"],
            [
                [
                    f"{float(_get(r, 'score', 0)):.1f}",
                    "@" + (_get(r, "screen_name") or _get(r, "author_id")),
                    _get(r, "text"),
                ]
                for r in plan.rows
            ],
            [4, 20, 62],
        )
        results = executor.execute(plan, confirm=bool(args.yes) or plan.dry_run)

    ok = sum(1 for r in results if r["ok"])
    suffix = "（干跑，未动账号）" if plan.dry_run else ""
    print(f"\n[ok] {ok}/{len(results)} 完成{suffix}")
    return 0


# ———————————————————————— report ————————————————————————
def cmd_report(args, cfg) -> int:
    tz = _tz(cfg.timezone)
    threshold = cfg.rules.min_score_review if args.min_score is None else args.min_score
    with Store(cfg.db_path) as store:
        rows = store.queue(threshold, args.limit)
        if args.only != "all":
            rows = [r for r in rows if _get(r, "suggested") == args.only]
        stats = store.stats()

    meta = {
        "generated_at": datetime.now(tz).strftime("%Y-%m-%d %H:%M"),
        "db": str(cfg.db_path),
        "total_items": stats["items"],
    }
    entries, _ = load_for(cfg)
    mask_entries = None if args.no_mask else entries
    if args.format == "jsonl":
        text = render_jsonl(rows)
        ext = "jsonl"
    elif args.format == "blocklist":
        text = render_blocklist(rows)
        ext = "txt"
    else:
        text = render_markdown(
            rows, meta=meta, dry_run=cfg.actions.dry_run, mask_entries=mask_entries
        )
        ext = "md"

    stamp = now_utc().strftime("%Y%m%d-%H%M")
    out = Path(args.out) if args.out else cfg.data_dir / f"report-{stamp}.{ext}"
    path = write_file(out, text)
    print(f"[ok] {len(rows)} 条 → {path}")
    if args.format == "jsonl":
        print("[!] jsonl 不脱敏（给程序吃的），分享前自己处理")
    if args.stdout:
        print("\n" + text)
    return 0


# ———————————————————————— gui ————————————————————————
def cmd_gui(args, cfg) -> int:
    from .gui import serve

    serve(cfg, host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_desktop(args, cfg) -> int:
    from .desktop import main as desktop_main

    return desktop_main(["--no-window"] if args.no_window else [], root=cfg.root)


# ———————————————————————— lexicon ————————————————————————
def cmd_lexicon(args, cfg) -> int:
    if args.action == "reset":
        path = save_lexicon(cfg.lexicon_path)
        print(f"[ok] 已写入内置默认词表 → {path}")
        print(f"     自定义词库（{cfg.lexicon_custom.name}）没动，界面里加的词还在")
        return 0

    if args.action == "custom":
        custom, warns = load_custom(cfg.lexicon_custom)
        for warning in warns:
            print(f"[!] {warning}")
        if not custom:
            print(f"（{cfg.lexicon_custom} 还是空的；在界面「词库」里加，或手写这个文件）")
            return 0
        _print_table(
            ["id", "tier", "kind", "pattern", "weight"],
            [[e.id, e.tier, e.kind, e.pattern, f"{e.weight:g}"] for e in custom],
            [24, 10, 9, 26, 6],
        )
        print(f"\n共 {len(custom)} 条自定义（叠在内置词表上面）")
        return 0

    entries, warnings = load_for(cfg)
    if args.action == "check":
        if not cfg.lexicon_path.exists():
            print(f"[--] {cfg.lexicon_path.name} 不存在，当前用内置默认")
        for warning in warnings:
            print(f"[!] {warning}")
        harassment = sum(1 for e in entries if e.tier == "harassment")
        print(
            f"[ok] {len(entries)} 条可用"
            f"（harassment {harassment} / opinion {len(entries) - harassment}）"
        )
        return 0

    ordered = sorted(entries, key=lambda e: (e.tier, e.category, -e.weight))
    _print_table(
        ["tier", "category", "kind", "pattern", "weight"],
        [[e.tier, e.category, e.kind, e.pattern, f"{e.weight:g}"] for e in ordered],
        [10, 14, 9, 28, 6],
    )
    return 0


# ———————————————————————— stats ————————————————————————
def cmd_stats(args, cfg) -> int:
    with Store(cfg.db_path) as store:
        stats = store.stats()
    width = max(display_width(k) for k in stats)
    for key, value in stats.items():
        print(f"{pad(key, width)}  {value}")
    return 0


# ———————————————————————— 解析 ————————————————————————
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fuck-maggot",
        description="蛆除打辱：蛆虫扫地机 — 评论区的本地可复核清扫器（只读采集，动手前必须你确认）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "典型流程：\n"
            "  1. 油猴脚本自动把通知/回复送到本地（或「粘贴导入」）\n"
            "  2. 界面上勾选、批量拉黑\n"
            "  3. 隐藏/举报逐条走：打开推文，你点一下\n"
        ),
    )
    parser.add_argument("--root", default=None, help="项目根目录（默认当前目录）")
    parser.add_argument("--config", default=None, help="指定 config.toml")
    parser.add_argument("--version", action="version", version=f"fuck-maggot {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor", help="体检")
    p.add_argument("--online", action="store_true", help="真的发只读请求验证 ck")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("whoami", help="看自己的 user_id（本地读 cookie）和 handle")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("me", help="查看或设置自己的 handle（可多个小号，空格分开）")
    p.add_argument("handles", nargs="*", default=None)
    p.set_defaults(func=cmd_me)

    p = sub.add_parser("purge-self", help="删掉库里自己的发言（被误记成别人的那些）")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_purge_self)

    p = sub.add_parser("import", help="导入采集结果（- 表示从 stdin 读）")
    p.add_argument("path")
    p.add_argument("--kind", default=None, choices=["reply", "mention", "quote", "dm"])
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("classify", help="打分")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--all", action="store_true", help="连已判定的也重算")
    p.set_defaults(func=cmd_classify)

    p = sub.add_parser("review", help="看复核队列")
    p.add_argument("--min-score", type=float, default=None, dest="min_score")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--only", default="all", choices=["all", "block", "review", "ignore"])
    p.add_argument("--no-mask", action="store_true", help="不脱敏，显示敏感词原文")
    p.add_argument("--interactive", action="store_true")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("apply", help="执行拉黑（默认真执行，要 --yes）")
    p.add_argument("--action", required=True, choices=["block"])
    p.add_argument("--min-score", type=float, default=None, dest="min_score")
    p.add_argument("--ids", nargs="*", default=None, help="指定 handle 或 user_id")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--dry-run", action="store_true", help="只演练，不动账号")
    p.add_argument("--yes", action="store_true", help="确认执行")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("report", help="出报告")
    p.add_argument("--format", default="markdown", choices=["markdown", "jsonl", "blocklist"])
    p.add_argument("--min-score", type=float, default=None, dest="min_score")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--only", default="all", choices=["all", "block", "review", "ignore"])
    p.add_argument("--no-mask", action="store_true", help="不脱敏，报告里保留原文")
    p.add_argument("--out", default=None)
    p.add_argument("--stdout", action="store_true", help="顺便打到终端")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("gui", help="打开可视化界面（本地 127.0.0.1，会开浏览器）")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=None, help="默认读 config.toml 的 [bridge] port")
    p.add_argument("--no-browser", action="store_true", help="只起服务，不自动开浏览器")
    p.set_defaults(func=cmd_gui)

    p = sub.add_parser("desktop", help="桌面模式：托盘常驻 + 独立应用窗口（不给控制台）")
    p.add_argument("--no-window", action="store_true", help="只起服务和托盘，不自动开窗口")
    p.set_defaults(func=cmd_desktop)

    p = sub.add_parser("lexicon", help="词表 list / check / custom / reset")
    p.add_argument(
        "action", nargs="?", default="list", choices=["list", "check", "custom", "reset"]
    )
    p.set_defaults(func=cmd_lexicon)

    p = sub.add_parser("stats", help="台账统计")
    p.set_defaults(func=cmd_stats)

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_stdout()
    args = build_parser().parse_args(argv)
    cfg = load_config(args.root, args.config)
    try:
        return args.func(args, cfg) or 0
    except ActionRefused as exc:
        print(f"[拒绝] {exc}", file=sys.stderr)
        return 2
    except CapabilityError as exc:
        print(f"[接口不可用] {exc}", file=sys.stderr)
        return 3
    except AuthError as exc:
        print(f"[认证失败] {exc}", file=sys.stderr)
        return 4
    except RateLimited as exc:
        print(f"[限速] {exc}", file=sys.stderr)
        return 5
    except XError as exc:
        print(f"[X 错误] {exc}", file=sys.stderr)
        return 6
    except KeyboardInterrupt:
        print("\n中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
