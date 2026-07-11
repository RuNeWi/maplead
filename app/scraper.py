from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any, Callable, Optional
from urllib.parse import quote, urljoin

from playwright.async_api import Browser, Page, async_playwright

from app.models import (
    CATEGORY_QUERIES,
    WEBSITE_NEED_CATEGORIES,
    BusinessCategory,
    Company,
    CompanyPhoto,
    ScrapeRequest,
)
from app.playwright_runner import get_runner

logger = logging.getLogger(__name__)

YANDEX_MAPS_BASE = "https://yandex.ru/maps"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

ORG_URL_RE = re.compile(r"/org/([^/]+)/(\d+)")

SOCIAL_DOMAINS = (
    "vk.com", "vk.ru", "t.me", "telegram.me", "instagram.com",
    "facebook.com", "ok.ru", "youtube.com", "tiktok.com", "wa.me",
)


def _clean_phone(phone: str) -> str:
    digits = re.sub(r"[^\d+]", "", phone)
    if digits.startswith("8") and len(digits) == 11:
        digits = "+7" + digits[1:]
    return digits


def _extract_phones(data: Any) -> list[str]:
    phones: list[str] = []
    if isinstance(data, str):
        found = re.findall(r"\+?\d[\d\s\-()]{8,}\d", data)
        phones.extend(_clean_phone(p) for p in found)
    elif isinstance(data, list):
        for item in data:
            phones.extend(_extract_phones(item))
    elif isinstance(data, dict):
        for key in ("phone", "phones", "formatted", "number", "value"):
            if key in data:
                phones.extend(_extract_phones(data[key]))
        for value in data.values():
            if isinstance(value, (dict, list, str)):
                phones.extend(_extract_phones(value))
    phones = [p for p in phones if len(re.sub(r"\D", "", p)) >= 10]
    return list(dict.fromkeys(phones))


def _is_valid_business(org: dict) -> bool:
    name = (org.get("name") or "").strip().lower()
    url = (org.get("yandex_url") or "").lower()
    org_id = str(org.get("id") or "")

    if not name or len(name) < 2:
        return False
    if name in ("россия", "москва", "спб", "санкт-петербург"):
        return False
    if "backend_" in org_id or "backend_" in url:
        return False
    if url.startswith("ymapsbm1://"):
        return False
    if "/org/" in url or org_id.isdigit():
        return True
    return False


def _parse_org_href(href: str) -> Optional[tuple[str, str, str]]:
    if not href or "/org/" not in href:
        return None
    if any(x in href for x in ("/reviews", "/gallery", "/prices", "/menu")):
        return None
    m = ORG_URL_RE.search(href)
    if not m:
        return None
    slug, oid = m.group(1), m.group(2)
    full_url = href if href.startswith("http") else urljoin(YANDEX_MAPS_BASE, href)
    if not full_url.endswith("/"):
        full_url += "/"
    return slug, oid, full_url


def _parse_snippet_meta(text: str) -> dict:
    data: dict = {}
    rating_m = re.search(r"(\d+[.,]\d+)", text)
    if rating_m:
        data["rating"] = float(rating_m.group(1).replace(",", "."))
    reviews_m = re.search(r"(\d[\d\s]*)\s*отзыв", text, re.IGNORECASE)
    if reviews_m:
        data["reviews_count"] = int(re.sub(r"\s", "", reviews_m.group(1)))
    return data


def _is_social_url(url: str) -> bool:
    if not url:
        return False
    lower = url.lower()
    return any(domain in lower for domain in SOCIAL_DOMAINS)


def _is_real_website(url: str) -> bool:
    if not url or not url.startswith("http"):
        return False
    lower = url.lower()
    if "yandex" in lower or "2gis" in lower or "google" in lower:
        return False
    return not _is_social_url(url)


def _calc_needs_website_score(
    company: dict,
    categories: list[str],
    has_website: bool,
    social_links: list[str],
) -> int:
    score = 0
    if not has_website:
        score += 35
    if company.get("phone") or company.get("phones"):
        score += 20
    reviews = company.get("reviews_count", 0) or 0
    if reviews >= 20:
        score += 20
    elif reviews >= 5:
        score += 12
    elif reviews >= 1:
        score += 5
    rating = company.get("rating")
    if rating and rating >= 4.5:
        score += 10
    elif rating and rating >= 4.0:
        score += 6
    cat_text = " ".join(categories).lower()
    if not cat_text and company.get("query_source"):
        cat_text = company["query_source"].lower()
    if any(kw in cat_text for kw in WEBSITE_NEED_CATEGORIES):
        score += 15
    if company.get("photos") or company.get("main_photo"):
        score += 8
    if social_links and not has_website:
        score -= 8
    return min(100, max(0, score))


