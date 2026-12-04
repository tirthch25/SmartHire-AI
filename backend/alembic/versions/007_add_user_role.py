"""Add role column to users table for admin access control.

Revision ID: 007_add_user_role
Revises: 006_sync_orm_schema
"""

from typing import Sequence, Union

from alembic import op

revision: str = "007_add_user_role"
down_revision: Union[str, None] = "006_sync_orm_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE public.users "
        "ADD COLUMN IF NOT EXISTS role varchar(20) NOT NULL DEFAULT 'user'"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'ck_users_role'
                  AND conrelid = 'public.users'::regclass
            ) THEN
                ALTER TABLE public.users
                    ADD CONSTRAINT ck_users_role
                    CHECK (role IN ('user', 'admin'));
            END IF;
        END $$
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE public.users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute("ALTER TABLE public.users DROP COLUMN IF EXISTS role")
