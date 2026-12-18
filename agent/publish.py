"""Save posts as Markdown, build a static HTML site, deploy to Cloudflare Pages."""
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "site" / "content"
PUBLIC = ROOT / "site" / "public"
TEMPLATES = ROOT / "site" / "templates"


def save_post(slug, title, summary, body_md):
    CONTENT.mkdir(parents=True, exist_ok=True)
    front = yaml.safe_dump({"title": title, "summary": summary, "date": date.today().isoformat()},
                           sort_keys=False)
    path = CONTENT / f"{slug}.md"
    path.write_text(f"---\n{front}---\n\n{body_md.strip()}\n", encoding="utf-8")
    return path


def _load_posts(affiliate_urls):
    posts = []
    for f in sorted(CONTENT.glob("*.md")):
        _, front, body = f.read_text(encoding="utf-8").split("---", 2)
        meta = yaml.safe_load(front)
        html = markdown.markdown(body, extensions=["tables", "fenced_code"])
        for url in affiliate_urls:  # mark affiliate links as sponsored (Google requirement)
            html = html.replace(f'href="{url}"', f'href="{url}" rel="sponsored nofollow"')
        posts.append({**meta, "slug": f.stem, "html": html, "date": str(meta.get("date", ""))})
    return sorted(posts, key=lambda p: p["date"], reverse=True)


def build_site(cfg):
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True)
    posts = _load_posts([a["url"] for a in cfg.get("affiliate_links") or []])
    if PUBLIC.exists():
        shutil.rmtree(PUBLIC)
    PUBLIC.mkdir(parents=True)
    ctx = {"site": cfg["site"], "niche": cfg["niche"]}
    (PUBLIC / "index.html").write_text(env.get_template("index.html").render(posts=posts, **ctx))
    for p in posts:
        out = PUBLIC / p["slug"]
        out.mkdir()
        (out / "index.html").write_text(env.get_template("post.html").render(post=p, **ctx))
    base = cfg["site"]["base_url"].rstrip("/")
    urls = [f"{base}/"] + [f"{base}/{p['slug']}/" for p in posts]
    (PUBLIC / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"<url><loc>{u}</loc></url>\n" for u in urls) + "</urlset>\n")
    (PUBLIC / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n")
    return len(posts)


def deploy(cfg):
    """Deploy site/public with Wrangler. Needs CLOUDFLARE_API_TOKEN + CLOUDFLARE_ACCOUNT_ID."""
    project = cfg["site"]["cloudflare_project"]
    cmd = ["npx", "--yes", "wrangler", "pages", "deploy", str(PUBLIC),
           "--project-name", project, "--branch", "main", "--commit-dirty=true"]
    r = subprocess.run(cmd, capture_output=True, text=True, env=os.environ.copy(), timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"wrangler deploy failed:\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
    return r.stdout[-500:]
