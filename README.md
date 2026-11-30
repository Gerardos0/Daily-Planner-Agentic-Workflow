# Multi-Agent Daily Planner

**CS 4390 / CS 5390 Agentic AI, Capstone.** A privacy-first, fully local multi-agent workflow that builds and adapts a
realistic time-blocked daily schedule from calendar, tasks, email, and Teams/Instagram-style notifications.

Four persona agents (Work, Productivity, Mental Health, Physical Health) each propose blocks from a compact
`DailyContextSnapshot`. An **Orchestrator** agent resolves their conflicts using priority-mode weights and logs a
rationale. A **deterministic validator** checks hard constraints, triggers a targeted repair pass, and falls back to a
subtractive deterministic repair if needed. Everything runs on one small local model (7-9B) through Ollama.

```
fixtures/connectors -> DailyContextSnapshot -> 4 persona calls -> Orchestrator -> Validator -> Repair loop -> Plan + Trade-Off Log
```

## Why a small local model
- **Privacy:** no personal context is sent to any third-party LLM service; inference is fully local.
- **Offline, zero per-token cost** once context is loaded.
- **Decomposition helps small models:** they struggle with competing priorities, noisy multi-channel input and time
  arithmetic in one prompt. Here the code precomputes free windows and meeting runs, personas stay narrow, and a validator
  enforces hard constraints.
- **Trade-offs:** limited context (mitigated by the compact snapshot, capped emails/notifications), arithmetic/scheduling
  errors (mitigated by the validator and repair loop), and latency (about 5 LLM calls per plan plus up to 2 repair calls;
  real wall-clock is reported by every run).

