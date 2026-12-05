"""網頁版的密碼登入（放到雲端或讓手機連線時使用）。

- 密碼來自環境變數 TXCHART_PASSWORD，只存在主機上；富果金鑰也只在主機上，瀏覽器永遠拿不到。
- 登入成功後發一個 HttpOnly cookie（由密碼推導的 HMAC，不含密碼本身），一年內免再輸入；
  換密碼後舊 cookie 自動失效。
- 這台電腦自己開的看盤視窗（直接連 127.0.0.1、沒有經過任何轉送）不需登入；
  經過 Cloudflare Tunnel、Tailscale 等轉送進來的連線會帶轉送標頭，一律要登入。
- 密碼錯誤一律延遲回應，且同時只處理一個錯誤嘗試，讓暴力猜密碼變得很慢。
"""

from __future__ import annotations

import hashlib
import hmac
import html
import threading
import time

COOKIE = "txchart_auth"
COOKIE_MAX_AGE = 365 * 24 * 3600
FAIL_DELAY = 1.5

# 不需登入即可取得：登入頁本身、健康檢查，以及瀏覽器「加到主畫面」時不帶 cookie 抓的檔案
PUBLIC_PATHS = {
    "/login",
    "/healthz",
    "/manifest.webmanifest",
    "/sw.js",
    "/icons/icon-192.png",
    "/icons/icon-512.png",
    "/icons/apple-touch-icon.png",
}


LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
PROXY_HEADERS = ("Cf-Connecting-Ip", "X-Forwarded-For", "X-Forwarded-Proto", "X-Real-Ip", "Forwarded",
                 "Tailscale-User-Login")


def is_direct_local(client_ip: str, headers) -> bool:
    """本機直接連線（不是經由通道或反向代理轉送）。"""
    return client_ip in LOOPBACK and not any(headers.get(h) for h in PROXY_HEADERS)


class Auth:
    def __init__(self, password: str | None):
        self.password = password or ""
        self._fail_lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.password)

    def token(self) -> str:
        return hmac.new(self.password.encode(), b"txchart-session-v1", hashlib.sha256).hexdigest()

    def check_cookie(self, cookie_header: str | None) -> bool:
        if not self.enabled:
            return True
        for part in (cookie_header or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE and hmac.compare_digest(value, self.token()):
                return True
        return False

    def check_password(self, attempt: str) -> bool:
        if hmac.compare_digest(attempt.encode(), self.password.encode()):
            return True
        with self._fail_lock:  # 錯誤嘗試排隊、每次延遲
            time.sleep(FAIL_DELAY)
        return False

    def set_cookie_header(self, secure: bool) -> str:
        attrs = [f"{COOKIE}={self.token()}", "Path=/", f"Max-Age={COOKIE_MAX_AGE}", "HttpOnly", "SameSite=Lax"]
        if secure:
            attrs.append("Secure")
        return "; ".join(attrs)


def login_page(error: str = "") -> bytes:
    msg = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#151a21">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
<title>台指期看盤・登入</title>
<style>
  body {{ margin:0; min-height:100dvh; display:grid; place-items:center; background:#0e1116; color:#d6dde6;
         font:16px/1.5 "PingFang TC","Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif; }}
  form {{ width:min(320px,88vw); display:grid; gap:12px; }}
  h1 {{ font-size:20px; margin:0 0 4px; }}
  input {{ font:inherit; padding:12px; border-radius:8px; border:1px solid #2b3440; background:#151a21; color:#d6dde6; }}
  button {{ font:inherit; padding:12px; border-radius:8px; border:0; background:#4c8dff; color:#fff; font-weight:600; }}
  .err {{ color:#e5484d; margin:0; }}
  .note {{ color:#7d8794; font-size:13px; margin:0; }}
</style></head>
<body><form method="post" action="/login">
  <h1>台指期看盤</h1>
  {msg}
  <input type="password" name="password" placeholder="密碼" autocomplete="current-password" autofocus required>
  <button type="submit">登入</button>
  <p class="note">登入一次後這支手機會記住一年。</p>
</form></body></html>""".encode()
