"""
Перевірка, чи жива сесія Pinterest-акаунта.

Запит до UserSettingsResource повертає дані користувача лише залогіненому клієнту,
а з мертвими cookies — 401 «Authentication failed». Мережеві збої, 429, 5xx та інші
незрозумілі відповіді — це UNKNOWN: через них акаунт вимикати не можна.
"""
import json
import random
import time
from enum import Enum
from urllib.parse import quote

import requests
from loguru import logger

from .cookies import normalize_cookies, has_session_cookie

CHECK_URL = "https://www.pinterest.com/resource/UserSettingsResource/get/"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


class SessionState(str, Enum):
    ALIVE = "alive"
    DEAD = "dead"
    UNKNOWN = "unknown"


def _proxy_url(proxy) -> str | None:
    if not proxy or not proxy.host or not proxy.port:
        return None
    credentials = ""
    if proxy.username:
        credentials = f"{quote(proxy.username, safe='')}:{quote(proxy.password or '', safe='')}@"
    return f"http://{credentials}{proxy.host}:{proxy.port}"


def check_session(account, timeout: int = 20, attempts: int = 2) -> SessionState:
    try:
        cookies = normalize_cookies(account.cookies)
    except Exception:
        cookies = []
    if not has_session_cookie(cookies):
        logger.warning(f"[SESSION] Account {account.id}: no session cookie")
        return SessionState.DEAD

    session = requests.Session()
    session.headers.update({
        "User-Agent": account.user_agent or DEFAULT_USER_AGENT,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "en-US,en;q=0.9",
        "X-Requested-With": "XMLHttpRequest",
        "X-Pinterest-AppState": "active",
        "X-Pinterest-PWS-Handler": "www/index.js",
    })
    for c in cookies:
        session.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
    proxy_url = _proxy_url(account.proxy)
    if proxy_url:
        session.proxies.update({"http": proxy_url, "https": proxy_url})

    params = {"source_url": "/settings/", "data": json.dumps({"options": {}, "context": {}})}

    for attempt in range(1, attempts + 1):
        try:
            response = session.get(CHECK_URL, params=params, timeout=timeout)
        except requests.RequestException as e:
            logger.warning(f"[SESSION] Account {account.id}: request failed (attempt {attempt}): {e}")
            continue

        try:
            body = response.json()
        except ValueError:
            body = {}
        resource = body.get("resource_response") or {}
        data = resource.get("data")
        authenticated = (body.get("client_context") or {}).get("is_authenticated")

        if response.status_code == 200 and isinstance(data, dict) and data.get("username"):
            logger.info(f"[SESSION] Account {account.id}: alive (@{data['username']})")
            return SessionState.ALIVE

        if response.status_code == 401 or (response.status_code == 200 and authenticated is False):
            logger.warning(f"[SESSION] Account {account.id}: session is dead ({response.status_code})")
            return SessionState.DEAD

        logger.warning(
            f"[SESSION] Account {account.id}: unclear response {response.status_code} "
            f"(attempt {attempt}): {response.text[:200]}"
        )
        if attempt < attempts:
            time.sleep(random.uniform(2, 4))

    return SessionState.UNKNOWN
