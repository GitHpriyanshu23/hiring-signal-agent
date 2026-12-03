"""Hiring Signal Agent pipeline.

English request
  -> (1) search plan            [Claude / Gemini, or rules]
  -> (2) POST /job/search       fresh roles matching the titles, at companies matching
                                stage / country / size: the hiring signal comes first
  -> (3) POST /company/search   ONE call: firmographics for the top hiring companies
  -> (4) POST /person/search    ONE call: founders / CTOs at those companies
  -> (5) rank + outreach        [Claude / Gemini, or templates]

Only 3 Crustdata calls per run, however many companies are found, so it stays fast on
the Starter tier (5 requests/minute) and costs a few cents.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Iterator

from .crustdata import Crustdata
from .llm import llm_label, parse_query, write_outreach

JOB_POOL = 60           # listings to scan (billed per result)
MAX_LEADS = 10           # companies to return
JOB_LOOKBACK_DAYS = 90   # ignore stale listings
STARTUP_MAX_HEADCOUNT = 1000

TITLE_RANK = [  # who to contact first
    ("cto", 0), ("chief technology", 0), ("co-founder", 1), ("cofounder", 1), ("founder", 1),
    ("vp engineering", 2), ("head of engineering", 2), ("ceo", 3), ("chief executive", 3),
]


def build_job_filters(plan: dict, since: str) -> dict:
    def any_word(words: list[str]) -> dict:
        conds = [{"field": "job_details.title", "type": "(.)", "value": w} for w in words]
        return conds[0] if len(conds) == 1 else {"op": "or", "conditions": conds}

    conds: list[dict] = [{"field": "metadata.date_added", "type": "=>", "value": since}]
    if plan.get("title_domain_keywords"):
        conds.append(any_word(plan["title_domain_keywords"]))
    if plan.get("title_role_keywords"):
        conds.append(any_word(plan["title_role_keywords"]))
    if plan.get("countries"):
        conds.append({"field": "company.locations.country", "type": "in", "value": plan["countries"]})
    if plan.get("round_types"):
        conds.append({"field": "company.funding.last_round_type", "type": "in", "value": plan["round_types"]})
    if plan.get("min_headcount"):
        conds.append({"field": "company.headcount.total", "type": ">", "value": plan["min_headcount"] - 1})
    max_hc = plan.get("max_headcount") or 0
    if not max_hc and plan.get("round_types"):
        # Some legacy records tag large enterprises with an old small round ("Series A, 2010").
        # Asking for a funding stage means asking for startups, so cap the size by default.
        max_hc = STARTUP_MAX_HEADCOUNT
    if max_hc:
        conds.append({"field": "company.headcount.total", "type": "<", "value": max_hc + 1})
    return {"op": "and", "conditions": conds}


def _funding_label(f: dict) -> str | None:
    rt = (f or {}).get("last_round_type")
    if not rt:
        return None
    label = rt.replace("_", " ").title().replace("Pre Seed", "Pre-seed")
    amt = f.get("last_round_amount_usd")
    if amt:
        label += f" (${amt / 1e6:.1f}M)" if amt >= 1e6 else f" (${amt / 1e3:.0f}K)"
    return label


def _contact_rank(title: str) -> int:
    t = (title or "").lower().replace("’", "'")
    if "founder's office" in t or "founders office" in t or "associate" in t or "assistant" in t:
        return 8
    for needle, rank in TITLE_RANK:
        if needle in t:
            return rank
    return 9


def _job_score(title: str, keywords: list[str]) -> int:
    t = f" {title.lower()} "
    return sum(1 for k in keywords if k.lower() in t)


def run(query: str, use_cache: bool = True, sender: dict | None = None) -> Iterator[dict]:
    """Yields progress events, then a final {'type': 'result', ...} event."""
    t0 = time.perf_counter()
    cd = Crustdata.from_env(use_cache=use_cache)

    def step(name: str, detail: str, **extra) -> dict:
        return {"type": "step", "step": name, "detail": detail,
                "elapsed_ms": int((time.perf_counter() - t0) * 1000), **extra}

    # 1. plan
    yield step("plan", "Understanding your request" + (f" with {llm_label()}" if llm_label() else ""))
    plan, plan_source = parse_query(query)
    since = (date.today() - timedelta(days=JOB_LOOKBACK_DAYS)).isoformat()
    job_filters = build_job_filters(plan, since)
    yield step("plan", plan["summary"], done=True, plan=plan, source=plan_source, filters=job_filters)

    # 2. jobs - the hiring signal
    yield step("jobs", "Scanning live job posts (POST /job/search)")
    jobs = cd.search_jobs(job_filters, JOB_POOL)
    kws = plan.get("title_domain_keywords", []) + plan.get("title_role_keywords", [])
    jobs_by_company: dict[int, list[dict]] = {}
    names: dict[int, str] = {}
    for j in jobs:
        cb = j.get("company", {}).get("basic_info", {})
        cid = cb.get("crustdata_company_id")
        if not cid:
            continue
        names[cid] = cb.get("name")
        jobs_by_company.setdefault(cid, []).append({
            "title": j["job_details"]["title"],
            "url": j["job_details"].get("url"),
            "category": j["job_details"].get("category"),
            "workplace": j["job_details"].get("workplace_type"),
            "location": (j.get("location") or {}).get("raw"),
            "posted": ((j.get("metadata") or {}).get("date_added") or "")[:10],
        })
    yield step("jobs", f"{len(jobs)} matching roles at {len(jobs_by_company)} companies", done=True,
               count=len(jobs))
    if not jobs_by_company:
        yield _result(query, plan, plan_source, [], cd, t0, "none")
        return

    def company_score(cid: int) -> tuple:
        js = jobs_by_company[cid]
        return (len(js), max(j["posted"] for j in js))

    hiring = sorted(jobs_by_company, key=company_score, reverse=True)[:MAX_LEADS]

    # 3. companies - one call
    yield step("companies", f"Profiling the top {len(hiring)} hiring companies (POST /company/search)")
    by_id = {c["crustdata_company_id"]: c for c in cd.get_companies(hiring)}
    yield step("companies", f"Funding, headcount and growth for {len(by_id)} companies", done=True,
               count=len(by_id))

    # 4. leaders - one call for the hiring companies
    yield step("people", f"Finding founders and CTOs at {len(hiring)} companies (POST /person/search)")
    people = cd.search_leaders(hiring, limit=len(hiring) * 3)
    people_by_company: dict[int, list[dict]] = {}
    for p in people:
        for cur in (p.get("experience", {}).get("employment_details", {}).get("current") or []):
            cid = cur.get("crustdata_company_id")
            if cid in hiring:
                people_by_company.setdefault(cid, []).append({
                    "name": p["basic_profile"]["name"],
                    "title": cur.get("title") or p["basic_profile"].get("current_title"),
                    "headline": p["basic_profile"].get("headline"),
                    "location": (p["basic_profile"].get("location") or {}).get("full_location"),
                    "linkedin": (p.get("social_handles", {}).get("professional_network_identifier") or {}).get("profile_url"),
                    "has_business_email": (p.get("contact") or {}).get("has_business_email"),
                })
                break
    for cid in people_by_company:
        people_by_company[cid].sort(key=lambda x: _contact_rank(x["title"]))
    yield step("people", f"Found decision makers at {len(people_by_company)} companies", done=True,
               count=sum(len(v) for v in people_by_company.values()))

    # 5. assemble + outreach
    leads = []
    for cid in hiring:
        c = by_id.get(cid, {"basic_info": {"name": names[cid]}})
        bi, f, hc = c.get("basic_info", {}), c.get("funding") or {}, c.get("headcount") or {}
        js = sorted(jobs_by_company[cid], key=lambda j: _job_score(j['title'], kws), reverse=True)
        contacts = people_by_company.get(cid, [])
        leads.append({
            "company_id": cid,
            "name": bi.get("name") or names[cid],
            "domain": bi.get("primary_domain"),
            "website": bi.get("website"),
            "linkedin": bi.get("professional_network_url"),
            "description": bi.get("description"),
            "founded": bi.get("year_founded"),
            "hq": (c.get("locations") or {}).get("headquarters"),
            "headcount": hc.get("total"),
            "growth_6m": round((hc.get("growth_percent") or {}).get("6m") or 0, 1),
            "funding_label": _funding_label(f),
            "last_fundraise_date": (f.get("last_fundraise_date") or "")[:10] or None,
            "total_funding_usd": f.get("total_investment_usd"),
            "investors": (f.get("investors") or [])[:4],
            "jobs": js,
            "contact": contacts[0] if contacts else None,
            "other_contacts": contacts[1:3],
        })

    yield step("outreach", "Writing personal outreach" + (f" with {llm_label()}" if llm_label() else " (templates)"))
    messages, outreach_source = write_outreach(leads, sender)
    for lead in leads:
        m = messages.get(lead["company_id"], {})
        lead["subject"], lead["message"] = m.get("subject"), m.get("message")
    yield step("outreach", f"{len(messages)} messages ready", done=True)

    yield _result(query, plan, plan_source, leads, cd, t0, outreach_source)


def _result(query, plan, plan_source, leads, cd: Crustdata, t0, outreach_source) -> dict:
    return {
        "type": "result",
        "query": query,
        "plan": plan,
        "plan_source": plan_source,
        "outreach_source": outreach_source,
        "leads": leads,
        "api_calls": [vars(c) for c in cd.calls],
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }
