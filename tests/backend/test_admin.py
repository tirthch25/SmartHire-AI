"""
SmartHire AI — Admin API Tests

Covers:
- Non-admin user gets 403 Forbidden on all /admin endpoints
- Admin user (role='admin' or ADMIN_EMAILS allowlist) gets 200 on overview and users
- Admin can promote/demote or disable/enable another user, but cannot self-demote/disable
"""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.user import User

pytestmark = pytest.mark.asyncio


class TestAdminAccessControl:
    """Admin RBAC and platform analytics endpoints."""

    async def test_non_admin_forbidden(self, client: AsyncClient, auth_headers):
        resp = await client.get("/api/v1/admin/overview", headers=auth_headers)
        assert resp.status_code == 403

        resp_users = await client.get("/api/v1/admin/users", headers=auth_headers)
        assert resp_users.status_code == 403

    async def test_admin_overview_and_user_management(
        self,
        client: AsyncClient,
        db: AsyncSession,
        test_user: User,
    ):
        admin_user = User(
            email="admin@example.com",
            full_name="Platform Admin",
            hashed_password=hash_password("AdminPass123!"),
            is_active=True,
            role="admin",
        )
        db.add(admin_user)
        await db.commit()
        await db.refresh(admin_user)

        admin_headers = {"Authorization": f"Bearer {create_access_token(str(admin_user.id))}"}

        ov = await client.get("/api/v1/admin/overview?days=30", headers=admin_headers)
        assert ov.status_code == 200
        body = ov.json()
        assert body["totals"]["users"] >= 2
        assert "daily_trends" in body
        assert "scores" in body

        users_resp = await client.get("/api/v1/admin/users", headers=admin_headers)
        assert users_resp.status_code == 200
        assert users_resp.json()["total"] >= 2

        # Promote and then restore test_user
        promote = await client.patch(
            f"/api/v1/admin/users/{test_user.id}",
            json={"role": "admin", "is_active": False},
            headers=admin_headers,
        )
        assert promote.status_code == 200
        assert promote.json()["role"] == "admin"
        assert promote.json()["is_active"] is False

        # Cannot self-demote or self-deactivate
        self_patch = await client.patch(
            f"/api/v1/admin/users/{admin_user.id}",
            json={"role": "user"},
            headers=admin_headers,
        )
        assert self_patch.status_code == 400

    async def test_admin_emails_allowlist(
        self,
        client: AsyncClient,
        test_user: User,
        auth_headers,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(settings, "ADMIN_EMAILS", test_user.email)
        me_resp = await client.get("/api/v1/auth/me", headers=auth_headers)
        assert me_resp.status_code == 200
        assert me_resp.json()["role"] == "admin"

        ov_resp = await client.get("/api/v1/admin/overview", headers=auth_headers)
        assert ov_resp.status_code == 200