## Setup (tested on Python 3.10+; any OS)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# local model (weights are NOT bundled)
curl -fsSL https://ollama.com/install.sh | sh          # or install from https://ollama.com
ollama pull qwen2.5:7b-instruct                        # default; override with PLANNER_MODEL or --model
ollama serve                                           # if not already running
```
Pick **one** model before benchmarking and keep it fixed. `OLLAMA_NUM_PARALLEL>1` is only needed for `--parallel`.

## Quick start
```bash
python -m planner.cli gen-fixtures                                   # (re)generate the 12 test days + demo day
python -m planner.cli plan --day data/days/crunch_1 --out /tmp/plan.json
python -m planner.cli demo disruption --pause                        # scripted video scenario (morning plan, 14:10 Teams mention, replan, diff)
python -m planner.cli demo disruption --mode deadline                # same scenario with Deadline weights
python -m planner.cli demo failure-a --day data/days/crunch_1        # validator catches a model error (add --inject-fault to force one)
python -m planner.cli demo failure-b --simulate-timeout email        # connector degradation
```
No GPU or model? Add `--backend mock` to any command to run the heuristic stand-in backend (tests, CI, rehearsal).
**Mock output is not evidence for the project's claims.**

## Using the UI

Install the Python requirements, then start the local interface:

```bash
python -m pip install -r requirements.txt
python -m planner.cli ui
```

The server binds to `127.0.0.1:8000` and opens the browser. Use `--port 8080` to choose another port or `--no-browser` to suppress the browser launch. The UI defaults to the mock backend and labels mock output; choose Ollama in Settings when Ollama is running locally. Fixture days and schedules are served from this project.

On the Plan tab, choose a **Scenario** to load a sample day's inputs; this is separate from the **Balanced / Deadline** planning mode. Use **Task** and **Meeting** to add day-specific inputs. Tasks have flexible times for the planner to choose; meetings require a start and end time. Use **Replan** to describe a scheduling request, or mark a task **Done** to immediately replan. Meeting completion lets you optionally adjust its actual end time. Added tasks and meetings are stored locally in `results/ui/day_inputs.json`.

## Reproducing the results
Each (day, seed) runs the LLM stages for A and C once; B and D reuse those raw outputs (paired design).

| Cond | Description |
|---|---|
| A | single prompt (same snapshot, same constraint text as the council) |
| B | A + validator/repair |
| C | council + orchestrator, no validator |
| D | full system (C + validator/repair) |

```bash
python -m planner.cli benchmark --backend ollama --days pilot             # 3-day pilot first
python -m planner.cli benchmark --backend ollama --days all --seeds 42 43 44   # full run (12 days x 3 seeds)
```
Outputs in `results/ollama_balanced/`: `summary.md` (tables), `per_run.csv`, `results.json`, and `raw/` (every raw model output,
so results can be re-scored without re-running the model; use `--force` to regenerate). Time one full run before the whole benchmark.

Protocol: model, temperature (0.2) and seeds (42, 43, 44) are fixed; every day has a fixed "now"; the main run uses Balanced
mode (run `--mode deadline --days deadline_1 deadline_2 deadline_3` for the optional side comparison). Seeds only matter at
temperature > 0 and GPU nondeterminism means reproduction is approximate. The team wrote both the test days and their
constraints (implicit in `planner/metrics.py`) before any condition was run.

**Metrics** (all programmatic, `planner/metrics.py`)
- *Hard violations:* overlap, calendar collision, past block, outside day window, bad time range, unknown task, unparseable output. Reported **pre-repair** (raw model quality) and final.
- *Well-being protection:* lunch >= 30 min fully inside 11:30-14:00; recovery block >= 15 min starting within 15 min after a 3h+ meeting run; a movement block >= 10 min when 3h+ remain (only counted when applicable).
- *Priority coverage:* each urgent task (priority 1 or deadline) fully scheduled (>= est. minutes), blocks >= 15 min (chunks >= 20 min if split), before its deadline.
- *Urgent notification answered:* a `reply` block exists when a high-urgency notification is present.
- *Runtime:* measured wall-clock. B = A generation + repair; D = C generation + repair.

Note: 0% final violations for B and D is expected by construction; the meaningful signals are the pre-repair rate, the
well-being and coverage rates, and how D compares with B.

## Design notes
- **Validator = checker only.** Creative trade-offs (defer a reply, protect a buffer) belong to the model. The fallback only
  drops, trims, or shifts existing blocks and never invents lunch or buffers; the repair prompt is restricted to hard-constraint fixes.
- **Meetings are added by code**, never by the model, so a model cannot silently drop or move them.
- **Independent persona calls** (sequential by default; `--parallel` issues them concurrently, which only helps if the server allows it).
- **Replan:** past blocks are locked, task minutes already worked are subtracted, new notifications are appended, and the
  council re-runs for the rest of the day. A schedule diff shows what moved.
- **Structured output:** Ollama JSON-schema mode plus one format retry on malformed output.

## Integrations
- **Core (reproducible):** fixture connectors for calendar (JSON/ICS), tasks (JSON), email (JSON, last 24h, top 15) and notifications.
- **Notification adapter (simulated/bridged, not real Teams/Instagram integrations):**
  `python -m planner.cli notify serve` starts a local endpoint (`POST /notify`, `GET /notifications`) that normalizes payloads into
  the common schema and appends to `data/live/notifications.jsonl`; use `plan --live-feed data/live/notifications.jsonl`.
  `notify push --source teams --sender Boss --summary "@you urgent ..."` writes directly.
- **Stretch:** `planner/connectors/google_calendar.py` (read-only Google Calendar; experimental, not used by the benchmark).
- Out of scope: sending messages, editing invites, scraping, clinical advice, mobile apps.

## Project layout
```
planner/            schemas, connectors, snapshot, prompts, agents, validator, pipeline, metrics, CLI, mock backend
evaluation/         fixture generator and the A-D benchmark
data/days/          12 benchmark days;  data/demo/  scripted video scenario
tests/              pytest suite (python -m pytest -q)
docs/               video storyboard and slide notes
```

## Tests
`python -m pytest -q` runs 30 tests on the mock backend: validator rules, fallback invariants, connector degradation, ICS and
notification parsing, paired conditions, fault injection and repair, and the replan scenario.

## Team contributions (fill in names before submitting)
| Member | Contribution |
|---|---|
| _name_ | Schemas, connectors, notification adapter |
| _name_ | Persona agents and prompts |
| _name_ | Orchestrator, modes, validator and repair loop |
| _name_ | Benchmark harness, metrics, README, video |

## Credits, reused work, and AI assistance
- **Our work:** all code in this repository, the fixtures, prompts, validator, and metrics.
- **Reused:** Ollama (local inference server), the open-weight instruction model named in `results/*/summary.md` (default Qwen2.5-7B-Instruct), Python standard library, `pydantic`, `pytest`.
- **AI assistance:** the initial implementation scaffold, tests and documentation were drafted with Claude (Anthropic) and then reviewed and adapted by the team. Project scope and evaluation design were also refined with AI assistance (Claude, Gemini).

## Limitations
Fixture-based inputs; simulated notification feed; 12 synthetic days; heuristic well-being rules (scheduling heuristics only, no
medical advice); a 7-9B model can still choose poor trade-offs that pass the hard-constraint checks.
