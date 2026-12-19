"""选题画像：按账号/内容类型调整候选打分与标题风格。"""
from __future__ import annotations

DEFAULT_PROFILE = {
    "name": "VTuber 切片",
    "preferred_seconds": [20, 150],
    "types": {
        "整活": 1.0, "对线": 0.95, "事故": 0.9,
        "吐槽": 0.8, "连麦": 0.75, "唱歌": 0.6, "游戏": 0.45,
    },
    "hook_keywords": ["不要", "真的", "居然", "凭什么", "给我", "不许", "再说一遍", "你再说"],
    "avoid": ["感谢", "拜拜", "下播", "循环", "广告", "抽奖"],
}

PRESETS = {
    "VTuber 切片": DEFAULT_PROFILE,
    "游戏区": {
        "name": "游戏区",
        "preferred_seconds": [30, 240],
        "types": {"操作": 1.0, "翻车": 0.95, "解说": 0.8, "整活": 0.85, "复盘": 0.6},
        "hook_keywords": ["这波", "完了", "翻了", "硬打", "不可能", "别啊"],
        "avoid": ["加载", "排队", "广告"],
    },
    "唱歌/生活": {
        "name": "唱歌/生活",
        "preferred_seconds": [45, 210],
        "types": {"唱歌": 1.0, "聊天": 0.8, "翻车": 0.9, "整活": 0.85},
        "hook_keywords": ["好听", "再来一遍", "破音", "你怎么", "我唱"],
        "avoid": ["感谢", "下播", "广告"],
    },
}


def normalize(profile: dict | None) -> dict:
    base = dict(DEFAULT_PROFILE)
    if profile:
        base.update({k: v for k, v in profile.items() if v not in (None, "", [])})
    base["name"] = str(base.get("name") or "未命名")
    lo, hi = base.get("preferred_seconds") or [20, 150]
    try:
        lo, hi = int(lo), int(hi)
    except (TypeError, ValueError):
        lo, hi = 20, 150
    base["preferred_seconds"] = [max(5, min(lo, hi)), max(lo, hi)]
    types = base.get("types") or {}
    base["types"] = {str(k): float(v) for k, v in types.items()} or dict(DEFAULT_PROFILE["types"])
    base["hook_keywords"] = [str(w) for w in (base.get("hook_keywords") or []) if str(w).strip()]
    base["avoid"] = [str(w) for w in (base.get("avoid") or []) if str(w).strip()]
    return base


def load(cfg) -> list[dict]:
    raw = cfg.get("profiles") or []
    if not raw:
        raw = [DEFAULT_PROFILE]
    return [normalize(p) for p in raw]


def active(cfg) -> dict:
    profiles = load(cfg)
    want = str(cfg.get("active_profile") or "")
    for p in profiles:
        if p["name"] == want:
            return p
    return profiles[0]


def save(cfg, profiles: list[dict], active_name: str) -> None:
    cfg.set("profiles", [normalize(p) for p in profiles])
    cfg.set("active_profile", active_name)
    cfg.save()


def duration_fit(seconds: float, profile: dict) -> float:
    lo, hi = profile["preferred_seconds"]
    if seconds <= 0:
        return 0.0
    if lo <= seconds <= hi:
        return 1.0
    if seconds < lo:
        return max(0.0, seconds / lo * 0.8)
    return max(0.0, 1.0 - (seconds - hi) / max(1.0, hi))


def type_weight(kind: str, profile: dict) -> float:
    types = profile["types"]
    if kind in types:
        return float(types[kind])
    return 0.4


def rank(cand: dict, profile: dict) -> float:
    """金句 40% + 情绪 25% + 弹幕 20% + 类型 10% + 时长 5%（时长只做微调，完整度优先）。"""
    hook = float(cand.get("hook_score") or cand.get("score") or 5) / 10.0
    emotion = min(1.0, float(cand.get("peak") or 0) / 3.0)
    danmaku = min(1.0, float(cand.get("mass") or 0) / 5.0)
    kind = str(cand.get("hook_type") or "")
    tw = type_weight(kind, profile)
    fit = duration_fit(float(cand.get("duration") or 0), profile)
    text = f"{cand.get('quote') or ''} {cand.get('title') or ''} {cand.get('transcript') or ''}"
    hits = [p for p in (profile.get("avoid") or []) if p and p in text]
    penalty = min(0.35, 0.12 * len(hits))
    liked = [p for p in (profile.get("liked") or []) if p and p in text]
    bonus = min(0.18, 0.07 * len(liked))
    return round(min(1.0, max(0.0, 0.40 * hook + 0.25 * emotion + 0.20 * danmaku
                                + 0.10 * tw + 0.05 * fit - penalty + bonus)), 3)
