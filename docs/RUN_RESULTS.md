# Using a run's results

Every run started from the Builder (or again from a run's page) now keeps a **run record**: the steps, each step's settings, the run input, and the version, image and hosting of every service used. The run page uses it for four things.

| On the run page | What it does |
|---|---|
| **Download results** | A zip with `run.json` (what the run used and each step's status) and `steps/NN-<step>/output-K.<ext>`, one file per result. SVG, CSV and text results keep their format; others are JSON. Results saved during the run are used when the orchestrator no longer has them. |
| **Run again** | Starts the same steps with the same settings and input. Services are called as they are in the catalogue now; differences are listed under *Changed since this run*. Available once the run has finished. |
| **Run again with a different input** | Same, with a new JSON input (or none). |
| **Compare with another run…** | Lists other runs of the same solution and opens a side-by-side view: differing input, settings and service versions, and each step's result with *Same result* or *Different result*. |

*What this run used* shows the record, and warns when the solution was edited or a service got a new version or image since the run. *Run again* repeats the recorded run, not the edited solution; to run the edited solution, open it in the Builder.

Runs started before run records existed can still be downloaded, but not repeated or compared.

## API

| Endpoint | |
|---|---|
| `GET /runs?solution_id=&limit=` | Your recorded runs, newest first (administrators see all). |
| `GET /runs/{workflow_id}/record` | The record, plus `changes_since`. |
| `POST /runs/{workflow_id}/run-again` | Body `{}` to repeat; `{"replace_input": true, "run_input": {...}}` for a new input. Returns the new `workflow_id`. |
| `GET /runs/{workflow_id}/results.zip` | The results download. |
| `GET /runs/compare?a=&b=` | The comparison. |

Only the person who started a run, or an administrator, can use these.
