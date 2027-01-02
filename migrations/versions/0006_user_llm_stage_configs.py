"""Add user_llm_configs.stage_configs column for per-stage independent endpoints.

Revision ID: 0006_user_llm_stage_configs
Revises: 0005_user_llm_api_format
Create Date: 2027-01-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_user_llm_stage_configs"
down_revision = "0005_user_llm_api_format"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "user_llm_configs" not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns("user_llm_configs")}
    if "stage_configs" not in cols:
        with op.batch_alter_table("user_llm_configs") as batch_op:
            batch_op.add_column(
                sa.Column("stage_configs", sa.Text(), nullable=False, server_default="{}")
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "user_llm_configs" not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns("user_llm_configs")}
    if "stage_configs" in cols:
        with op.batch_alter_table("user_llm_configs") as batch_op:
            batch_op.drop_column("stage_configs")
