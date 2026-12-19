"""从 UP 主页抓播放最高的 200 个视频，生成画像并覆盖现有配置。"""
from __future__ import annotations

import hashlib
import json
import statistics
import sys
import time
import urllib.parse
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(r"D:\dsh-install\liveclip-desktop")
sys.path.insert(0, str(ROOT))
from app import profile as prof  # noqa: E402
from app.store import Config  # noqa: E402

MID = 487332423
TYPES = ["整活", "对线", "事故", "吐槽", "连麦", "唱歌", "游戏", "其他"]
MIXIN_TAB = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
             33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
             26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
             20, 34, 44, 52]


def session() -> httpx.Client:
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
        "Referer": f"https://space.bilibili.com/{MID}/video",
        "Origin": "https://space.bilibili.com",
    }
    c = httpx.Client(headers=headers, timeout=25)
    data = json.loads((ROOT / "cookies.json").read_text(encoding="utf-8"))
    for ck in (data.get("cookie_info") or {}).get("cookies", []):
        c.cookies.set(ck["name"], ck["value"], domain=".bilibili.com")
    return c


def wbi_key(c: httpx.Client) -> str:
    nav = c.get("https://api.bilibili.com/x/web-interface/nav").json()
    img = nav["data"]["wbi_img"]["img_url"].rsplit("/", 1)[1].split(".")[0]
    sub = nav["data"]["wbi_img"]["sub_url"].rsplit("/", 1)[1].split(".")[0]
    raw = img + sub
    return "".join(raw[i] for i in MIXIN_TAB)[:32]


def signed(params: dict, mixin: str) -> str:
    params = dict(params, wts=int(time.time()))
    items = sorted((k, "".join(ch for ch in str(v) if ch not in "!'()*")) for k, v in params.items())
    query = urllib.parse.urlencode(items)
    params["w_rid"] = hashlib.md5((query + mixin).encode()).hexdigest()
    return urllib.parse.urlencode(sorted(params.items()))


def fetch(c: httpx.Client, mixin: str, want: int = 200) -> list[dict]:
    out: list[dict] = []
    for pn in range(1, 6):
        params = {"mid": MID, "ps": 50, "pn": pn, "order": "click", "platform": "web",
                  "web_location": 1550101, "dm_img_list": "[]", "dm_img_str": "V2ViR0wgMS4w",
                  "dm_cover_img_str": "QU5HTEUgKE5WSURJQSwgTlZJRElBIEdlRm9yY2UgUlRYIDMwNzAg",
                  "dm_img_inter": '{"ds":[],"wh":[0,0,0],"of":[0,0,0]}'}
        r = c.get(f"https://api.bilibili.com/x/space/wbi/arc/search?{signed(params, mixin)}").json()
        if r.get("code") != 0:
            print("ERR", r.get("code"), r.get("message"))
            break
        vlist = r["data"]["list"]["vlist"]
        if not vlist:
            break
        out.extend(vlist)
        if len(out) >= want:
            break
        time.sleep(0.6)
    return out[:want]


def to_seconds(text: str | int | None) -> int:
    if isinstance(text, int):
        return text
    if not text:
        return 0
    try:
        parts = [int(p) for p in str(text).split(":")]
    except ValueError:
        return 0
    sec = 0
    for p in parts:
        sec = sec * 60 + p
    return sec


def classify(cfg: Config, titles: list[str]) -> list[str]:
    import httpx as hx
    out: list[str] = []
    batch = 40
    for i in range(0, len(titles), batch):
        part = titles[i:i + batch]
        numbered = "\n".join(f"{j + 1}. {t}" for j, t in enumerate(part))
        prompt = (f"下面是一批 B 站视频标题，请为每个标题判断内容类型，只能从这些里选：{('、'.join(TYPES))}。\n"
                  f"判断不了就选「其他」。\n\n{numbered}\n\n"
                  '只输出 JSON：{"types":["整活","对线",...]}，数量必须和标题数一致。')
        payload = {"model": str(cfg.get("llm_model")), "messages": [
            {"role": "system", "content": "你是内容分类器，只输出 JSON。"},
            {"role": "user", "content": prompt}],
            "temperature": 0, "response_format": {"type": "json_object"}}
        r = hx.post(f"{str(cfg.get('llm_base_url')).rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
                    json=payload, timeout=120)
        data = r.json()
        text = data["choices"][0]["message"]["content"]
        got = json.loads(text).get("types") or []
        got = [str(x) for x in got]
        got += ["其他"] * (len(part) - len(got))
        out.extend(got[:len(part)])
        print(f"  分类 {i + len(part)}/{len(titles)}")
    return out


def main() -> None:
    cfg = Config()
    c = session()
    mixin = wbi_key(c)
    vids = fetch(c, mixin, 200)
    print("MARK videos:", len(vids))
    rows = [{"title": v["title"], "dur": to_seconds(v.get("length")), "play": v.get("play") or 0}
            for v in vids]
    rows = [r for r in rows if r["dur"] > 0]
    rows.sort(key=lambda r: r["play"], reverse=True)

    kinds = classify(cfg, [r["title"] for r in rows])
    for r, k in zip(rows, kinds):
        r["kind"] = k

    durs = [r["dur"] for r in rows]
    q = statistics.quantiles(durs, n=4)
    top40 = rows[:40]
    q40 = statistics.quantiles([r["dur"] for r in top40], n=4)
    lo, hi = int(q40[0]), int(q40[2])

    by_kind: dict[str, list[dict]] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    eff: dict[str, float] = {}
    for k, items in by_kind.items():
        eff[k] = statistics.median(r["play"] / max(1, r["dur"]) * 60 for r in items)
    top_eff = max(eff.values()) if eff else 1.0
    weights: dict[str, float] = {}
    for k, items in by_kind.items():
        norm = eff[k] / top_eff
        n = len(items)
        shrink = min(1.0, n / 8.0)
        w = 0.5 + (norm - 0.5) * shrink
        weights[k] = round(max(0.2, min(1.0, w)), 2)
    weights.pop("其他", None)
    weights = dict(sorted(weights.items(), key=lambda kv: -kv[1]))

    words = Counter()
    for r in rows:
        for w in r["title"].replace("，", " ").replace("？", " ").replace("！", " ").split():
            if 2 <= len(w) <= 5:
                words[w] += 1

    name = f"VTuber 切片（{MID} 前200）"
    profile = prof.normalize({
        "name": name,
        "preferred_seconds": [max(10, lo), hi],
        "types": weights,
        "hook_keywords": [w for w, _ in words.most_common(10)],
        "avoid": ["感谢", "拜拜", "下播", "循环", "广告", "抽奖"],
    })

    backup = ROOT / "docs" / "profile-before-import.json"
    backup.write_text(json.dumps(prof.load(cfg), ensure_ascii=False, indent=1), encoding="utf-8")
    prof.save(cfg, [profile], name)

    out = ROOT / "runs" / "up_profile"
    out.mkdir(parents=True, exist_ok=True)
    (out / "derived-profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=1),
                                              encoding="utf-8")
    (out / "top200.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    print("MARK duration p25/median/p75:", [int(x) for x in q], "top40:", [int(x) for x in q40])
    print("MARK weights:", weights)
    print("MARK kinds:", {k: len(v) for k, v in sorted(by_kind.items(), key=lambda kv: -len(kv[1]))})
    print("MARK profile:", json.dumps(profile, ensure_ascii=False))


if __name__ == "__main__":
    main()
