"""B 站扫码登录（TV 端流程，产出 biliup 兼容的 cookies.json）。

网页扫码拿不到 access_token，biliup 的 Rust CLI 会报
`missing field access_token`；TV 端登录会同时返回 cookie_info 与 token_info。
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
from pathlib import Path

import requests

APPKEY = "4409e2ce8ffd12b8"
APPSEC = "59b43e04ad6965f34319062b478f83dd"
AUTH_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code"
POLL_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}

STATUS_TEXT = {
    0: "登录成功",
    86038: "二维码已过期，正在刷新…",
    86090: "已扫码，请在手机上确认",
    86101: "等待扫码",
    86039: "等待扫码（扫完请在手机上点确认）",
}


class LoginError(RuntimeError):
    pass


def _sign(params: dict) -> str:
    query = urllib.parse.urlencode(params)
    return hashlib.md5((query + APPSEC).encode()).hexdigest()


class BiliLogin:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.auth_code = ""
        self.url = ""
        self.data: dict = {}

    def generate(self) -> str:
        params = {"appkey": APPKEY, "local_id": "0", "ts": int(time.time())}
        params["sign"] = _sign(params)
        r = self.session.post(AUTH_URL, data=params, timeout=15)
        body = r.json()
        if body.get("code") != 0:
            raise LoginError(f"获取二维码失败：{body.get('message')}")
        data = body.get("data") or {}
        self.auth_code = data.get("auth_code", "")
        self.url = data.get("url", "")
        if not self.auth_code:
            raise LoginError("接口没有返回 auth_code")
        return self.url

    def poll(self) -> tuple[int, str]:
        params = {"appkey": APPKEY, "auth_code": self.auth_code,
                  "local_id": "0", "ts": int(time.time())}
        params["sign"] = _sign(params)
        r = self.session.post(POLL_URL, data=params, timeout=15)
        body = r.json()
        code = int(body.get("code", -1))
        message = str(body.get("message") or "")
        if code != 0:
            # TV 端接口把「未扫码/已扫码/过期」直接放在顶层 code
            return code, STATUS_TEXT.get(code, message or "未知状态")
        data = body.get("data") or {}
        inner = int(data.get("code", 0))
        if inner != 0:
            return inner, str(data.get("message") or STATUS_TEXT.get(inner, "未知状态"))
        if code == 0:
            self.data = data
            # 合并 Set-Cookie，保证 SESSDATA 等也在
            cookies = {c.name: c.value for c in r.cookies}
            if cookies:
                info = self.data.setdefault("cookie_info", {})
                existing = {c.get("name") for c in info.get("cookies", [])}
                for name, value in cookies.items():
                    if name not in existing:
                        info.setdefault("cookies", []).append({"name": name, "value": value})
        return code, str(data.get("message") or STATUS_TEXT.get(code, "未知状态"))

    def cookies(self) -> dict:
        info = (self.data.get("cookie_info") or {}).get("cookies") or []
        return {c.get("name"): c.get("value") for c in info}

    def save(self, path: Path) -> Path:
        if not self.data or "access_token" not in self.data:
            raise LoginError("登录数据不完整，缺少 access_token")
        path.parent.mkdir(parents=True, exist_ok=True)
        # 覆盖前先备份旧账号，防止换号后回不去
        if path.is_file():
            try:
                import shutil
                import time as _t
                bak = path.with_name(f"cookies.{_t.strftime('%Y%m%d-%H%M%S')}.bak.json")
                shutil.copy2(path, bak)
                old = sorted(path.parent.glob("cookies.*.bak.json"))[:-3]
                for f in old:
                    f.unlink(missing_ok=True)
            except OSError:
                pass
        path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        return path
