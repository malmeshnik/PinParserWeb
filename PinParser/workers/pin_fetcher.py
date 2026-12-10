import random
import time
from typing import Optional
from urllib.parse import quote

import requests
from loguru import logger
from requests import Response

from apps.parser.services.pin_parser import PinParser

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:118.0) "
    "Gecko/20100101 Firefox/118.0",
]

class PinFetcher:
    def __init__(
        self,
        account,
        task=None,
        timeout: int = 20,
        max_retries: int = 2,
        delay_range: tuple[float, float] = (1.0, 3.0),
    ):
        self.account = account
        self.task = task
        self.timeout = timeout
        self.max_retries = max_retries
        self.delay_range = delay_range
        self.session = requests.Session()
        self._prepare_session()

    def fetch(self, pin_url: str) -> Optional[str]:
        for attempt in range(1, self.max_retries + 1):
            try:

                response = self.session.get(
                    pin_url,
                    timeout=self.timeout,
                    allow_redirects=True,
                )

                if self._is_valid_response(response):
                    return response.text

                if response.status_code in (200, 403, 429):
                    self._rotate_everything()

                logger.warning(
                    f"[PIN FETCH] Unusable pin response "
                    f"{response.status_code} | {pin_url}"
                )

            except requests.RequestException as e:
                logger.warning(
                    f"[PIN FETCH] Attempt {attempt} failed | {e}"
                )
                self._rotate_everything()

            time.sleep(random.uniform(*self.delay_range))

        logger.bind(
            task_id=self.task.id if self.task else None,
            account_id=self.account.id if self.account else None,
            url=pin_url,
        ).error(f"[PIN FETCH] Failed after retries | {pin_url}")

        return None

    def _rotate_everything(self):
        new_ua = random.choice(USER_AGENTS)
        self.session.headers.update({"User-Agent": new_ua})
        if self.account:
            self.account.user_agent = new_ua
            self.account.save(update_fields=['user_agent'])

    def _prepare_session(self):
        ua = self.account.user_agent if self.account and self.account.user_agent else random.choice(USER_AGENTS)

        self.session.headers.update({
            "User-Agent": ua,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": (
                "text/html,application/xhtml+xml,"
                "application/xml;q=0.9,image/webp,*/*;q=0.8"
            ),
            "Connection": "keep-alive",
        })

        if self.account and self.account.cookies:
            from apps.accounts.cookies import normalize_cookies

            for cookie in normalize_cookies(self.account.cookies):
                cookie_options = {
                    "domain": cookie["domain"],
                    "path": cookie["path"],
                    "secure": cookie["secure"],
                }
                if cookie["expires"] > 0:
                    cookie_options["expires"] = int(cookie["expires"])
                self.session.cookies.set(
                    cookie["name"],
                    cookie["value"],
                    **cookie_options,
                )

        proxy = self.account.proxy if self.account else None
        if proxy and proxy.host and proxy.port:
            credentials = ""
            if proxy.username:
                username = quote(proxy.username, safe="")
                password = quote(proxy.password or "", safe="")
                credentials = f"{username}:{password}@"

            proxy_url = f"http://{credentials}{proxy.host}:{proxy.port}"
            self.session.proxies.update({
                "http": proxy_url,
                "https": proxy_url,
            })


    def _is_valid_response(self, response: Response) -> bool:
        if response.status_code != 200:
            return False

        return PinParser.has_supported_html(response.text)
