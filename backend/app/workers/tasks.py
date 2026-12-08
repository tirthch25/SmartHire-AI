"""
SmartHire AI — Celery Task Definitions & Shared Runners

Five async tasks that handle all AI-heavy, long-running operations:
1. process_resume_upload              — PDF/DOCX extraction + Gemini parsing + pgvector
2. generate_ats_analysis              — Full 5-component ATS scoring
3. generate_cover_letter_task         — Gemini cover letter generation
4. generate_interview_questions_task  — Gemini interview question generation
5. export_pdf_report_task             — ReportLab PDF generation + Blob upload
"""

import uuid
from typing import Callable, Optional

import structlog
from celery import Task
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.workers.celery_app import celery_app

logger = structlog.get_logger(__name__)
ProgressCB = Optional[Callable[[int, str], None]]


def _make_sync_engine():
    from sqlalchemy import create_engine as _ce

    from app.core.config import settings

    return _ce(
        settings.sync_database_url,
        pool_size=2,
        max_overflow=5,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


_sync_engine = None
_SyncSessionLocal = None


def _get_sync_session():
    """Return a synchronous SQLAlchemy session reused across tasks in the process."""
    global _sync_engine, _SyncSessionLocal
    if _sync_engine is None:
        _sync_engine = _make_sync_engine()
        _SyncSessionLocal = sessionmaker(bind=_sync_engine)
    return _SyncSessionLocal()


def _emit_progress(
    task: Optional[Task],
    progress_cb: ProgressCB,
    progress: int,
    message: str,
) -> None:
    """Report progress either to a Celery task backend or an in-process callback."""
    if progress_cb is not None:
        progress_cb(progress, message)
    if task is not None:
        task.update_state(
            state="PROGRESS",
            meta={"progress": progress, "message": message},
        )


def run_process_resume_upload(
    resume_id: str,
    progress_cb: ProgressCB = None,
    task: Optional[Task] = None,
    task_id: Optional[str] = None,
) -> dict:
    """Shared resume upload processing pipeline (Celery worker & in-process fallback)."""
    db = None
    try:
        from app.core.blob_client import download_bytes
        from app.models.resume import Resume
        from app.services.embedding_service import embedding_service
        from app.services.pdf_parser import pdf_parser
        from app.services.resume_parser import resume_parser

        db = _get_sync_session()

        resume = db.execute(select(Resume).where(Resume.id == resume_id)).scalar_one()
        resume.status = "processing"
        resume.celery_task_id = task.request.id if task is not None else task_id
        db.commit()

        _emit_progress(task, progress_cb, 10, "Downloading resume from private storage...")
        logger.info(f"Processing resume {resume_id}")

        file_bytes = download_bytes(resume.s3_key)

        _emit_progress(task, progress_cb, 30, "Extracting text from resume...")
        parse_result = pdf_parser.parse_document(file_bytes, resume.filename)
        raw_text = parse_result.raw_text

        _emit_progress(task, progress_cb, 55, "Analyzing resume with AI...")
        parsed_data = resume_parser.extract_resume_entities(raw_text)

        _emit_progress(task, progress_cb, 75, "Building semantic embeddings...")
        embedding = embedding_service.encode(raw_text)
        embedding_service.add_resume(
            resume_id=resume_id,
            text=raw_text,
            metadata={"user_id": str(resume.user_id)},
            embedding=embedding,
        )

        _emit_progress(task, progress_cb, 90, "Saving results...")
        resume.raw_text = raw_text
        resume.parsed_data = parsed_data
        resume.status = "completed"
        db.commit()

        _emit_progress(task, progress_cb, 100, "Resume processing complete!")
        logger.info("Resume processed successfully", resume_id=resume_id)
        return {
            "resume_id": resume_id,
            "status": "completed",
            "skills_count": len(parsed_data.get("skills", [])),
            "experience_count": len(parsed_data.get("experience", [])),
        }
    except Exception:
        logger.error("Resume processing failed", resume_id=resume_id, exc_info=True)
        if db:
            try:
                from app.models.resume import Resume

                resume = db.execute(select(Resume).where(Resume.id == resume_id)).scalar_one_or_none()
                if resume:
                    resume.status = "failed"
                    db.commit()
            except Exception:
                pass
        raise
    finally:
        if db:
            db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.process_resume_upload",
    max_retries=3,
    default_retry_delay=10,
    queue="resume",
)
def process_resume_upload(self: Task, resume_id: str) -> dict:
    try:
        return run_process_resume_upload(resume_id, task=self)
    except Exception as exc:
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 10)


