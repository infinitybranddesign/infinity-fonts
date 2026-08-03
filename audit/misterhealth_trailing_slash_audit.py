#!/usr/bin/env python3
"""Trailing-slash audit for misterhealth.com.

Crawls same-domain pages (BFS, max depth 5), extracts internal anchor hrefs,
flags internal links whose path does not end in a trailing slash (excluding
file extensions, mailto:, tel:, pure-anchor links, external domains), then
checks each flagged URL without following redirects.
"""
import csv
import re
import sys
import time
from collections import deque
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

START_URL = "https://misterhealth.com/"
DOMAIN_HOSTS = {"misterhealth.com", "www.misterhealth.com"}
MAX_DEPTH = 5
UA = {"User-Agent": "Mozilla/5.0 (compatible; InfinityBrandLinkAudit/1.0)"}

FILE_EXT_RE = re.compile(
    r"\.(pdf|jpe?g|png|gif|webp|svg|ico|css|js|json|xml|txt|zip|mp3|mp4|mov|"
    r"avi|wav|woff2?|ttf|otf|eot|doc|docx|xls|xlsx|ppt|pptx|csv|rss|atom|webmanifest)$",
    re.IGNORECASE,
)

session = requests.Session()
session.headers.update(UA)


def is_internal(url):
    host = urlparse(url).netloc.lower().split(":")[0]
    return host in DOMAIN_HOSTS


def normalize_page(url):
    """Normalize a URL for crawl dedup: strip fragment and query."""
    p = urlparse(url)
    return urlunparse((p.scheme, p.netloc.lower(), p.path or "/", "", "", ""))


def classify_href(href, base_url):
    """Return (kind, absolute_url). kind: 'skip', 'internal_ok', 'flagged'."""
    href = href.strip()
    if not href or href.startswith("#"):
        return "skip", None
    scheme = href.split(":", 1)[0].lower() if ":" in href.split("/", 1)[0] else ""
    if scheme in ("mailto", "tel", "javascript", "sms", "data"):
        return "skip", None
    absolute = urljoin(base_url, href)
    p = urlparse(absolute)
    if p.scheme not in ("http", "https"):
        return "skip", None
    if not is_internal(absolute):
        return "skip", None
    path = p.path or "/"
    if FILE_EXT_RE.search(path):
        return "internal_ok", absolute
    # Rebuild without fragment for reporting
    clean = urlunparse((p.scheme, p.netloc, path, p.params, p.query, ""))
    if path.endswith("/") and not p.query:
        return "internal_ok", clean
    if path.endswith("/") and p.query:
        # trailing slash present; query string doesn't break the slash rule
        return "internal_ok", clean
    return "flagged", clean


def fetch_page(url):
    try:
        r = session.get(url, timeout=20, allow_redirects=True)
        ct = r.headers.get("Content-Type", "")
        if "text/html" not in ct:
            return None
        return r
    except requests.RequestException as e:
        print(f"  ! fetch error {url}: {e}", file=sys.stderr)
        return None


def check_no_redirect(url):
    """Request URL without following redirects; return (status, location)."""
    try:
        r = session.get(url, timeout=20, allow_redirects=False)
        return r.status_code, r.headers.get("Location", "")
    except requests.RequestException as e:
        return "ERROR", str(e)


def main():
    visited = set()
    queue = deque([(START_URL, 0)])
    flagged_rows = []  # (source_page, link_url)
    pages_crawled = []

    while queue:
        url, depth = queue.popleft()
        norm = normalize_page(url)
        if norm in visited:
            continue
        visited.add(norm)
        print(f"[depth {depth}] crawling {norm}")
        resp = fetch_page(norm)
        if resp is None:
            continue
        final_url = resp.url  # after redirects
        pages_crawled.append(norm)
        soup = BeautifulSoup(resp.text, "html.parser")
        seen_on_page = set()
        for a in soup.find_all("a", href=True):
            kind, absolute = classify_href(a["href"], final_url)
            if kind == "skip":
                continue
            if kind == "flagged" and absolute not in seen_on_page:
                seen_on_page.add(absolute)
                flagged_rows.append((norm, absolute))
            # enqueue internal HTML pages for crawling
            if absolute and not FILE_EXT_RE.search(urlparse(absolute).path):
                child = normalize_page(absolute)
                if child not in visited and depth + 1 <= MAX_DEPTH:
                    queue.append((child, depth + 1))
        time.sleep(0.3)

    print(f"\nCrawled {len(pages_crawled)} pages; {len(flagged_rows)} flagged link instances.")

    # Check each unique flagged URL once, without following redirects
    status_cache = {}
    for _, link in flagged_rows:
        if link not in status_cache:
            status_cache[link] = check_no_redirect(link)
            time.sleep(0.2)
            print(f"  checked {link} -> {status_cache[link][0]}")

    out = sys.argv[1] if len(sys.argv) > 1 else "trailing_slash_audit.csv"
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source_page", "link_url", "status_code", "redirects_to"])
        for source, link in sorted(flagged_rows):
            status, location = status_cache[link]
            w.writerow([source, link, status, location])
    print(f"\nWrote {out} ({len(flagged_rows)} rows)")

    with open(out.replace(".csv", "_pages.txt"), "w") as f:
        f.write("\n".join(sorted(pages_crawled)))


if __name__ == "__main__":
    main()
