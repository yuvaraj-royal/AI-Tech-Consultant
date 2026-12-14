import argparse
import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup


SITEMAP_URL = "https://support.brilliantdirectories.com/support/sitemap.xml"
DATA_DIR = Path(__file__).resolve().parent / "data"
BOT = "BDKnowledgeScraper"
USER_AGENT = f"{BOT}/1.0"
MIN_DELAY = 2
MAX_ATTEMPTS = 4
REDIRECT_CODES = {301, 302, 303, 307, 308}


class RobotsDenied(ValueError):
    pass


def normalize_path(path: str) -> str:
    def normalize_escape(match):
        char = chr(int(match[0][1:], 16))
        if char.isascii() and (char.isalnum() or char in "-._~"):
            return char
        return match[0].upper()

    path = re.sub(r"[^\x00-\x7f]", lambda m: "".join(
        f"%{byte:02X}" for byte in m[0].encode("utf-8")
    ), path)
    return re.sub(r"%[0-9a-fA-F]{2}", normalize_escape, path)


class RobotsRules:
    def __init__(self, body: str):
        groups = []
        agents, directives = [], []
        for line in body.splitlines():
            key, sep, value = line.split("#", 1)[0].partition(":")
            value = value.strip()
            key = key.strip().lower()
            if not sep:
                continue
            if key == "user-agent":
                if directives:
                    groups.append((agents, directives))
                    agents, directives = [], []
                agents.append(value.lower())
            elif agents and key in {"allow", "disallow", "crawl-delay"}:
                directives.append((key, value))
        groups.append((agents, directives))
        specific = [rules for agents, rules in groups if BOT.lower() in agents]
        selected = specific or [rules for agents, rules in groups if "*" in agents]

        self.delay = MIN_DELAY
        self.rules = []
        for rules in selected:
            for key, value in rules:
                if key == "crawl-delay":
                    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
                        self.delay = max(self.delay, float(value))
                elif value.startswith("/"):
                    pattern = normalize_path(value)
                    anchored = pattern.endswith("$")
                    path = pattern.removesuffix("$")
                    expression = ".*".join(map(re.escape, path.split("*")))
                    if anchored:
                        expression += "$"
                    literals = path.replace("*", "")
                    specificity = len(re.sub(r"%[0-9A-F]{2}", "x", literals))
                    self.rules.append((re.compile(expression), specificity, key == "allow"))

    def allows(self, url: httpx.URL) -> bool:
        path = normalize_path(url.raw_path.decode("ascii"))
        return max(
            ((length, allow) for regex, length, allow in self.rules if regex.match(path)),
            default=(0, True),
        )[1]


def retry_after(value: str) -> float:
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return float(value)
    try:
        date = parsedate_to_datetime(value)
    except (ValueError, TypeError, OverflowError):
        return 0
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return max(0, (date - datetime.now(timezone.utc)).total_seconds())


class Crawler:
    def __init__(self, client: httpx.AsyncClient, *, host: str | None = None):
        self.client = client
        self.host = host
        self.robots = {}
        self.last_request = float("-inf")
        self.next_request = 0

    async def request(self, url: httpx.URL, delay: float) -> httpx.Response:
        for attempt in range(MAX_ATTEMPTS):
            wait = max(self.next_request, self.last_request + delay) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self.last_request = time.monotonic()
            try:
                response = await self.client.get(url)
            except httpx.RequestError:
                if attempt == MAX_ATTEMPTS - 1:
                    raise
            else:
                server_delay = retry_after(response.headers.get("Retry-After", ""))
                self.next_request = time.monotonic() + server_delay
                retryable = response.status_code in {408, 429} or response.status_code >= 500
                if not retryable or attempt == MAX_ATTEMPTS - 1:
                    return response
            self.next_request = max(self.next_request, time.monotonic() + MIN_DELAY * 2**attempt)
        raise RuntimeError("Request attempts exhausted")

    async def robots_for(self, url: httpx.URL) -> RobotsRules:
        robots_url = url.copy_with(path="/robots.txt", query=None, fragment=None)
        if robots_url not in self.robots:
            try:
                response = await self.get(robots_url, check_robots=False)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in {404, 410}:
                    raise
                rules = RobotsRules("")
            else:
                rules = RobotsRules(response.text.lstrip("\ufeff"))
            self.robots[robots_url] = rules
        return self.robots[robots_url]

    async def get(self, url: str | httpx.URL, *, check_robots: bool = True) -> httpx.Response:
        url = httpx.URL(url)
        for _ in range(6):
            if self.host and (
                url.scheme != "https" or url.host != self.host
                or url.port not in (None, 443) or url.userinfo
            ):
                raise ValueError("URL outside the configured sitemap origin")
            delay = MIN_DELAY
            if check_robots:
                rules = await self.robots_for(url)
                if not rules.allows(url):
                    raise RobotsDenied(f"Disallowed by robots.txt: {url}")
                delay = rules.delay
            response = await self.request(url, delay)
            if response.status_code in REDIRECT_CODES and "Location" in response.headers:
                url = response.url.join(response.headers["Location"])
                continue
            response.raise_for_status()
            return response
        raise httpx.TooManyRedirects(f"Too many redirects: {url}")