def run_generate_ats_analysis(
    resume_id: str,
    job_id: str,
    user_id: str,
    progress_cb: ProgressCB = None,
    task: Optional[Task] = None,
    task_id: Optional[str] = None,
) -> dict:
    """Shared 5-component ATS scoring pipeline."""
    del task_id
    db = None
    try:
        from app.models.analysis import ATSAnalysis
        from app.models.job import Job
        from app.models.resume import Resume
        from app.services.ats_scorer import ats_scorer
        from app.services.embedding_service import embedding_service
        from app.services.resume_parser import resume_parser

        db = _get_sync_session()

        _emit_progress(task, progress_cb, 10, "Loading resume and job data...")
        resume = db.execute(select(Resume).where(Resume.id == resume_id)).scalar_one()
        job = db.execute(select(Job).where(Job.id == job_id)).scalar_one()

        if not resume.parsed_data:
            raise ValueError(f"Resume {resume_id} has not been parsed yet. Status: {resume.status}")

        if not job.parsed_data:
            _emit_progress(task, progress_cb, 20, "Parsing job description...")
            job_parsed = resume_parser.extract_job_entities(job.description)
            job.required_skills = job_parsed.get("required_skills", [])
            job.parsed_data = job_parsed
            db.commit()
        else:
            job_parsed = job.parsed_data

        _emit_progress(task, progress_cb, 30, "Loading semantic embeddings...")
        resume_embedding = embedding_service.get_resume_embedding(resume_id)
        job_embedding = embedding_service.get_job_embedding(job_id)

        if not job_embedding:
            _emit_progress(task, progress_cb, 40, "Generating job embeddings...")
            job_embedding = embedding_service.add_job(
                job_id=job_id,
                text=job.description,
                metadata={"user_id": user_id, "title": job.title},
            )

        _emit_progress(task, progress_cb, 50, "Computing ATS score components...")
        result = ats_scorer.score(
            resume_text=resume.raw_text or "",
            resume_parsed=resume.parsed_data,
            job_parsed=job_parsed,
            resume_embedding=resume_embedding,
            job_embedding=job_embedding,
        )

        _emit_progress(task, progress_cb, 85, "Saving analysis results...")
        analysis = ATSAnalysis(
            id=uuid.uuid4(),
            resume_id=resume_id,
            job_id=job_id,
            user_id=user_id,
            overall_score=result.overall_score,
            keyword_score=result.keyword_score,
            formatting_score=result.formatting_score,
            section_score=result.section_score,
            skills_score=result.skills_score,
            experience_score=result.experience_score,
            detailed_report=result.detailed_report,
        )
        db.add(analysis)
        db.commit()
        db.refresh(analysis)

        _emit_progress(task, progress_cb, 100, "ATS analysis complete!")
        logger.info("ATS analysis complete", resume_id=resume_id, overall=result.overall_score, analysis_id=str(analysis.id))
        return {
            "analysis_id": str(analysis.id),
            "resume_id": resume_id,
            "job_id": job_id,
            "overall_score": result.overall_score,
        }
    finally:
        if db:
            db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.generate_ats_analysis",
    max_retries=2,
    default_retry_delay=15,
    queue="ats",
)
def generate_ats_analysis(self: Task, resume_id: str, job_id: str, user_id: str) -> dict:
    try:
        return run_generate_ats_analysis(resume_id, job_id, user_id, task=self)
    except Exception as exc:
        logger.error("ATS analysis failed", resume_id=resume_id, exc_info=True)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 10)


