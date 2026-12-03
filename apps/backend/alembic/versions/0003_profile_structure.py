"""Store the structure a mapping profile was confirmed against.

Revision ID: 0003_profile_structure
Revises: 0002_isolation_constraints
Create Date: 2026-12-02

The snapshot is nullable. Profiles created before this revision keep header-only
fingerprint comparison. Confirmation writes the column for every new profile.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_profile_structure"
down_revision: str | Sequence[str] | None = "0002_isolation_constraints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE mapping_profiles ADD COLUMN structure JSONB",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE mapping_profiles DROP COLUMN IF EXISTS structure",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
