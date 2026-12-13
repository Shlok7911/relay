# Cross-Reference Guide — Business Operations + People, Culture & Workplace

## Shared company identity
- Company: Northstar Systems Group (NSG)
- Headquarters: London, United Kingdom
- Offices: London, Doha, Singapore, Toronto
- Fiscal year: calendar year (1 January–31 December)
- Group reporting currency: USD
- Departments and cost centres:
  - Engineering — CC-100
  - Product — CC-200
  - Sales — CC-300
  - Marketing — CC-400
  - People & Culture — CC-500
  - Finance & Legal — CC-600
  - Operations — CC-700

## Shared employee keys
The HR `employee_directory.csv.employee_id` joins exactly to Business Operations `08_Datasets/employee_reference.csv.employee_ref`. The 170 IDs EMP-1001 through EMP-1170 are shared. HR employee names and job details are synthetic enrichment; the original business reference file is authoritative only for its own fields.

## Shared approval and spend governance
Employee expense limits in PC-005 must be read alongside the Business Operations procurement policy and SOPs. Employee expense reimbursement does not authorise supplier commitments or bypass procurement, purchase-order, vendor onboarding or delegated financial approval requirements. For a conflict, use the stricter applicable approval and escalate to Finance/Procurement.

## Evidence boundaries
- HR policy baseline is synthetic and not legal advice.
- The HR datasets are generated examples and are not connected to a live HRIS.
- The business operations employee reference does not contain individual compensation, leave or benefit entitlements.
- The HR pack intentionally does not encode local statutory leave/notice rules for UK, Qatar, Singapore or Canada. It instructs HR to validate current local law.
- Do not infer a person's net salary, medical diagnosis, legal status or live benefit coverage from these datasets.
