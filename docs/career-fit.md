# Career fit — December 14, 2026

Existing projects cover webhooks, ETL/data quality, retrieval evaluation, ML serving, PostgreSQL transactions, tenant authorization and job leases. SupplyLens adds async HTTP dependency integration and explicit failure policies. It uses synthetic suppliers and contains no model or AI evaluation.

Employer postings checked on December 14 had application controls available:

- [Capgemini Junior Python Developer, Iași, Romania](https://careers.capgemini.com/job/Iasi-Junior-Python-Developer/1427338033/) names Python, REST, web services and application integration, with FastAPI and pytest advantageous. Despite the junior title it requests two years in IT, one year hands-on Python and French/English. This project provides examples of integration and testing; it does not establish eligibility.
- [SimplifyNext AI Engineer (Graduate), Singapore](https://job-boards.greenhouse.io/simplifynext/jobs/4996764007) welcomes 0–3 years and names Python, reusable microservices, API integration and scenario testing. SupplyLens demonstrates supporting backend practices. It does not demonstrate ML training, model evaluation or actual model-provider integration.
- [RapidFort Senior Backend Engineer (Python / Go), Remote](https://job-boards.greenhouse.io/rapidfortinc/jobs/4272902009) names async workflows, timeouts, circuit breakers, caching and comprehensive tests. Its 7+ years, expert Go and production ownership requirements make it a senior skills reference, not an entry-level recommendation.

Request coalescing and explicit stale/degraded results are engineering choices for this project, not asserted requirements in every posting. No hiring, salary or business-outcome promise is made.

Technical references: [Python 3.11 tasks, cancellation and timeouts](https://docs.python.org/3.11/library/asyncio-task.html), [HTTPX2 async streaming](https://httpx2.pydantic.dev/async/). The implementation also checks the installed pinned HTTPX2 API. Third-party libraries retain their own licenses; project code and synthetic data are MIT licensed.
