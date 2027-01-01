"""Add section_revisions table for chapter snapshot & rollback history.

Revision ID: 0002_section_revisions
Revises: 0001_initial
Create Date: 2027-01-02
"""
from __future__ import annotations

from alembic import op

from paperforge.db_schema import section_revisions

revision = "0002_section_revisions"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    section_revisions.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    section_revisions.drop(bind=op.get_bind(), checkfirst=True)
