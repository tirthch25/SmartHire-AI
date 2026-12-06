"""
SmartHire AI — Analytics Service

Computes aggregated statistics for the dashboard.
All results are Redis-cached with configurable TTL.

Provides:
- Summary stats (counts, averages)
- Score trends over time (for line charts)
- Component averages (for radar/bar charts)
- Recent activity feed
- Top matched jobs
"""

from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis_client import cache_get, cache_set
from app.models.analysis import ATSAnalysis
from app.models.cover_letter import CoverLetter
from app.models.job import Job
from app.models.resume import Resume

logger = structlog.get_logger(__name__)


class AnalyticsService:
    """
    Aggregates user statistics for the dashboard.

    All methods accept an AsyncSession and user_id.
    Results are cached in Redis with 5-minute TTL.

    Usage:
        svc = AnalyticsService()
        stats = await svc.get_stats(db, user_id)
        analytics = await svc.get_analytics(db, user_id, days=30)
    """

    async def get_stats(self, db: AsyncSession, user_id: str) -> dict:
        """
        Get summary statistics for the user's dashboard.

        Returns:
            Dict with total counts, average scores, and last activity.
        """
        cache_key = f"cache:dashboard:{user_id}"
        cached = await cache_get(cache_key)
        if cached:
            logger.debug("Dashboard stats served from cache", user_id=user_id)
            return cached

        # Single SQL round-trip using scalar subqueries instead of 7 sequential queries.
        stats_stmt = select(
            select(func.count(Resume.id))
            .where(Resume.user_id == user_id)
            .scalar_subquery()
            .label("total_resumes"),
            select(func.count(Job.id))
            .where(Job.user_id == user_id)
            .scalar_subquery()
            .label("total_jobs"),
            select(func.count(ATSAnalysis.id))
            .where(ATSAnalysis.user_id == user_id)
            .scalar_subquery()
            .label("total_analyses"),
            select(func.count(CoverLetter.id))
            .where(CoverLetter.user_id == user_id)
            .scalar_subquery()
            .label("total_cover_letters"),
            select(func.avg(ATSAnalysis.overall_score))
            .where(ATSAnalysis.user_id == user_id)
            .scalar_subquery()
            .label("avg_score"),
            select(func.max(ATSAnalysis.overall_score))
            .where(ATSAnalysis.user_id == user_id)
            .scalar_subquery()
            .label("best_score"),
            select(func.max(Resume.created_at))
            .where(Resume.user_id == user_id)
            .scalar_subquery()
            .label("last_upload"),
        )
        row = (await db.execute(stats_stmt)).one()

        stats = {
            "total_resumes": int(row.total_resumes or 0),
            "total_analyses": int(row.total_analyses or 0),
            "total_jobs": int(row.total_jobs or 0),
            "total_cover_letters": int(row.total_cover_letters or 0),
            "average_ats_score": round(float(row.avg_score), 2) if row.avg_score else 0.0,
            "best_ats_score": round(float(row.best_score), 2) if row.best_score else 0.0,
            "last_upload": row.last_upload.isoformat() if row.last_upload else None,
        }

        await cache_set(cache_key, stats, ttl=settings.CACHE_TTL_SECONDS)
        logger.info("Dashboard stats computed and cached", user_id=user_id)
        return stats

    async def get_analytics(
        self, db: AsyncSession, user_id: str, days: int = 30
    ) -> dict:
        """
        Get analytics data for charts (score trends, component averages).

        Args:
            db: Async database session.
            user_id: User UUID string.
            days: Number of days to look back.

        Returns:
            Dict with score_trend, component_averages, top_matched_jobs.
        """
        cache_key = f"cache:analytics:{user_id}:{days}"
        cached = await cache_get(cache_key)
        if cached:
            logger.debug("Analytics served from cache", user_id=user_id, days=days)
            return cached

        cutoff = datetime.now(timezone.utc) - timedelta(days=days)

        # Score trend: daily average scores
        trend_result = await db.execute(
            select(
                func.date(ATSAnalysis.created_at).label("date"),
                func.avg(ATSAnalysis.overall_score).label("avg_score"),
                func.count(ATSAnalysis.id).label("count"),
            )
            .where(
                ATSAnalysis.user_id == user_id,
                ATSAnalysis.created_at >= cutoff,
            )
            .group_by(func.date(ATSAnalysis.created_at))
            .order_by(func.date(ATSAnalysis.created_at))
        )
        trend_rows = trend_result.all()
        score_trend = [
            {
                "date": str(row.date),
                "score": round(float(row.avg_score), 2),
                "count": int(row.count),
            }
            for row in trend_rows
        ]

        # Component averages
        comp_result = await db.execute(
            select(
                func.avg(ATSAnalysis.keyword_score).label("keyword"),
                func.avg(ATSAnalysis.formatting_score).label("formatting"),
                func.avg(ATSAnalysis.section_score).label("section"),
                func.avg(ATSAnalysis.skills_score).label("skills"),
                func.avg(ATSAnalysis.experience_score).label("experience"),
            )
            .where(
                ATSAnalysis.user_id == user_id,
                ATSAnalysis.created_at >= cutoff,
            )
        )
        comp_row = comp_result.first()
        component_averages = {
            "keyword_match": round(float(comp_row.keyword or 0), 2),
            "formatting": round(float(comp_row.formatting or 0), 2),
            "section_completeness": round(float(comp_row.section or 0), 2),
            "skills_match": round(float(comp_row.skills or 0), 2),
            "experience_relevance": round(float(comp_row.experience or 0), 2),
        }

        # Top matched jobs (highest scoring analyses)
        top_result = await db.execute(
            select(ATSAnalysis, Job)
            .join(Job, ATSAnalysis.job_id == Job.id, isouter=True)
            .where(
                ATSAnalysis.user_id == user_id,
                ATSAnalysis.job_id.is_not(None),
            )
            .order_by(ATSAnalysis.overall_score.desc())
            .limit(5)
        )
        top_rows = top_result.all()
        top_matched_jobs = [
            {
                "job_title": row.Job.title if row.Job else "Unknown",
                "company": row.Job.company if row.Job else None,
                "score": round(row.ATSAnalysis.overall_score, 2),
                "analysis_id": str(row.ATSAnalysis.id),
            }
            for row in top_rows
        ]

        analytics = {
            "score_trend": score_trend,
            "component_averages": component_averages,
            "top_matched_jobs": top_matched_jobs,
            "period_days": days,
        }

        await cache_set(cache_key, analytics, ttl=settings.CACHE_TTL_SECONDS)
        logger.info("Analytics computed and cached", user_id=user_id, days=days)
        return analytics

    async def get_activity(self, db: AsyncSession, user_id: str, limit: int = 10) -> dict:
        """
        Get recent user activity feed (Redis-cached for 60s).

        Combines events from resumes, analyses, cover letters, and interview sessions,
        sorted by timestamp descending.
        """
        cache_key = f"cache:activity:{user_id}:{limit}"
        cached = await cache_get(cache_key)
        if cached:
            logger.debug("Dashboard activity served from cache", user_id=user_id)
            return cached

        activities = []
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)

        # Recent resume uploads
        resume_result = await db.execute(
            select(Resume)
            .where(Resume.user_id == user_id, Resume.created_at >= cutoff)
            .order_by(Resume.created_at.desc())
            .limit(limit)
        )
        for resume in resume_result.scalars():
            activities.append({
                "type": "resume_uploaded",
                "description": f"Uploaded {resume.filename}",
                "timestamp": resume.created_at.isoformat(),
                "metadata": {"resume_id": str(resume.id), "status": resume.status},
            })

        # Recent ATS analyses
        analysis_result = await db.execute(
            select(ATSAnalysis, Job)
            .join(Job, ATSAnalysis.job_id == Job.id, isouter=True)
            .where(ATSAnalysis.user_id == user_id, ATSAnalysis.created_at >= cutoff)
            .order_by(ATSAnalysis.created_at.desc())
            .limit(limit)
        )
        for analysis, job in analysis_result.all():
            job_info = f" for {job.title}" + (f" at {job.company}" if job and job.company else "") if job else ""
            activities.append({
                "type": "ats_analysis_completed",
                "description": f"ATS score: {analysis.overall_score:.0f}{job_info}",
                "timestamp": analysis.created_at.isoformat(),
                "metadata": {
                    "analysis_id": str(analysis.id),
                    "score": analysis.overall_score,
                },
            })

        # Recent cover letters
        letter_result = await db.execute(
            select(CoverLetter)
            .where(CoverLetter.user_id == user_id, CoverLetter.created_at >= cutoff)
            .order_by(CoverLetter.created_at.desc())
            .limit(5)
        )
        for letter in letter_result.scalars():
            activities.append({
                "type": "cover_letter_generated",
                "description": f"Cover letter generated ({letter.tone} tone)",
                "timestamp": letter.created_at.isoformat(),
                "metadata": {"letter_id": str(letter.id)},
            })

        # Sort all activities by timestamp descending
        activities.sort(key=lambda x: x["timestamp"], reverse=True)

        payload = {"activities": activities[:limit]}
        await cache_set(cache_key, payload, ttl=60)
        return payload

    async def get_overview(
        self, db: AsyncSession, user_id: str, days: int = 30, limit: int = 8
    ) -> dict:
        """Return stats, analytics, and recent activity in a single response payload."""
        stats = await self.get_stats(db, user_id)
        analytics = await self.get_analytics(db, user_id, days=days)
        activity = await self.get_activity(db, user_id, limit=limit)
        return {
            "stats": stats,
            "analytics": analytics,
            "activity": activity,
        }

    async def invalidate_user_cache(self, user_id: str) -> None:
        """Invalidate all dashboard and suggestion caches for a user."""
        from app.core.redis_client import cache_delete_pattern
        await cache_delete_pattern(f"cache:dashboard:{user_id}")
        await cache_delete_pattern(f"cache:analytics:{user_id}:*")
        await cache_delete_pattern(f"cache:activity:{user_id}:*")
        await cache_delete_pattern(f"job_suggestions:{user_id}:*")
        logger.info("User analytics cache invalidated", user_id=user_id)


# Module-level singleton
analytics_service = AnalyticsService()
