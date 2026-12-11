import re
import json
import requests
import time
import random
from typing import Optional, Dict
from loguru import logger

from apps.tasks.models import AutoPostUniquenessConfig, AIProvider, ReasoningEffort

# Обидва провайдери мають OpenAI-сумісний Chat Completions API
API_URLS = {
    AIProvider.GROQ: "https://api.groq.com/openai/v1/chat/completions",
    AIProvider.OPENAI: "https://api.openai.com/v1/chat/completions",
}

# Думаючі моделі OpenAI: приймають reasoning_effort і лише temperature за замовчуванням
OPENAI_REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")


def _openai_reasoning_value(model: str, effort: str) -> Optional[str]:
    """Значення reasoning_effort для API або None, якщо параметр не передаємо."""
    if not effort or effort == ReasoningEffort.DEFAULT:
        return None
    if effort != ReasoningEffort.OFF:
        return effort
    # «Не думати»: у gpt-5 / gpt-5-mini / gpt-5-nano це "minimal",
    # у gpt-5.1 і новіших — "none", а o-серія мінімум має "low"
    if model == "gpt-5" or model.startswith("gpt-5-"):
        return "minimal"
    if model.startswith("gpt-5"):
        return "none"
    return "low"


class AutoPostUniquenessService:
    """Унікалізація контенту через Groq або OpenAI (провайдер, ключ, модель і промпт — з адмінки)"""

    def __init__(self, config: AutoPostUniquenessConfig):
        self.provider = config.provider or AIProvider.GROQ
        self.api_key = (config.api_key or "").strip()
        self.prompt_template = config.prompt
        self.model = (config.model or "").strip()
        self.reasoning_effort = config.reasoning_effort
        self.api_url = API_URLS.get(self.provider, API_URLS[AIProvider.GROQ])
        self.tag = f"[{AIProvider(self.provider).name}]"
        # Текст останньої помилки — для перевірки конфігу з адмінки
        self.last_error = None

    def uniquify(
        self,
        title: str,
        description: str,
        alt_text: str = "",
        annotation: str = "",
        max_retries: int = 3,
    ) -> Optional[Dict[str, str]]:
        """
        Унікалізує title та description через AI-провайдера з конфігу

        Args:
            title: Оригінальний заголовок
            description: Оригінальний опис
            alt_text: Alt текст
            annotation: Анотація
            max_retries: Кількість спроб при помилках

        Returns:
            Dict з ключами 'title' та 'description' або None якщо всі спроби невдалі
        """
        self.last_error = None

        if not self.api_key:
            logger.error(f"{self.tag} API ключ не вказано")
            self.last_error = "API ключ не вказано"
            return None

        final_prompt = self.prompt_template.replace("{{title}}", title or "")
        final_prompt = final_prompt.replace("{{description}}", description or "")
        final_prompt = final_prompt.replace("{{alt_text}}", alt_text or "")
        final_prompt = final_prompt.replace("{{annotation}}", annotation or "")
        final_prompt += "\n\nOutput must be a valid JSON object."

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": final_prompt
                }
            ],
            "response_format": {"type": "json_object"}
        }
        if self.provider == AIProvider.OPENAI and self.model.startswith(OPENAI_REASONING_PREFIXES):
            effort = _openai_reasoning_value(self.model, self.reasoning_effort)
            if effort:
                payload["reasoning_effort"] = effort
        else:
            payload["temperature"] = 0.5

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        last_error = None

        for attempt in range(1, max_retries + 1):
            try:
                response = requests.post(
                    self.api_url,
                    headers=headers,
                    json=payload,
                    timeout=30,
                )

                # Rate limit — більше НЕ чекаємо, одразу здаємось
                if response.status_code == 429:
                    logger.warning(
                        f"{self.tag} Rate limit (спроба {attempt}/{max_retries}), пропускаємо без очікування"
                    )
                    last_error = f"429: {response.text}"
                    self.last_error = last_error
                    return None

                # Серверні помилки — короткий backoff (макс ~2с), не десятки хвилин
                if response.status_code >= 500:
                    wait_time = self._backoff_delay(attempt)
                    logger.warning(
                        f"{self.tag} Серверна помилка {response.status_code} (спроба {attempt}/{max_retries}), "
                        f"чекаємо {wait_time:.1f}с"
                    )
                    last_error = f"{response.status_code}: {response.text}"
                    time.sleep(wait_time)
                    continue

                # Клієнтські помилки (400, 401, 403 тощо) — повторювати сенсу немає
                if response.status_code != 200:
                    logger.error(
                        f"{self.tag} Помилка API: {response.status_code} | {response.text}"
                    )
                    self.last_error = f"{response.status_code}: {response.text[:500]}"
                    return None

                # Статус 200 — парсимо відповідь
                res_data = response.json()
                self._log_usage(res_data, attempt)
                content = res_data["choices"][0]["message"]["content"].strip()

                match = re.search(r'\{[\s\S]*\}', content)
                result = json.loads(match.group(0)) if match else json.loads(content)

                if "title" in result and "description" in result:
                    logger.success(f"{self.tag} Успішно унікалізовано (спроба {attempt})")
                    return {
                        "title": result["title"],
                        "description": result["description"]
                    }
                else:
                    logger.warning(
                        f"{self.tag} Відповідь не містить title/description (спроба {attempt}/{max_retries})"
                    )
                    last_error = "missing title/description in response"
                    time.sleep(self._backoff_delay(attempt))
                    continue

            except requests.Timeout as e:
                last_error = f"timeout: {e}"
                wait_time = self._backoff_delay(attempt)
                logger.warning(
                    f"{self.tag} Таймаут (спроба {attempt}/{max_retries}), чекаємо {wait_time:.1f}с"
                )
                time.sleep(wait_time)
                continue

            except requests.RequestException as e:
                last_error = f"network error: {e}"
                wait_time = self._backoff_delay(attempt)
                logger.warning(
                    f"{self.tag} Помилка мережі (спроба {attempt}/{max_retries}): {e}, чекаємо {wait_time:.1f}с"
                )
                time.sleep(wait_time)
                continue

            except json.JSONDecodeError as e:
                last_error = f"json decode error: {e}"
                logger.warning(
                    f"{self.tag} Помилка парсингу JSON (спроба {attempt}/{max_retries}): {e}"
                )
                time.sleep(self._backoff_delay(attempt))
                continue

            except Exception as e:
                last_error = f"unexpected error: {e}"
                logger.error(f"{self.tag} Критична помилка (спроба {attempt}/{max_retries}): {e}")
                time.sleep(self._backoff_delay(attempt))
                continue

        logger.error(f"{self.tag} Всі {max_retries} спроб вичерпано. Остання помилка: {last_error}")
        self.last_error = last_error
        return None

    def _log_usage(self, res_data: dict, attempt: int):
        """Логує витрату токенів запиту: вхід (з них з кешу), вихід (з них на міркування)."""
        usage = res_data.get("usage") or {}
        if not usage:
            return
        prompt_tokens = usage.get("prompt_tokens") or 0
        completion_tokens = usage.get("completion_tokens") or 0
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        cache_pct = round(cached * 100 / prompt_tokens) if prompt_tokens else 0
        logger.info(
            f"{self.tag} tokens | model={self.model} | in {prompt_tokens} (cached {cached}, {cache_pct}%) "
            f"| out {completion_tokens} (reasoning {reasoning}) | спроба {attempt}"
        )

    @staticmethod
    def _backoff_delay(attempt: int) -> float:
        """Коротка експоненційна затримка з jitter: ~1с, 2с (макс 2с)"""
        base = min(2 ** (attempt - 1), 2)
        return base + random.uniform(0, 0.5)

    @staticmethod
    def generate_slug(text: str) -> str:
        """Генерує slug з тексту (як в Google Apps Script)"""
        if not text:
            return ""

        import unicodedata

        text = text.lower()
        text = unicodedata.normalize('NFD', text)
        text = re.sub(r'[̀-ͯ]', '', text)
        text = text.replace('đ', 'd').replace('Đ', 'd')
        text = re.sub(r'[^a-z0-9\s-]', '', text)
        text = text.strip()
        text = re.sub(r'\s+', '-', text)
        text = re.sub(r'-+', '-', text)

        return text