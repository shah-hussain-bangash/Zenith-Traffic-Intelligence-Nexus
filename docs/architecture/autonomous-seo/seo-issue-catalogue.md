# Candidate issue catalogue — 63 proposed checks

All entries are **design scope, not implemented or verified live**. A check may produce a recommendation only. "A" means eligible for narrowly pre-authorized low-risk correction with verified connector and backup; "R" means owner review/approval before any change; "D" means diagnose/notify; repairs may need separate approved plan. No unrestricted automation.

| ID | Issue | Planned action | Default |
|---|---|---|---|
| SEO-01 | Broken internal link | Verified replacement URL and diff | A |
| SEO-02 | Broken external link | Verify and suggest alternative | R |
| SEO-03 | HTTP 404 | Diagnose missing page; propose recovery | R |
| SEO-04 | HTTP 500 | Inspect available authorized logs; escalate | D |
| SEO-05 | Redirect chain | Propose simplified redirect | R |
| SEO-06 | Redirect loop | Identify conflicting redirect rules | R |
| SEO-07 | Duplicate URLs | Propose consolidation | R |
| SEO-08 | Missing canonical | Recommend target from evidence | R |
| SEO-09 | Incorrect canonical | Preview proposed correction | R |
| SEO-10 | Sitemap error | Validate and propose repair | R |
| SEO-11 | Robots.txt error | Review directives and proposed crawl change | R |
| SEO-12 | Incorrect noindex | Verify intent and propose correction | R |
| SEO-13 | Missing title | Generate scoped title | A |
| SEO-14 | Duplicate title | Propose unique title | R |
| SEO-15 | Missing meta description | Propose relevant description | A |
| SEO-16 | Incorrect H1 | Propose appropriate heading | R |
| SEO-17 | Poor heading hierarchy | Propose revised semantic structure | R |
| SEO-18 | Missing ALT text | Generate accurate descriptive ALT | A |
| SEO-19 | Thin content | Recommend factual useful additions | R |
| SEO-20 | Duplicate content | Propose consolidation or rewrite | R |
| SEO-21 | Outdated content | Verify facts and draft update | R |
| SEO-22 | Missing relevant FAQs | Draft reviewed FAQs | R |
| SEO-23 | Weak internal linking | Suggest relevant destination and anchor | R |
| SEO-24 | Keyword cannibalization | Identify overlapping pages | D |
| SEO-25 | Weak landing relevance | Recommend content and intent improvements | R |
| SEO-26 | Missing structured data | Generate validated page-matching markup | R |
| SEO-27 | Invalid schema | Validate and propose correction | R |
| SEO-28 | Slow loading | Diagnose measured bottleneck | D |
| SEO-29 | Oversized image | Compress safely with original preserved | A |
| SEO-30 | Broken image | Identify missing asset and review replacement | R |
| SEO-31 | Excessive JavaScript | Recommend scoped optimization | R |
| SEO-32 | Excessive CSS | Recommend scoped optimization | R |
| SEO-33 | Cache configuration | Preview and stage settings | R |
| SEO-34 | Poor LCP | Diagnose primary content latency | R |
| SEO-35 | Poor INP | Diagnose interaction delays | R |
| SEO-36 | Poor CLS | Identify layout shifts and propose fix | R |
| SEO-37 | Mobile responsiveness | Recommend tested responsive fix | R |
| SEO-38 | Accessibility | Identify and propose verified accessibility improvement | R |
| SEO-39 | Crawled not indexed | Diagnose quality, canonical and duplication | D |
| SEO-40 | Discovered not indexed | Diagnose crawl access and internal links | D |
| SEO-41 | Blocked pages | Identify intentional/unintentional restrictions | R |
| SEO-42 | Sitemap submission errors | Validate mapping; recommend resubmission | R |
| SEO-43 | Keyword ranking decline | Compare exact GSC evidence | D |
| SEO-44 | Low CTR | Recommend title and description review | R |
| SEO-45 | Content gaps | Identify relevant missing topics | R |
| SEO-46 | Low organic impressions | Analyze visibility; propose work | D |
| SEO-47 | First-page opportunities | Prioritize relevant query/page work | D |
| SEO-48 | Missing GA4 tag | Confirm configuration and repair proposal | R |
| SEO-49 | Wrong Measurement ID | Validate approved property mapping | R |
| SEO-50 | Duplicate GA4 tracking | Diagnose duplicate implementations | R |
| SEO-51 | Zero recorded traffic | Separate tag failure, missing data and actual zero | D |
| SEO-52 | Missing lead events | Verify genuine form instrumentation, not generate events | R |
| SEO-53 | Traffic decline | Analyze historical acquisition channels | D |
| SEO-54 | Poor engagement | Diagnose landing pages using observed metrics | D |
| SEO-55 | Abnormal traffic spike | Flag suspicious or unexplained observation | D |
| SEO-56 | SSL error/expiry | Diagnose and support approved renewal | R |
| SEO-57 | DNS error | Diagnose and propose exact DNS change | R |
| SEO-58 | Downtime | Availability diagnosis and alert | D |
| SEO-59 | Domain expiry | Notify authorized owner | D |
| SEO-60 | Hosting errors | Review authorized infrastructure evidence | D |
| SEO-61 | Plugin conflicts | Diagnose and propose tested recovery | R |
| SEO-62 | Outdated plugins | Stage a tested approved update | R |
| SEO-63 | Broken functionality | Verify current behavior and propose regression-tested repair | R |

## Acceptance for each issue

1. Fixture demonstrates detection and no false detection for healthy control.
2. Finding identifies site and affected resource, confidence and reproducible evidence.
3. Recommendation is typed, scope-limited and policy validated; unsupported action remains diagnostic.
4. Any write requires exact approval or a versioned preauthorization, tested backup, precondition check and idempotency.
5. Verification demonstrates the targeted fix without regressions; failure preserves evidence and rolls back or escalates.
6. Every finding and attempted repair has a traceable daily history. No outcome claim without evidence.
