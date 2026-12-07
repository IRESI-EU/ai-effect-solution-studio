# Ways to run a solution

A solution designed in the Builder from catalogue services can run in six places. Its services, settings and workflow stay the same everywhere. Only the place it runs changes.

| Where | Who it is for | How |
|---|---|---|
| On AI-EFFECT | Anyone signed in | **Run now** on the solution page, or the Builder's Run tab. Results, history and comparisons are under Runs. |
| From a script | Notebooks, pipelines, CI | The run API with a personal access token ([RUN_API.md](RUN_API.md)). |
| At a node | Services that must stay on site | The service runs at its node and is reached through the hub gateway ([NODE_GATEWAY.md](NODE_GATEWAY.md)). |
| Your computer | Trying it, offline work, teaching | **Docker bundle**: one command with Docker Desktop or Docker ([BUNDLES.md](BUNDLES.md)). |
| Kubernetes | An organisation's own cluster: AKS, EKS, GKE, OpenShift, k3s | **Kubernetes manifests**: plain YAML and a run script. |
| A cloud VM | A one-off run on rented hardware | **cloud-init file**: a fresh Ubuntu VM on any cloud runs the bundle by itself. |

The solution page shows all of these in **Ways to run this**, and says why an option is not available yet.

The last three need every service to be **portable** and to declare how it runs elsewhere (an image, or a public source to build). Kubernetes cannot build images, so it also needs every service, helper and the orchestrator to be a **published image**.

## Showcases

Administrators can share a solution with every signed-in user (**Showcase** on the solution page). A showcase is listed under **Showcases**, and anyone signed in can open it, run it on the platform as their own run, and download it for Docker, Kubernetes or a cloud VM. Only its owner and administrators can change it. Someone viewing a showcase sees only their own runs of it.

Staging has four showcases, each built in the Builder from catalogue services:

| Showcase | Services | Images |
|---|---|---|
| German node: synthetic load and generation chronics | data provider, VILLAS chronics (with a VILLASnode helper), output formatter | `ghcr.io/iresi-eu/aie-germany-*`, `aie-villas-node` |
| Danish node: district-heating topologies | configuration assistant, topology generator, topology drawings | `ghcr.io/iresi-eu/aie-denmark-*` |
| Dutch node: synthetic grid data benchmark | grid data synthesiser, benchmark runner | `ghcr.io/iresi-eu/aie-dutch-*`, built from the Dutch node's fork as deployed on the server |
| File-based energy pipeline | input provider, data generator, data analyser, report generator | `borgdrone7/ai-effect-file-based-*` on Docker Hub |

Every image is pinned by digest in its service's declaration.

## Kubernetes

The download holds `solution.yaml`, `runner-job.yaml`, `results-reader.yaml`, `run.sh` and a README. `./run.sh` does this:

1. Creates a namespace named after the solution.
2. Starts Redis, the orchestrator, two workers and each service as Deployments, with a Service for each.
3. Runs the workflow once as the Job `runner`.
4. Copies each step's outputs to `results/`.
5. Deletes the namespace. Set `KEEP_RUNNING=1` to keep it.

It needs `kubectl` pointed at a cluster that can pull public images and has a default storage class.

- **Shared folders** are `ReadWriteOnce` volumes, so the pods that share them are kept on one node (`podAffinity`). With a `ReadWriteMany` storage class, change `accessModes` and remove the affinity to spread them out.
- **Services** are headless, so a name resolves straight to its pod. Helper containers do not have to declare their ports.
- **Privileged helpers** (VILLASnode) need a namespace that allows them.
- **Nothing is exposed outside the cluster.** `kubectl port-forward svc/orchestrator 8000` reaches the orchestrator.

## A cloud VM

The cloud-init file holds the whole Docker bundle. Give it as the user data of a fresh Ubuntu 22.04 or 24.04 VM. The VM installs Docker, unpacks the bundle into `/opt/ai-effect/`, runs it once and keeps the results in `results/`, with the exit code in `results/exit-code` and progress in `/var/log/ai-effect-bundle.log`. The top of the file has the command for AWS, Azure and Google Cloud. Others (Hetzner, OVHcloud, Scaleway, OpenStack) take it in their user data or cloud-init field.

AWS limits user data to 16 KB, and the file says so when it is larger. The staging showcases are about 12 KB.

## Trial on staging

On 7 December 2026 each staging showcase was run every way, using bundles downloaded from staging. That run used the code merged in PR #45.

| Showcase | On AI-EFFECT | Docker bundle | Kubernetes | Cloud VM |
|---|---|---|---|---|
| German chronics | completed | completed, 2 min 23 s | completed, 2 min 7 s | completed, 3 min 6 s |
| Danish topologies | completed | completed, 43 s | completed, 58 s | completed, 2 min 3 s |
| Dutch synthetic grid data | completed | completed, 5 min 35 s | completed, 6 min 19 s | completed, time not recorded* |
| File-based energy pipeline | completed | completed, 39 s | completed, 58 s | completed, 5 min 2 s |

\* The machine running the trial went into standby during this run, so its time doesn't reflect the bundle.

How each was run:

- **On AI-EFFECT:** **Run now** on staging.
- **Docker bundle:** `run.sh` on a clean Docker engine (Docker in Docker, with no images).
- **Kubernetes:** `run.sh` on a fresh single-node k3s cluster (`rancher/k3s:v1.31.4-k3s1`).
- **Cloud VM:** an Ubuntu 24.04 container stood in for the VM. `cloud-init schema` checked the file, then its packages, files and commands were applied in order, with Docker started by hand because the container has no systemd. A real cloud VM was not used.

Times include downloading the images. Every run completed every step:

- the German runs wrote all five chronics files;
- the Danish runs drew three topologies;
- the pipeline wrote its energy report.

The Dutch services return a reference to their data (a gRPC address) rather than the data itself, so their saved results are those references.

Three problems turned up on the way, and are fixed in the images:

- **VILLASnode and Kubernetes:** VILLASnode asks for huge pages, which Kubernetes pods do not get. The `-heap` chronics image turns them off.
- **Old Dutch images:** the Dutch node's Docker Hub images were older than the services the platform runs.
- **Dutch package versions:** an unpinned Python package (`pyarrow`) broke the benchmark. The Dutch images are now built with the exact package versions of the server's containers.

## What these do not do

- They run one workflow at a time. There is no Builder or run history outside the platform.
- Node-hosted services reached through the hub gateway are not portable, so a solution that uses one runs only on the platform.
- No keys or passwords are included in any download. A service that needs one must say so in its notes, and whoever runs it sets it.