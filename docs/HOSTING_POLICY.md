# Hosting policy for node teams

Every service in the catalogue says **where it runs**, **who keeps it running**, **whether it may be run elsewhere**, and **whether its data may leave its site**. Designers see this on the service page, on Builder cards and next to each step of a run. This page explains what each answer means and what you commit to when you give it.

## The four questions

| Question | Choices | What it means |
|---|---|---|
| Runs at | AI-EFFECT server · At a node · Provider's own infrastructure | The machine that executes the service when a solution runs. |
| Site | Free text, required unless it runs on the AI-EFFECT server | Where, in words a partner understands: "Danish Node, DTU Risø", "German Node, RWTH lab". |
| Operated by | Free text, defaults to the provider | The team that restarts it, updates it and answers when it fails. Add an operations contact if it is not the usual node contact. |
| Portable | Yes · No · Not stated | **Yes**: anyone may download the image and run it elsewhere (a partner's cloud, a laptop). **No**: it only runs where it is hosted, for example because it needs lab hardware, a licence or local data. |
| Data | Results may leave the site · Data stays on site · Handles no sensitive data | **Data stays on site**: the service reads data that must not leave your site; only results you are happy to share are returned. **No sensitive data**: synthetic or public data only. |

A service that does not declare anything is shown as running on the AI-EFFECT server, operated by its provider, with portability and data "not stated".

A service whose data must stay on site cannot be marked portable: moving it would move the data.

## Where to declare it

- **When adding a service:** the *Connect* step of *Add a service* has a "Where it runs" section.
- **In a manifest or package:** add a `hosting` block next to `service`, `runtime` and `interface`:

  ```json
  "hosting": {
    "runs_at": "node",
    "site": "Danish Node, DTU Risø",
    "operator": "Danish Node team",
    "contact": "ops@example.org",
    "portable": false,
    "data_rule": "stays_on_site",
    "notes": "Needs the SysLAB real-time simulator"
  }
  ```

  Only these fields are accepted. `site` is required when `runs_at` is `node` or `external`. Text limits: site and operator 120 characters, contact 200, notes 500.
- **Later:** on the service page in the catalogue, *Where it runs → Edit*. Node managers can edit their node's services; administrators can edit any.
- **Via the API:** `GET /services/{id}/hosting` and `PUT /services/{id}/hosting` (body as above, or `null` to remove the declaration).

## What you commit to

| If you declare | You commit to |
|---|---|
| Runs at a node | Keeping the service reachable from the AI-EFFECT server during agreed hours, telling the platform team before planned downtime, and keeping the declared site accurate. |
| Operated by your team | Answering failures in runs that use your service within two working days. |
| Portable: yes | Publishing an image that runs without your network, secrets or lab equipment, and accepting that others run it outside AI-EFFECT. Do not mark a service portable if its licence forbids this. |
| Data stays on site | Returning only results you are allowed to share. The platform stores what your service returns (results, previews, run records); it never fetches anything else from your site. |

## Today and next

- **Today (January 2027 release):** declarations are information for designers and administrators. Services still execute where their container runs; the platform does not yet route calls based on this field.
- **Gateway and bundles:** node-hosted services can be reached through the hub gateway ([NODE_GATEWAY.md](NODE_GATEWAY.md)), and solutions whose services are all portable can be downloaded as a bundle ([BUNDLES.md](BUNDLES.md)). Both use these declarations, so keep them accurate.

Questions: contact the AI-EFFECT platform team.
