"""
SmartHire AI — Resilient Task Dispatcher & Local Fallback Runner

Dispatches background work to Celery when the Redis broker is healthy, and
automatically falls back to FastAPI in-process background execution with an
in-memory progress store if Redis is unreachable or exceeds free-tier quotas.
"""

import time
import uuid
from collections import OrderedDict
from typing import Any, Callable, Optional

import structlog
from fastapi import BackgroundTasks

from app.schemas.resume import TaskStatusResponse

logger = structlog.get_logger(__name__)

_MAX_LOCAL_TASKS = 500
_LOCAL_TASKS: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_broker_unhealthy_until: float = 0.0


def _set_local_status(
    task_id: str,
    state: str,
    progress: int = 0,
    message: str = "",
    result: Optional[dict[str, Any]] = None,
) -> None:
    """Record task progress in memory and bound dictionary size."""
    _LOCAL_TASKS[task_id] = {
        "task_id": task_id,
        "state": state,
        "progress": progress,
        "message": message,
        "result": result or {},
    }
    _LOCAL_TASKS.move_to_end(task_id)
    while len(_LOCAL_TASKS) > _MAX_LOCAL_TASKS:
        _LOCAL_TASKS.popitem(last=False)


def _execute_local_task(
    task_id: str,
    runner_fn: Callable[..., dict[str, Any]],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> None:
    """Execute a synchronous worker function in FastAPI's threadpool and track progress."""

    def progress_cb(progress: int, message: str) -> None:
        _set_local_status(task_id, "PROGRESS", progress=progress, message=message)

    try:
        _set_local_status(task_id, "PROGRESS", progress=5, message="Starting background job...")
        result = runner_fn(*args, progress_cb=progress_cb, task_id=task_id, **kwargs)
        _set_local_status(
            task_id,
            "SUCCESS",
            progress=100,
            message="Complete",
            result=result if isinstance(result, dict) else {},
        )
    except Exception as exc:
        logger.error("In-process fallback task failed", task_id=task_id, exc_info=True)
        _set_local_status(task_id, "FAILURE", progress=0, message=str(exc) or "Task failed")


def _can_use_redis_broker() -> bool:
    """Avoid repeated failing Redis broker attempts when Redis is down/quota-limited."""
    if time.monotonic() < _broker_unhealthy_until:
        return False
    try:
        from app.core.redis_client import _redis_client

        return _redis_client is not None
    except Exception:
        return False


def mark_broker_unhealthy(cooldown_seconds: float = 30.0) -> None:
    """Temporarily route tasks in-process after a Redis broker error."""
    global _broker_unhealthy_until
    _broker_unhealthy_until = time.monotonic() + cooldown_seconds


def dispatch_background_task(
    *,
    celery_task: Any,
    local_runner: Callable[..., dict[str, Any]],
    background_tasks: BackgroundTasks,
    args: tuple[Any, ...] = (),
    kwargs: Optional[dict[str, Any]] = None,
) -> str:
    """
    Enqueue `celery_task` via Redis when available; seamlessly run `local_runner`
    via FastAPI BackgroundTasks if Redis/Celery raises or is unavailable.
    """
    kw = dict(kwargs or {})

    if _can_use_redis_broker():
        try:
            async_result = celery_task.delay(*args, **kw)
            return str(async_result.id)
        except Exception as exc:
            logger.warning(
                "Celery broker dispatch failed; falling back to in-process execution",
                task=getattr(celery_task, "name", "unknown"),
                error=str(exc),
            )
            mark_broker_unhealthy()

    task_id = str(uuid.uuid4())
    _set_local_status(task_id, "PENDING", progress=0, message="Queued...")
    background_tasks.add_task(_execute_local_task, task_id, local_runner, args, kw)
    return task_id


def get_task_status_response(
    task_id: str,
    celery_app: Any,
    default_progress_msg: str = "Working...",
    default_success_msg: str = "Complete",
    default_failure_msg: str = "Task failed",
) -> TaskStatusResponse:
    """Return status from in-memory fallback store first, then safely query Celery."""
    local = _LOCAL_TASKS.get(task_id)
    if local is not None:
        return TaskStatusResponse(**local)

    if time.monotonic() < _broker_unhealthy_until:
        return TaskStatusResponse(
            task_id=task_id,
            state="PENDING",
            progress=0,
            message="Queued...",
        )

    try:
        task_result = celery_app.AsyncResult(task_id)
        state = task_result.state
        meta = task_result.info or {}

        if state == "PENDING":
            return TaskStatusResponse(task_id=task_id, state="PENDING", progress=0, message="Queued...")
        if state == "PROGRESS":
            return TaskStatusResponse(
                task_id=task_id,
                state="PROGRESS",
                progress=meta.get("progress", 0) if isinstance(meta, dict) else 0,
                message=meta.get("message", default_progress_msg) if isinstance(meta, dict) else default_progress_msg,
            )
        if state == "SUCCESS":
            return TaskStatusResponse(
                task_id=task_id,
                state="SUCCESS",
                progress=100,
                message=default_success_msg,
                result=meta if isinstance(meta, dict) else {},
            )
        if state == "FAILURE":
            return TaskStatusResponse(
                task_id=task_id,
                state="FAILURE",
                progress=0,
                message=str(task_result.result) or default_failure_msg,
            )
        return TaskStatusResponse(task_id=task_id, state=state, progress=0)
    except Exception as exc:
        logger.warning("Celery AsyncResult lookup failed", task_id=task_id, error=str(exc))
        mark_broker_unhealthy()
        return TaskStatusResponse(
            task_id=task_id,
            state="FAILURE",
            progress=0,
            message="Task status backend temporarily unavailable.",
        )
