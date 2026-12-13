# People, Culture & Workplace — RAG Knowledge Base

**Company:** Northstar Systems Group (NSG)  
**Created:** 2026-12-13  
**Effective policy baseline:** 1 January 2026  
**Purpose:** Synthetic enterprise HR corpus for policy retrieval, eligibility reasoning, calculations, cross-document joins and evidence-gap evaluation.

## Company consistency
This is the HR companion corpus for the existing Business Operations & Intelligence knowledge base. It uses the same London-headquartered B2B software and managed-services group, 960-person planning baseline, offices (London, Doha, Singapore, Toronto), seven departments/cost centres, calendar fiscal year and USD group reporting currency. HR dataset records reuse the exact 170 employee reference IDs EMP-1001–EMP-1170 from the business corpus.

## Contents
- 14 substantial policy/procedure documents plus 12 operational HR SOPs.
- 6 structured CSV datasets: employee directory, leave balances, benefits register, compensation bands, training records and performance reviews.
- 170 synthetic employee records.
- 48 RAG evaluation questions with expected answers, source references and abstention flags.
- Data dictionary, document index, cross-reference guide and file manifest.

## Important caveats
All people, policies, compensation and records are fictional. Policies are global synthetic baselines, not legal advice. Country-specific statutory entitlements are intentionally not invented; HR must verify current local law and signed employment terms. Dataset values are illustrative, not live HRIS/payroll data. Compensation bands are not individual salaries. Do not infer individual net pay, medical details or live coverage.

## Folder structure
- `01_People_Culture/`
- `02_Leave_Time_Off/`
- `03_Compensation_Payroll/`
- `04_Benefits/`
- `05_Expenses_Reimbursements/`
- `06_Performance_Career/`
- `07_Recruitment_Onboarding/`
- `08_Workplace_Remote/`
- `09_Conduct_Wellbeing/`
- `10_HR_SOPs/`
- `11_Datasets/`
- `12_RAG_Evaluation/`

## RAG guidance
Chunk policy documents by heading. Preserve document IDs, versions, effective dates and section headings in metadata. Treat CSVs as structured records; retain primary keys. Require source filenames and record IDs in answers. If evidence is absent, abstain explicitly. Use `CROSS_REFERENCE_GUIDE.md` when joining to the Business Operations corpus.
