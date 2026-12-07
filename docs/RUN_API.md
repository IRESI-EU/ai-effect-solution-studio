# Run API

Run your solutions from your own scripts and fetch the results, without opening the Builder.

Base URL: `https://platform.ai-effect.eu/api` (staging: `https://staging.platform.ai-effect.eu/api`).

## 1. Create a token

On the website: **Account → Access tokens → Create token**. Give it a name and a lifetime (7 to 365 days) and copy it straight away: it is shown once. Send it with every request:

```
Authorization: Bearer aie_...
```

A token acts as you, but only for the requests below. Everything else (changing your account, creating tokens, publishing or editing services, Design with AI, administration) needs a signed-in session on the website and is refused with `403`. An invalid, expired or revoked token gets `401`. Tokens stop working when your account is suspended. You can hold up to 10 tokens; revoke one on the Account page as soon as you no longer need it. Treat a token like a password: keep it out of code repositories and shared notebooks (use an environment variable).

## 2. What a token can do

| Request | |
|---|---|
| `GET /auth/me` | Who the token belongs to. |
| `GET /services` · `GET /services/{id}` | The catalogue. |
| `GET /solutions` · `GET /solutions/{id}` | Your solutions. `nodes` lists the step ids, which you need to change settings. |
| `POST /solutions/{id}/runs` | Start a run. Body (all optional): `run_input` (JSON object, max 64 KiB), `settings` (`{"<step id>": {"<setting>": value}}`, for this run only), `name`. Returns `workflow_id` and links. |
| `GET /runs/{workflow_id}` | Status of the run and of each step; `finished` is true when it completed or failed. |
| `GET /runs/{workflow_id}/results` | Each step's results as JSON. |
| `GET /runs/{workflow_id}/results.zip` | The same as a zip, with `run.json`. |
| `GET /runs/{workflow_id}/record` | What the run used: services, versions, settings, input. |
| `POST /runs/{workflow_id}/run-again` | Repeat a run (`{}`), or with a new input (`{"replace_input": true, "run_input": {...}}`). |
| `GET /runs?solution_id=&limit=` | Your recent runs. |
| `GET /runs/compare?a=&b=` | Compare two runs. |
| `GET /solutions/{id}/bundle/check` · `GET /solutions/{id}/bundle` | Whether the solution can be downloaded as a bundle, and the bundle itself (see [BUNDLES.md](BUNDLES.md)). |
| `GET /solutions/{id}/bundle/kubernetes` · `GET /solutions/{id}/bundle/cloud-init` | The solution as Kubernetes manifests, or as a cloud-init file for a cloud VM (see [DEPLOYMENT_OPTIONS.md](DEPLOYMENT_OPTIONS.md)). |
| `GET /showcases` | The solutions shared with everyone, and the ways each one can run. |

You can only run and read your own solutions and runs.

## 3. Examples

### curl

```bash
export AIE_TOKEN=aie_...            # from the Account page
API=https://platform.ai-effect.eu/api

# Start a run of a saved solution with an input and one changed setting
curl -s -X POST "$API/solutions/<solution id>/runs" \
  -H "Authorization: Bearer $AIE_TOKEN" -H "Content-Type: application/json" \
  -d '{"run_input": {"load": 3}, "settings": {"<step id>": {"horizon": 48}}}'

# Check on it, then download the results
curl -s "$API/runs/<workflow id>" -H "Authorization: Bearer $AIE_TOKEN"
curl -s -o results.zip "$API/runs/<workflow id>/results.zip" -H "Authorization: Bearer $AIE_TOKEN"
```

### Python

```python
import os, time, requests

API = "https://platform.ai-effect.eu/api"
session = requests.Session()
session.headers["Authorization"] = f"Bearer {os.environ['AIE_TOKEN']}"

run = session.post(f"{API}/solutions/<solution id>/runs", json={"run_input": {"load": 3}}).json()
workflow_id = run["workflow_id"]

while not (status := session.get(f"{API}/runs/{workflow_id}").json())["finished"]:
    time.sleep(5)
print("Run", status["status"])

for step in session.get(f"{API}/runs/{workflow_id}/results").json()["steps"]:
    print(step["step"], step["node_key"], step["status"], [o["content"] for o in step["outputs"]])
```

## Errors

| Code | Meaning |
|---|---|
| 401 | Missing, invalid, expired or revoked token. |
| 403 | Not your solution or run, or a request a token may not make. |
| 404 | No such solution or run. Runs started before run records existed cannot be repeated or compared. |
| 409 | A service the solution needs is not ready; the body lists which. |
| 422 | The input is too large, a setting value is invalid, or a step id is unknown. |
| 502 | The orchestrator could not be reached. |
