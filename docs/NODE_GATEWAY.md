# Remote services through the hub gateway

A node can keep a service on its own site and still use it in Solution Studio workflows. The platform reaches the service through two small gateways. Nothing changes in the orchestrator or in the service.

```
orchestrator ──► hub gateway ──HTTPS + key──► node gateway ──► the service
 (platform)        (platform)                    (node)          (node)
```

- The **hub gateway** runs on the platform. It looks like an ordinary service container to the orchestrator. It forwards each call over HTTPS to the node and adds the node's key.
- The **node gateway** runs at the node, behind the node's own HTTPS reverse proxy. It refuses any call that lacks the right key, then passes the call to the service.

Only the control interface goes through: `POST /control/execute`, `GET /control/status/{id}`, `GET /control/output/{id}` and `GET /health`. Every other path is refused, so the gateway cannot be used to reach anything else on the node's network.

The code is in [`apps/gateway`](../apps/gateway). It is one Python file that uses only the standard library, so the image has no other dependencies.

## What the node runs

1. **The service**, as usual. It does not need a public port.
2. **The node gateway**, from `apps/gateway/Dockerfile`, configured like [`node.example.json`](../apps/gateway/node.example.json):

   ```json
   {
     "mode": "node",
     "upstream": "http://syslab-service:8080",
     "key_env": "AI_EFFECT_GATEWAY_KEY",
     "health_path": "/health",
     "timeout": 120,
     "relay_files": true,
     "data_dir": "/data"
   }
   ```

   - `upstream` is the service's address on the node's own Docker network.
   - The key goes in the environment variable named by `key_env`. It must be at least 32 characters (for example `openssl rand -hex 32`). Exchange it with the platform team by a channel you trust, never by email or chat in plain text.
   - `relay_files` and `data_dir` are needed when the service reads and writes files (see "Files" below). `data_dir` must be the same folder that the service sees as `/data`.
3. **HTTPS in front of the node gateway**: the node's existing reverse proxy (Traefik, nginx, Caddy) with a valid certificate, for example at `https://ai-effect.node.example.org/syslab`. Only the node gateway should be reachable from outside.

The node gateway reports its own state at `/_gateway/health` (no key needed, no details given).

## What the platform does

1. Add a route to the hub gateway configuration (see [`hub.example.json`](../apps/gateway/hub.example.json)):

   ```json
   {
     "mode": "hub",
     "routes": {
       "dk-syslab-gateway": {
         "target": "https://ai-effect.node.example.org/syslab",
         "key_env": "DK_SYSLAB_KEY",
         "health_path": "/health",
         "timeout": 60,
         "relay_files": true,
         "data_dir": "/data"
       }
     }
   }
   ```

   The route name (`dk-syslab-gateway`) is the network alias of the hub gateway container on the services network. It must be distinctive, because staging and production share that network. Targets must use HTTPS. Plain HTTP is allowed only with `"allow_http": true`, for tests. `ca_file` accepts a private certificate authority.
2. Give the hub gateway the key in the variable named by `key_env`. Keep it in a server-side env file with mode 600.
3. In the catalogue, set the service's **internal host** to the route name. In **Hosting**, choose "At a node site" and tick **Reached through the hub gateway**. The service page then shows where it runs and how it is reached. The runtime readiness check calls the service's health through both gateways.

The Builder then uses the service like any other. The run page shows the node site for that step.

## Files

Many services exchange data as files, for example `file:///data/<workflow>/task_x.json` on the platform's shared volume. A node cannot read that volume. With `relay_files` turned on at both ends:

- The hub gateway packs each `file` input under its `data_dir` into the request. The node gateway writes it to the same relative path under its own `data_dir`, and the service receives an ordinary file reference.
- On the way back, the node gateway packs the output file. It also packs companion files: files in the same folder whose names start with the output's name followed by `_` (for example `task_1.json` brings `task_1_network_001.svg`). The hub gateway writes them to the platform's volume, so later steps, the run page previews and the results download all find them.

Limits: 5 MiB in total per file reference, including its companions; at most 50 companions; 10 MiB per request. A path that tries to leave `data_dir` is refused. For larger data, agree on an object store with the platform team instead.

## Revoking access

- **Stop one node at once:** remove its route from the hub configuration, or change the node's key at the node. Calls fail with `401` straight away.
- **Rotate a key:** set the new key at the node and on the platform, then restart both gateways.

Each gateway logs one line per call: route, method, path, status and time. It never logs the key or any data.

## Errors

| Code | Meaning |
|---|---|
| 401 | Missing or wrong key (node gateway). |
| 403 | A path outside the control interface. |
| 404 | No route with that name (hub gateway). |
| 405 | A method the control interface does not use. |
| 413 | Request or response over 10 MiB. |
| 422 | A relayed file is too large, or its path leaves `data_dir`. |
| 502 | The node or the service could not be reached. |
| 504 | The node did not answer in time. |

## Trial on staging

On 5 December 2026 a stand-in node ran on the staging server. It was a separate compose project with its own network and volume, reached only through public HTTPS and the key. The "W4 pilot: drawing at a node" solution ran config assistant and topology generator on the platform and the drawing step at the stand-in. All three steps completed. The drawings came back to the platform and showed on the run page. Calls without the key, or with a wrong key, got `401`.

Remove the stand-in with `docker compose -p ai-effect-pilot-gateway down -v` in `~/ai-effect-staging/pilot-gateway`.

## Tests

```
docker build -f apps/gateway/Dockerfile.test -t aie-gateway-test apps/gateway
docker run --rm aie-gateway-test
```