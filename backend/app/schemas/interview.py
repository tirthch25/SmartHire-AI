"""
SmartHire AI — Interview Session Pydantic Schemas
"""

import uuid
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class AnswerFeedback(BaseModel):
    """Structured AI evaluation of a candidate's practice answer."""
    score: float = Field(ge=0, le=10)
    star_score: float = Field(ge=0, le=10)
    clarity_score: float = Field(ge=0, le=10)
    technical_score: float = Field(ge=0, le=10)
    strengths: List[str] = []
    improvements: List[str] = []
    follow_up_questions: List[str] = []
    evaluated_at: str


class Question(BaseModel):
    """A single generated interview question."""
    id: int
    question: str
    category: str  # Technical | Behavioral | Situational | Culture Fit
    difficulty: str  # easy | medium | hard
    hints: Optional[List[str]] = None
    sample_answer: Optional[str] = None
    user_answer: Optional[str] = None
    feedback: Optional[AnswerFeedback] = None


class EvaluateAnswerRequest(BaseModel):
    """Request body for evaluating a user's practice answer."""
    answer: str = Field(min_length=15, max_length=6000)


class EvaluateAnswerResponse(BaseModel):
    """Response after grading and persisting a practice answer."""
    session_id: uuid.UUID
    question_id: int
    user_answer: str
    feedback: AnswerFeedback


class InterviewSessionCreate(BaseModel):
    """Request body for generating interview questions."""
    resume_id: uuid.UUID
    job_id: uuid.UUID
    focus_areas: List[str] = Field(
        default=[],
        max_length=5,
        description="e.g. ['system design', 'behavioral', 'algorithms']",
    )
    difficulty: str = Field(
        default="medium",
        pattern="^(easy|medium|hard)$",
    )
    question_count: int = Field(default=15, ge=5, le=30)


class InterviewSessionResponse(BaseModel):
    """Full interview session record."""
    id: uuid.UUID
    user_id: uuid.UUID
    resume_id: Optional[uuid.UUID]
    job_id: Optional[uuid.UUID]
    questions: List[Question]
    question_count: int
    created_at: datetime

    model_config = {"from_attributes": True}


class InterviewSessionSummary(BaseModel):
    """Lightweight session info for list views."""
    id: uuid.UUID
    job_id: Optional[uuid.UUID]
    question_count: int
    created_at: datetime

    model_config = {"from_attributes": True}


class PaginatedSessions(BaseModel):
    items: List[InterviewSessionSummary]
    total: int
    page: int
    page_size: int
