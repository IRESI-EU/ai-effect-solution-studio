# Bundles: take a solution away

A solution whose services are all portable can be downloaded as a bundle and run on any computer with Docker: the same services, settings and orchestrator as on the platform, started with one command.

## Download a bundle

Open the solution and find **Take it away**. When every service is ready, **Download bundle** gives a zip. When it is not, the panel lists each step that blocks it and why.

Scripts can do the same with an access token (see [RUN_API.md](RUN_API.md)):

```
GET /solutions/{id}/bundle/check
GET /solutions/{id}/bundle                 # the zip
GET /solutions/{id}/bundle?from_run=<id>   # with that run's input and settings
```

Only your own solutions can be downloaded (administrators can download any).

## Run it

You need Docker with the compose plugin (Docker Desktop on Windows and macOS). Unzip the bundle, then in its folder run:

```
./run.sh          # Linux and macOS
.\run.ps1         # Windows PowerShell
```

The script builds or downloads the images, starts the services and the orchestrator, and runs the workflow once. It saves each step's outputs in `results/<run id>/`, with `run.json` as a summary, then stops the services. The first run takes longest because it builds everything. Set `KEEP_RUNNING=1` to leave the services running. `docker compose down -v` removes everything, including the data volumes.

To use another input, put a JSON object in `input.json`.

### What is in a bundle

| File | |
|---|---|
| `compose.yaml` | The services, the orchestrator (with Redis and two workers) and the runner. No ports are published. |
| `workflow.json` | The workflow exactly as the platform sends it to the orchestrator, with the solution's settings. |
| `bundle.json` | The health checks the runner waits for, and where the bundle came from. |
| `runner/run.py` | Waits for the services, submits the workflow, waits for it to finish and saves the results. It uses only the Python standard library. |
| `run.sh`, `run.ps1` | The one command. |
| `README.md` | The steps, versions and sources, and anything to know before running (such as privileged helpers or large images). |

A bundle contains no keys or passwords.

## Make a service bundle-ready

A service can go in a bundle when its owner has done both of these:

1. Marked it **portable** under **Where it runs**. A service whose data must stay on site cannot be portable.
2. Declared how to run it elsewhere under **Run it elsewhere** on the service page (or `PUT /services/{id}/bundle`).

The declaration is JSON:

```json
{
  "build": {
    "git": "https://github.com/AI-EFFECT/ai-effect-wp3.git",
    "ref": "b12cf2fce9b21f0d97d039514fc9d5a4a92681c3",
    "context": "use-cases",
    "dockerfile": "germany-node/services/villas_chronics/Dockerfile"
  },
  "environment": {"PORT": "8080", "VILLAS_NODE_URL": "http://villas-node:80"},
  "volumes": [{"name": "shared", "path": "/shared"}],
  "sidecars": [
    {"name": "villas-node", "image": "<villas-node image>", "command": ["node"], "privileged": true,
     "volumes": [{"name": "shared", "path": "/shared"}]}
  ],
  "notes": "The VILLASnode helper image is about 3 GB."
}
```

| Field | |
|---|---|
| `image` or `build` | A pullable image (`ghcr.io/org/name:tag`, ideally pinned with `@sha256:`), or a public https git repository at a fixed commit, with the folder (`context`) and `dockerfile` to build. Exactly one. |
| `environment` | Plain settings the container needs. Names that look like secrets (`KEY`, `TOKEN`, `PASSWORD`, …) are refused, because bundles are shared. |
| `command` | Overrides the image's command. |
| `volumes` | Folders shared between the bundle's containers. Services that use the same name share the folder. The runner reads output files from these. |
| `seed` | Files from the build source copied into the container before it starts, e.g. `{"from": "germany-node/data", "to": "/data"}`. Build sources only. |
| `sidecars` | Helper containers the service calls, by name, with their own image or build, command, environment, volumes and `privileged`. A privileged helper is listed as a warning before download and in the bundle's README. |
| `notes` | Anything people should know first, shown as a warning. |

The service's container name in the bundle comes from its internal host in the catalogue (for example `data-provider`). Its health check uses the catalogue's port and health path.

## Published images

Pulling ready-made images is much faster than building on every computer, and pins exactly what runs. The **Bundle images** workflow (`.github/workflows/bundle-images.yml`) builds these from public source at fixed commits and publishes them to `ghcr.io/iresi-eu`:

| Image | Built from |
|---|---|
| `aie-orchestrator` | AI-EFFECT/ai-effect-wp3 `orchestrator/` |
| `aie-germany-data-provider` | AI-EFFECT/ai-effect-wp3 German node, with `germany-node/data` copied to `/data` |
| `aie-germany-villas-chronics` | AI-EFFECT/ai-effect-wp3 German node |
| `aie-germany-output-formatter` | AI-EFFECT/ai-effect-wp3 German node |
| `aie-villas-node` | VILLASframework/node `packaging/docker/Dockerfile.debian` (target `app`) |

Each tag is the first 12 characters of the source commit. The run summary lists each image with its digest; use `name:tag@sha256:…` in declarations so a bundle always gets the same image. To publish a new version, change the commit at the top of the workflow and run it from the Actions tab.

**The packages must be public before bundles can use them.** The IRESI-EU organisation currently allows only private packages (an owner can allow public ones under Settings → Member privileges → Package creation). Until then, declarations build from public source and `BUNDLE_ORCHESTRATOR_IMAGE` stays empty. Once the packages are public, point the declarations at the images (by digest) and set `BUNDLE_ORCHESTRATOR_IMAGE` to the `aie-orchestrator` image. The images are built for `linux/amd64`. Apple silicon Macs run them through Docker Desktop's emulation, which is slower.

## What a bundle does not do

- Services that are not portable, including node-hosted services reached through the hub gateway, cannot be bundled.
- A bundle runs one workflow per command. It has no Builder and no run history; results stay in `results/`.
- Images are built or pulled on the computer that runs the bundle. Build sources must be public.
- The orchestrator is built from `https://github.com/AI-EFFECT/ai-effect-wp3` at `BUNDLE_ORCHESTRATOR_REF`, or pulled from `BUNDLE_ORCHESTRATOR_IMAGE` when that is set.

## Trial

On 6 December 2026 the German chronics solution was downloaded from staging and run with `run.sh` on a clean Docker engine (Docker in Docker, with no images or networks). Everything was built from public source:

- the orchestrator from AI-EFFECT/ai-effect-wp3;
- the German services from the commit with the German fixes (AI-EFFECT/ai-effect-wp3#8);
- VILLASnode from VILLASframework/node.

The first run took 7 minutes on an 8-core machine. All three steps completed, and all five chronics files had rows. Change the German services' `ref` to the merge commit once #8 is merged.
