import json
import re
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlparse

from loguru import logger

NUMERIC_PIN_URL = re.compile(r"/pin/(\d+)/?")
# Мета-теги з посиланням на сам пін (не og:see_also — там зовнішнє посилання)
PIN_URL_META_KEYS = ("og:url", "al:android:url", "al:ios:url", "twitter:app:url:googleplay", "twitter:app:url:iphone")

RELAY_PATTERN = re.compile(
    r'__PWS_RELAY_REGISTER_COMPLETED_REQUEST__\([^,]+,\s*(\{.*?\})\s*\);',
    re.DOTALL
)


class _PinMetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.metadata: dict[str, str] = {}
        self.title_parts: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta":
            key = attributes.get("property") or attributes.get("name")
            value = attributes.get("content")
            if key and value:
                self.metadata.setdefault(key.lower(), value.strip())
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title and data.strip():
            self.title_parts.append(data.strip())


class PinParser:

    def parse(self, html: str, pin_url: str, keyword: str) -> Optional[dict]:
        try:
            relay_json = self._extract_relay_json(html)
            pin = None
            if isinstance(relay_json, dict):
                relay_data = relay_json.get("data")
                if isinstance(relay_data, dict):
                    query = relay_data.get("v3GetPinQueryv2")
                    if isinstance(query, dict):
                        pin = query.get("data")

            if not isinstance(pin, dict):
                pin = self._extract_pin_metadata(html, pin_url)
                if pin:
                    logger.info(f"[PIN PARSER] Parsed Open Graph fallback | {pin_url}")

            if not isinstance(pin, dict):
                if relay_json:
                    logger.warning(f"[PIN PARSER] Invalid Relay structure | {pin_url}")
                else:
                    logger.warning(f"[PIN PARSER] Relay JSON and pin metadata not found | {pin_url}")
                return None

            return self._map_pin(pin, pin_url, keyword)
        except Exception as e:
            logger.warning(
                f"[PIN PARSER] Failed pin {pin_url} | {e}"
            )
            return None

        
    
    def _extract_relay_json(self, html: str) -> Optional[dict]:
        match = RELAY_PATTERN.search(html)
        if not match:
            return None

        raw_json = match.group(1)

        try:
            return json.loads(raw_json)
        except json.JSONDecodeError:
            logger.warning("[PIN PARSER] Failed to decode Relay JSON")
            return None

    def _extract_pin_metadata(self, html: str, pin_url: str) -> Optional[dict]:
        metadata_parser = _PinMetadataParser()
        metadata_parser.feed(html)
        metadata = metadata_parser.metadata

        if metadata.get("og:type", "").lower() != "pinterestapp:pin":
            return None

        # Для alias-пінів (/pin/AZEW_.../) шукаємо справжній числовий ID у мета-тегах
        pin_id = self._numeric_pin_id(
            metadata.get(key) for key in PIN_URL_META_KEYS
        ) or self._pin_id_from_url(pin_url)
        title = (
            metadata.get("og:title")
            or metadata.get("twitter:title")
            or " ".join(metadata_parser.title_parts)
        )
        image_url = metadata.get("og:image") or metadata.get("twitter:image")

        if not pin_id or not (title or image_url):
            return None

        linked_url = metadata.get("og:see_also")
        try:
            domain = urlparse(linked_url).hostname if linked_url else None
        except ValueError:
            domain = None
        if domain and domain.startswith("www."):
            domain = domain[4:]

        return {
            "entityId": pin_id,
            "title": title,
            "description": metadata.get("og:description")
                or metadata.get("description")
                or metadata.get("twitter:description"),
            "seoAltText": metadata.get("og:image:alt")
                or metadata.get("twitter:image:alt"),
            "images_orig": {"url": image_url} if image_url else {},
            "domain": domain,
        }

    @staticmethod
    def has_supported_html(html: str) -> bool:
        if "v3getpinqueryv2" in html.lower():
            return True

        metadata_parser = _PinMetadataParser()
        metadata_parser.feed(html)
        metadata = metadata_parser.metadata
        return (
            metadata.get("og:type", "").lower() == "pinterestapp:pin"
            and bool(
                metadata.get("og:title")
                or metadata.get("twitter:title")
                or metadata_parser.title_parts
                or metadata.get("og:image")
                or metadata.get("twitter:image")
            )
        )

    @staticmethod
    def _numeric_pin_id(values) -> Optional[str]:
        for value in values:
            match = NUMERIC_PIN_URL.search(value or "")
            if match:
                return match.group(1)
        return None

    @staticmethod
    def _pin_id_from_url(pin_url: str) -> Optional[str]:
        parts = urlparse(pin_url).path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] == "pin":
            return parts[1]
        return None

    def _map_pin(self, pin: dict, pin_url: str, keyword: str) -> dict:
        if not isinstance(pin, dict):
            return None

        aggregated = pin.get("aggregatedPinData") or {}
        if not isinstance(aggregated, dict):
            aggregated = {}

        stats = aggregated.get("aggregatedStats") or {}
        if not isinstance(stats, dict):
            stats = {}

        return {
            "pin_url": pin_url,
            "keyword": keyword,
            "pin_id": pin.get("entityId") or self._pin_id_from_url(pin_url),

            "title": pin.get("title") or pin.get("gridTitle"),
            "description": pin.get("closeupUnifiedDescription")
                or pin.get("description"),
            "alt_text": pin.get("seoAltText"),

            "image_url": self._best_image(pin),

            "domain": pin.get("domain"),
            "pinner_username": self._get_username(pin),

            "saves": stats.get("saves"),

            "creation_date": pin.get("createdAt"),
            "annotation": self._join_annotations(pin),
        }
    
    def _best_image(self, pin: dict) -> Optional[str]:
        images = pin.get("images_orig") or {}
        if isinstance(images, dict):
            return images.get("url")

        for key in ("images_736x", "images_564x", "images_474x"):
            img = pin.get(key)
            if isinstance(img, dict):
                return img.get("url")

        return None
    
    def _get_username(self, pin: dict) -> Optional[str]:
        for key in ("pinner", "originPinner", "nativeCreator"):
            user = pin.get(key) or {}
            if isinstance(user, dict):
                return user.get("username")
        return None
    
    def _join_annotations(self, pin: dict) -> str | None:
        pin_join = pin.get("pinJoin", {})

        if not isinstance(pin_join, dict):
            return None

        annotations = pin_join.get("visualAnnotation")

        if isinstance(annotations, list):
            return ", ".join(annotations)

        return None