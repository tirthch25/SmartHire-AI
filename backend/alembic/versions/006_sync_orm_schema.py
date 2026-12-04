"""Sync database columns, types, and nullability with SQLAlchemy ORM models.

Revision ID: 006_sync_orm_schema
Revises: 005_index_foreign_keys
"""

from typing import Sequence, Union

from alembic import op

revision: str = "006_sync_orm_schema"
down_revision: Union[str, None] = "005_index_foreign_keys"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CELERY_TABLES = (
    "resumes",
    "ats_analyses",
    "cover_letters",
    "interview_sessions",
)

_SET_NULL_RESUME_TABLES = (
    "cover_letters",
    "interview_sessions",
)


def upgrade() -> None:
    # 1. Add missing celery_task_id columns expected by ORM models and API routes.
    for table in _CELERY_TABLES:
        op.execute(
            f'ALTER TABLE public."{table}" '
            "ADD COLUMN IF NOT EXISTS celery_task_id varchar(255)"
        )

    # 2. Align jobs.required_skills from text[] (001_initial) to jsonb (Job ORM).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'jobs'
                  AND column_name = 'required_skills'
                  AND data_type = 'ARRAY'
            ) THEN
                ALTER TABLE public.jobs
                    ALTER COLUMN required_skills TYPE jsonb
                    USING CASE
                        WHEN required_skills IS NULL THEN NULL
                        ELSE to_jsonb(required_skills)
                    END;
            END IF;
        END $$
        """
    )

    # 3. Align cover_letters.resume_id & interview_sessions.resume_id with ORM
    #    (nullable=True, ON DELETE SET NULL).
    for table in _SET_NULL_RESUME_TABLES:
        op.execute(
            f"""
            DO $$
            DECLARE
                fk_name text;
            BEGIN
                ALTER TABLE public."{table}" ALTER COLUMN resume_id DROP NOT NULL;
                SELECT c.conname INTO fk_name
                FROM pg_constraint c
                JOIN pg_attribute a
                  ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
                WHERE c.conrelid = 'public."{table}"'::regclass
                  AND c.contype = 'f'
                  AND a.attname = 'resume_id';
                IF fk_name IS NOT NULL THEN
                    EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT %I', '{table}', fk_name);
                END IF;
                ALTER TABLE public."{table}"
                    ADD CONSTRAINT "{table}_resume_id_fkey"
                    FOREIGN KEY (resume_id) REFERENCES public.resumes(id) ON DELETE SET NULL;
            END $$
            """
        )


def downgrade() -> None:
    for table in reversed(_SET_NULL_RESUME_TABLES):
        op.execute(
            f"""
            DO $$
            DECLARE
                fk_name text;
            BEGIN
                SELECT c.conname INTO fk_name
                FROM pg_constraint c
                JOIN pg_attribute a
                  ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
                WHERE c.conrelid = 'public."{table}"'::regclass
                  AND c.contype = 'f'
                  AND a.attname = 'resume_id';
                IF fk_name IS NOT NULL THEN
                    EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT %I', '{table}', fk_name);
                END IF;
                ALTER TABLE public."{table}"
                    ADD CONSTRAINT "{table}_resume_id_fkey"
                    FOREIGN KEY (resume_id) REFERENCES public.resumes(id) ON DELETE CASCADE;
            END $$
            """
        )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'jobs'
                  AND column_name = 'required_skills'
                  AND udt_name = 'jsonb'
            ) THEN
                ALTER TABLE public.jobs
                    ALTER COLUMN required_skills TYPE text[]
                    USING CASE
                        WHEN required_skills IS NULL THEN NULL
                        ELSE ARRAY(SELECT jsonb_array_elements_text(required_skills))
                    END;
            END IF;
        END $$
        """
    )

    for table in reversed(_CELERY_TABLES):
        op.execute(
            f'ALTER TABLE public."{table}" DROP COLUMN IF EXISTS celery_task_id'
        )
