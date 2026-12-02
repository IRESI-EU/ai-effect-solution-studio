"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Download, GitCompare, RotateCcw, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";

export type RunRecordService = {
  node_id: string;
  service_id: string | null;
  name: string;
  version: string | null;
  image: string | null;
  provider: string | null;
  hosting: { runs_at: string; site?: string | null; operator?: string | null; data_rule?: string | null } | null;
};

export type RunRecord = {
  workflow_id: string;
  name: string;
  solution_id: string | null;
  started_at: string | null;
  rerun_of: string | null;
  services: RunRecordService[];
  settings: { node_id: string; values: Record<string, unknown> }[];
  run_input: Record<string, unknown> | null;
  changes_since: {
    services: { node_id: string; name: string; change: "version" | "image" | "removed"; before?: string | null; after?: string | null }[];
    solution_changed: boolean;
  };
};

type RunSummary = { workflow_id: string; name: string; started_at: string | null };

function when(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("en-IE", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(date);
}

function errorText(data: any, fallback: string) {
  const detail = data?.detail;
  if (typeof detail === "string") return detail;
  if (detail?.message) return detail.message;
  return fallback;
}

export function useRunRecord(workflowId: string) {
  const [record, setRecord] = useState<RunRecord | null>(null);
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    if (!workflowId) return;
    let cancelled = false;
    fetch(`/api/runs/${encodeURIComponent(workflowId)}/record`, { cache: "no-store" })
      .then(async (res) => {
        if (cancelled) return;
        if (res.ok) setRecord(await res.json());
        else setMissing(true);
      })
      .catch(() => !cancelled && setMissing(true));
    return () => { cancelled = true; };
  }, [workflowId]);
  return { record, missing };
}

