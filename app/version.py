"""版本号与 GitHub 更新检查。"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

APP_VERSION = "1.0.0"
UPDATE_REPO = "yb13887/youye-clip"
RELEASES_URL = f"https://github.com/{UPDATE_REPO}/releases"
REPO_URL = f"https://github.com/{UPDATE_REPO}"


def _parse(text: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(x) for x in nums[:4]) if nums else ()


def newer(latest: str, current: str) -> bool:
    a, b = _parse(latest), _parse(current)
    return bool(a) and a > b


@dataclass
class UpdateInfo:
    current: str
    latest: str
    has_new: bool
    url: str
    error: str = ""


def _fetch_latest(timeout: float = 12.0) -> str:
    ua = {"User-Agent": "liveclip-desktop"}
    # 1) Releases（如果作者打了 tag）
    try:
        r = httpx.get(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
                      headers=ua, timeout=timeout)
        if r.status_code == 200:
            tag = str((r.json() or {}).get("tag_name") or "").strip()
            if _parse(tag):
                return tag
    except Exception:  # noqa: BLE001
        pass
    # 2) 仓库根目录的 VERSION 文件（走 API，raw 在某些网络下会被 reset）
    r = httpx.get(f"https://api.github.com/repos/{UPDATE_REPO}/contents/VERSION",
                  headers=ua, timeout=timeout)
    if r.status_code == 200:
        import base64
        data = r.json() or {}
        if data.get("content"):
            return base64.b64decode(data["content"]).decode("utf-8", errors="replace").strip()
    # 3) raw
    r = httpx.get(f"https://raw.githubusercontent.com/{UPDATE_REPO}/main/VERSION",
                  headers=ua, timeout=timeout, follow_redirects=True)
    if r.status_code == 200 and r.text.strip():
        return r.text.strip().splitlines()[0].strip()
    raise RuntimeError(f"读取版本信息失败 HTTP {r.status_code}")


def check(current: str = APP_VERSION) -> UpdateInfo:
    try:
        latest = _fetch_latest()
    except Exception as exc:  # noqa: BLE001
        return UpdateInfo(current, "", False, REPO_URL, str(exc))
    return UpdateInfo(current, latest, newer(latest, current),
                      RELEASES_URL if newer(latest, current) else REPO_URL)
