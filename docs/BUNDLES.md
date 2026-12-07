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
| `aie-denmark-config-assistant`, `aie-denmark-topology-generator`, `aie-denmark-draw-topology` | AI-EFFECT/ai-effect-wp3 Danish node |
| `aie-dutch-grid-synth`, `aie-dutch-benchmarking` | The Dutch node's fork paulban/ai-effect-wp3 at the commit deployed on the AI-EFFECT server, with its git dependencies pinned and the exact Python package versions of the server's containers ([`.github/bundle-images/`](../.github/bundle-images)) |

Each tag is the first 12 characters of the source commit. `aie-germany-villas-chronics:…-heap` also sets `hugepages = 0` in its VILLASnode configuration template, so VILLASnode uses ordinary memory: Kubernetes pods get no huge pages unless they request them. `only` in the workflow's run form builds just the images whose names contain it. The run summary lists each image with its digest; use `name:tag@sha256:…` in declarations so a bundle always gets the same image. To publish a new version, change the commit at the top of the workflow and run it from the Actions tab.

The packages are public, so anyone can pull them without signing in. The images that the staging showcases use ([DEPLOYMENT_OPTIONS.md](DEPLOYMENT_OPTIONS.md)) are:

```
ghcr.io/iresi-eu/aie-orchestrator:b12cf2fce9b2@sha256:52f2fabd0290a053f4474b0aa188a7bea18ee199141a6eff5bea900cb34ab6f3
ghcr.io/iresi-eu/aie-germany-data-provider:ff66cd3741ab@sha256:b93af3674eee0d690512748f40a483aa05175db311bd1d25c34cbc21ad9b69ad
ghcr.io/iresi-eu/aie-germany-villas-chronics:ff66cd3741ab-heap@sha256:b661b09cbb0cd7c88d3e96d2d453a633759c2ce1ac8adf1d015ee26a92e0d7f8
ghcr.io/iresi-eu/aie-germany-output-formatter:ff66cd3741ab@sha256:c2488645869db6f79c8efc57ce25ef811f0536c7ff96e525a5fb8b00642389aa
ghcr.io/iresi-eu/aie-villas-node:f2fbc82b5f74@sha256:e16954fd1099dae9c98f6c588241faa9f5970ee8c5f5b4a3697d61b16919a750
ghcr.io/iresi-eu/aie-denmark-config-assistant:b12cf2fce9b2@sha256:fe0deb7dedf3432e0388c82b9f2a0052a177c2742d9117d124aa0681085815f8
ghcr.io/iresi-eu/aie-denmark-topology-generator:b12cf2fce9b2@sha256:ebcede01f73b9b9d77cb3a6321a01de3853adc92f79b7b90e5489b7ac6942d37
ghcr.io/iresi-eu/aie-denmark-draw-topology:b12cf2fce9b2@sha256:3c56e484cd315d90af9a83204f98a584698521948aa9ac9f2e2a4d2ef8a8e70a
ghcr.io/iresi-eu/aie-dutch-grid-synth:ba598b2459f9@sha256:dbf552784e7074c78c18c73b804f1611fcd8171d2c482e9c86ad12ca84d757aa
ghcr.io/iresi-eu/aie-dutch-benchmarking:ba598b2459f9@sha256:8f7680399e9019383fb1c819acf002713ab0bffb8fc98982ad5013261bef1311
```

New packages have been public from their first publish since the organisation allowed public packages. If one is private, an organisation owner can change it under the package's settings (Danger Zone, Change visibility). The images are built for `linux/amd64`. Apple silicon Macs run them through Docker Desktop's emulation, which is slower.

## What a bundle does not do

- Services that are not portable, including node-hosted services reached through the hub gateway, cannot be bundled.
- A bundle runs one workflow per command. It has no Builder and no run history; results stay in `results/`.
- Images are built or pulled on the computer that runs the bundle. Build sources must be public.
- The orchestrator is pulled from `BUNDLE_ORCHESTRATOR_IMAGE` (by default the published `aie-orchestrator` image). When that setting is empty, it is built from `https://github.com/AI-EFFECT/ai-effect-wp3` at `BUNDLE_ORCHESTRATOR_REF`.

## Trial

On 7 December 2026 the German chronics solution was downloaded from staging and run with `run.sh` on a clean Docker engine (Docker in Docker, with no images or networks). Every image was pulled from `ghcr.io/iresi-eu` without signing in, by the digests listed above. The run took 3 minutes, including the downloads. All three steps completed, and all five chronics files had 10 rows.

An earlier trial, on 6 December, built everything from public source instead and took 7 minutes.

The German images are built from the commit with the German fixes (AI-EFFECT/ai-effect-wp3#8). Once #8 is merged, publish them again from the merge commit and update the declarations.
