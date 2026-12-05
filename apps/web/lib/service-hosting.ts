// Shared (server + client) helpers for where a service runs. Mirrors apps/api/app/services/service_hosting.py.

export type RunsAt = "hub" | "node" | "external";
export type DataRule = "may_leave" | "stays_on_site" | "no_data";

export type HostingDeclaration = {
  runs_at: RunsAt;
  site?: string;
  operator?: string;
  contact?: string;
  portable?: boolean;
  data_rule?: DataRule;
  notes?: string;
  via_gateway?: boolean;
};

export type Hosting = {
  declared: boolean;
  runs_at: RunsAt;
  site?: string;
  operator: string;
  contact?: string;
  portable: boolean | null;
  data_rule: DataRule | null;
  notes?: string;
  via_gateway?: boolean;
};

export const RUNS_AT_LABELS: Record<RunsAt, string> = {
  hub: "AI-EFFECT server",
  node: "At a node",
  external: "Provider's own infrastructure",
};

export const DATA_RULE_LABELS: Record<DataRule, string> = {
  may_leave: "Results may leave the site",
  stays_on_site: "Data stays on site",
  no_data: "Handles no sensitive data",
};

type ServiceLike = { provider?: string | null; interface_contract?: Record<string, unknown> | null } | null | undefined;

/** The service's hosting with defaults filled in, read from its contract (same rules as the API). */
export function hostingOf(service: ServiceLike): Hosting {
  const raw = service?.interface_contract?.hosting as Partial<HostingDeclaration> | undefined;
  const operator = service?.provider || "Its provider";
  if (raw && typeof raw === "object" && (raw.runs_at === undefined || raw.runs_at in RUNS_AT_LABELS)) {
    const runsAt = (raw.runs_at || "hub") as RunsAt;
    if (runsAt === "hub" || raw.site) {
      return {
        declared: true,
        runs_at: runsAt,
        site: raw.site,
        operator: raw.operator || operator,
        contact: raw.contact,
        portable: typeof raw.portable === "boolean" ? raw.portable : null,
        data_rule: raw.data_rule && raw.data_rule in DATA_RULE_LABELS ? raw.data_rule : null,
        notes: raw.notes,
        via_gateway: raw.via_gateway === true,
      };
    }
  }
  return { declared: false, runs_at: "hub", operator, portable: null, data_rule: null };
}

/** Short place name for badges: "AI-EFFECT server" or the site. */
export function hostingPlace(hosting: Hosting) {
  return hosting.runs_at === "hub" ? RUNS_AT_LABELS.hub : hosting.site || RUNS_AT_LABELS[hosting.runs_at];
}
