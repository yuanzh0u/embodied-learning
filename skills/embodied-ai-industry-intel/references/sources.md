# 18 Source Families

Fixed registry in `embodied_learning/industry/sources.py` (`SOURCE_SPECS`, length asserted = 18).
Each family has a tier, primary fact types, access mode, base URLs, rate group and optional auth env.

| # | family | label | tier | access | rate group | facts |
|---:|---|---|---|---|---|---|
| 1 | `arxiv` | arXiv API / RSS | A | api | arxiv | products, patents_count |
| 2 | `academic_graph` | Semantic Scholar / OpenAlex / Crossref | A | api | crossref | company_profile, products |
| 3 | `github` | GitHub REST API | A | api | github | company_profile, products, hiring |
| 4 | `huggingface` | Hugging Face Hub API | A | api | huggingface | products, company_profile |
| 5 | `official_site` | 企业官网与 Newsroom | B | mixed | industry_site | profile, products, customers, partnerships, facilities, leadership |
| 6 | `careers_ats` | 招聘页与 ATS (Greenhouse/Lever/Ashby) | B | mixed | industry_site | hiring, profile, facilities |
| 7 | `sec_edgar` | SEC EDGAR (data.sec.gov) | A | api | sec | funding, revenue, public_market, leadership, facilities |
| 8 | `crunchbase` | Crunchbase | A | mixed | crunchbase | funding, valuation, total_funding, profile, leadership |
| 9 | `cn_registry` | 中国工商与创投公开页 | B | mixed | industry_site | profile, funding, equity_chain, leadership |
| 10 | `patents` | USPTO/EPO/WIPO/Google Patents | A | mixed | patents | patents_count, products, profile |
| 11 | `industry_media` | TechCrunch / The Robot Report / IEEE Spectrum / 36Kr | C | rss | industry_site | products, customers, sales, funding, partnerships |
| 12 | `industry_reports` | IFR 等协会与研究报告 | B | mixed | industry_site | profile, sales, revenue, policy, other |
| 13 | `gov_policy` | 政府与监管公开公告 | A | mixed | industry_site | policy, profile, funding |
| 14 | `product_reviews` | Product Hunt / G2 / App Store (iTunes API) | B | mixed | app_store | products, customers |
| 15 | `video_demos` | YouTube / Bilibili | C | mixed | industry_site | products, customers |
| 16 | `community_social` | Reddit / Hacker News / X | D | api | industry_site | other (calibration only) |
| 17 | `conferences_awards` | ICRA/CoRL/IROS/CES/WAIC 榜单与奖项 | B | mixed | industry_site | awards, products, profile |
| 18 | `public_knowledge` | Wikipedia / Wikidata | D | api | industry_site | profile (entity baseline only) |

## Tiers

- **A** — structured or authoritative first-hand (official APIs, filings, academic databases).
- **B** — first-party public company/institution material (official sites, careers, product pages, conferences, reports).
- **C** — second-hand reporting and demos (media, video).
- **D** — community and public knowledge; discovery/calibration only, never supports an accepted fact alone.

## Status semantics

`ok | partial | blocked | needs_key | unreachable | not_attempted`.

- Any non-`ok` status must carry a `reason` (enforced by `check-bundle`).
- Restricted or unreachable hosts degrade through `web_agent.py` (WebSearch/WebFetch via the harness)
  and store explicit `agent-web` excerpt snapshots (`via="agent-web"`); the family tier is unchanged.
- Missing API keys are recorded as `needs_key` with a public-page fallback; structured responses are never fabricated.

## Dedicated search / fetch tool channel

When the host sandbox cannot reach a source directly, the pipeline uses the model gateway's HTTP tools
(`embodied_learning/industry/tools.py`):

| tool | endpoint | behavior |
|---|---|---|
| search | `POST https://www.dmxapi.cn/v1/tools/search` | `{query, count(1–50), need_content}` → `results[{title,url,snippet,summary,content,date}]`, ~0.5s |
| fetch | `POST https://www.dmxapi.cn/v1/tools/fetch` | `{url}` → `{title, content}` Markdown (works for many sites; some return 404 and fall back to search content) |

Key: `DMXAPI_API_KEY` or `ANTHROPIC_AUTH_TOKEN` (env-overridable base URL `INDUSTRY_TOOL_BASE_URL`).
Search results are stored as `via="dmx-tool-search"` (`kind="search-result"`), fetched pages as
`via="dmx-tool-fetch"`; the slow headless WebSearch/WebFetch agent remains the last-resort fallback
when the tool channel is unavailable or returns nothing.
