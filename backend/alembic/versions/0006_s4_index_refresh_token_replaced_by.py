"""s4 index refresh_tokens.replaced_by

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23 12:00:00.000000

Written by hand from docs/database.md, like 0001 to 0005.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Deleting a token makes Postgres find the rows whose replaced_by points at it; without
    # this index that is a full scan per deleted token (ADR-058).
    op.create_index("refresh_tokens_replaced_by_idx", "refresh_tokens", ["replaced_by"])


def downgrade() -> None:
    op.drop_index("refresh_tokens_replaced_by_idx", table_name="refresh_tokens")
