import json
from pathlib import Path

import pytest

from planner.assemble import assemble
from planner.config import Settings
from planner.connectors.base import SimulatedTimeout, gather
from planner.connectors.fixtures import JsonListConnector, parse_ics
from planner.connectors.notifications import normalize_notification, push_notification
from planner.llm import make_client, parse_json_model
from planner.loader import load_day
from planner.metrics import evaluate_plan
from planner.pipeline import baseline_plan, diff_plans, finalize, plan_day, replan
from planner.schemas import CalendarEvent, DailyContextSnapshot, ModelBlock, Notification, OrchestratorOutput, RawPlan, Task
from planner.timeutil import free_windows, to_min
from planner.validator import deterministic_fallback, validate

ROOT = Path(__file__).resolve().parent.parent
DAYS = ROOT / "data" / "days"
S = Settings()


def snap(now="08:00", meetings=((("09:00", "10:00")),), tasks=()):
    return DailyContextSnapshot(
        date="2026-12-01", now=now,
        calendar=[CalendarEvent(id=f"m{i}", title=f"Meet{i}", start=s, end=e) for i, (s, e) in enumerate(meetings)],
        tasks=[Task(id=f"t{i}", title=f"T{i}", est_minutes=d, priority=p) for i, (d, p) in enumerate(tasks)])


def mb(start, end, title="x", kind="task", task_id=None):
    return ModelBlock(start=start, end=end, title=title, kind=kind, task_id=task_id)


# ------------------------------------------------------------- time + schema
def test_free_windows():
    assert free_windows([(540, 600)], 480, 1080) == [(480, 540), (600, 1080)]


def test_modelblock_is_lenient_on_cosmetics():
    b = ModelBlock(start="9:00", end="9:30", title="Eat", kind="meal", task_id="null")
    assert (b.start, b.kind, b.task_id) == ("09:00", "lunch", None)


def test_modelblock_rejects_garbage_time():
    with pytest.raises(Exception):
        ModelBlock(start="nine", end="10:00", title="x")


def test_parse_json_model_handles_fences_and_errors():
    ok, err = parse_json_model('```json\n{"blocks":[{"start":"09:00","end":"09:30","title":"a"}]}\n```', OrchestratorOutput)
    assert ok and len(ok.blocks) == 1
    bad, err = parse_json_model("sorry, here you go", OrchestratorOutput)
    assert bad is None and err


# ------------------------------------------------------------- validator
def test_validator_catches_each_hard_violation():
    s = snap(now="08:30")
    blocks = assemble(s, [
        mb("09:15", "09:45", "hits meeting"),        # calendar collision
        mb("08:00", "08:20", "in the past"),          # past + before now
        mb("10:00", "10:30", "a"), mb("10:15", "10:45", "b"),  # overlap
        mb("17:45", "18:30", "late"),                 # outside window
        mb("11:00", "10:00", "backwards"),            # invalid range
        mb("12:00", "12:30", "ghost", task_id="nope"),  # unknown task
    ])
    codes = {i.code for i in validate(s, blocks)}
    assert {"calendar_collision", "past_block", "overlap", "outside_day_window", "invalid_time_range", "unknown_task"} <= codes


def test_valid_plan_has_no_issues():
    s = snap()
    assert validate(s, assemble(s, [mb("08:00", "08:45"), mb("10:00", "10:30")])) == []


def test_fallback_resolves_everything_and_never_adds_blocks():
    s = snap(now="08:30")
    blocks = assemble(s, [mb("09:15", "09:45", "hits meeting"), mb("08:00", "08:20", "past"), mb("10:00", "10:30", "a"),
                          mb("10:15", "10:45", "b"), mb("17:45", "18:30", "late")])
    n_flex_before = len([b for b in blocks if not b.fixed])
    fixed, log = deterministic_fallback(s, blocks)
    assert validate(s, fixed) == []
    assert len([b for b in fixed if not b.fixed]) <= n_flex_before
    assert not any(b.kind in ("lunch", "buffer") for b in fixed)  # fallback may not invent well-being blocks
    assert log


# ------------------------------------------------------------- connectors
def test_connector_degrades_gracefully():
    c = {"tasks": JsonListConnector("tasks", DAYS / "normal_1" / "tasks.json", Task)}
    c["email"] = SimulatedTimeout(JsonListConnector("email", DAYS / "normal_1" / "emails.json", __import__("planner.schemas", fromlist=["Email"]).Email))
    res, warns = gather(c, "2026-12-01", 500)
    assert res["tasks"] and res["email"] == [] and len(warns) == 1 and "email" in warns[0]


def test_load_day_with_simulated_gmail_timeout_still_plans():
    snapshot = load_day(DAYS / "normal_1", S, simulate_timeout="gmail")
    assert snapshot.emails == [] and any("email" in w for w in snapshot.warnings)
    plan = plan_day(snapshot, make_client("mock", S), S, 42)
    assert plan.issues_after == [] and any("email" in w for w in plan.warnings)


