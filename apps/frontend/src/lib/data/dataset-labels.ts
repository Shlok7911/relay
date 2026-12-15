/**
 * Presentation labels for known dataset identifiers.
 * Canonical API identifiers are never changed — this is display-only.
 */
const KNOWN_DATASET_LABELS: Record<string, string> = {
  purchase_orders: "Purchase Orders",
  vendor_master: "Vendor Directory",
  employee_registry: "Employee Directory",
  employee_directory: "Employee Directory",
  employee_reference: "Employee Reference",
  expense_transactions: "Expense Transactions",
  invoices: "Invoices",
  project_register: "Project Register",
  department_master: "Department Directory",
  department_budgets_quarterly: "Department Budgets (Quarterly)",
  financial_quarterly_summary: "Financial Quarterly Summary",
  compensation_bands: "Compensation Bands",
  performance_review_records: "Performance Reviews",
  training_development_records: "Training & Development",
  risk_register: "Risk Register",
  data_dictionary: "Data Dictionary",
  employees: "Employees",
};

/** Human-readable label for a dataset identifier or stored name. */
export function formatDatasetLabel(identifier: string): string {
  const trimmed = identifier.trim();
  if (!trimmed) return identifier;

  const known = KNOWN_DATASET_LABELS[trimmed] ?? KNOWN_DATASET_LABELS[trimmed.toLowerCase()];
  if (known) return known;

  if (!/[_-]/.test(trimmed)) return trimmed;

  return trimmed
    .split(/[_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
