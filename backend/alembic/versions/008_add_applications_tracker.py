"""Add applications table for job pipeline tracking.

Revision ID: 008_add_applications_tracker
Revises: 007_add_user_role
"""

from typing import Sequence, Union

from alembic import op

revision: str = "008_add_applications_tracker"
down_revision: Union[str, None] = "007_add_user_role"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS public.applications (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
            job_id uuid REFERENCES public.jobs(id) ON DELETE SET NULL,
            resume_id uuid REFERENCES public.resumes(id) ON DELETE SET NULL,
            role_title varchar(255) NOT NULL,
            company varchar(255),
            stage varchar(24) NOT NULL DEFAULT 'saved',
            ats_score double precision,
            job_url varchar(2048),
            notes text,
            applied_at timestamptz,
            next_follow_up timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_applications_stage CHECK (
                stage IN ('saved', 'applied', 'screening', 'interview', 'offer', 'rejected')
            )
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_applications_user_id ON public.applications (user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_applications_user_stage ON public.applications (user_id, stage)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_applications_job_id ON public.applications (job_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_applications_resume_id ON public.applications (resume_id)")
    op.execute('ALTER TABLE public."applications" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.applications CASCADE")
