import json
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from dishka import AsyncContainer
from fastapi import FastAPI

from app.core.config import AppConfig
from app.core.constants import API_V1
from app.core.db.uow import UnitOfWork
from app.core.enums import Role, SessionAudience
from app.core.security import create_access_token, hash_refresh_token
from app.core.utils.time import datetime_now
from app.modules.antifraud import network
from app.modules.antifraud.tasks import run_antifraud_scan_task
from app.modules.auth.dto import CreateSessionDto
from app.modules.auth.repository import SessionRepository
from app.modules.users import CreateUserDto, UserRepository


async def _auth(
    role: Role,
    config: AppConfig,
    users: UserRepository,
    sessions: SessionRepository,
    uow: UnitOfWork,
) -> dict[str, str]:
    async with uow:
        user = await users.create(CreateUserDto(name=role.name, role=role))
        session = await sessions.create(
            CreateSessionDto(
                user_id=user.id,
                refresh_token_hash=hash_refresh_token(f"antifraud-test-{role.value}"),
                ip_address="127.0.0.1",
                user_agent=None,
                expires_at=datetime_now() + timedelta(days=1),
                audience=SessionAudience.DASHBOARD,
            )
        )
    token = create_access_token(user.id, session.id, config.jwt_secret.get_secret_value())
    return {"Authorization": f"Bearer {token}"}


async def test_antifraud_settings_require_an_owner_and_are_off_by_default(
    api_app: FastAPI,
    test_container: AsyncContainer,
    config: AppConfig,
    user_repository: UserRepository,
    session_repository: SessionRepository,
    uow: UnitOfWork,
) -> None:
    api_app.state.dishka_container = test_container
    owner = await _auth(Role.OWNER, config, user_repository, session_repository, uow)
    admin = await _auth(Role.ADMIN, config, user_repository, session_repository, uow)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_app),
        base_url="http://testserver",
    ) as client:
        url = f"{API_V1}/antifraud/settings"
        response = await client.get(url, headers=admin)
        assert response.status_code == 200
        assert response.json() == {
            "notify_customer": True,
            "enabled": False,
            "action": "OBSERVE",
            "window_days": 30,
        }
        new_settings = {"notify_customer": True, "enabled": True, "action": "DISABLE_TRIAL"}
        response = await client.put(url, headers=admin, json=new_settings)
        assert response.status_code == 403
        response = await client.put(url, headers=owner, json=new_settings)
        assert response.status_code == 200
        assert response.json() == {**new_settings, "window_days": 30}
        conflict = {**new_settings, "trial_device_action": "PAUSE"}
        assert (await client.put(url, headers=owner, json=conflict)).status_code == 422
        for days in (0, 366):
            assert (
                await client.put(url, headers=owner, json={**new_settings, "window_days": days})
            ).status_code == 422
        pause = {**new_settings, "window_days": 7}
        assert (await client.put(url, headers=owner, json=pause)).json() == pause
        assert (await client.get(url, headers=owner)).json() == pause
        assert (await client.put(url, headers=owner, json=new_settings)).status_code == 200
        assert (await client.get(url, headers=owner)).json() == {
            **new_settings,
            "window_days": 30,
        }
        response = await client.get(f"{API_V1}/antifraud/incidents", headers=admin)
        assert response.status_code == 200
        assert response.json() == {"items": [], "total": 0}


async def test_manual_scan_requires_start_permission_and_queues_once(
    api_app: FastAPI,
    test_container: AsyncContainer,
    config: AppConfig,
    user_repository: UserRepository,
    session_repository: SessionRepository,
    uow: UnitOfWork,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_app.state.dishka_container = test_container
    dispatch = AsyncMock()
    monkeypatch.setattr(run_antifraud_scan_task, "kiq", dispatch)
    owner = await _auth(Role.OWNER, config, user_repository, session_repository, uow)
    admin = await _auth(Role.ADMIN, config, user_repository, session_repository, uow)
    base = f"{API_V1}/antifraud"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_app), base_url="http://testserver"
    ) as client:
        assert (await client.post(f"{base}/actions/scan", headers=admin)).status_code == 403
        response = await client.get(f"{base}/scan", headers=admin)
        assert response.status_code == 200
        assert response.json() == {
            "running_id": None,
            "last": None,
        }
        response = await client.post(f"{base}/actions/scan", headers=owner)
        assert response.status_code == 202
        payload = response.json()
        assert payload["running_id"]
        second = await client.post(f"{base}/actions/scan", headers=owner)
        assert second.status_code == 202 and second.json() == payload
        assert (await client.get(f"{base}/scan", headers=owner)).json() == payload
    dispatch.assert_awaited_once_with(scan_id=payload["running_id"])


async def test_antifraud_network_observation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    api_app: FastAPI,
    test_container: AsyncContainer,
    config: AppConfig,
    user_repository: UserRepository,
    session_repository: SessionRepository,
    uow: UnitOfWork,
) -> None:
    api_app.state.dishka_container = test_container
    owner = await _auth(Role.OWNER, config, user_repository, session_repository, uow)
    monkeypatch.setattr(network, "_DIRECTORY", tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_app),
        base_url="http://testserver",
    ) as client:
        url = f"{API_V1}/antifraud/network"
        assert (await client.get(url)).status_code in (401, 403)
        now = int(time.time())
        item = {
            "id": "a" * 24,
            "src": "b" * 16,
            "ts": now,
            "kind": "probe",
            "hits": 3,
            "reason": "cms",
            "historical": 0,
            "protected": 0,
        }
        payload = {
            "version": 1,
            "now": now,
            "last_ok": now,
            "snapshot": now,
            "gaps": 0,
            "truncated": False,
            "items": [item],
            "totals": [],
        }
        path = tmp_path / "network.json"
        path.write_text(json.dumps(payload))
        assert (await client.get(url, headers=owner)).json()["state"] == "ready"
        action = f"{url}/{'a' * 24}/actions/acknowledge"
        for _ in range(2):
            assert (await client.post(action, headers=owner)).status_code == 204
        assert (await client.get(url, headers=owner)).json()["seen"] == ["a" * 24]
        assert (
            await client.post(f"{url}/unknown/actions/acknowledge", headers=owner)
        ).status_code == 404
        path.write_text(json.dumps(dict(payload, gaps=1)))
        assert (await client.post(action, headers=owner)).status_code == 409
        assert network.read_snapshot(tmp_path, now).state == "stale"
        for raw in (b"{}", b"x" * 524289, json.dumps(dict(payload, ip="private")).encode()):
            path.write_bytes(raw)
            assert network.read_snapshot(tmp_path, now).state == "unavailable"
        assert network.read_snapshot(tmp_path / "absent", now).state == "disabled"
