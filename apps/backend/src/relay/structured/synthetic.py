"""Synthetic Northstar workbooks for development. These are not production records."""

from io import BytesIO

from openpyxl import Workbook


def build_northstar_workbook() -> bytes:
    workbook = Workbook()
    employees = workbook.active
    employees.title = "Employees"
    employees.append(["employee_id", "employee_name", "department", "email", "hire_date", "currency"])
    employees.append(["E-1001", "Amina Rahman", "Finance", "amina.rahman@northstar.example", "2021-03-14", "AED"])
    employees.append(["E-1002", "Jonas Keller", "Engineering", "jonas.keller@northstar.example", "2019-11-02", "EUR"])
    employees.append(["E-1003", None, "Operations", None, "not-a-date", "USD"])
    employees.append(["E-1001", "Lina Rahman", "Finance", "lina.rahman@northstar.example", "2021-03-14", "aed"])

    vendors = workbook.create_sheet("Vendors")
    vendors.append(["vendor_id", "vendor_name", "currency"])
    vendors.append(["V-200", "Helix Supplies", "EUR"])
    vendors.append(["V-201", "Acme Facilities", "AED"])
    vendors.append(["V-200", "Helix Supplies", "EUR"])

    invoices = workbook.create_sheet("Invoices")
    invoices.append(["invoice_number", "vendor_id", "invoice_date", "due_date", "amount", "currency", "project_id"])
    invoices.append(["INV-5001", "V-200", "2026-01-15", "2026-02-14", 12500, "EUR", "P-10"])
    invoices.append(["INV-5002", "V-201", "32/13/2026", "2026-03-01", 800, "USD", "P-11"])
    invoices.append(["INV-5001", "V-200", "2026-01-20", "2026-02-20", 4000, "EUR", "P-10"])
    invoices["E2"] = "$12500"

    expenses = workbook.create_sheet("Expenses")
    expenses.append(["expense_id", "employee_id", "expense_date", "amount", "currency", "project_id"])
    expenses.append(["X-1", "E-1001", "2026-01-12", 86.4, "AED", "P-10"])
    expenses.append(["X-2", "E-1002", "yesterday", 120, "EUR", "P-11"])

    budgets = workbook.create_sheet("Budgets")
    budgets.append(["department_id", "budget_period", "budget_amount", "currency"])
    budgets.append(["D-1", "FY2026", 2400000, "AED"])
    budgets.append(["D-2", "FY2026", 5100000, "EUR"])

    projects = workbook.create_sheet("Projects")
    projects.append(["project_id", "project_name", "department", "budget_amount", "currency"])
    projects.append(["P-10", "Harbor Ledger", "Finance", 800000, "EUR"])
    projects.append(["P-11", "Atlas Relay", "Engineering", 1200000, "USD"])

    orders = workbook.create_sheet("Purchase Orders")
    orders.append(["po_number", "vendor_id", "project_id", "amount", "currency"])
    orders.append(["PO-900", "V-200", "P-10", 5000, "EUR"])
    orders.append(["PO-901", "V-201", "P-11", 1500, "USD"])

    supplies = workbook.create_sheet("Office Supplies")
    supplies.append(["item_code", "color", "qty_on_hand"])
    supplies.append(["PEN-1", "Teal", 40])
    supplies.append(["PEN-1", "Teal", 40])
    supplies["D2"] = "=C2"

    workbook.create_sheet("Empty")

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()
