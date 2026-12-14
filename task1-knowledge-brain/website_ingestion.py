"""Fetch a bounded set of changed support articles without rewriting the scraper snapshot."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import re

import httpx

from scraper import Crawler, SITEMAP_URL, USER_AGENT, get_sitemap_entries, scrape_article


logger = logging.getLogger(__name__)
HOST = httpx.URL(SITEMAP_URL).host
ARTICLE_PREFIX = "/support/solutions/articles/"


def article_key(url):
    path = httpx.URL(url).path
    match = re.fullmatch(r"/support/solutions/articles/(\d+)(?:-[^/]+)?/?", path)
    return match[1] if match else url


def valid_lastmod(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat()


def content_hash(article):
    return hashlib.sha256(json.dumps(article, sort_keys=True).encode("utf-8")).hexdigest()


async def refresh(crawler, state, scope, articles, limit):
    sitemap = await get_sitemap_entries(crawler)
    now = datetime.now(timezone.utc)
    stale_after = (now - timedelta(days=30)).isoformat()
    known = {article_key(url): url for url in articles}
    checkpoints = state.website_articles(scope)
    candidates = {}
    for location, stamp in sitemap.items():
        url = httpx.URL(location)
        if (url.scheme != "https" or url.host != HOST or url.port not in (None, 443)
                or url.userinfo or not url.path.startswith(ARTICLE_PREFIX)):
            continue
        location = str(url.copy_with(fragment=None))
        key = article_key(location)
        lastmod = valid_lastmod(stamp)
        previous_entry = candidates.get(key)
        if previous_entry is None or (lastmod or "") > (previous_entry[1] or ""):
            candidates[key] = (location, lastmod)

    if not candidates:
        raise ValueError("Sitemap contains no trusted article URLs")
    pending = []
    for key, (location, lastmod) in candidates.items():
        stored_url = known.get(key, location)
        previous = checkpoints.get(stored_url, {})
        if (previous.get("retry_at") or "") > now.isoformat():
            continue
        checked = previous.get("checked_at")
        if stored_url not in articles or not checked or previous["lastmod"] != lastmod or (
            lastmod is None and checked < stale_after
        ):
            if previous.get("error"):
                priority = 4
            elif stored_url not in articles:
                priority = 0
            elif checked and previous["lastmod"] != lastmod:
                priority = 1
            else:
                priority = 3 if checked else 2
            pending.append((priority, stored_url, location, lastmod))

    counts = {"discovered": len(candidates), "pending": len(pending), "fetched": 0, "changed": 0, "failed": 0}
    for _, stored_url, location, lastmod in sorted(pending)[:limit]:
        try:
            article = await scrape_article(crawler, location)
            if not article["content"].strip():
                raise ValueError("Article content is empty")
        except (httpx.HTTPError, ValueError) as exc:
            error = type(exc).__name__
            retry_at = (now + timedelta(hours=1)).isoformat()
            state.save_website_failure(scope, stored_url, retry_at, error)
            counts["failed"] += 1
            logger.warning("Article refresh failed for %s (%s)", httpx.URL(location).path, error)
            continue
        counts["fetched"] += 1
        # Freshdesk can change the slug without changing the numeric article ID.
        article["url"] = stored_url
        previous_article = articles.get(stored_url)
        changed = previous_article is None or content_hash(article) != content_hash(previous_article)
        state.save_website_article(scope, stored_url, lastmod, article if changed else None)
        if changed:
            articles[stored_url] = article
            counts["changed"] += 1
    return counts


async def refresh_website(state, scope, articles, limit):
    async with httpx.AsyncClient(
        timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=False,
    ) as client:
        return await refresh(Crawler(client, host=HOST), state, scope, articles, limit)
