"""多账号管理：每个账号一份 biliup 兼容的 cookies 文件。"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS_DIR = ROOT / "accounts"
DEFAULT_FILE = ROOT / "cookies.json"


def _safe(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "_", str(name)).strip() or "account"
    return name[:40]


def ensure_dir() -> Path:
    ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)
    return ACCOUNTS_DIR


def list_accounts(cfg) -> list[dict]:
    """返回 [{name, file}]，文件不存在时自动剔除。"""
    out = []
    for item in list(cfg.get("accounts") or []):
        name = str(item.get("name") or "")
        file = str(item.get("file") or "")
        if name and file and Path(file).is_file():
            out.append({"name": name, "file": file})
    return out


def save_accounts(cfg, items: list[dict], active: str | None = None) -> None:
    cfg.set("accounts", items)
    if active:
        cfg.set("active_account", active)
    cfg.save()


def register(cfg, source: Path, name: str) -> dict:
    """把登录得到的 cookies 文件注册成账号（同名覆盖）。"""
    ensure_dir()
    target = ACCOUNTS_DIR / f"{_safe(name)}.json"
    shutil.copy2(source, target)
    items = list_accounts(cfg)
    items = [i for i in items if i["name"] != name]
    items.append({"name": name, "file": str(target)})
    save_accounts(cfg, items, name)
    return {"name": name, "file": str(target)}


def ensure_default(cfg) -> None:
    """没有账号时，把根目录 cookies.json 收编成一个账号。"""
    items = list_accounts(cfg)
    if items or not DEFAULT_FILE.is_file():
        return
    try:
        data = json.loads(DEFAULT_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    name = "账号1"
    try:
        import httpx
        jar = {c["name"]: c["value"] for c in
               (data.get("cookie_info") or {}).get("cookies", [])}
        nav = httpx.get("https://api.bilibili.com/x/web-interface/nav", cookies=jar,
                        headers={"User-Agent": "Mozilla/5.0"}, timeout=8).json()
        name = str((nav.get("data") or {}).get("uname") or name)
    except Exception:  # noqa: BLE001
        nid = str((data.get("token_info") or {}).get("mid") or "")
        if nid:
            name = f"UID{nid}"
    register(cfg, DEFAULT_FILE, name)


def active_account(cfg) -> dict | None:
    items = list_accounts(cfg)
    if not items:
        return None
    want = str(cfg.get("active_account") or "")
    for item in items:
        if item["name"] == want:
            return item
    return items[0]


def by_name(cfg, name: str) -> dict | None:
    for item in list_accounts(cfg):
        if item["name"] == name:
            return item
    return None


def next_account(cfg, current: str | None) -> dict | None:
    """限流时换下一个账号。"""
    items = list_accounts(cfg)
    if len(items) <= 1:
        return None
    names = [i["name"] for i in items]
    if current in names:
        return items[(names.index(current) + 1) % len(items)]
    return items[0]


def score_of(clip: dict) -> float:
    rank = clip.get("rank")
    if rank is not None:
        return float(rank) * 10
    return float(clip.get("score") or 0)


def resolve_for_clip(cfg, clip: dict) -> tuple[dict | None, bool]:
    """返回 (账号, 是否锁定)。

    锁定表示这条切片必须发到这个账号：单独指定了账号，或命中评分规则。
    锁定后限流也不会换号，避免低分切片被塞进高分专用号。
    """
    pub = clip.get("publish") or {}
    if pub.get("account"):
        hit = by_name(cfg, str(pub["account"]))
        if hit:
            return hit, True
    threshold = float(cfg.get("score_account_threshold") or 0)
    score_name = str(cfg.get("score_account") or "")
    if threshold > 0 and score_name:
        hit = by_name(cfg, score_name)
        if hit and score_of(clip) >= threshold:
            return hit, True
    return active_account(cfg), False


def reserved_name(cfg) -> str:
    """被评分规则占用的账号，普通切片不要挤进去。"""
    if float(cfg.get("score_account_threshold") or 0) > 0:
        return str(cfg.get("score_account") or "")
    return ""


def next_account(cfg, current: str | None, clip: dict | None = None) -> dict | None:
    """限流时换号：跳过被评分规则占用的账号；命中规则的切片不换号。"""
    _acc, locked = resolve_for_clip(cfg, clip or {})
    if locked:
        return None
    reserved = reserved_name(cfg)
    items = [i for i in list_accounts(cfg) if i["name"] != reserved]
    if len(items) <= 1:
        return None
    names = [i["name"] for i in items]
    if current in names:
        return items[(names.index(current) + 1) % len(names)]
    return items[0]
