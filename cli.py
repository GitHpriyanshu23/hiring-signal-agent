"""Run the Hiring Signal Agent from the terminal.

    .venv/bin/python cli.py "Seed to Series B AI startups in India hiring AI engineers"
    .venv/bin/python cli.py --fresh "..."   # skip the cache, call Crustdata live
"""

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from agent.export import to_csv  # noqa: E402
from agent.crustdata import CreditsExhausted  # noqa: E402
from agent.pipeline import run  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", default="Seed to Series B AI startups in India hiring AI engineers")
    ap.add_argument("--fresh", action="store_true", help="bypass the response cache")
    args = ap.parse_args()

    result = None
    try:
        for ev in run(args.query, use_cache=not args.fresh):
            if ev["type"] == "step":
                mark = "✓" if ev.get("done") else "…"
                print(f"[{ev['elapsed_ms'] / 1000:5.1f}s] {mark} {ev['step']:<9} {ev['detail']}")
            else:
                result = ev
    except CreditsExhausted as exc:
        print(f"\n{exc}\n")
        raise SystemExit(1)

    print(f"\n{len(result['leads'])} leads in {result['elapsed_ms'] / 1000:.1f}s "
          f"({len(result['api_calls'])} Crustdata calls)\n")
    for i, lead in enumerate(result["leads"], 1):
        c = lead["contact"] or {}
        print(f"{i:>2}. {lead['name']} · {lead['funding_label'] or '-'} · {lead['headcount']} people")
        print(f"    hiring: {', '.join(j['title'] for j in lead['jobs'][:3])}")
        print(f"    contact: {c.get('name', '-')} ({c.get('title', '-')})")

    out = Path(__file__).parent / "out"
    out.mkdir(exist_ok=True)
    (out / "last_run.json").write_text(json.dumps(result, indent=2))
    (out / "last_run.csv").write_text(to_csv(result["leads"]))
    print(f"\nSaved out/last_run.json and out/last_run.csv")


if __name__ == "__main__":
    main()
