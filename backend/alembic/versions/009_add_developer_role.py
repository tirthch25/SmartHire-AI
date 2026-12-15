"""Allow developer role in users table and assign developer owner.

Revision ID: 009_add_developer_role
Revises: 008_add_applications_tracker
"""

from typing import Sequence, Union

from alembic import op

revision: str = "009_add_developer_role"
down_revision: Union[str, None] = "008_add_applications_tracker"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute(
        "ALTER TABLE public.users "
        "ADD CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin', 'developer'))"
    )
    op.execute(
        "UPDATE public.users SET role = 'developer' "
        "WHERE lower(email) = 'tirthchankeshwara@gmail.com'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE public.users SET role = 'admin' WHERE role = 'developer'"
    )
    op.execute("ALTER TABLE public.users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute(
        "ALTER TABLE public.users "
        "ADD CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin'))"
    )
