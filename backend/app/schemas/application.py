"""
SmartHire AI — Application Pipeline Tracker Pydantic Schemas
"""

import uuid
from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

STAGE_PATTERN = "^(saved|applied|screening|interview|offer|rejected)$"


class ApplicationCreate(BaseModel):
    """Create a tracked job application."""
    role_title: str = Field(min_length=1, max_length=255, strip_whitespace=True)
    company: Optional[str] = Field(None, max_length=255)
    stage: str = Field(default="saved", pattern=STAGE_PATTERN)
    job_id: Optional[uuid.UUID] = None
    resume_id: Optional[uuid.UUID] = None
    ats_score: Optional[float] = Field(None, ge=0, le=100)
    job_url: Optional[str] = Field(None, max_length=2048)
    notes: Optional[str] = Field(None, max_length=5000)
    next_follow_up: Optional[datetime] = None


class ApplicationUpdate(BaseModel):
    """Update tracked application stage, details, or notes."""
    role_title: Optional[str] = Field(None, min_length=1, max_length=255, strip_whitespace=True)
    company: Optional[str] = Field(None, max_length=255)
    stage: Optional[str] = Field(None, pattern=STAGE_PATTERN)
    ats_score: Optional[float] = Field(None, ge=0, le=100)
    job_url: Optional[str] = Field(None, max_length=2048)
    notes: Optional[str] = Field(None, max_length=5000)
    applied_at: Optional[datetime] = None
    next_follow_up: Optional[datetime] = None


class ApplicationResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    job_id: Optional[uuid.UUID] = None
    resume_id: Optional[uuid.UUID] = None
    role_title: str
    company: Optional[str] = None
    stage: str
    ats_score: Optional[float] = None
    job_url: Optional[str] = None
    notes: Optional[str] = None
    applied_at: Optional[datetime] = None
    next_follow_up: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PaginatedApplications(BaseModel):
    items: List[ApplicationResponse]
    total: int
    stage_counts: Dict[str, int]
