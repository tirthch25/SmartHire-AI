"""
SmartHire AI — Admin & Developer RBAC API Tests

Covers:
- Non-admin user gets 403 Forbidden on all /admin endpoints
- Developer owner (tirthchankeshwara@gmail.com / role='developer') gets full control:
  can promote/demote admins and toggle active status on any other user/admin
- Regular admin gets 200 on overview/users and can disable/enable standard users,
  but gets 403 when trying to promote/remove admins or modify another admin/developer
"""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.user import User

pytestmark = pytest.mark.asyncio


class TestAdminAccessControl:
    """Developer > Admin > User RBAC and platform analytics endpoints."""

    async def test_non_admin_forbidden(self, client: AsyncClient, auth_headers):
        resp = await client.get("/api/v1/admin/overview", headers=auth_headers)
        assert resp.status_code == 403

        resp_users = await client.get("/api/v1/admin/users", headers=auth_headers)
        assert resp_users.status_code == 403

    async def test_developer_has_exclusive_admin_role_control(
        self,
        client: AsyncClient,
        db: AsyncSession,
        test_user: User,
    ):
        dev_user = User(
            email="tirthchankeshwara@gmail.com",
            full_name="Tirth Developer",
            hashed_password=hash_password("DevPass123!"),
            is_active=True,
            role="developer",
        )
        regular_admin = User(
            email="admin@example.com",
            full_name="Platform Admin",
            hashed_password=hash_password("AdminPass123!"),
            is_active=True,
            role="admin",
        )
        db.add_all([dev_user, regular_admin])
        await db.commit()
        await db.refresh(dev_user)
        await db.refresh(regular_admin)

        dev_headers = {"Authorization": f"Bearer {create_access_token(str(dev_user.id))}"}
        admin_headers = {"Authorization": f"Bearer {create_access_token(str(regular_admin.id))}"}

        # /auth/me resolves developer role automatically
        me_dev = await client.get("/api/v1/auth/me", headers=dev_headers)
        assert me_dev.status_code == 200
        assert me_dev.json()["role"] == "developer"

        # Overview and users accessible by both developer and admin
        ov = await client.get("/api/v1/admin/overview?days=30", headers=dev_headers)
        assert ov.status_code == 200
        assert ov.json()["totals"]["users"] >= 3

        users_resp = await client.get("/api/v1/admin/users", headers=admin_headers)
        assert users_resp.status_code == 200
        assert users_resp.json()["total"] >= 3

        # Regular admin CANNOT promote a user to admin or remove an admin
        forbidden_promote = await client.patch(
            f"/api/v1/admin/users/{test_user.id}",
            json={"role": "admin"},
            headers=admin_headers,
        )
        assert forbidden_promote.status_code == 403

        # Regular admin CANNOT modify or deactivate the developer or another admin
        forbidden_dev_edit = await client.patch(
            f"/api/v1/admin/users/{dev_user.id}",
            json={"is_active": False},
            headers=admin_headers,
        )
        assert forbidden_dev_edit.status_code == 403

        # Regular admin CAN disable/re-enable a regular user
        toggle_std_user = await client.patch(
            f"/api/v1/admin/users/{test_user.id}",
            json={"is_active": False},
            headers=admin_headers,
        )
        assert toggle_std_user.status_code == 200
        assert toggle_std_user.json()["is_active"] is False

        # Developer HAS full control: promote test_user -> admin, then demote back -> user
        dev_promote = await client.patch(
            f"/api/v1/admin/users/{test_user.id}",
            json={"role": "admin", "is_active": True},
            headers=dev_headers,
        )
        assert dev_promote.status_code == 200
        assert dev_promote.json()["role"] == "admin"
        assert dev_promote.json()["is_active"] is True

        # Regular admin still cannot demote the newly promoted admin
        forbidden_demote = await client.patch(
            f"/api/v1/admin/users/{test_user.id}",
            json={"role": "user"},
            headers=admin_headers,
        )
        assert forbidden_demote.status_code == 403

        # Developer demotes test_user back to user and can disable/enable regular_admin
        dev_demote = await client.patch(
            f"/api/v1/admin/users/{test_user.id}",
            json={"role": "user"},
            headers=dev_headers,
        )
        assert dev_demote.status_code == 200
        assert dev_demote.json()["role"] == "user"

        dev_disable_admin = await client.patch(
            f"/api/v1/admin/users/{regular_admin.id}",
            json={"is_active": False},
            headers=dev_headers,
        )
        assert dev_disable_admin.status_code == 200
        assert dev_disable_admin.json()["is_active"] is False

        # Cannot self-demote or self-deactivate
        self_patch = await client.patch(
            f"/api/v1/admin/users/{dev_user.id}",
            json={"role": "user"},
            headers=dev_headers,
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
