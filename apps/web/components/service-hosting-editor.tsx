"use client";

import { MapPin } from "lucide-react";
import { useState } from "react";
import { useAuth } from "./auth-context";
import {
  DATA_RULE_LABELS,
  RUNS_AT_LABELS,
  hostingPlace,
  type DataRule,
  type Hosting,
  type HostingDeclaration,
  type RunsAt,
} from "../lib/service-hosting";

export type HostingForm = Form;

type Form = {
  runs_at: RunsAt;
  site: string;
  operator: string;
  contact: string;
  portable: "" | "yes" | "no";
  data_rule: "" | DataRule;
  notes: string;
  via_gateway: boolean;
};

export const emptyHostingForm: Form = { runs_at: "hub", site: "", operator: "", contact: "", portable: "", data_rule: "", notes: "", via_gateway: false };

/** Form values from a declaration found in a manifest or package (unknown values are dropped). */
export function hostingFormFromManifest(raw: unknown): Form {
  if (!raw || typeof raw !== "object") return { ...emptyHostingForm };
  const r = raw as Record<string, unknown>;
  const text = (key: string) => (typeof r[key] === "string" ? (r[key] as string) : "");
  return {
    runs_at: r.runs_at === "node" || r.runs_at === "external" ? r.runs_at : "hub",
    site: text("site"), operator: text("operator"), contact: text("contact"), notes: text("notes"),
    portable: r.portable === true ? "yes" : r.portable === false ? "no" : "",
    data_rule: r.data_rule === "may_leave" || r.data_rule === "stays_on_site" || r.data_rule === "no_data" ? r.data_rule : "",
    via_gateway: r.via_gateway === true,
  };
}

/** True when nothing beyond the default (AI-EFFECT server, nothing stated) was filled in. */
export function hostingFormIsEmpty(form: Form) {
  return form.runs_at === "hub" && !form.site.trim() && !form.operator.trim() && !form.contact.trim() && !form.portable && !form.data_rule && !form.notes.trim() && !form.via_gateway;
}

function toForm(hosting: Hosting): Form {
  return {
    runs_at: hosting.runs_at,
    site: hosting.site || "",
    operator: hosting.declared ? hosting.operator : "",
    contact: hosting.contact || "",
    portable: hosting.portable === null ? "" : hosting.portable ? "yes" : "no",
    data_rule: hosting.data_rule || "",
    notes: hosting.notes || "",
    via_gateway: Boolean(hosting.via_gateway),
  };
}

/** Turns the form into the declaration the API stores; throws a readable message when it is incomplete. */
export function toDeclaration(form: Form): HostingDeclaration {
  if (form.runs_at !== "hub" && !form.site.trim()) throw new Error("Say where the service runs, for example \"Danish Node, DTU Risø\".");
  if (form.portable === "yes" && form.data_rule === "stays_on_site") throw new Error("A service whose data must stay on site cannot be portable.");
  const out: HostingDeclaration = { runs_at: form.runs_at };
  if (form.runs_at !== "hub" && form.site.trim()) out.site = form.site.trim();
  if (form.operator.trim()) out.operator = form.operator.trim();
  if (form.contact.trim()) out.contact = form.contact.trim();
  if (form.portable) out.portable = form.portable === "yes";
  if (form.data_rule) out.data_rule = form.data_rule;
  if (form.notes.trim()) out.notes = form.notes.trim();
  if (form.via_gateway && form.runs_at !== "hub") out.via_gateway = true;
  return out;
}

export function portableLabel(portable: boolean | null) {
  if (portable === null) return "Not stated";
  return portable ? "Yes, it may be downloaded and run elsewhere" : "No, it runs only where it is hosted";
}

