# Business Operations & Intelligence — RAG Knowledge Base

**Company:** Northstar Systems Group (NSG)  
**Created:** 2026-12-13  
**Purpose:** Synthetic enterprise repository for RAG retrieval, financial calculation, policy lookup, cross-document joins and evidence-gap evaluation.

## Company profile
London-headquartered B2B software and managed-services group founded in 2022. 960 employees, seven departments, four offices: London, Doha, Singapore and Toronto. Fiscal year is calendar year; reporting currency USD.

## Folder structure
- `01_Corporate/`: overview, organization, locations, terminology.
- `02_Finance/`: financial policy, annual reports, quarterly notes, budgeting guide.
- `03_Procurement/`: sourcing, approvals, invoice and PO controls.
- `04_Vendors_Contracts/`: vendor process, directory dataset, contract register and 18 contracts.
- `05_Operations_SOPs/`: 13 detailed standard operating procedures.
- `06_Risk_Compliance/`: risk framework.
- `07_Management_Reviews/`: six QBRs and recorded decisions.
- `08_Datasets/`: structured CSV datasets and data dictionary.
- `09_RAG_Evaluation/`: 44 questions with expected answers and evidence references.

## Dataset inventory
| CSV | Rows | Key |
|---|---:|---|
| expense_transactions.csv | 1,200 | transaction_id |
| department_budgets_quarterly.csv | 84 | fiscal_year + quarter + department |
| vendor_master.csv | 40 | vendor_id |
| purchase_orders.csv | 120 | po_number |
| invoices.csv | 120 | invoice_reference |
| project_register.csv | 22 | project_id |
| risk_register.csv | 14 | risk_id |
| financial_quarterly_summary.csv | 12 | fiscal_year + quarter |
| department_master.csv | 7 | department_id |
| employee_reference.csv | 170 | employee_ref |
| rag_evaluation_questions_and_answer_key.csv | 48 | question_id |

## Relationships
- Expense `vendor_id` → vendor master `vendor_id`; `project_id` → project register `project_id`; `cost_center` → department master.
- PO `vendor_id` → vendor master; PO `invoice_reference` ↔ invoice `invoice_reference`.
- Invoice `po_number` → PO `po_number`; invoice/project fields join to project register.
- Budget `department` → department master; QBRs cite stable project and risk IDs.
- Contracts identify vendor ID and relationship owner; contract register maps contract IDs to vendor records.

## Conventions and evidence caveats
1. Expense `amount_in_reporting_currency` is authoritative USD for aggregations. Local currency amount is converted using fixed synthetic rates: USD 1.000, GBP 1.270, QAR 0.2747, SGD 0.744, CAD 0.735, EUR 1.090.
2. Vendor annual contract values and contract documents are USD.
3. Annual approved budget repeats on each quarterly row; never sum that repeated column. Sum quarterly allocations and actuals.
4. Expense transactions are a synthetic ledger sample and do not reconcile to consolidated P&L. Budget dataset is a separately modelled control dataset.
5. Quarterly financial summary is authoritative for consolidated P&L arithmetic. Annual reports sum its four quarters.
6. Financial summary is not a complete statutory balance sheet or cash flow statement. Closing cash, debt and customer-level revenue by country are not provided.
7. POs and invoices are 1:1 by invoice reference. Two invoice rows are flagged for duplicate review.
8. All records are fictional. Contract documents are test artifacts, not legal advice or enforceable agreements.
9. Missing evidence must be reported as missing rather than inferred.

## RAG evaluation
Use `09_RAG_Evaluation/rag_evaluation_questions_and_answer_key.csv`. Require citations to filenames and record IDs. Test exact lookups, arithmetic, policy interpretation, cross-document joins, historical decisions and explicit abstention where evidence is absent.
