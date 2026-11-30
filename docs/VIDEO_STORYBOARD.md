# 5-minute video storyboard (narrate live; label any sped-up/skipped parts; report actual runtime)

| Time | Show | Say |
|---|---|---|
| 0:00-0:45 | `python -m planner.cli demo disruption --pause`, step 1: show the input fixtures and morning plan | Multi-channel input (calendar, tasks, email, notifications) -> snapshot -> 4 personas -> orchestrator -> validated plan. State actual runtime. |
| 0:45-2:15 | Scroll the morning plan and the Trade-Off Log | Walk through one arbitration (for example buffer vs lunch). |
| 2:15-3:15 | Press Enter: 14:10 urgent Teams mention, replan, diff | **Model-directed decision:** Work wants an immediate reply, Mental Health protects the buffer, Orchestrator defers the reply; show the diff. Optionally `--mode deadline` for contrast. |
| 3:15-4:15 | `results/<run>/summary.md` | A-D table: pre-repair violations, well-being, coverage, real runtimes, and the B-vs-D comparison. |
| 4:15-5:00 | `demo failure-a` (and a 20 s `demo failure-b`) | Validator catches the collision, repair fixes it; state the remaining limitation. If `--inject-fault` was used, say so. |

Rehearse once with the screen recording, timed. Slides (3 min) + video (5 min) must total 8 minutes.
