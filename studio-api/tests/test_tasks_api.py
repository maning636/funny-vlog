"""Tests for tasks API - execute_task resolves pipeline_def from project.

Covers WS-180: execute_task must query the project, parse pipeline_def (JSON)
or fall back to pipeline_type (YAML), and surface structured errors.
"""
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


SAMPLE_PIPELINE_DEF = {
    "name": "character-animation",
    "stages": {
        "render": {"tools_available": ["remotion_render"]},
        "export": {"tools_available": ["ffmpeg_concat"]},
    },
}


def _make_task(project_id: int = 1, stage: str = "render"):
    task = MagicMock()
    task.id = 1
    task.project_id = project_id
    task.stage = stage
    return task


def _make_project(
    pipeline_def=None,
    pipeline_type="animated-explainer",
    render_runtime="remotion",
):
    project = MagicMock()
    project.pipeline_def = pipeline_def
    project.pipeline_type = pipeline_type
    project.render_runtime = render_runtime
    return project


class TestExecuteTask:
    @pytest.mark.asyncio
    async def test_resolves_pipeline_from_project_json(self):
        """execute_task should parse project.pipeline_def (JSON) and dispatch."""
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(stage="render"))
            task_svc.update_status = AsyncMock(return_value=_make_task())
            task_svc.update_progress = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(
                    return_value=_make_project(
                        pipeline_def=SAMPLE_PIPELINE_DEF,
                        pipeline_type="animated-explainer",
                    )
                )

                with patch("app.api.v1.tasks.job_queue") as mock_queue:
                    mock_queue.enqueue_render = AsyncMock(return_value={
                        "job_id": "abc-123", "status": "queued", "queue": "render",
                    })

                    response = client.post("/api/v1/tasks/1/execute")
                    assert response.status_code == 202
                    data = response.json()
                    assert data["task_id"] == 1
                    assert data["status"] == "accepted"
                    assert data["pipeline_def"] == "character-animation"
                    assert data["render_runtime"] == "remotion"
                    assert data["stages"] == ["render", "export"]

                    # Verify enqueue was called with project-derived values
                    call_kwargs = mock_queue.enqueue_render.call_args[1]
                    assert call_kwargs["pipeline_def"] == "character-animation"
                    assert call_kwargs["render_runtime"] == "remotion"
                    assert call_kwargs["stage_id"] == "render"

    @pytest.mark.asyncio
    async def test_falls_back_to_pipeline_type_when_json_missing(self):
        """When project.pipeline_def is None, fall back to pipeline_type YAML."""
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(stage="export"))
            task_svc.update_status = AsyncMock(return_value=_make_task())
            task_svc.update_progress = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(
                    return_value=_make_project(
                        pipeline_def=None,
                        pipeline_type="animated-explainer",
                        render_runtime="hyperframes",
                    )
                )

                with patch("app.api.v1.tasks.PipelineLoader") as MockLoader:
                    loader_inst = MockLoader.return_value
                    loader_inst.get_pipeline = MagicMock(return_value={
                        "name": "animated-explainer",
                        "stages": {
                            "export": {"tools_available": ["ffmpeg_concat"]},
                        },
                    })

                    with patch("app.api.v1.tasks.job_queue") as mock_queue:
                        mock_queue.enqueue_render = AsyncMock(return_value={
                            "job_id": "abc-123", "status": "queued", "queue": "render",
                        })

                        response = client.post("/api/v1/tasks/1/execute")
                        assert response.status_code == 202

                        loader_inst.get_pipeline.assert_called_with("animated-explainer")
                        call_kwargs = mock_queue.enqueue_render.call_args[1]
                        assert call_kwargs["pipeline_def"] == "animated-explainer"
                        assert call_kwargs["render_runtime"] == "hyperframes"

    def test_404_when_task_not_found(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=None)

            response = client.post("/api/v1/tasks/999/execute")
            assert response.status_code == 404
            assert response.json()["detail"] == "Task not found"

    def test_404_when_project_not_found(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(project_id=99))
            task_svc.update_status = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(return_value=None)

                response = client.post("/api/v1/tasks/1/execute")
                assert response.status_code == 404
                assert "Project 99" in response.json()["detail"]
                # Task should be marked failed
                task_svc.update_status.assert_awaited()
                update_call = task_svc.update_status.call_args_list[0]
                assert update_call.args[1] == "failed"

    def test_400_when_pipeline_def_invalid(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(stage="render"))
            task_svc.update_status = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(
                    return_value=_make_project(
                        # missing 'stages'
                        pipeline_def={"name": "broken"},
                        pipeline_type=None,
                    )
                )

                response = client.post("/api/v1/tasks/1/execute")
                assert response.status_code == 400
                assert "Invalid pipeline_def" in response.json()["detail"]
                # Task should be marked failed with the parse error
                update_call = task_svc.update_status.call_args_list[0]
                assert update_call.args[1] == "failed"
                assert "stages" in update_call.kwargs.get("error_message", "")

    def test_400_when_stage_not_in_pipeline(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(stage="unknown_stage"))
            task_svc.update_status = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(
                    return_value=_make_project(
                        pipeline_def=SAMPLE_PIPELINE_DEF,
                        pipeline_type="animated-explainer",
                    )
                )

                response = client.post("/api/v1/tasks/1/execute")
                assert response.status_code == 400
                detail = response.json()["detail"]
                assert "unknown_stage" in detail
                assert "not defined" in detail

    def test_500_when_enqueue_fails(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(stage="render"))
            task_svc.update_status = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(
                    return_value=_make_project(
                        pipeline_def=SAMPLE_PIPELINE_DEF,
                        pipeline_type="animated-explainer",
                    )
                )

                with patch("app.api.v1.tasks.job_queue") as mock_queue:
                    mock_queue.enqueue_render = AsyncMock(
                        side_effect=RuntimeError("redis down")
                    )

                    response = client.post("/api/v1/tasks/1/execute")
                    assert response.status_code == 500
                    assert "enqueue" in response.json()["detail"].lower()

    def test_direct_mode_simulates_progress(self):
        with patch("app.api.v1.tasks.TaskService") as MockTaskSvc:
            task_svc = MockTaskSvc.return_value
            task_svc.get_task = AsyncMock(return_value=_make_task(stage="render"))
            task_svc.update_status = AsyncMock(return_value=_make_task())
            task_svc.update_progress = AsyncMock(return_value=_make_task())

            with patch("app.api.v1.tasks.ProjectService") as MockProjSvc:
                MockProjSvc.return_value.get_project = AsyncMock(
                    return_value=_make_project(
                        pipeline_def=SAMPLE_PIPELINE_DEF,
                        pipeline_type="animated-explainer",
                    )
                )

                with patch("app.api.v1.tasks.job_queue") as mock_queue:
                    mock_queue.enqueue_render = AsyncMock(return_value={
                        "job_id": None, "status": "accepted", "queue": "render", "mode": "direct",
                    })

                    response = client.post("/api/v1/tasks/1/execute")
                    assert response.status_code == 202

                    # Progress should be ticked through 25 -> 50 -> 75 -> 100
                    progress_calls = task_svc.update_progress.call_args_list
                    progress_values = [c.args[1] for c in progress_calls]
                    assert progress_values == [25, 50, 75, 100]
                    # And the task should be completed
                    final_status_call = task_svc.update_status.call_args_list[-1]
                    assert final_status_call.args[1] == "completed"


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
