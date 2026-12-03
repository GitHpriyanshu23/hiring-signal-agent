"""Exports: flat rows for CSV / Google Sheets, and the n8n webhook push."""

from __future__ import annotations

import csv
import io
import os

import httpx

COLUMNS = ["company", "website", "funding", "last_raise", "headcount", "growth_6m_pct", "open_roles",
           "top_role_url", "contact_name", "contact_title", "contact_linkedin", "subject", "message"]


def to_rows(leads: list[dict]) -> list[dict]:
    rows = []
    for l in leads:
        c = l.get("contact") or {}
        rows.append({
            "company": l["name"],
            "website": l.get("website") or l.get("domain"),
            "funding": l.get("funding_label"),
            "last_raise": l.get("last_fundraise_date"),
            "headcount": l.get("headcount"),
            "growth_6m_pct": l.get("growth_6m"),
            "open_roles": "; ".join(j["title"] for j in l["jobs"][:5]),
            "top_role_url": l["jobs"][0].get("url") if l["jobs"] else None,
            "contact_name": c.get("name"),
            "contact_title": c.get("title"),
            "contact_linkedin": c.get("linkedin"),
            "subject": l.get("subject"),
            "message": l.get("message"),
        })
    return rows


def to_csv(leads: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS)
    w.writeheader()
    w.writerows(to_rows(leads))
    return buf.getvalue()


def push_to_n8n(query: str, leads: list[dict]) -> dict:
    url = os.environ.get("N8N_WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("N8N_WEBHOOK_URL is not set in .env")
    resp = httpx.post(url, json={"query": query, "rows": to_rows(leads)}, timeout=30)
    resp.raise_for_status()
    return {"status": resp.status_code, "rows": len(leads)}