def _deep_find_keys(obj: Any, keys: set[str], depth: int = 0) -> list[Any]:
    if depth > 12:
        return []
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys:
                found.append(v)
            found.extend(_deep_find_keys(v, keys, depth + 1))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_deep_find_keys(item, keys, depth + 1))
    return found


def _parse_org_from_api_item(item: dict) -> Optional[dict]:
    try:
        name = (
            item.get("title")
            or item.get("name")
            or (item.get("snippet") or {}).get("title")
            or (item.get("business") or {}).get("name")
        )
        if not name:
            return None

        org_id = str(
            item.get("id")
            or item.get("businessId")
            or item.get("oid")
            or item.get("business_oid")
            or uuid.uuid4()
        )

        uri = item.get("uri") or item.get("url") or ""
        if uri and not uri.startswith("http"):
            uri = urljoin(YANDEX_MAPS_BASE, uri)

        address = (
            item.get("address")
            or (item.get("snippet") or {}).get("address")
            or (item.get("fullAddress") or "")
        )
        if isinstance(address, dict):
            address = address.get("formatted") or address.get("text") or ""

        coords = item.get("coordinates") or item.get("geometry") or {}
        if isinstance(coords, list) and len(coords) >= 2:
            lon, lat = coords[0], coords[1]
        elif isinstance(coords, dict):
            lat = coords.get("lat") or (coords.get("coordinates") or [None, None])[1]
            lon = coords.get("lon") or coords.get("lng") or (coords.get("coordinates") or [None, None])[0]
        else:
            lat = lon = None

        phones = _extract_phones(item)
        urls_raw = _deep_find_keys(item, {"url", "urls", "website", "link"})
        websites: list[str] = []
        social: list[str] = []
        for u in urls_raw:
            if isinstance(u, str) and u.startswith("http"):
                if _is_real_website(u):
                    websites.append(u)
                elif _is_social_url(u):
                    social.append(u)
            elif isinstance(u, list):
                for x in u:
                    if isinstance(x, str) and x.startswith("http"):
                        if _is_real_website(x):
                            websites.append(x)
                        elif _is_social_url(x):
                            social.append(x)

        categories = []
        for cat in _deep_find_keys(item, {"categories", "category", "rubrics", "rubric"}):
            if isinstance(cat, str):
                categories.append(cat)
            elif isinstance(cat, dict):
                categories.append(cat.get("name") or cat.get("title") or "")
            elif isinstance(cat, list):
                for c in cat:
                    if isinstance(c, str):
                        categories.append(c)
                    elif isinstance(c, dict):
                        categories.append(c.get("name") or c.get("title") or "")
        categories = [c for c in categories if c]

        rating = item.get("rating") or (item.get("business") or {}).get("rating")
        if isinstance(rating, dict):
            rating = rating.get("value") or rating.get("score")
        reviews_count = (
            item.get("reviewsCount")
            or item.get("reviews_count")
            or item.get("reviewCount")
            or 0
        )

        photos = []
        for photo in _deep_find_keys(item, {"photos", "images", "photo"}):
            if isinstance(photo, str) and photo.startswith("http"):
                photos.append({"url": photo})
            elif isinstance(photo, dict):
                url = photo.get("url") or photo.get("src") or photo.get("link")
                if url:
                    photos.append({"url": url, "preview_url": photo.get("preview")})

        return {
            "id": org_id,
            "name": str(name).strip(),
            "address": str(address).strip() if address else "",
            "phone": phones[0] if phones else None,
            "phones": phones,
            "website": websites[0] if websites else None,
            "social_links": list(dict.fromkeys(social)),
            "categories": list(dict.fromkeys(categories)),
            "rating": float(rating) if rating else None,
            "reviews_count": int(reviews_count) if reviews_count else 0,
            "latitude": float(lat) if lat else None,
            "longitude": float(lon) if lon else None,
            "yandex_url": uri or f"{YANDEX_MAPS_BASE}/?oid={org_id}",
            "photos": photos[:10],
            "main_photo": photos[0]["url"] if photos else None,
        }
    except Exception as e:
        logger.debug("parse org error: %s", e)
        return None