/** Run again, download the results, compare with another run of the same solution. */
export function RunActions({ workflowId, record, finished }: { workflowId: string; record: RunRecord | null; finished: boolean }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [editingInput, setEditingInput] = useState(false);
  const [inputText, setInputText] = useState("");
  const [others, setOthers] = useState<RunSummary[]>([]);

  useEffect(() => {
    if (!record?.solution_id) return;
    fetch(`/api/runs?solution_id=${encodeURIComponent(record.solution_id)}&limit=20`, { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : { runs: [] }))
      .then((data) => setOthers((data.runs || []).filter((run: RunSummary) => run.workflow_id !== workflowId)))
      .catch(() => undefined);
  }, [record?.solution_id, workflowId]);

  async function runAgain(withNewInput: boolean) {
    setError("");
    let body: Record<string, unknown> = {};
    if (withNewInput) {
      try {
        const parsed = inputText.trim() ? JSON.parse(inputText) : null;
        if (parsed !== null && (typeof parsed !== "object" || Array.isArray(parsed))) throw new Error();
        body = { replace_input: true, run_input: parsed };
      } catch {
        setError("The input must be a JSON object, for example {\"load\": 3}.");
        return;
      }
    }
    setBusy(true);
    try {
      const res = await fetch(`/api/runs/${encodeURIComponent(workflowId)}/run-again`, {
        method: "POST", headers: { "Content-Type": "application/json" }, credentials: "include", body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(errorText(data, `The run could not be started (HTTP ${res.status}).`));
      router.push(`/deployments/${encodeURIComponent(data.workflow_id)}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The run could not be started.");
      setBusy(false);
    }
  }

  return (
    <section className="ae-card run-actions" aria-label="Use the results">
      <div className="run-actions__row">
        <a className="ae-btn ae-btn--secondary" href={`/api/runs/${encodeURIComponent(workflowId)}/results.zip`} download>
          <Download size={16} aria-hidden="true" /> Download results
        </a>
        {record && (
          <>
            <button type="button" className="ae-btn ae-btn--primary" disabled={busy || !finished} onClick={() => runAgain(false)}
              title={finished ? "Start this run again with the same settings and input" : "Available when this run has finished"}>
              <RotateCcw size={16} aria-hidden="true" /> {busy ? "Starting…" : "Run again"}
            </button>
            <button type="button" className="ae-btn ae-btn--ghost" disabled={busy || !finished}
              onClick={() => { setInputText(record.run_input ? JSON.stringify(record.run_input, null, 2) : ""); setEditingInput((open) => !open); }}>
              Run again with a different input
            </button>
          </>
        )}
        {others.length > 0 && (
          <label className="run-actions__compare">
            <GitCompare size={16} aria-hidden="true" />
            <select className="ae-select" defaultValue="" aria-label="Compare with another run"
              onChange={(event) => event.target.value && router.push(`/deployments/compare?a=${encodeURIComponent(workflowId)}&b=${encodeURIComponent(event.target.value)}`)}>
              <option value="">Compare with another run…</option>
              {others.map((run) => <option key={run.workflow_id} value={run.workflow_id}>{when(run.started_at)} · {run.workflow_id.slice(0, 8)}</option>)}
            </select>
          </label>
        )}
      </div>
      {editingInput && (
        <div className="run-actions__input">
          <label className="ae-field">
            <span className="ae-field__label">Input for the new run (JSON object; leave empty for none)</span>
            <textarea className="ae-input ae-mono" rows={6} value={inputText} onChange={(event) => setInputText(event.target.value)} />
          </label>
          <button type="button" className="ae-btn ae-btn--primary" disabled={busy} onClick={() => runAgain(true)}>
            <RotateCcw size={16} aria-hidden="true" /> Start the run
          </button>
        </div>
      )}
      {error && <p role="alert" className="ae-field__error">{error}</p>}
    </section>
  );
}

/** What the run used: services and versions, settings, input; and what has changed since. */
export function RunRecordPanel({ record, missing }: { record: RunRecord | null; missing: boolean }) {
  if (missing) {
    return <p className="muted run-record__missing">This run started before run records existed, so its versions, settings and input were not recorded.</p>;
  }
  if (!record) return null;
  const changes = record.changes_since;
  const settingsByNode = Object.fromEntries(record.settings.map((entry) => [entry.node_id, entry.values]));
  return (
    <section className="ae-card run-record" aria-label="Run record">
      <h2 className="section__title">What this run used</h2>
      {record.rerun_of && (
        <p className="muted" style={{ margin: 0 }}>A repeat of <Link href={`/deployments/${encodeURIComponent(record.rerun_of)}`}>run {record.rerun_of.slice(0, 8)}</Link>.</p>
      )}
      {(changes.services.length > 0 || changes.solution_changed) && (
        <div className="ae-alert ae-alert--warning run-record__changes">
          <TriangleAlert size={18} aria-hidden="true" />
          <div>
            <span className="ae-alert__title">Changed since this run</span>
            <ul>
              {changes.solution_changed && <li>The solution has been edited. <em>Run again</em> repeats this run's steps and settings, not the edited solution.</li>}
              {changes.services.map((change) => (
                <li key={change.node_id}>
                  {change.name}: {change.change === "removed" ? "no longer in the catalogue" : `${change.change} ${change.before || "unknown"} → ${change.after || "unknown"}`}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
      <table className="run-record__table">
        <thead><tr><th>Service</th><th>Version</th><th>Runs at</th><th>Settings</th></tr></thead>
        <tbody>
          {record.services.map((service) => (
            <tr key={service.node_id}>
              <td>{service.name}{service.image && <div className="ae-mono muted">{service.image}</div>}</td>
              <td>{service.version || "—"}</td>
              <td>{!service.hosting || service.hosting.runs_at === "hub" ? "AI-EFFECT server" : service.hosting.site || service.hosting.runs_at}</td>
              <td className="ae-mono">{settingsByNode[service.node_id] ? JSON.stringify(settingsByNode[service.node_id]) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="details">
        <summary>Run input</summary>
        <div className="details__body"><pre className="ae-mono run-record__input">{record.run_input ? JSON.stringify(record.run_input, null, 2) : "No input"}</pre></div>
      </details>
    </section>
  );
}