def test_ics_parser():
    ics = "BEGIN:VEVENT\nUID:a1\nSUMMARY:Sync\nDTSTART:20261201T093000\nDTEND:20261201T100000\nEND:VEVENT\n" \
          "BEGIN:VEVENT\nUID:a2\nSUMMARY:Other day\nDTSTART:20261202T093000\nDTEND:20261202T100000\nEND:VEVENT"
    ev = parse_ics(ics, "2026-12-01")
    assert len(ev) == 1 and ev[0].start == "09:30" and ev[0].title == "Sync"


def test_notification_adapter_normalizes_loose_payloads(tmp_path):
    n = normalize_notification({"from": "Boss", "message": "@you urgent: prod is down", "mention": True}, now_iso="2026-12-01T14:00:00")
    assert n.source == "teams" and n.urgency == "high"
    ig = normalize_notification({"username": "friend", "text": "liked your photo"}, now_iso="2026-12-01T14:00:00")
    assert ig.source == "instagram" and ig.urgency == "low"
    feed = tmp_path / "feed.jsonl"
    push_notification(feed, {"source": "teams", "sender": "A", "summary": "hi", "timestamp": "2026-12-01T09:00:00"})
    assert json.loads(feed.read_text().splitlines()[0])["source"] == "teams"


# ------------------------------------------------------------- pipeline (mock backend)
@pytest.mark.parametrize("day", sorted(p.name for p in DAYS.iterdir()))
def test_full_system_is_valid_on_every_fixture_day(day):
    s = load_day(DAYS / day, S)
    plan = plan_day(s, make_client("mock", S), S, 42)
    assert plan.issues_after == []


def test_injected_faults_are_caught_and_repaired():
    llm = make_client("mock", S, fault_rates={"orchestrator": 1.0, "repair": 0.0})
    s = load_day(DAYS / "crunch_1", S)
    plan = plan_day(s, llm, S, 42)
    assert plan.issues_before and plan.issues_after == [] and plan.repair_passes >= 1


def test_unparseable_model_output_falls_back_to_greedy_plan():
    s = load_day(DAYS / "normal_1", S)
    raw = RawPlan(parse_failed=True)
    plan = finalize(s, raw, None, S, 1)
    assert plan.fallback_used and plan.issues_after == [] and any(b.kind == "task" for b in plan.blocks)


def test_paired_conditions_share_raw_output():
    s = load_day(DAYS / "crunch_1", S)
    llm = make_client("mock", S, fault_rates={"single_prompt": 1.0})
    from planner.agents import generate_single_prompt
    raw = generate_single_prompt(s, llm, S, 7)
    a, b = finalize(s, raw, llm, S, 7, use_repair=False), finalize(s, raw, llm, S, 7, use_repair=True)
    assert [x.model_dump() for x in a.issues_before] == [x.model_dump() for x in b.issues_before]
    assert b.issues_after == []


def test_council_beats_naive_baseline_on_wellbeing_with_mock():
    s = load_day(DAYS / "crunch_1", S)
    llm = make_client("mock", S)
    council = evaluate_plan(s, plan_day(s, llm, S, 1).blocks)
    single = evaluate_plan(s, baseline_plan(s, llm, S, 1, use_repair=True).blocks)
    assert council["wellbeing_ok"] is True and single["wellbeing_ok"] is False


# ------------------------------------------------------------- replan scenario
def test_demo_replan_defers_reply_behind_buffer_in_balanced_mode():
    demo = ROOT / "data" / "demo"
    s = load_day(demo / "demo_disruption", S)
    llm = make_client("mock", S)
    plan = plan_day(s, llm, S, 42)
    note = Notification.model_validate(json.loads((demo / "disruption_notification.json").read_text()))
    s2, p2, diff = replan(s, plan, "14:10", [note], llm, S, 42)
    assert p2.issues_after == []
    reply = next(b for b in p2.blocks if b.kind == "reply")
    buf = next(b for b in p2.blocks if b.kind == "buffer" and not b.locked)
    assert buf.start_min == to_min("15:00") and reply.start_min >= buf.end_min          # buffer kept, reply deferred behind it
    assert all(b.start_min >= to_min("14:10") for b in p2.blocks if not (b.fixed or b.locked))
    assert any(d for d in p2.decisions if "Reply" in d.topic)                           # logged decision
    assert any(b.title.startswith("Reply") for b in diff["added"])


def test_deadline_mode_changes_the_outcome():
    demo = ROOT / "data" / "demo"
    llm = make_client("mock", S)
    note = Notification.model_validate(json.loads((demo / "disruption_notification.json").read_text()))
    starts = {}
    for mode in ("balanced", "deadline"):
        s = load_day(demo / "demo_disruption", S, mode)
        plan = plan_day(s, llm, S, 42)
        _, p2, _ = replan(s, plan, "14:10", [note], llm, S, 42, mode)
        starts[mode] = next(b for b in p2.blocks if b.kind == "reply").start
    assert starts["deadline"] < starts["balanced"]


def test_replan_locks_history_and_reduces_task_time():
    s = load_day(DAYS / "disruption_1", S, now_override="09:00")
    llm = make_client("mock", S)
    plan = plan_day(s, llm, S, 42)
    s2, p2, _ = replan(s, plan, "14:10", [], llm, S, 42)
    assert all(b.locked for b in p2.blocks if not b.fixed and b.end_min <= to_min("14:10"))
    assert p2.issues_after == []
