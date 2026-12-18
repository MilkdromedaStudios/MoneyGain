"""CLI: python main.py status | run-once [--dry-run] | run-forever [--dry-run]"""
import argparse
import time
from datetime import datetime

import yaml
from dotenv import load_dotenv

from agent.loop import Agent
from agent.memory import Memory
from agent.router import AllProvidersExhausted, Router


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["status", "ping", "run-once", "run-forever"])
    ap.add_argument("--dry-run", action="store_true", help="build the site but do not deploy")
    ap.add_argument("--config", default="config.yaml")
    args = ap.parse_args()

    load_dotenv()
    cfg = yaml.safe_load(open(args.config))
    memory = Memory()
    router = Router.from_config(cfg, memory)

    if args.command == "status":
        print(f"{len(router.providers)} providers with keys")
        for r in router.status():
            print(f"  {r['provider']:<11} today {r['today']:>4}/{r['rpd']:<5} "
                  f"cooldown {r['cooldown_s']:>5}s  fails {r['fails']}  {r['last_error'] or ''}")
        print(f"Published today: {memory.published_today()}/{cfg['limits']['posts_per_day']}")
        for title, score, status, ts in memory.recent_posts():
            print(f"  {datetime.fromtimestamp(ts):%Y-%m-%d %H:%M}  {status:<9} {score:>4}  {title}")
        return

    if args.command == "ping":  # one tiny call per provider, to check each key works
        for p in router.providers:
            solo = Router([p], memory)
            try:
                text, _ = solo.chat([{"role": "user", "content": "Reply with: ok"}], max_tokens=5)
                print(f"  {p.name:<11} OK   {text.strip()[:20]}")
            except AllProvidersExhausted as e:
                print(f"  {p.name:<11} FAIL {str(e)[:150]}")
        return

    agent = Agent(cfg, router, memory)
    while True:
        try:
            slug = agent.run_cycle(dry_run=args.dry_run)
            if slug:
                print(f"Done: site/public/{slug}/index.html")
        except AllProvidersExhausted as e:
            print(f"All providers exhausted for now: {e}")
        except Exception as e:  # keep the loop alive in autonomous mode
            memory.log("cycle_error", error=repr(e))
            print(f"Cycle failed: {e!r}")
            if args.command == "run-once":
                raise
        if args.command == "run-once":
            break
        mins = cfg["limits"]["cycle_interval_minutes"]
        print(f"Sleeping {mins} min...")
        time.sleep(mins * 60)


if __name__ == "__main__":
    main()