def run_generate_cover_letter(
    letter_id: str,
    resume_id: str,
    job_id: str,
    user_id: str,
    tone: str = "professional",
    highlights: Optional[list] = None,
    word_limit: int = 400,
    progress_cb: ProgressCB = None,
    task: Optional[Task] = None,
    task_id: Optional[str] = None,
) -> dict:
    """Shared cover letter generation pipeline."""
    del user_id, task_id
    db = None
    try:
        from app.models.cover_letter import CoverLetter
        from app.models.job import Job
        from app.models.resume import Resume
        from app.services.cover_letter_generator import cover_letter_generator

        db = _get_sync_session()

        _emit_progress(task, progress_cb, 20, "Loading resume and job data...")
        resume = db.execute(select(Resume).where(Resume.id == resume_id)).scalar_one_or_none()
        job = db.execute(select(Job).where(Job.id == job_id)).scalar_one_or_none()

        if resume is None:
            raise ValueError(f"Resume {resume_id} not found (may have been deleted)")
        if job is None:
            raise ValueError(f"Job {job_id} not found (may have been deleted)")
        if not resume.parsed_data:
            raise ValueError(f"Resume {resume_id} must be processed before generating a cover letter")

        job_parsed = job.parsed_data or {"title": job.title, "company": job.company, "description": job.description}

        _emit_progress(task, progress_cb, 50, "Generating cover letter with AI...")
        content = cover_letter_generator.generate(
            resume_parsed=resume.parsed_data,
            job_parsed=job_parsed,
            tone=tone,
            highlights=highlights or [],
            word_limit=word_limit,
        )

        _emit_progress(task, progress_cb, 85, "Saving cover letter...")
        letter = db.execute(select(CoverLetter).where(CoverLetter.id == letter_id)).scalar_one()
        letter.content = content
        db.commit()

        _emit_progress(task, progress_cb, 100, "Cover letter generated!")
        logger.info("Cover letter generated", letter_id=letter_id, word_count=len(content.split()))
        return {"letter_id": letter_id, "word_count": len(content.split())}
    finally:
        if db:
            db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.generate_cover_letter_task",
    max_retries=2,
    default_retry_delay=10,
    queue="ai",
)
def generate_cover_letter_task(
    self: Task,
    letter_id: str,
    resume_id: str,
    job_id: str,
    user_id: str,
    tone: str = "professional",
    highlights: Optional[list] = None,
    word_limit: int = 400,
) -> dict:
    try:
        return run_generate_cover_letter(
            letter_id, resume_id, job_id, user_id,
            tone=tone, highlights=highlights, word_limit=word_limit, task=self,
        )
    except Exception as exc:
        logger.error("Cover letter generation failed", letter_id=letter_id, exc_info=True)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 8)


