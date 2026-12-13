# Contributing to SmartHire AI

Thank you for your interest in contributing! This document covers the development workflow, code standards, and submission process.

---

## Development Setup

1. **Fork** the repository on GitHub
2. **Clone** your fork: `git clone https://github.com/YOUR-USERNAME/SmartHire-AI.git`
3. Follow the **Local Development** steps in [README.md](README.md)
4. Create a **feature branch**: `git checkout -b feat/your-feature-name`

---

## Branch Naming

| Type | Pattern | Example |
|------|---------|---------|
| Feature | `feat/<name>` | `feat/skill-gap-chart` |
| Bug fix | `fix/<name>` | `fix/ats-score-rounding` |
| Documentation | `docs/<name>` | `docs/api-examples` |
| Refactor | `refactor/<name>` | `refactor/celery-tasks` |
| Test | `test/<name>` | `test/cover-letter-export` |

---

## Code Standards

### Backend (Python)

- **Style**: Follow [PEP 8](https://peps.python.org/pep-0008/)
- **Linting**: Run `ruff check app/ --select E,F,W,I --ignore E501,F821` inside `backend/` (must pass CI)
- **Type hints**: Required on all public functions
- **Docstrings**: Required on all modules, classes, and public methods
- **Route ordering**: In FastAPI routers (`backend/app/api/v1/*.py`), register static paths (e.g. `/list`, `/suggestions`, `/quick-role`, `/overview`) **before** wildcard `/{id}` routes so UUID path parsing does not intercept static routes
- **Tests**: Required for all new API endpoints (see `tests/backend/` and CI smoke tests in `backend/tests/`)
- **Async & Cache**: Use `async/await` in FastAPI routes (wrap blocking Gemini SDK calls in `asyncio.to_thread` with explicit request timeouts), invalidate user caches via `analytics_service.invalidate_user_cache()` on mutations, and dispatch long-running work through `dispatch_background_task` in `backend/app/core/task_runner.py` (which routes to Celery when Redis is healthy and automatically falls back to FastAPI `BackgroundTasks` with shared sync runners in `backend/app/workers/tasks.py`)

```python
# Good
async def get_resume(
    resume_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> ResumeResponse:
    """Retrieve a resume by ID, scoped to the current user."""
    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    return ResumeResponse.model_validate(resume)
```

### Frontend (TypeScript)

- **Style**: Follow the existing component patterns in `frontend/src/components/`
- **Linting & Build**: Run `npm run lint` and `npm run build` inside `frontend/` (React 19 ESLint enforces `react-hooks/set-state-in-effect` — keep state updates in async callbacks or event handlers)
- **Types**: Prefer explicit interfaces over `any`
- **CSS**: Use CSS variables from `frontend/src/app/globals.css` — avoid hardcoded theme colors
- **Data, Caching & Polling**:
  - Use `api` from `src/lib/api.ts` for all API calls
  - Use `src/lib/cache.ts` and `src/lib/workspace.ts` for cached workspace lists and cache invalidation
  - Use `pollTaskStatus` from `src/lib/polling.ts` with `TaskProgressCard` (`src/components/TaskProgressCard.tsx`) for long-running Celery tasks

---

## Writing Tests

All new API endpoints **must** have tests. Place them in `tests/backend/test_<feature>.py`.

```python
import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

class TestMyFeature:
    async def test_success(self, client: AsyncClient, auth_headers):
        resp = await client.post("/api/v1/my-endpoint", json={...}, headers=auth_headers)
        assert resp.status_code == 201
        # assert specific fields in resp.json()

    async def test_unauthenticated(self, client: AsyncClient):
        resp = await client.post("/api/v1/my-endpoint", json={...})
        assert resp.status_code == 401
```

Run tests with:
```bash
# Full backend unit/integration suite (from project root; uses SQLite + FakeRedis fixtures)
pytest tests/backend/test_<feature>.py -v

# Backend CI smoke & config tests (from backend/)
cd backend
pytest tests/ -v
```

---

## Pull Request Process

1. **Ensure CI passes**:
   - Backend lint: `cd backend && ruff check app/ --select E,F,W,I --ignore E501,F821`
   - Backend tests: `pytest` (root suite) and `cd backend && pytest tests/ -v`
   - Frontend lint & build: `cd frontend && npm run lint && npm run build`
2. **Add/update tests** for any changed behavior
3. **Update docs** if you change API contracts or add new environment variables
4. **Keep PRs focused**: one feature or fix per PR
5. **Write a clear PR description** explaining:
   - What the change does
   - Why it's needed
   - Any trade-offs or alternatives considered

### PR Checklist

- [ ] Tests added/updated and passing locally (`tests/backend/` and `backend/tests/`)
- [ ] Ruff linter passes (`cd backend && ruff check app/ --select E,F,W,I --ignore E501,F821`)
- [ ] Frontend lint and build pass (`cd frontend && npm run lint && npm run build`)
- [ ] No secrets or credentials committed
- [ ] Docstrings added for new public functions
- [ ] `.env.example` / `frontend/.env.example` updated if new env vars added

---

## Adding a New AI Service

1. Create `backend/app/services/my_service.py` following the existing pattern (include bounded `request_options={"timeout": ...}` and deterministic fallbacks on external LLM errors)
2. Add a shared sync runner (`run_*`) and Celery wrapper in `backend/app/workers/tasks.py`, dispatched via `dispatch_background_task` in `backend/app/core/task_runner.py` (or `asyncio.to_thread` for interactive Gemini calls)
3. Add the API endpoint in the appropriate router under `backend/app/api/v1/` (static paths before wildcard `/{id}` routes; call `analytics_service.invalidate_user_cache()` on mutations)
4. Add tests in `tests/backend/test_<feature>.py` (and `backend/tests/test_api.py` if testing auth/schema behavior)
5. Add or update the frontend page/component using `src/lib/polling.ts` + `TaskProgressCard` if async

---

## Releases & Versioning

Releases follow semantic tags (`v1.0.0`, `v2.0.0`, `v2.1.0`, `v2.2.0`, …). Pushing a `v*` tag triggers [`.github/workflows/release.yml`](.github/workflows/release.yml) to publish a GitHub Release automatically. Update the **Version History** table in [README.md](README.md) when cutting a release.

---

## Reporting Issues

Use GitHub Issues with the following templates:

- **Bug report**: Include steps to reproduce, expected vs actual behavior, and relevant log output
- **Feature request**: Describe the use case, proposed solution, and any alternatives

---

## Questions

Open a GitHub Discussion for questions that aren't bugs or feature requests.
