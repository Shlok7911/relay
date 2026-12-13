# Departmental Budgeting Guide

| Document control | Value |
|---|---|
| Document ID | FIN-GUIDE-002 |
| Version | 1.0 |
| Creation date | 2026-12-13 |
| Owner | FP&A |
| Classification | Internal — synthetic test data |

## Budget mechanics
Quarterly records are in `department_budgets_quarterly.csv`. Annual approved budget is repeated on every quarter row; do not sum that repeated field. Annual actual is the sum of quarterly actuals. Remaining budget is allocation less actual; negative means overrun. Annual allocation phasing is 24%, 25%, 25%, 26%.

## Owners
- Engineering: Maya Chen, cost centre CC-100; CFO is approval owner.
- Product: Daniel Okafor, cost centre CC-200; CFO is approval owner.
- Sales: Sofia Martinez, cost centre CC-300; CFO is approval owner.
- Marketing: Ethan Brooks, cost centre CC-400; CFO is approval owner.
- People & Culture: Priya Nair, cost centre CC-500; CFO is approval owner.
- Finance & Legal: Oliver Grant, cost centre CC-600; CFO is approval owner.
- Operations: Amina Rahman, cost centre CC-700; CFO is approval owner.

FY2025 Marketing is intentionally over budget at 108% of annual budget. FY2026 Operations is intentionally under-utilised at 72% due to deferred facilities and logistics milestones. Use the CSV for exact quarter calculations.

