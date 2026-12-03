"""配置加载：config.toml → 冻结的 Config 对象。"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from .util import ensure_dir

DEFAULT_CONFIG: dict[str, Any] = {
    "general": {
        "data_dir": "data",
        "lexicon": "lexicon.toml",
        "lexicon_custom": "lexicon.custom.toml",
        "cookies": "secrets/cookies.json",
        "timezone": "Asia/Shanghai",
    },
    "fetch": {"lookback_days": 7, "max_items": 500},
    "bridge": {"token": "maggot-local", "port": 8765},
    "rules": {"min_score_review": 2.0, "min_score_block": 6.0, "require_confirmation": True},
    "actions": {
        "allow_mute": False,
        "allow_block": True,
        "allow_report": False,
        "dry_run": False,
        "rate_limit_seconds": 2.0,
        "daily_cap": 40,
    },
    "weights": {
        "lexicon": 1.0,
        "repeat": 1.8,
        "bot": 0.9,
        "multi_category": 1.2,
        "dogwhistle": 2.0,
        "dogwhistle_aggressive": 5.5,
        "aggression_gate": 1.5,
        "opinion": 0.7,
    },
    # 大模型（OpenAI 兼容接口）。默认关着，key 存在 secrets/llm.json，
    # 界面上填的会覆盖这里的默认值。
    "llm": {
        "enabled": False,
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "timeout": 40,
        "temperature": 0.7,
        "max_tokens": 500,
        "auto_per_ingest": 20,
    },
}


@dataclass(frozen=True)
class Rules:
    min_score_review: float = 2.0
    min_score_block: float = 6.0
    require_confirmation: bool = True


@dataclass(frozen=True)
class Actions:
    allow_mute: bool = False
    allow_block: bool = True
    allow_report: bool = False
    dry_run: bool = False
    rate_limit_seconds: float = 2.0
    daily_cap: int = 40


@dataclass(frozen=True)
class Llm:
    """大模型（OpenAI 兼容：/chat/completions）。"""

    enabled: bool = False
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    timeout: float = 40.0
    temperature: float = 0.7
    max_tokens: int = 500
    auto_per_ingest: int = 20

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.api_key and self.base_url and self.model)


@dataclass(frozen=True)
class Config:
    root: Path
    data_dir: Path
    db_path: Path
    cookies_path: Path
    lexicon_path: Path
    lexicon_custom: Path = Path("lexicon.custom.toml")
    timezone: str = "Asia/Shanghai"

    def cookies_path_for(self, platform: str = "x") -> Path:
        """每个平台一个 cookie 文件。推特沿用原来的 cookies.json（不动老用户）。"""
        if platform and platform != "x":
            return self.cookies_path.with_name(f"cookies_{platform}.json")
        return self.cookies_path
    lookback_days: int = 7
    max_items: int = 500
    rules: Rules = field(default_factory=Rules)
    actions: Actions = field(default_factory=Actions)
    llm: Llm = field(default_factory=Llm)
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_CONFIG["weights"]))
    bridge_token: str = "maggot-local"
    bridge_port: int = 8765
    source_path: Path | None = None

    # —— 便捷访问 ——
    @property
    def dry_run(self) -> bool:
        return self.actions.dry_run

    def weight(self, key: str, default: float = 1.0) -> float:
        try:
            return float(self.weights.get(key, default))
        except (TypeError, ValueError):
            return default

    def with_actions(self, **changes: Any) -> "Config":
        return replace(self, actions=replace(self.actions, **changes))

    def summary(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "data_dir": str(self.data_dir),
            "db_path": str(self.db_path),
            "cookies_path": str(self.cookies_path),
            "lexicon_path": str(self.lexicon_path),
            "rules": asdict(self.rules),
            "actions": asdict(self.actions),
            "weights": dict(self.weights),
        }


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_toml(path: Path) -> dict:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    # 记事本 / PowerShell 存的 UTF-8 可能带 BOM，tomllib 不认，先剥掉
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise SystemExit(f"[!] 配置文件不是 UTF-8：{path}\n    {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"[!] 配置文件不是合法 TOML：{path}\n    {exc}") from exc


def load_config(root: str | Path | None = None, config_path: str | Path | None = None) -> Config:
    root_path = Path(root or Path.cwd()).resolve()
    cfg_path = Path(config_path) if config_path else root_path / "config.toml"
    raw = _deep_merge(DEFAULT_CONFIG, _read_toml(Path(cfg_path)))

    general = raw.get("general", {})
    fetch = raw.get("fetch", {})
    bridge = raw.get("bridge", {})
    rules_raw = raw.get("rules", {})
    actions_raw = raw.get("actions", {})

    data_dir = (root_path / str(general.get("data_dir", "data"))).resolve()
    ensure_dir(data_dir)

    rules = Rules(
        min_score_review=float(rules_raw.get("min_score_review", 2.0)),
        min_score_block=float(rules_raw.get("min_score_block", 6.0)),
        require_confirmation=bool(rules_raw.get("require_confirmation", True)),
    )
    # 兜底：判定为「可拉黑」的门槛必须高于「进队列」的门槛，否则配置写反会静默出事故
    if rules.min_score_block < rules.min_score_review:
        raise SystemExit(
            f"[!] min_score_block({rules.min_score_block}) 不能低于 "
            f"min_score_review({rules.min_score_review})"
        )

    actions = Actions(
        allow_mute=bool(actions_raw.get("allow_mute", True)),
        allow_block=bool(actions_raw.get("allow_block", True)),
        allow_report=bool(actions_raw.get("allow_report", False)),
        dry_run=bool(actions_raw.get("dry_run", True)),
        rate_limit_seconds=max(0.0, float(actions_raw.get("rate_limit_seconds", 6.0))),
        daily_cap=max(0, int(actions_raw.get("daily_cap", 40))),
    )

    # 大模型：config.toml 的 [llm] 是默认值，secrets/llm.json（界面里填的）覆盖它
    llm_raw = dict(raw.get("llm", {}))
    try:
        from .llm import load_saved as _load_llm_saved

        saved = _load_llm_saved(root_path)
    except Exception:  # noqa: BLE001 - 读不到就当没配
        saved = {}
    if isinstance(saved, dict) and saved:
        llm_raw.update(saved)
    llm = Llm(
        enabled=bool(llm_raw.get("enabled", False)),
        base_url=str(llm_raw.get("base_url") or "https://api.deepseek.com/v1").rstrip("/"),
        api_key=str(llm_raw.get("api_key") or ""),
        model=str(llm_raw.get("model") or "deepseek-chat"),
        timeout=float(llm_raw.get("timeout", 40) or 40),
        temperature=float(llm_raw.get("temperature", 0.7) or 0.7),
        max_tokens=max(64, int(llm_raw.get("max_tokens", 500) or 500)),
        auto_per_ingest=max(0, int(llm_raw.get("auto_per_ingest", 20) or 0)),
    )

    return Config(
        root=root_path,
        data_dir=data_dir,
        db_path=data_dir / "maggot.db",
        cookies_path=(root_path / str(general.get("cookies", "secrets/cookies.json"))).resolve(),
        lexicon_path=(root_path / str(general.get("lexicon", "lexicon.toml"))).resolve(),
        lexicon_custom=(
            root_path / str(general.get("lexicon_custom", "lexicon.custom.toml"))
        ).resolve(),
        timezone=str(general.get("timezone", "Asia/Shanghai")),
        lookback_days=int(fetch.get("lookback_days", 7)),
        max_items=int(fetch.get("max_items", 500)),
        rules=rules,
        actions=actions,
        llm=llm,
        weights={k: float(v) for k, v in raw.get("weights", {}).items()},
        bridge_token=str(bridge.get("token", "maggot-local")),
        bridge_port=int(bridge.get("port", 8765)),
        source_path=Path(cfg_path) if Path(cfg_path).exists() else None,
    )