def run_generate_interview_questions(
    session_id: str,
    resume_id: str,
    job_id: str,
    focus_areas: Optional[list] = None,
    difficulty: str = "medium",
    question_count: int = 15,
    progress_cb: ProgressCB = None,
    task: Optional[Task] = None,
    task_id: Optional[str] = None,
) -> dict:
    """Shared interview question generation pipeline."""
    del task_id
    db = None
    try:
        from app.models.interview_session import InterviewSession
        from app.models.job import Job
        from app.models.resume import Resume
        from app.services.interview_generator import interview_generator

        db = _get_sync_session()

        _emit_progress(task, progress_cb, 20, "Loading resume and job data...")
        resume = db.execute(select(Resume).where(Resume.id == resume_id)).scalar_one_or_none()
        job = db.execute(select(Job).where(Job.id == job_id)).scalar_one_or_none()

        if resume is None:
            raise ValueError(f"Resume {resume_id} not found (may have been deleted)")
        if job is None:
            raise ValueError(f"Job {job_id} not found (may have been deleted)")
        if not resume.parsed_data:
            raise ValueError(f"Resume {resume_id} must be processed first")

        job_parsed = job.parsed_data or {"title": job.title, "tech_stack": [], "seniority_level": "mid"}

        _emit_progress(task, progress_cb, 50, "Generating interview questions with AI...")
        questions = interview_generator.generate(
            resume_parsed=resume.parsed_data,
            job_parsed=job_parsed,
            focus_areas=focus_areas or [],
            difficulty=difficulty,
            question_count=question_count,
        )

        _emit_progress(task, progress_cb, 85, "Saving questions...")
        session = db.execute(
            select(InterviewSession).where(InterviewSession.id == session_id)
        ).scalar_one()
        session.questions = questions
        db.commit()

        _emit_progress(task, progress_cb, 100, "Interview questions ready!")
        logger.info(f"Interview questions generated: {session_id}", count=len(questions))
        return {"session_id": session_id, "question_count": len(questions)}
    finally:
        if db:
            db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.generate_interview_questions_task",
    max_retries=2,
    default_retry_delay=10,
    queue="ai",
)
def generate_interview_questions_task(
    self: Task,
    session_id: str,
    resume_id: str,
    job_id: str,
    focus_areas: Optional[list] = None,
    difficulty: str = "medium",
    question_count: int = 15,
) -> dict:
    try:
        return run_generate_interview_questions(
            session_id, resume_id, job_id,
            focus_areas=focus_areas, difficulty=difficulty, question_count=question_count, task=self,
        )
    except Exception as exc:
        logger.error(f"Interview generation failed: {session_id}", exc_info=exc)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 8)


def run_export_pdf_report(
    analysis_id: str,
    user_id: str,
    progress_cb: ProgressCB = None,
    task: Optional[Task] = None,
    task_id: Optional[str] = None,
) -> dict:
    """Shared ATS PDF export pipeline."""
    del task_id
    db = None
    try:
        from app.models.analysis import ATSAnalysis
        from app.services.pdf_export_service import pdf_export_service

        db = _get_sync_session()

        _emit_progress(task, progress_cb, 25, "Loading analysis data...")
        analysis = db.execute(select(ATSAnalysis).where(ATSAnalysis.id == analysis_id)).scalar_one()

        analysis_data = {
            "id": str(analysis.id),
            "overall_score": analysis.overall_score,
            "components": {
                "keyword_match": {"score": analysis.keyword_score, "weight": 0.30, "weighted": analysis.keyword_score * 0.30},
                "formatting": {"score": analysis.formatting_score, "weight": 0.15, "weighted": analysis.formatting_score * 0.15},
                "section_completeness": {"score": analysis.section_score, "weight": 0.15, "weighted": analysis.section_score * 0.15},
                "skills_match": {"score": analysis.skills_score, "weight": 0.20, "weighted": analysis.skills_score * 0.20},
                "experience_relevance": {"score": analysis.experience_score, "weight": 0.20, "weighted": analysis.experience_score * 0.20},
            },
            "detailed_report": analysis.detailed_report or {},
        }

        _emit_progress(task, progress_cb, 50, "Generating PDF report...")
        s3_key, download_url = pdf_export_service.export_ats_report(
            analysis_data=analysis_data,
            user_id=user_id,
        )

        _emit_progress(task, progress_cb, 90, "Saving private file reference...")
        analysis.report_s3_key = s3_key
        db.commit()

        _emit_progress(task, progress_cb, 100, "PDF report ready!")
        logger.info(f"ATS report exported: {analysis_id}", s3_key=s3_key)
        return {
            "analysis_id": analysis_id,
            "s3_key": s3_key,
            "download_url": download_url,
        }
    finally:
        if db:
            db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.export_pdf_report_task",
    max_retries=2,
    default_retry_delay=5,
    queue="export",
)
def export_pdf_report_task(self: Task, analysis_id: str, user_id: str) -> dict:
    try:
        return run_export_pdf_report(analysis_id, user_id, task=self)
    except Exception as exc:
        logger.error(f"PDF export failed: {analysis_id}", exc_info=exc)
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 5)
