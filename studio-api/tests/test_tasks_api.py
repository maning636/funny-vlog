"""Tests for tasks API - execute_task resolves pipeline_def from project."""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from fastapi.testclient import TestClient
from app.main import app
from app.core.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession


client = TestClient(app)


async def override_get_db():
    """Override DB dependency for testing."""
    mock_session = MagicMock(spec=AsyncSession)
    yield mock_session


app.dependency_overrides[get_db] = override_get_db


class TestExecuteTask:
    @pytest.mark.asyncio
    async def test_execute_task_resolves_pipeline_from_project(self):
        mock_task = MagicMock()
        mock_task.project_id = 1
        mock_task.stage = "render"

        mock_project = MagicMock()
        mock_project.pipeline_def = "character-animation"
        mock_project.render_runtime = "remotion"

        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=mock_task)
            task_svc.update_status = AsyncMock(return_value=mock_task)
            task_svc.update_progress = AsyncMock(return_value=mock_task)

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                proj_svc = MockProjSvc.return_value
                proj_svc.get_project = AsyncMock(return_value=mock_project)

                with patch("app.api.v1.tasks.job_queue") as mock_queue:
                    mock_queue.enqueue_render = AsyncMock(return_value={
                        "job_id": "abc-123",
                        "status": "queued",
                        "queue": "render",
                    })

                    response = client.post("/api/v1/tasks/1/execute")
                    assert response.status_code == 202
                    data = response.json()
                    assert data["task_id"] == 1
                    assert data["status"] == "accepted"

                    # Verify enqueue was called with project-derived values
                    mock_queue.enqueue_render.assert_awaited_once()
                    call_kwargs = mock_queue.enqueue_render.call_args[1]
                    assert call_kwargs["pipeline_def"] == "character-animation"
                    assert call_kwargs["render_runtime"] == "remotion"
                    assert call_kwargs["stage_id"] == "render"

    @pytest.mark.asyncio
    async def test_execute_task_fallback_when_no_project(self):
        mock_task = MagicMock()
        mock_task.project_id = 99
        mock_task.stage = "export"

        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=mock_task)
            task_svc.update_status = AsyncMock(return_value=mock_task)
            task_svc.update_progress = AsyncMock(return_value=mock_task)

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                proj_svc = MockProjSvc.return_value
                proj_svc.get_project = AsyncMock(return_value=None)

                with patch("app.api.v1.tasks.job_queue") as mock_queue:
                    mock_queue.enqueue_render = AsyncMock(return_value={
                        "job_id": "abc-123",
                        "status": "queued",
                        "queue": "render",
                    })

                    response = client.post("/api/v1/tasks/99/execute")
                    assert response.status_code == 202

                    # Verify fallback defaults
                    call_kwargs = mock_queue.enqueue_render.call_args[1]
                    assert call_kwargs["pipeline_def"] == "animated-explainer"
                    assert call_kwargs["render_runtime"] == "hyperframes"

    def test_execute_task_not_found(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=None)

            response = client.post("/api/v1/tasks/999/execute")
            assert response.status_code == 404
            assert response.json()["detail"] == "Task not found"


class TestTaskCRUD:
    def test_list_tasks(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.list_tasks = AsyncMock(return_value=[])

            response = client.get("/api/v1/tasks/")
            assert response.status_code == 200
            assert response.json() == []

    def test_get_task_not_found(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=None)

            response = client.get("/api/v1/tasks/999")
            assert response.status_code == 404
