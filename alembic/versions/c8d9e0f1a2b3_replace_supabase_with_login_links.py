"""Replace Supabase identities and beta invites with personal login links (ADR-0028).

An invite becomes an account without a link, so nobody already invited is lost.

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-24 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID

revision = "c8d9e0f1a2b3"
down_revision = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("login_key_hash", sa.String(length=64), nullable=True))
    op.create_unique_constraint("uq_accounts_login_key_hash", "accounts", ["login_key_hash"])
    op.drop_constraint("uq_accounts_supabase_user_id", "accounts", type_="unique")
    op.drop_column("accounts", "supabase_user_id")
    op.execute(
        "INSERT INTO accounts (email) SELECT email FROM beta_invites "
        "WHERE status IN ('invited', 'accepted') "
        "AND NOT EXISTS (SELECT 1 FROM accounts WHERE lower(accounts.email) = beta_invites.email)"
    )
    op.drop_table("beta_invites")


def downgrade() -> None:
    """Restore the schema and re-invite every account; the original Supabase user ids are gone."""
    op.create_table(
        "beta_invites",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="invited"),
        sa.Column("invited_by", UUID(as_uuid=True), nullable=True),
        sa.Column("invited_at", TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("accepted_at", TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email", name="uq_beta_invites_email"),
    )
    op.execute("INSERT INTO beta_invites (email) SELECT DISTINCT lower(email) FROM accounts")
    op.add_column("accounts", sa.Column("supabase_user_id", sa.String(length=128), nullable=True))
    op.execute("UPDATE accounts SET supabase_user_id = id::text")
    op.alter_column("accounts", "supabase_user_id", nullable=False)
    op.create_unique_constraint("uq_accounts_supabase_user_id", "accounts", ["supabase_user_id"])
    op.drop_constraint("uq_accounts_login_key_hash", "accounts", type_="unique")
    op.drop_column("accounts", "login_key_hash")
