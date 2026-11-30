"""Contract checks for the local planner UI API."""
import time

from fastapi.testclient import TestClient

from ui import server
from planner.loader import load_day
from planner.pipeline import make_replan_snapshot
from planner.schemas import Block, PlanResult
from planner.config import Settings
from pathlib import Path


def test_read_only_ui_endpoints():
    with TestClient(server.app) as client:
        days = client.get("/api/days")
        assert days.status_code == 200
        assert any(d["id"] == "crunch_1" for d in days.json())
        day = client.get("/api/days/crunch_1")
        assert day.status_code == 200
        assert {"meetings", "tasks", "emails", "notifications"} <= day.json().keys()
        assert client.get("/api/settings").status_code == 200
        assert client.get("/api/results").status_code == 200


def test_add_task_and_meeting_are_kept_per_day(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DAY_INPUTS_FILE", tmp_path / "day_inputs.json")
    with TestClient(server.app) as client:
        task = client.post("/api/days/crunch_1/tasks", json={"title": "Take a break", "est_minutes": 30, "priority": 2})
        meeting = client.post("/api/days/crunch_1/meetings", json={"title": "New check-in", "start": "16:00", "end": "16:30"})
        assert task.status_code == meeting.status_code == 200
        snapshot = client.get("/api/days/crunch_1").json()
        assert any(x["id"] == task.json()["id"] for x in snapshot["tasks"])
        assert any(x["id"] == meeting.json()["id"] for x in snapshot["meetings"])


def test_ui_completion_locks_the_selected_task_only():
    snapshot = load_day(Path(__file__).resolve().parents[1] / "data" / "days" / "crunch_1", Settings())
    plan = PlanResult(blocks=[
        Block(id="block-first", title="First task", start="09:00", end="09:30", kind="task", task_id="t1"),
        Block(id="block-selected", title="Selected task", start="10:00", end="10:30", kind="task", task_id="t2"),
    ])
    updated = make_replan_snapshot(snapshot, plan, "14:00", [], completed_block_ids=["block-selected"],
                                   assume_elapsed_complete=False, completed_task_ids=["t2"])
    assert [b.id for b in updated.locked_blocks] == ["block-selected"]
    assert not any(t.id == "t2" for t in updated.tasks)
    assert next(t for t in updated.tasks if t.id == "t1").est_minutes == 45


def test_results_does_not_treat_local_input_store_as_a_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "UI_RESULTS", tmp_path)
    (tmp_path / "day_inputs.json").write_text('{"crunch_1":{"tasks":[],"meetings":[]}}', encoding="utf-8")
    assert server.results()["plan"] is None


def test_replan_rejects_time_outside_fixture_workday():
    snapshot = load_day(Path(__file__).resolve().parents[1] / "data" / "days" / "crunch_1", Settings())
    server.plans["out-of-hours-test"] = {"snapshot": snapshot, "plan": PlanResult(),
                                          "data": {"day_id": "crunch_1"}}
    try:
        with TestClient(server.app) as client:
            response = client.post("/api/replan", json={"plan_id": "out-of-hours-test", "now": "22:06",
                                                          "request": "Please schedule a nap"})
        assert response.status_code == 422
        assert "08:00-18:00" in response.json()["detail"]
    finally:
        server.plans.pop("out-of-hours-test", None)


def test_mock_plan_job_completes(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "UI_RESULTS", tmp_path)
    with TestClient(server.app) as client:
        started = client.post("/api/plan", json={"day": "crunch_1", "mode": "balanced", "backend": "mock", "seed": 42})
        assert started.status_code == 200
        job_id = started.json()["job_id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = client.get(f"/api/jobs/{job_id}").json()
            if status["state"] in ("done", "failed", "cancelled"):
                break
            time.sleep(.05)
        assert status["state"] == "done", status
        result = status["result"]
        assert result["plan_id"]
        assert result["mock"] is True
        assert all({"start", "end", "title", "kind"} <= block.keys() for block in result["blocks"])
        # Force disk restoration to cover a server restart before the replan.
        server.plans.pop(result["plan_id"])
        task_blocks = [block for block in result["blocks"] if block["kind"] == "task" and block.get("task_id")]
        assert len(task_blocks) >= 2, result["blocks"]
        selected_task_block = task_blocks[1]
        started = client.post("/api/replan", json={"plan_id": result["plan_id"], "now": "14:10", "mode": "balanced",
            "request": "Please leave room for a nap.", "completed_block_ids": [selected_task_block["id"]],
            "completed_task_ids": [selected_task_block["task_id"]],
            "meeting_actual_ends": {"m1": "09:50"},
            "notification": {"id": "ui-test-alert", "source": "instagram", "sender": "Alex", "urgency": "high",
                             "timestamp": f"{result['snapshot']['date']}T14:10:00", "summary": "Send the update"}})
        assert started.status_code == 200
        job_id = started.json()["job_id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = client.get(f"/api/jobs/{job_id}").json()
            if status["state"] in ("done", "failed", "cancelled"):
                break
            time.sleep(.05)
        assert status["state"] == "done", status
        assert status["result"]["diff"] is not None
        assert "nap" in status["result"]["user_request"].lower()
        assert any(block["title"] == "Nap" for block in status["result"]["blocks"])
        assert any(block["title"] == selected_task_block["title"] and block["locked"]
                   for block in status["result"]["blocks"])


def test_busy_job_rejects_second_request(monkeypatch):
    with TestClient(server.app) as client:
        event = __import__("threading").Event()
        started = server._start_job("test", lambda _on_event, _cancel: event.wait(2))
        other = client.post("/api/plan", json={"day": "crunch_1", "backend": "mock"})
        assert other.status_code == 409
        event.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and server.active_job:
            time.sleep(.02)
