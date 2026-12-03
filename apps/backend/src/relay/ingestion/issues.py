"""Delete ingestion-origin issues that belong to a replaced preview or snapshot.

Relationship issues stay attached to their snapshot and cascade with it.
"""

from uuid import UUID

from sqlalchemy import delete, or_
from sqlalchemy.orm import Session

from relay.models import ImportIssue
from relay.models.enums import IssueOrigin


def delete_ingestion_issues(
    session: Session,
    job_id: UUID,
    *,
    mapping_revision: int | None = None,
) -> None:
    """Remove ingestion issues for a job, or for one mapping revision.

    A null revision removes every ingestion issue on the job. A specific
    revision also removes legacy issues that never recorded a revision, matching
    the database trigger.
    """

    statement = delete(ImportIssue).where(
        ImportIssue.job_id == job_id,
        ImportIssue.origin == IssueOrigin.INGESTION,
    )
    if mapping_revision is not None:
        statement = statement.where(
            or_(
                ImportIssue.mapping_revision == mapping_revision,
                ImportIssue.mapping_revision.is_(None),
            )
        )
    session.execute(statement)
