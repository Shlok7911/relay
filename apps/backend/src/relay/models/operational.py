"""Workspace-scoped operational records created by a committed import.

Business keys are unique inside a workspace. Reference columns store the
target business key, and the composite foreign key includes workspace_id so
a row cannot point at another workspace.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from relay.models.base import Base

_JOB_LEVELS = ", ".join(f"'L{level}'" for level in range(1, 11))
_EMPLOYMENT = "'active', 'on_leave', 'terminated'"


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _workspace() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _custom() -> Mapped[dict]:
    return mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


def _string(length: int, *, required: bool = False) -> Mapped[str | None]:
    return mapped_column(String(length), nullable=not required)


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_employees_id_workspace"),
        UniqueConstraint("workspace_id", "employee_id", name="uq_employees_workspace_employee_id"),
        CheckConstraint("length(btrim(employee_id)) > 0", name="employee_id_present"),
        CheckConstraint(
            f"job_level IS NULL OR job_level IN ({_JOB_LEVELS})",
            name="job_level",
        ),
        CheckConstraint(
            f"employment_status IS NULL OR employment_status IN ({_EMPLOYMENT})",
            name="employment_status",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "manager_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_employees_manager_workspace_employees",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_employees_workspace_manager", "workspace_id", "manager_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    employee_id: Mapped[str] = mapped_column(String(64), nullable=False)
    full_name: Mapped[str | None] = _string(255)
    email: Mapped[str | None] = _string(255)
    job_level: Mapped[str | None] = mapped_column(String(8))
    job_level_title: Mapped[str | None] = _string(128)
    manager_id: Mapped[str | None] = mapped_column(String(64))
    department: Mapped[str | None] = _string(128)
    job_title: Mapped[str | None] = _string(128)
    location: Mapped[str | None] = _string(128)
    employment_status: Mapped[str | None] = mapped_column(String(32))
    join_date: Mapped[datetime | None] = mapped_column(Date)
    is_department_leader: Mapped[bool | None] = mapped_column(Boolean)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class HrRequest(Base):
    __tablename__ = "hr_requests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_hr_requests_id_workspace"),
        UniqueConstraint("workspace_id", "hr_request_id", name="uq_hr_requests_workspace_hr_request_id"),
        CheckConstraint("length(btrim(hr_request_id)) > 0", name="hr_request_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "employee_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_hr_requests_employee_workspace_employees",
            ondelete="RESTRICT",
        ),
        Index("ix_hr_requests_workspace_employee", "workspace_id", "employee_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    hr_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    employee_id: Mapped[str] = mapped_column(String(64), nullable=False)
    request_type: Mapped[str | None] = _string(128)
    status: Mapped[str | None] = _string(64)
    submitted_on: Mapped[datetime | None] = mapped_column(Date)
    description: Mapped[str | None] = _string(4000)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Vendor(Base):
    __tablename__ = "vendors"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_vendors_id_workspace"),
        UniqueConstraint("workspace_id", "vendor_id", name="uq_vendors_workspace_vendor_id"),
        CheckConstraint("length(btrim(vendor_id)) > 0", name="vendor_id_present"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    vendor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str | None] = _string(255)
    email: Mapped[str | None] = _string(255)
    status: Mapped[str | None] = _string(64)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class VendorTicket(Base):
    __tablename__ = "vendor_tickets"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_vendor_tickets_id_workspace"),
        UniqueConstraint(
            "workspace_id",
            "vendor_ticket_id",
            name="uq_vendor_tickets_workspace_vendor_ticket_id",
        ),
        CheckConstraint("length(btrim(vendor_ticket_id)) > 0", name="vendor_ticket_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "vendor_id"],
            ["vendors.workspace_id", "vendors.vendor_id"],
            name="fk_vendor_tickets_vendor_workspace_vendors",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "assignee_employee_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_vendor_tickets_assignee_workspace_employees",
            ondelete="RESTRICT",
        ),
        Index("ix_vendor_tickets_workspace_vendor", "workspace_id", "vendor_id"),
        Index("ix_vendor_tickets_workspace_assignee", "workspace_id", "assignee_employee_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    vendor_ticket_id: Mapped[str] = mapped_column(String(64), nullable=False)
    vendor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    assignee_employee_id: Mapped[str | None] = mapped_column(String(64))
    subject: Mapped[str | None] = _string(255)
    status: Mapped[str | None] = _string(64)
    opened_on: Mapped[datetime | None] = mapped_column(Date)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class ExpenseClaim(Base):
    __tablename__ = "expense_claims"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_expense_claims_id_workspace"),
        UniqueConstraint(
            "workspace_id",
            "expense_claim_id",
            name="uq_expense_claims_workspace_expense_claim_id",
        ),
        CheckConstraint("length(btrim(expense_claim_id)) > 0", name="expense_claim_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "employee_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_expense_claims_employee_workspace_employees",
            ondelete="RESTRICT",
        ),
        Index("ix_expense_claims_workspace_employee", "workspace_id", "employee_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    expense_claim_id: Mapped[str] = mapped_column(String(64), nullable=False)
    employee_id: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency: Mapped[str | None] = _string(8)
    submitted_on: Mapped[datetime | None] = mapped_column(Date)
    status: Mapped[str | None] = _string(64)
    description: Mapped[str | None] = _string(4000)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_approvals_id_workspace"),
        UniqueConstraint("workspace_id", "approval_id", name="uq_approvals_workspace_approval_id"),
        CheckConstraint("length(btrim(approval_id)) > 0", name="approval_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "expense_claim_id"],
            ["expense_claims.workspace_id", "expense_claims.expense_claim_id"],
            name="fk_approvals_expense_claim_workspace_expense_claims",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "approver_employee_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_approvals_approver_workspace_employees",
            ondelete="RESTRICT",
        ),
        Index("ix_approvals_workspace_expense_claim", "workspace_id", "expense_claim_id"),
        Index("ix_approvals_workspace_approver", "workspace_id", "approver_employee_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    approval_id: Mapped[str] = mapped_column(String(64), nullable=False)
    expense_claim_id: Mapped[str] = mapped_column(String(64), nullable=False)
    approver_employee_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str | None] = _string(64)
    decided_on: Mapped[datetime | None] = mapped_column(Date)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_clients_id_workspace"),
        UniqueConstraint("workspace_id", "client_id", name="uq_clients_workspace_client_id"),
        CheckConstraint("length(btrim(client_id)) > 0", name="client_id_present"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str | None] = _string(255)
    email: Mapped[str | None] = _string(255)
    status: Mapped[str | None] = _string(64)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class ClientTicket(Base):
    __tablename__ = "client_tickets"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_client_tickets_id_workspace"),
        UniqueConstraint(
            "workspace_id",
            "client_ticket_id",
            name="uq_client_tickets_workspace_client_ticket_id",
        ),
        CheckConstraint("length(btrim(client_ticket_id)) > 0", name="client_ticket_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "client_id"],
            ["clients.workspace_id", "clients.client_id"],
            name="fk_client_tickets_client_workspace_clients",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "assignee_employee_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_client_tickets_assignee_workspace_employees",
            ondelete="RESTRICT",
        ),
        Index("ix_client_tickets_workspace_client", "workspace_id", "client_id"),
        Index("ix_client_tickets_workspace_assignee", "workspace_id", "assignee_employee_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    client_ticket_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    assignee_employee_id: Mapped[str | None] = mapped_column(String(64))
    subject: Mapped[str | None] = _string(255)
    status: Mapped[str | None] = _string(64)
    opened_on: Mapped[datetime | None] = mapped_column(Date)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Meeting(Base):
    __tablename__ = "meetings"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_meetings_id_workspace"),
        UniqueConstraint("workspace_id", "meeting_id", name="uq_meetings_workspace_meeting_id"),
        CheckConstraint("length(btrim(meeting_id)) > 0", name="meeting_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "client_id"],
            ["clients.workspace_id", "clients.client_id"],
            name="fk_meetings_client_workspace_clients",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "organizer_employee_id"],
            ["employees.workspace_id", "employees.employee_id"],
            name="fk_meetings_organizer_workspace_employees",
            ondelete="RESTRICT",
        ),
        Index("ix_meetings_workspace_client", "workspace_id", "client_id"),
        Index("ix_meetings_workspace_organizer", "workspace_id", "organizer_employee_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    meeting_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str | None] = mapped_column(String(64))
    organizer_employee_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str | None] = _string(255)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_feedback_id_workspace"),
        UniqueConstraint("workspace_id", "feedback_id", name="uq_feedback_workspace_feedback_id"),
        CheckConstraint("length(btrim(feedback_id)) > 0", name="feedback_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "client_id"],
            ["clients.workspace_id", "clients.client_id"],
            name="fk_feedback_client_workspace_clients",
            ondelete="RESTRICT",
        ),
        Index("ix_feedback_workspace_client", "workspace_id", "client_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    feedback_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_on: Mapped[datetime | None] = mapped_column(Date)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    comments: Mapped[str | None] = _string(4000)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_invoices_id_workspace"),
        UniqueConstraint("workspace_id", "invoice_id", name="uq_invoices_workspace_invoice_id"),
        CheckConstraint("length(btrim(invoice_id)) > 0", name="invoice_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "client_id"],
            ["clients.workspace_id", "clients.client_id"],
            name="fk_invoices_client_workspace_clients",
            ondelete="RESTRICT",
        ),
        Index("ix_invoices_workspace_client", "workspace_id", "client_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    invoice_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency: Mapped[str | None] = _string(8)
    issued_on: Mapped[datetime | None] = mapped_column(Date)
    due_on: Mapped[datetime | None] = mapped_column(Date)
    status: Mapped[str | None] = _string(64)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_payments_id_workspace"),
        UniqueConstraint("workspace_id", "payment_id", name="uq_payments_workspace_payment_id"),
        CheckConstraint("length(btrim(payment_id)) > 0", name="payment_id_present"),
        ForeignKeyConstraint(
            ["workspace_id", "invoice_id"],
            ["invoices.workspace_id", "invoices.invoice_id"],
            name="fk_payments_invoice_workspace_invoices",
            ondelete="RESTRICT",
        ),
        Index("ix_payments_workspace_invoice", "workspace_id", "invoice_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    workspace_id: Mapped[uuid.UUID] = _workspace()
    payment_id: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_id: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency: Mapped[str | None] = _string(8)
    paid_on: Mapped[datetime | None] = mapped_column(Date)
    method: Mapped[str | None] = _string(64)
    custom_attributes: Mapped[dict] = _custom()
    created_at: Mapped[datetime] = _created()