async def get_sitemap_entries(crawler: Crawler, sitemap_url: str = SITEMAP_URL):
    pending = [sitemap_url]
    seen = set()
    entries = {}
    while pending:
        url = pending.pop()
        if url in seen:
            continue
        seen.add(url)
        response = await crawler.get(url)
        root = ET.fromstring(response.content)
        is_index = root.tag.rsplit("}", 1)[-1] == "sitemapindex"
        entry_tag = "sitemap" if is_index else "url"
        locations = []
        for element in root.findall(f"{{*}}{entry_tag}"):
            location = (element.findtext("{*}loc") or "").strip()
            if location:
                locations.append((urljoin(str(response.url), location),
                                  (element.findtext("{*}lastmod") or "").strip()))
        if is_index:
            pending.extend(location for location, _ in reversed(locations))
        else:
            for location, lastmod in locations:
                entries[location] = max(entries.get(location, ""), lastmod)
    return entries


async def get_urls(crawler: Crawler, sitemap_url: str = SITEMAP_URL) -> list[str]:
    return list(await get_sitemap_entries(crawler, sitemap_url))


async def scrape_article(crawler: Crawler, url: str) -> dict:
    response = await crawler.get(url)
    soup = BeautifulSoup(response.text, "html.parser")
    title = soup.find("h1")
    content = soup.select_one(".fw-article-content, .article-body")
    if content is None:
        raise ValueError("Article content not found")

    images = []
    image_offsets = {}
    image_metadata = {}
    text_parts = []
    for node in content.descendants:
        if node.name == "img" and node.get("src"):
            image_url = urljoin(str(response.url), node["src"])
            images.append(image_url)
            image_offsets.setdefault(image_url, len(text_parts))
            image_metadata.setdefault(image_url, {
                key: (" ".join(node.get(key, [])) if isinstance(node.get(key), list)
                      else str(node.get(key, "")))[:300]
                for key in ("alt", "title", "width", "height", "class", "role", "aria-hidden")
            })
        elif node.name is None and node.strip() and node.parent.name not in {"script", "style"}:
            text_parts.append(node.strip())

    return {
        "url": url,
        "title": title.get_text(strip=True) if title else "",
        "content": content.get_text(separator="\n", strip=True),
        "images": images,
        "image_contexts": {
            image_url: " ".join(text_parts[max(0, offset - 4):offset + 4])[:600]
            for image_url, offset in image_offsets.items()
        },
        "image_metadata": image_metadata,
    }


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as temp:
            temp_path = Path(temp.name)
            json.dump(data, temp, indent=4, ensure_ascii=False)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


async def crawl(crawler: Crawler, data_dir: Path, limit: int | None) -> None:
    articles_path = data_dir / "articles.json"
    failures_path = data_dir / "failed_urls.json"
    articles = load_json(articles_path, [])
    completed = {article["url"] for article in articles}
    failures = load_json(failures_path, {})
    unresolved = {url: error for url, error in failures.items() if url not in completed}
    if unresolved != failures:
        failures = unresolved
        save_json(failures_path, failures)

    article_urls = [
        url for url in await get_urls(crawler)
        if "/support/solutions/articles/" in httpx.URL(url).path
    ]
    pending = [url for url in article_urls if url not in completed]
    print(f"Found {len(article_urls)} article URLs, {len(pending)} pending.")
    for url in pending[:limit]:
        try:
            article = await scrape_article(crawler, url)
        except (httpx.HTTPError, ValueError) as exc:
            failures[url] = str(exc)
            save_json(failures_path, failures)
            print(f"Failed: {url} - {exc}")
            continue
        articles.append(article)
        save_json(articles_path, articles)
        if url in failures:
            del failures[url]
            save_json(failures_path, failures)
        print("Scraped:", article["title"])
    print(f"Saved {len(articles)} articles total, {len(failures)} unresolved failures.")


async def main(limit: int | None, data_dir: Path) -> None:
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        await crawl(Crawler(client), data_dir, limit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Crawl Brilliant Directories support articles.")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--limit", type=int, default=5, help="Maximum pending URLs to try (default: 5).")
    scope.add_argument("--all", action="store_true", help="Try all pending article URLs.")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="Checkpoint directory.")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    asyncio.run(main(None if args.all else args.limit, args.data_dir))
