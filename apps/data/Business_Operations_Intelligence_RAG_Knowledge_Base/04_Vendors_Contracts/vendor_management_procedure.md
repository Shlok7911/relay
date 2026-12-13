# Vendor Management Procedure

| Document control | Value |
|---|---|
| Document ID | VEND-SOP-001 |
| Version | 1.0 |
| Creation date | 2026-12-13 |
| Owner | Head of Procurement |
| Classification | Internal — synthetic test data |

## Lifecycle and scorecard
Procurement owns vendor process; relationship owner is accountable for service outcomes. Risk tier reflects criticality, data access, spend and substitutability. High-risk vendors are reviewed quarterly, medium-risk semi-annually, low-risk annually.

| Evaluation dimension | Weight |
|---|---:|
| Service quality / SLA | 30% |
| Security and privacy | 25% |
| Commercial value | 20% |
| Resilience and continuity | 15% |
| Sustainability and ethics | 10% |

Score below 3.0/5 triggers corrective action. Below 2.5 or material security breach may trigger suspension. Renewal review begins 120 days before expiry; owner submits recommendation by 90 days. Procurement benchmarks price, Legal reviews amendments, Finance confirms budget. Auto-renewals require 120/90/60-day calendar alerts. `vendor_id` is the stable join key; inactive suppliers require formal reactivation.

