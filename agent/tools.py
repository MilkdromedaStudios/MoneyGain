"""Research tools the agent uses. All free, no API keys needed."""
import json
import os
import re

import httpx

UA = "content-agent/0.1 (+research bot)"
_http = httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True)


def web_search(query, max_results=5):
    """Web search -> [{title, url, snippet}].

    Uses the first search backend that has a key (Tavily, then Brave, both have free
    tiers) and falls back to keyless DuckDuckGo, which often blocks cloud servers.
    """
    if os.getenv("TAVILY_API_KEY"):
        try:
            r = _http.post("https://api.tavily.com/search", json={
                "api_key": os.environ["TAVILY_API_KEY"], "query": query, "max_results": max_results})
            r.raise_for_status()
            return [{"title": x["title"], "url": x["url"], "snippet": x.get("content", "")}
                    for x in r.json().get("results", [])]
        except Exception:
            pass
    if os.getenv("BRAVE_API_KEY"):
        try:
            r = _http.get("https://api.search.brave.com/res/v1/web/search",
                          params={"q": query, "count": max_results},
                          headers={"X-Subscription-Token": os.environ["BRAVE_API_KEY"]})
            r.raise_for_status()
            return [{"title": x["title"], "url": x["url"], "snippet": x.get("description", "")}
                    for x in r.json().get("web", {}).get("results", [])]
        except Exception:
            pass
    try:
        from ddgs import DDGS
        results = DDGS().text(query, max_results=max_results)
    except Exception as e:  # blocked, rate-limited, package change...
        return [{"error": str(e)}]
    return [{"title": r.get("title"), "url": r.get("href"), "snippet": r.get("body")}
            for r in results or []]


def fetch_page(url, max_chars=4000):
    """Download a page and return its main readable text."""
    try:
        import trafilatura
        r = _http.get(url)
        r.raise_for_status()
        text = trafilatura.extract(r.text, include_comments=False, include_tables=True) or ""
    except Exception as e:
        return f"[fetch failed: {e}]"
    return text[:max_chars]


def trending_topics(niche_cfg, limit=25):
    """Recent popular discussions in the niche from Reddit and Hacker News."""
    items = []
    for sub in niche_cfg.get("subreddits", []):
        try:
            r = _http.get(f"https://www.reddit.com/r/{sub}/top.json", params={"t": "week", "limit": 10})
            for c in r.json()["data"]["children"]:
                d = c["data"]
                items.append({"source": f"r/{sub}", "title": d["title"], "score": d.get("score", 0)})
        except Exception:
            pass
    for kw in niche_cfg.get("hn_keywords", []):
        try:
            r = _http.get("https://hn.algolia.com/api/v1/search",
                          params={"query": kw, "tags": "story", "hitsPerPage": 10})
            for h in r.json()["hits"]:
                items.append({"source": "hn", "title": h["title"], "score": h.get("points", 0)})
        except Exception:
            pass
    items.sort(key=lambda x: x["score"] or 0, reverse=True)
    return items[:limit]


def parse_json(text):
    """Pull the first JSON object out of an LLM reply (handles ```json fences and chatter)."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(candidate)


def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:80] or "post"
