"""Add users.token_version and jobs worker lease heartbeat columns.

Revision ID: 0004_token_version_and_job_lease
Revises: 0003_redemption_codes
Create Date: 2027-01-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_token_version_and_job_lease"
down_revision = "0003_redemption_codes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    user_cols = {c["name"] for c in insp.get_columns("users")}
    if "token_version" not in user_cols:
        with op.batch_alter_table("users") as batch_op:
            batch_op.add_column(
                sa.Column("token_version", sa.Integer(), nullable=False, server_default="1")
            )

    job_cols = {c["name"] for c in insp.get_columns("jobs")}
    with op.batch_alter_table("jobs") as batch_op:
        if "worker_id" not in job_cols:
            batch_op.add_column(
                sa.Column("worker_id", sa.Text(), nullable=False, server_default="")
            )
        if "heartbeat_at" not in job_cols:
            batch_op.add_column(
                sa.Column("heartbeat_at", sa.Float(), nullable=True)
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    job_cols = {c["name"] for c in insp.get_columns("jobs")}
    with op.batch_alter_table("jobs") as batch_op:
        if "heartbeat_at" in job_cols:
            batch_op.drop_column("heartbeat_at")
        if "worker_id" in job_cols:
            batch_op.drop_column("worker_id")

    user_cols = {c["name"] for c in insp.get_columns("users")}
    if "token_version" in user_cols:
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("token_version")