/** Catalogue detail: where the service runs, who operates it, whether it is portable, and what may leave its site. */
export function ServiceHostingEditor({ serviceId, ownerNode, initial }: { serviceId: string; ownerNode: string | null; initial: Hosting }) {
  const { user } = useAuth();
  const [hosting, setHosting] = useState<Hosting>(initial);
  const [form, setForm] = useState<Form>(toForm(initial));
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");

  const canEdit = user?.role === "platform_admin" || (user?.role === "node_manager" && !!ownerNode && user.node === ownerNode);

  async function save(clear = false) {
    setError("");
    setSaved("");
    let body: HostingDeclaration | null = null;
    try {
      body = clear ? null : toDeclaration(form);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Please check the form.");
      return;
    }
    setSaving(true);
    try {
      const res = await fetch(`/api/services/${encodeURIComponent(serviceId)}/hosting`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Could not save (HTTP ${res.status}).`);
      setHosting(data.hosting);
      setForm(toForm(data.hosting));
      setEditing(false);
      setSaved(clear ? "Hosting declaration removed." : "Saved. Designers now see where this service runs.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save.");
    } finally {
      setSaving(false);
    }
  }

  const set = (patch: Partial<Form>) => setForm((current) => ({ ...current, ...patch }));

  return (
    <section className="ae-card service-section" aria-label="Where it runs">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <h2 className="section__title"><MapPin size={18} aria-hidden="true" /> Where it runs</h2>
        {canEdit && !editing && (
          <button type="button" className="ae-btn ae-btn--secondary" onClick={() => { setForm(toForm(hosting)); setError(""); setSaved(""); setEditing(true); }}>
            {hosting.declared ? "Edit" : "Declare hosting"}
          </button>
        )}
      </div>

      {!editing && (
        <>
          <dl className="kv hosting-kv">
            <dt>Runs at</dt><dd>{hostingPlace(hosting)}{hosting.runs_at !== "hub" && <span className="muted"> ({RUNS_AT_LABELS[hosting.runs_at].toLowerCase()})</span>}</dd>
            {hosting.via_gateway && (<><dt>Reached</dt><dd>Through the AI-EFFECT hub gateway, over an encrypted connection with a key the node can revoke</dd></>)}
            <dt>Operated by</dt><dd>{hosting.operator}{hosting.contact && <span className="muted"> · {hosting.contact}</span>}</dd>
            <dt>Portable</dt><dd>{portableLabel(hosting.portable)}</dd>
            <dt>Data</dt><dd>{hosting.data_rule ? DATA_RULE_LABELS[hosting.data_rule] : "Not stated"}</dd>
            {hosting.notes && (<><dt>Notes</dt><dd>{hosting.notes}</dd></>)}
          </dl>
          {!hosting.declared && (
            <p className="muted" style={{ margin: 0 }}>
              Not declared yet, so it is assumed to run on the AI-EFFECT server.
              {canEdit && " Declare it so designers know where it runs and what may leave the site."}
            </p>
          )}
        </>
      )}

      {editing && (
        <div style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
          <label className="ae-field">
            <span className="ae-field__label">Runs at</span>
            <select className="ae-select" value={form.runs_at} onChange={(e) => set({ runs_at: e.target.value as RunsAt })}>
              {Object.entries(RUNS_AT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {form.runs_at !== "hub" && (
            <label className="ae-field">
              <span className="ae-field__label">Site</span>
              <input className="ae-input" value={form.site} maxLength={120} onChange={(e) => set({ site: e.target.value })} placeholder="Danish Node, DTU Risø" />
            </label>
          )}
          {form.runs_at !== "hub" && (
            <label className="ae-field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <input type="checkbox" checked={form.via_gateway} onChange={(e) => set({ via_gateway: e.target.checked })} />
              <span className="ae-field__label">Reached through the hub gateway</span>
            </label>
          )}
          <label className="ae-field">
            <span className="ae-field__label">Operated by (optional)</span>
            <input className="ae-input" value={form.operator} maxLength={120} onChange={(e) => set({ operator: e.target.value })} placeholder={hosting.operator} />
          </label>
          <label className="ae-field">
            <span className="ae-field__label">Operations contact (optional)</span>
            <input className="ae-input" value={form.contact} maxLength={200} onChange={(e) => set({ contact: e.target.value })} placeholder="ops@example.org" />
          </label>
          <label className="ae-field">
            <span className="ae-field__label">Portable</span>
            <select className="ae-select" value={form.portable} onChange={(e) => set({ portable: e.target.value as Form["portable"] })}>
              <option value="">Not stated</option>
              <option value="yes">Yes, may be downloaded and run elsewhere</option>
              <option value="no">No, runs only where it is hosted</option>
            </select>
          </label>
          <label className="ae-field">
            <span className="ae-field__label">Data</span>
            <select className="ae-select" value={form.data_rule} onChange={(e) => set({ data_rule: e.target.value as Form["data_rule"] })}>
              <option value="">Not stated</option>
              {Object.entries(DATA_RULE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label className="ae-field" style={{ gridColumn: "1 / -1" }}>
            <span className="ae-field__label">Notes (optional)</span>
            <textarea className="ae-input" rows={2} maxLength={500} value={form.notes} onChange={(e) => set({ notes: e.target.value })} placeholder="e.g. Needs the real-time simulator in the lab" />
          </label>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", gridColumn: "1 / -1" }}>
            <button type="button" className="ae-btn ae-btn--primary" disabled={saving} onClick={() => save(false)}>{saving ? "Saving..." : "Save"}</button>
            <button type="button" className="ae-btn ae-btn--secondary" disabled={saving} onClick={() => setEditing(false)}>Cancel</button>
            {hosting.declared && (
              <button type="button" className="ae-btn ae-btn--ghost" style={{ color: "var(--danger-600)" }} disabled={saving} onClick={() => save(true)}>Remove declaration</button>
            )}
          </div>
        </div>
      )}

      {error && <p role="alert" className="ae-field__error">{error}</p>}
      {saved && <p role="status" style={{ color: "var(--success-600)", margin: 0 }}>{saved}</p>}
    </section>
  );
}
