"""来源的自动扫描设置：定时、实时监控、文件稳定检测

Revision ID: 0002_source_watch
Revises: a0f21acc4602
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_source_watch"
down_revision = "a0f21acc4602"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sources", schema=None) as batch_op:
        batch_op.add_column(sa.Column("auto_scan", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(
            sa.Column("scan_interval_minutes", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("watch_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("stability_seconds", sa.Integer(), nullable=False, server_default="20"))
        batch_op.add_column(sa.Column("last_watch_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("sources", schema=None) as batch_op:
        batch_op.drop_column("last_watch_at")
        batch_op.drop_column("stability_seconds")
        batch_op.drop_column("watch_enabled")
        batch_op.drop_column("scan_interval_minutes")
        batch_op.drop_column("auto_scan")