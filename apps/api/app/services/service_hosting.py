"""Where a service runs, who keeps it running, and what may leave its site.

Stored in ``service.interface_contract["hosting"]``:

    {
      "runs_at": "hub" | "node" | "external",
      "site": "Danish Node, DTU Risø",        # where, in words (node or external)
      "operator": "Danish Node team",          # who keeps it running
      "contact": "ops@example.org",            # optional
      "portable": true,                        # may be downloaded and run elsewhere
      "data_rule": "may_leave" | "stays_on_site" | "no_data",
      "notes": "Needs the SysLAB hardware",    # optional
      "via_gateway": true                      # reached through the hub gateway
    }

A service without a declaration runs on the AI-EFFECT server (the hub) and is
operated by its provider; portability and the data rule are then unknown.
"""

from __future__ import annotations

from typing import Any

HOSTING_KEY = "hosting"
RUNS_AT = ("hub", "node", "external")
DATA_RULES = ("may_leave", "stays_on_site", "no_data")
TEXT_LIMITS = {"site": 120, "operator": 120, "contact": 200, "notes": 500}


class HostingError(ValueError):
    """Raised when a hosting declaration is malformed."""


def normalize_hosting(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise HostingError("hosting must be an object")
    unknown = set(raw) - {"runs_at", "portable", "data_rule", "via_gateway", *TEXT_LIMITS}
    if unknown:
        raise HostingError(f"unknown hosting fields: {', '.join(sorted(unknown))}")
    runs_at = raw.get("runs_at", "hub")
    if runs_at not in RUNS_AT:
        raise HostingError(f"runs_at must be one of: {', '.join(RUNS_AT)}")
    out: dict[str, Any] = {"runs_at": runs_at}
    for key, limit in TEXT_LIMITS.items():
        value = raw.get(key)
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            raise HostingError(f"{key} must be text")
        value = value.strip()
        if len(value) > limit:
            raise HostingError(f"{key} must be at most {limit} characters")
        if value:
            out[key] = value
    if runs_at != "hub" and not out.get("site"):
        raise HostingError("say where the service runs (site) when it does not run on the AI-EFFECT server")
    if "portable" in raw and raw["portable"] is not None:
        if not isinstance(raw["portable"], bool):
            raise HostingError("portable must be true or false")
        out["portable"] = raw["portable"]
    if "data_rule" in raw and raw["data_rule"] is not None:
        if raw["data_rule"] not in DATA_RULES:
            raise HostingError(f"data_rule must be one of: {', '.join(DATA_RULES)}")
        out["data_rule"] = raw["data_rule"]
    if "via_gateway" in raw and raw["via_gateway"] is not None:
        if not isinstance(raw["via_gateway"], bool):
            raise HostingError("via_gateway must be true or false")
        if raw["via_gateway"] and runs_at == "hub":
            raise HostingError("a service on the AI-EFFECT server is not reached through the gateway")
        if raw["via_gateway"]:
            out["via_gateway"] = True
    if out.get("data_rule") == "stays_on_site" and out.get("portable"):
        raise HostingError("a service whose data must stay on site cannot be marked portable")
    return out


def get_hosting(service: Any) -> dict[str, Any]:
    """The service's hosting, with defaults filled in; ``declared`` says whether its owner set it."""
    contract = service.interface_contract if isinstance(service.interface_contract, dict) else {}
    stored = contract.get(HOSTING_KEY)
    if isinstance(stored, dict):
        try:
            hosting = normalize_hosting(stored)
            return {"declared": True, "operator": service.provider, "portable": None, "data_rule": None, **hosting}
        except HostingError:
            pass
    return {"declared": False, "runs_at": "hub", "operator": service.provider, "portable": None, "data_rule": None}