class YandexMapsScraper:
    def __init__(self):
        self._browser: Optional[Browser] = None
        self._playwright = None

    async def start(self):
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )

    async def stop(self):
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def scrape(
        self,
        request: ScrapeRequest,
        on_progress: Optional[Callable] = None,
    ) -> list[Company]:
        main_loop = asyncio.get_running_loop()

        def bridge_progress(data: dict) -> None:
            if not on_progress:
                return
            if asyncio.iscoroutinefunction(on_progress):
                fut = asyncio.run_coroutine_threadsafe(on_progress(data), main_loop)
                fut.result(timeout=30)
            else:
                on_progress(data)

        return await get_runner().run(self._scrape_impl(request, bridge_progress))

    async def _scrape_impl(
        self,
        request: ScrapeRequest,
        on_progress: Optional[Callable] = None,
    ) -> list[Company]:
        if not self._browser:
            await self.start()

        queries = self._build_queries(request)
        all_orgs: dict[str, dict] = {}
        seen_names: set[str] = set()

        for qi, query in enumerate(queries):
            if on_progress:
                on_progress({
                    "status": "searching",
                    "message": f"Поиск: «{query}» ({qi + 1}/{len(queries)})",
                    "current": qi,
                    "total": len(queries),
                    "companies_found": len(all_orgs),
                })

            found = await self._search_query(
                query,
                max(20, request.max_results * 3 // len(queries)),
            )
            for org in found:
                key = org.get("id") or org.get("name", "").lower()
                if key and key not in all_orgs:
                    all_orgs[key] = org

            if len(all_orgs) >= request.max_results:
                break
            await asyncio.sleep(1.5)

        org_list = list(all_orgs.values())

        if request.only_without_website:
            org_list.sort(key=lambda o: (o.get("website_hint", False), -o.get("reviews_count", 0)))

        enrich_limit = min(len(org_list), max(request.max_results * 4, 30))
        org_list = org_list[:enrich_limit]

        if on_progress:
            on_progress({
                "status": "details",
                "message": f"Сбор деталей: 0/{len(org_list)}",
                "current": 0,
                "total": len(org_list),
                "companies_found": len(org_list),
            })

        enriched = []
        companies: list[Company] = []
        for i, org in enumerate(org_list):
            detailed = await self._enrich_org(org)
            enriched.append(detailed)
            candidate = self._to_company(detailed, request.city, request)
            companies = self._apply_filters(companies + [candidate], request)
            if on_progress and i % 2 == 0:
                on_progress({
                    "status": "details",
                    "message": f"Сбор деталей: {i + 1}/{len(org_list)} | найдено без сайта: {len(companies)}",
                    "current": i + 1,
                    "total": len(org_list),
                    "companies_found": len(companies),
                })
            if len(companies) >= request.max_results:
                break
            await asyncio.sleep(0.4)

        if not enriched:
            companies = []
        elif len(companies) < len(enriched):
            companies = self._apply_filters(
                [self._to_company(o, request.city, request) for o in enriched],
                request,
            )

        raw_count = len(enriched)
        logger.info("filtered %d -> %d companies", raw_count, len(companies))

        if on_progress:
            on_progress({
                "status": "done",
                "message": f"Готово! Найдено {len(companies)} компаний без сайта (из {raw_count} обработанных)",
                "current": len(org_list),
                "total": len(org_list),
                "companies_found": len(companies),
                "companies": [c.model_dump() for c in companies],
            })

        return companies

    def _build_queries(self, request: ScrapeRequest) -> list[str]:
        city = request.city.strip()
        if request.custom_query:
            return [f"{request.custom_query} {city}"]

        base = CATEGORY_QUERIES.get(request.category, CATEGORY_QUERIES[BusinessCategory.ALL])
        limit = min(5, len(base))
        return [f"{q} {city}" for q in base[:limit]]

    async def _search_query(self, query: str, limit: int) -> list[dict]:
        assert self._browser
        context = await self._browser.new_context(
            locale="ru-RU",
            user_agent=USER_AGENT,
            viewport={"width": 1400, "height": 900},
        )
        page = await context.new_page()
        collected: dict[str, dict] = {}

        search_url = f"{YANDEX_MAPS_BASE}/?text={quote(query)}"
        try:
            await page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(4000)

            for _ in range(15):
                if len(collected) >= limit:
                    break
                await self._collect_from_dom(page, query, collected, limit)
                if len(collected) >= limit:
                    break
                await self._scroll_results(page)
                await page.wait_for_timeout(1200)

        except Exception as e:
            logger.warning("search error for %s: %s", query, e)
        finally:
            await context.close()

        results = [v for v in collected.values() if _is_valid_business(v)]
        logger.info("search '%s': found %d valid orgs", query, len(results))
        return results[:limit]

    async def _collect_from_dom(
        self, page: Page, query: str, collected: dict[str, dict], limit: int
    ) -> None:
        try:
            snippets = await page.locator(".search-snippet-view").all()
            for snippet in snippets:
                if len(collected) >= limit:
                    break
                link = snippet.locator("a[href*='/org/']").first
                if await link.count() == 0:
                    continue
                href = await link.get_attribute("href") or ""
                parsed = _parse_org_href(href)
                if not parsed:
                    continue
                slug, oid, full_url = parsed
                if oid in collected:
                    continue

                name_el = snippet.locator("[class*='title']").first
                name = (await name_el.inner_text()).strip() if await name_el.count() else ""
                if not name:
                    name = (await link.inner_text()).strip().split("\n")[0]

                snippet_text = (await snippet.inner_text()).strip()
                meta = _parse_snippet_meta(snippet_text)
                website_hint = await self._snippet_has_website(snippet)

                collected[oid] = {
                    "id": oid,
                    "name": name,
                    "address": "",
                    "yandex_url": full_url,
                    "query_source": query,
                    "phones": [],
                    "categories": [],
                    "reviews_count": meta.get("reviews_count", 0),
                    "rating": meta.get("rating"),
                    "photos": [],
                    "website_hint": website_hint,
                }

            if len(collected) < limit:
                links = await page.locator("a[href*='/org/']").all()
                for link in links:
                    if len(collected) >= limit:
                        break
                    href = await link.get_attribute("href") or ""
                    parsed = _parse_org_href(href)
                    if not parsed:
                        continue
                    slug, oid, full_url = parsed
                    if oid in collected:
                        continue
                    name = (await link.inner_text()).strip().split("\n")[0]
                    if not name or len(name) < 2:
                        continue
                    meta = _parse_snippet_meta(await link.inner_text())
                    collected[oid] = {
                        "id": oid,
                        "name": name,
                        "address": "",
                        "yandex_url": full_url,
                        "query_source": query,
                        "phones": [],
                        "categories": [],
                        "reviews_count": meta.get("reviews_count", 0),
                        "rating": meta.get("rating"),
                        "photos": [],
                        "website_hint": False,
                    }
        except Exception as e:
            logger.debug("dom collect error: %s", e)

    async def _snippet_has_website(self, snippet) -> bool:
        try:
            links = snippet.locator("a[href^='http'], a[class*='business-url']")
            count = await links.count()
            for i in range(min(count, 5)):
                href = await links.nth(i).get_attribute("href") or ""
                if _is_real_website(href):
                    return True
        except Exception:
            pass
        return False

    def _extract_items_from_json(self, data: Any) -> list[dict]:
        items = []
        if isinstance(data, dict):
            for key in ("items", "results", "businesses", "snippets", "data"):
                if key in data and isinstance(data[key], list):
                    items.extend(data[key])
            if "type" in data and data.get("type") in ("business", "org", "search"):
                items.append(data)
            for v in data.values():
                if isinstance(v, (dict, list)):
                    items.extend(self._extract_items_from_json(v))
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    items.append(item)
                    items.extend(self._extract_items_from_json(item))
        return items

    async def _scroll_results(self, page: Page):
        selectors = [
            ".scroll__container",
            ".search-list-view__list",
            "[class*='search-list']",
            "[class*='sidebar']",
        ]
        for sel in selectors:
            try:
                el = page.locator(sel).first
                if await el.count() > 0:
                    await el.evaluate("el => el.scrollTop += 800")
                    return
            except Exception:
                continue
        await page.mouse.wheel(0, 800)

    async def _enrich_org(self, org: dict) -> dict:
        url = org.get("yandex_url", "")
        if not url or "yandex" not in url:
            return org

        assert self._browser
        context = await self._browser.new_context(locale="ru-RU", user_agent=USER_AGENT)
        page = await context.new_page()

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(2000)

            ld_data = await self._parse_json_ld(page)
            if ld_data:
                org = self._merge_ld(org, ld_data)

            dom_data = await self._parse_org_page_dom(page)
            org = self._merge_dom(org, dom_data)

            selector_data = await self._parse_org_selectors(page)
            org = self._merge_dom(org, selector_data)

            photos = await self._extract_photos(page)
            if photos:
                org["photos"] = photos
                org["main_photo"] = photos[0]["url"]

        except Exception as e:
            logger.debug("enrich error %s: %s", org.get("name"), e)
        finally:
            await context.close()

        return org

    async def _parse_org_selectors(self, page: Page) -> dict:
        data: dict = {}
        try:
            phone_els = await page.locator("[class*='phone']").all()
            for el in phone_els[:3]:
                text = (await el.inner_text()).strip()
                first_line = text.split("\n")[0].strip()
                phones = _extract_phones(first_line)
                if phones:
                    data["phones"] = phones
                    break

            if not data.get("phones"):
                tel_link = page.locator("a[href^='tel:']").first
                if await tel_link.count():
                    phones = _extract_phones(await tel_link.get_attribute("href") or "")
                    if phones:
                        data["phones"] = phones

            site_link = page.locator(
                "a[class*='business-url'], "
                "a:has-text('Сайт'), "
                "div[class*='business-urls'] a"
            ).first
            if await site_link.count():
                href = await site_link.get_attribute("href") or ""
                if _is_real_website(href):
                    data["website"] = href
                elif _is_social_url(href):
                    data.setdefault("social_links", []).append(href)

            cats = await page.locator("[class*='rubric'], [class*='category']").all()
            categories = []
            for cat in cats[:5]:
                text = (await cat.inner_text()).strip()
                if text and len(text) < 60:
                    categories.append(text)
            if categories:
                data["categories"] = categories

        except Exception as e:
            logger.debug("selector parse: %s", e)
        return data

    async def _parse_json_ld(self, page: Page) -> Optional[dict]:
        try:
            scripts = await page.locator('script[type="application/ld+json"]').all()
            for script in scripts:
                text = await script.inner_text()
                data = json.loads(text)
                if isinstance(data, list):
                    for item in data:
                        if item.get("@type") in ("LocalBusiness", "Restaurant", "Store", "Organization"):
                            return item
                elif data.get("@type") in ("LocalBusiness", "Restaurant", "Store", "Organization"):
                    return data
        except Exception:
            pass
        return None

    def _merge_ld(self, org: dict, ld: dict) -> dict:
        if ld.get("name"):
            org["name"] = ld["name"]
        if ld.get("address"):
            addr = ld["address"]
            if isinstance(addr, dict):
                org["address"] = addr.get("streetAddress") or addr.get("name") or org.get("address", "")
            else:
                org["address"] = str(addr)
        if ld.get("telephone"):
            phones = _extract_phones(ld["telephone"])
            org["phones"] = list(dict.fromkeys(org.get("phones", []) + phones))
            org["phone"] = org["phones"][0] if org["phones"] else org.get("phone")
        if ld.get("url") and _is_real_website(ld["url"]):
            org["website"] = ld["url"]
        if ld.get("aggregateRating"):
            ar = ld["aggregateRating"]
            org["rating"] = float(ar.get("ratingValue", org.get("rating") or 0)) or org.get("rating")
            org["reviews_count"] = int(ar.get("reviewCount", org.get("reviews_count", 0)))
        if ld.get("image"):
            img = ld["image"]
            urls = img if isinstance(img, list) else [img]
            for u in urls:
                if isinstance(u, str):
                    org.setdefault("photos", []).append({"url": u})
        if ld.get("description"):
            org["description"] = ld["description"]
        return org

    async def _parse_org_page_dom(self, page: Page) -> dict:
        data: dict = {}
        try:
            text = await page.content()

            for pattern in (
                r'href="(tel:[^"]+)"',
                r'"telephone"\s*:\s*"([^"]+)"',
            ):
                for m in re.finditer(pattern, text):
                    phones = _extract_phones(m.group(1))
                    if phones:
                        data.setdefault("phones", []).extend(phones)

            hours_match = re.search(
                r"(?:ежедневно|пн|вт|ср|чт|пт|сб|вс)[^\<]{5,80}",
                text, re.IGNORECASE
            )
            if hours_match:
                data["working_hours"] = hours_match.group(0).strip()[:120]

            for pattern in (
                r'class="[^"]*business-url[^"]*"[^>]*href="(https?://[^"]+)"',
                r'"businessUrl"\s*:\s*"(https?://[^"]+)"',
            ):
                for m in re.finditer(pattern, text, re.IGNORECASE):
                    url = m.group(1).replace("\\/", "/")
                    if _is_real_website(url):
                        data["website"] = url
                    elif _is_social_url(url):
                        data.setdefault("social_links", []).append(url)

            rating_m = re.search(r'"ratingValue"\s*:\s*([\d.]+)', text)
            if rating_m:
                data["rating"] = float(rating_m.group(1))
            reviews_m = re.search(r'"reviewCount"\s*:\s*(\d+)', text)
            if reviews_m:
                data["reviews_count"] = int(reviews_m.group(1))

        except Exception as e:
            logger.debug("dom org parse: %s", e)
        return data

    def _merge_dom(self, org: dict, dom: dict) -> dict:
        if dom.get("phones"):
            org["phones"] = list(dict.fromkeys(org.get("phones", []) + dom["phones"]))
            org["phone"] = org["phones"][0]
        if dom.get("website"):
            org["website"] = dom["website"]
        if dom.get("social_links"):
            org["social_links"] = list(dict.fromkeys(org.get("social_links", []) + dom["social_links"]))
        if dom.get("working_hours"):
            org["working_hours"] = dom["working_hours"]
        if dom.get("rating"):
            org["rating"] = dom["rating"]
        if dom.get("reviews_count"):
            org["reviews_count"] = dom["reviews_count"]
        return org

    async def _extract_photos(self, page: Page) -> list[dict]:
        photos = []
        try:
            imgs = await page.locator(
                "img[src*='avatars.mds'], img[src*='yandex'], [class*='photo'] img"
            ).all()
            for img in imgs[:15]:
                src = await img.get_attribute("src")
                if src and "http" in src and "icon" not in src.lower():
                    if not any(p["url"] == src for p in photos):
                        photos.append({"url": src, "preview_url": src})
        except Exception:
            pass
        return photos[:10]

    def _to_company(self, org: dict, city: str, request: ScrapeRequest) -> Company:
        has_website = bool(org.get("website") and _is_real_website(org["website"]))
        social = org.get("social_links", [])
        categories = org.get("categories", [])
        score = _calc_needs_website_score(org, categories, has_website, social)

        photos = [CompanyPhoto(**p) if isinstance(p, dict) else CompanyPhoto(url=p) for p in org.get("photos", [])]

        return Company(
            id=str(org.get("id", uuid.uuid4())),
            name=org.get("name", "Без названия"),
            address=org.get("address", ""),
            city=city,
            phone=org.get("phone"),
            phones=org.get("phones", []),
            website=org.get("website"),
            social_links=social,
            categories=categories or ([org.get("query_source", "").split()[0]] if org.get("query_source") else []),
            rating=org.get("rating"),
            reviews_count=org.get("reviews_count", 0),
            working_hours=org.get("working_hours"),
            description=org.get("description"),
            photos=photos,
            main_photo=org.get("main_photo"),
            latitude=org.get("latitude"),
            longitude=org.get("longitude"),
            yandex_url=org.get("yandex_url", ""),
            needs_website_score=score,
            has_social_only=bool(social) and not has_website,
            query_source=org.get("query_source", ""),
        )

    def _apply_filters(self, companies: list[Company], request: ScrapeRequest) -> list[Company]:
        result = []
        for c in companies:
            if request.only_without_website:
                if c.website and _is_real_website(c.website):
                    continue
            if request.require_phone and not c.phone and not c.phones:
                continue
            if c.reviews_count < request.min_reviews:
                continue
            if c.rating is not None and c.rating < request.min_rating:
                continue
            if request.only_needs_website and c.needs_website_score < 30:
                continue
            result.append(c)

        result.sort(key=lambda x: x.needs_website_score, reverse=True)
        return result[: request.max_results]


_scraper_instance: Optional[YandexMapsScraper] = None


async def get_scraper() -> YandexMapsScraper:
    global _scraper_instance
    if _scraper_instance is None:
        _scraper_instance = YandexMapsScraper()
        await get_runner().run(_scraper_instance.start())
    return _scraper_instance


async def shutdown_scraper():
    global _scraper_instance
    if _scraper_instance:
        await get_runner().run(_scraper_instance.stop())
        _scraper_instance = None
    get_runner().shutdown()
