# Crustdata API: notes from building the Hiring Signal Agent

These notes come from my first day building on the API as a new self-serve user. I've listed them in the order I ran into them. Each one says what happened, why it slowed me down, and a suggestion.

## 1. Filter field names don't match response field names

- **What happened:** The response returns `company.basic_info.crustdata_company_id` and `experience.employment_details.current.crustdata_company_id`. Filtering on those exact names returns a 400. The filter fields are `company.basic_info.company_id` and `...current.company_id`.
- **Why it matters:** The natural workflow is to read an ID from one response and filter on it in the next call (jobs → people). That workflow fails on the first try.
- **What already helps:** The 400 error says *"Did you mean `...current.company_id`?"*. That got me unstuck in one retry.
- **Suggestion:** Accept both names as aliases, or add a note at the top of each search reference: "filter on `company_id`, returned as `crustdata_company_id`".

## 2. Some fields can be filtered on but not returned

- **What happened:** `basic_info.industries` works in `/company/search` `filters`. Putting it in `fields` returns `400 Invalid fields: basic_info.industries`.
- **Suggestion:** Return every filterable field, or mark which fields are filter-only in the docs.

## 3. Country format differs between input and output

- **What happened:** I filtered with `locations.country in ["India"]`, and the response returned `"country": "IND"`. Job listings return `"India"`.
- **Suggestion:** Use one format everywhere, or document that both are accepted and what each endpoint returns.

## 4. An industry filter can silently shrink the result set

- **What happened:** India plus Seed to Series B matched 5,888 companies. Adding `basic_info.industries (.) "artificial intelligence"` cut that to 8. Filtering job titles for "AI" at the same companies found 123 fresh roles.
- **Why it matters:** The industry tag is much sparser than what companies actually do, and nothing tells you so. I changed my design to start from job posts instead of the industry tag.
- **Suggestion:** Add an autocomplete or values endpoint for industries, as for companies, and a docs recipe: "To find AI companies, filter job titles or descriptions, not only industry."

## 5. Credits vs. dollars

- **What happened:** The dashboard shows a balance of **$60** and prices in dollars ($9 per 1k search records). `GET /account/credits` returns `credits: 200.0`, and the docs price endpoints in credits (0.03 per result).
- **Suggestion:** Show the conversion (1 credit = $0.30?) in the dashboard and the docs, or return dollars from the API too.

## 6. The Starter tier rate limit hits during exploration

- **What happened:** 5 requests per minute on search is fine for a product, but I hit `429` within a few minutes of trying filters by hand.
- **What already helps:** The 429 message is clear and links to the tiers page.
- **Suggestion:** Offer a free count-only mode (for example `limit: 0` returning only `total_count`) with a separate limit. Exploring filters is how developers learn the data, and it currently uses up both credits and rate limit.

## What worked really well

- The three search endpoints share one filter language (`op`/`conditions`, `(.)`, `in`, `=>`), so one helper covered all of them.
- `fields` keeps responses small, and job listings embed company funding and headcount, which saved a call.
- People search with `seniority_level in ["CXO", "Owner / Partner"]` plus a company ID list found a founder or CTO at all 10 hiring companies in one request.
