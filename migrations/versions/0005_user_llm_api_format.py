"""Add user_llm_configs.api_format column for Responses API protocol selection.

Revision ID: 0005_user_llm_api_format
Revises: 0004_token_version_and_job_lease
Create Date: 2027-01-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_user_llm_api_format"
down_revision = "0004_token_version_and_job_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "user_llm_configs" not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns("user_llm_configs")}
    if "api_format" not in cols:
        with op.batch_alter_table("user_llm_configs") as batch_op:
            batch_op.add_column(
                sa.Column("api_format", sa.Text(), nullable=False, server_default="auto")
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "user_llm_configs" not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns("user_llm_configs")}
    if "api_format" in cols:
        with op.batch_alter_table("user_llm_configs") as batch_op:
            batch_op.drop_column("api_format")
