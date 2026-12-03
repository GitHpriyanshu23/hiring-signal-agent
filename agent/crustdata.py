"""Thin Crustdata API client.

Design notes (the FDE bits):
- Every request carries the three required headers (auth, x-api-version, content-type).
- Responses are cached on disk, keyed by endpoint + body, so demo re-runs cost no credits
  and never hit the Starter-tier limit of 5 requests/minute.
- Each call is recorded (endpoint, filter, result count, latency) so the UI can show
  exactly which API calls the agent made.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

BASE_URL = "https://api.crustdata.com"
API_VERSION = "2025-11-01"
# Vercel (and other serverless hosts) only allow writes under /tmp.
CACHE_DIR = Path(os.environ.get("CACHE_DIR") or ("/tmp/hiring-signal-cache" if os.environ.get("VERCEL")
                                                 else Path(__file__).resolve().parent.parent / "cache"))
CACHE_TTL_SECONDS = 24 * 3600


class CrustdataError(RuntimeError):
    pass


class CreditsExhausted(CrustdataError):
    """The account has no credits left. The UI and CLI show a friendly note instead of a raw API error."""

    MESSAGE = (
        "Welp, my Crustdata credits are gone. 💸 I'm a fresher hunting for a job, so I didn't buy "
        "a subscription (yet). Plot twist: you can sign up at crustdata.com and get $60 of free credits, "
        "drop your key in .env and this thing is back in business. Thanks for trying it! 🙏"
    )


# Words Crustdata uses when a request is refused for lack of credits (no fixed error code for it).
_CREDIT_WORDS = ("credit", "insufficient", "balance", "quota", "exhausted", "upgrade your plan", "payment")


def _is_out_of_credits(status: int, msg: str) -> bool:
    if status == 402:
        return True
    return status in (400, 401, 403) and any(w in msg.lower() for w in _CREDIT_WORDS)


@dataclass
class CallLog:
    endpoint: str
    body: dict
    status: int
    results: int
    ms: int
    cached: bool


@dataclass
class Crustdata:
    api_key: str
    use_cache: bool = True
    calls: list[CallLog] = field(default_factory=list)

    @classmethod
    def from_env(cls, use_cache: bool = True) -> "Crustdata":
        key = os.environ.get("CRUSTDATA_API_KEY", "").strip()
        if not key:
            raise CrustdataError("CRUSTDATA_API_KEY is not set (add it to .env)")
        return cls(api_key=key, use_cache=use_cache)

    # ---- low level -------------------------------------------------------
    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "x-api-version": API_VERSION,
            "content-type": "application/json",
        }

    def _cache_path(self, path: str, body: dict) -> Path:
        digest = hashlib.sha256((path + json.dumps(body, sort_keys=True)).encode()).hexdigest()[:24]
        return CACHE_DIR / f"{path.strip('/').replace('/', '_')}_{digest}.json"

    def post(self, path: str, body: dict, result_key: str) -> dict:
        cache_file = self._cache_path(path, body)
        if self.use_cache and cache_file.exists() and time.time() - cache_file.stat().st_mtime < CACHE_TTL_SECONDS:
            data = json.loads(cache_file.read_text())
            self.calls.append(CallLog(path, body, 200, len(data.get(result_key, [])), 0, True))
            return data

        start = time.perf_counter()
        for attempt in range(3):
            resp = httpx.post(BASE_URL + path, headers=self._headers(), json=body, timeout=60)
            if resp.status_code != 429:
                break
            # Starter tier is 5 RPM: back off and retry instead of failing the whole run.
            time.sleep(int(resp.headers.get("retry-after", "15")))
        ms = int((time.perf_counter() - start) * 1000)

        if resp.status_code >= 400:
            self.calls.append(CallLog(path, body, resp.status_code, 0, ms, False))
            try:
                msg = resp.json().get("error", {}).get("message", resp.text)
            except ValueError:
                msg = resp.text
            if _is_out_of_credits(resp.status_code, str(msg)):
                raise CreditsExhausted(CreditsExhausted.MESSAGE)
            raise CrustdataError(f"{path} returned {resp.status_code}: {msg[:400]}")

        data = resp.json()
        self.calls.append(CallLog(path, body, resp.status_code, len(data.get(result_key, [])), ms, False))
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(data))
        except OSError:
            pass  # read-only disk: the run still works, it just isn't cached
        return data

    # ---- the three calls the agent makes ---------------------------------
    def search_jobs(self, filters: dict, limit: int) -> list[dict]:
        """Call 1: open roles that match the request. Each listing embeds its company."""
        body = {
            "filters": filters,
            "limit": limit,
            "sorts": [{"field": "metadata.date_added", "order": "desc"}],
            "fields": [
                "job_details.title",
                "job_details.url",
                "job_details.category",
                "job_details.workplace_type",
                "location.raw",
                "metadata.date_added",
                "company.basic_info.crustdata_company_id",
                "company.basic_info.name",
            ],
        }
        return self.post("/job/search", body, "job_listings").get("job_listings", [])

    def get_companies(self, company_ids: list[int]) -> list[dict]:
        """Call 2: firmographics for the hiring companies, in one request."""
        body = {
            "filters": {"field": "crustdata_company_id", "type": "in", "value": company_ids},
            "limit": len(company_ids),
            "fields": [
                "crustdata_company_id",
                "basic_info.name",
                "basic_info.primary_domain",
                "basic_info.website",
                "basic_info.description",
                "basic_info.professional_network_url",
                "basic_info.year_founded",
                "locations.headquarters",
                "headcount.total",
                "headcount.growth_percent",
                "funding.last_round_type",
                "funding.last_round_amount_usd",
                "funding.last_fundraise_date",
                "funding.total_investment_usd",
                "funding.investors",
            ],
        }
        return self.post("/company/search", body, "companies").get("companies", [])

    def search_leaders(self, company_ids: list[int], limit: int) -> list[dict]:
        """Call 3: founders / CXOs currently at those companies, in one request."""
        body = {
            "filters": {"op": "and", "conditions": [
                # NB: filter field is `company_id`; the response calls it `crustdata_company_id`.
                {"field": "experience.employment_details.current.company_id", "type": "in", "value": company_ids},
                {"field": "experience.employment_details.current.seniority_level", "type": "in",
                 "value": ["CXO", "Owner / Partner"]},
            ]},
            "limit": limit,
            "fields": [
                "crustdata_person_id",
                "basic_profile.name",
                "basic_profile.headline",
                "basic_profile.current_title",
                "basic_profile.location.full_location",
                "social_handles.professional_network_identifier.profile_url",
                "contact.has_business_email",
                "experience.employment_details.current.crustdata_company_id",
                "experience.employment_details.current.title",
            ],
        }
        return self.post("/person/search", body, "profiles").get("profiles", [])
