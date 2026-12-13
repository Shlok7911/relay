# Data Dictionary — People, Culture & Workplace
All records are fictional. Employee keys are reused from the Business Operations & Intelligence corpus.

| File | Rows | Primary key / grain | Important fields |
|---|---:|---|---|
| employee_directory.csv | 170 | employee_id | Department, title, level, manager, location, status, work arrangement |
| leave_balances.csv | 340 | employee_id + leave_type | Annual entitlement, accrued, used, remaining, carry-forward, expiry |
| benefits_register.csv | 680 | employee_id + benefit_type | Eligibility, limit, currency, enrollment |
| compensation_bands.csv | 140 | department + job_level + applicable_location | Min/mid/max annual base salary and local currency |
| training_development_records.csv | 90 | training_id | Employee, course, provider, cost, completion and approval |
| performance_review_records.csv | 170 | employee_id + review_period | Rating, goal completion, strengths, development and promotion recommendation |

## Field notes
- `employee_id` exactly matches `employee_ref` in the Business Operations & Intelligence `employee_reference.csv` (EMP-1001–EMP-1170).
- `manager_id` is a synthetic employee key; blank means no manager is assigned in the generated sample.
- `annual_entitlement` is in working days. `remaining_days` is the generated illustrative balance, not a live HRIS balance.
- Compensation band values are annual base salary in the stated local currency; they are not individual employee salaries.
- Benefits limits are synthetic policy limits; enrollment state is not proof of current insurer coverage.
- Training costs are synthetic USD examples.
- Performance reviews are illustrative records and must not be used for real employment decisions.
