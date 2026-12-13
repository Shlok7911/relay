# Cross-reference Guide

| Query area | Primary source | Join / corroborating source |
|---|---|---|
| Company identity, offices, departments | `01_Corporate/company_overview.md` | `08_Datasets/department_master.csv` |
| Spend authority and budget governance | `02_Finance/financial_management_policy.md` | `03_Procurement/procurement_and_purchasing_policy.md` |
| Consolidated financials | `08_Datasets/financial_quarterly_summary.csv` | Annual reports and quarterly notes |
| Expenses and supplier spend | `08_Datasets/expense_transactions.csv` | Vendor master by vendor_id |
| Department budget remaining | `08_Datasets/department_budgets_quarterly.csv` | Budgeting guide |
| Supplier owner and ACV | Vendor master | Contract register and contract document |
| Renewal, SLA, termination | Individual contract markdown | Vendor master for owner |
| PO, invoice and payment | PO and invoice CSVs | Vendor master, project register |
| Projects | Project register | Expenses and QBRs |
| SOPs | Operations SOP folder | Finance and procurement policies |
| Risk | Risk register CSV | Risk framework and QBRs |
| Management decisions | QBR markdowns | Project, risk and budget records |
| RAG benchmark | Evaluation CSV | All cited sources |

Stable keys: vendor_id, project_id, department, cost_center, po_number, invoice_reference, risk_id, transaction_id, employee_ref, and fiscal_year + fiscal_quarter.
