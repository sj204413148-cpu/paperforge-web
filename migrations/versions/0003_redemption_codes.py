"""Add redemption_codes table for self-service credit top-ups.

Revision ID: 0003_redemption_codes
Revises: 0002_section_revisions
Create Date: 2027-01-02
"""
from __future__ import annotations

from alembic import op

from paperforge.db_schema import redemption_codes

revision = "0003_redemption_codes"
down_revision = "0002_section_revisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    redemption_codes.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    redemption_codes.drop(bind=op.get_bind(), checkfirst=True)
