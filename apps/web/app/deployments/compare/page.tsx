"use client";

import Link from "next/link";
import { ArrowLeft, CircleX, Equal, TriangleAlert } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { serviceText } from "../../../lib/service-presentation";

type Side = { workflow_id: string; name: string; started_at: string | null; status: string | null };
type Comparison = {
  a: Side;
  b: Side;
  same_solution: boolean;
  input: { same: boolean; a: unknown; b: unknown };
  settings: { node_id: string; name: string | null; key: string; a: unknown; b: unknown }[];
  services: { node_id: string; name: string | null; only_in?: "a" | "b"; a_version?: string | null; b_version?: string | null; a_image?: string | null; b_image?: string | null }[];
  steps: { node_key: string; a_status: string | null; b_status: string | null; same_result: boolean | null; a_result: unknown; b_result: unknown }[];
};

function when(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("en-IE", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(date);
}

function show(value: unknown) {
  if (value === undefined || value === null) return "—";
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function stepName(nodeKey: string) {
  const [container, operation] = String(nodeKey || "").split(":");
  return serviceText({ name: container || nodeKey, operation_name: operation || null }).title;
}

export default function CompareRunsPage() {
  return (
    <Suspense fallback={<div className="page"><div className="ae-card" style={{ padding: 28 }}>Loading comparison…</div></div>}>
      <CompareRuns />
    </Suspense>
  );
}

function CompareRuns() {
  const params = useSearchParams();
  const a = params.get("a") || "";
  const b = params.get("b") || "";
  const [data, setData] = useState<Comparison | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!a || !b) {
      setError("Choose two runs to compare from a run's page.");
      return;
    }
    fetch(`/api/runs/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!res.ok) throw new Error(typeof body?.detail === "string" ? body.detail : `The runs could not be compared (HTTP ${res.status}).`);
        setData(body);
      })
      .catch((caught) => setError(caught instanceof Error ? caught.message : "The runs could not be compared."));
  }, [a, b]);

  return (
    <div className="page run-page compare-page">
      <Link href={a ? `/deployments/${encodeURIComponent(a)}` : "/deployments"} className="back-link"><ArrowLeft size={16} aria-hidden="true" />Back to the run</Link>
      <header className="page-header">
        <div className="page-header__text">
          <h1 className="page-header__title">Compare runs</h1>
          {data && <p className="page-header__lead">{data.a.name}{data.same_solution ? "" : ` and ${data.b.name}`}: what differs between the two runs, and their results side by side.</p>}
        </div>
      </header>

      {error && <div className="ae-alert ae-alert--danger run-alert"><CircleX size={20} aria-hidden="true" /><div>{error}</div></div>}

      {data && (
        <>
          <div className="compare-grid compare-heads">
            <span />
            {(["a", "b"] as const).map((side) => (
              <div key={side} className="ae-card compare-head">
                <strong>Run {side.toUpperCase()}</strong>
                <Link href={`/deployments/${encodeURIComponent(data[side].workflow_id)}`} className="ae-mono">{data[side].workflow_id.slice(0, 8)}</Link>
                <span className="muted">{when(data[side].started_at)} · {data[side].status || "unknown"}</span>
              </div>
            ))}
          </div>

          <section className="ae-card compare-section">
            <h2 className="section__title">What went in</h2>
            {data.input.same && data.settings.length === 0 && data.services.length === 0 && (
              <p className="muted" style={{ margin: 0 }}>Same input, settings and service versions.</p>
            )}
            {!data.input.same && (
              <div className="compare-grid">
                <span className="compare-label">Input</span>
                <pre className="ae-mono compare-value">{show(data.input.a)}</pre>
                <pre className="ae-mono compare-value">{show(data.input.b)}</pre>
              </div>
            )}
            {data.settings.map((row) => (
              <div key={row.node_id + row.key} className="compare-grid">
                <span className="compare-label">{row.name || row.node_id}: <code>{row.key}</code></span>
                <span className="ae-mono compare-value">{show(row.a)}</span>
                <span className="ae-mono compare-value">{show(row.b)}</span>
              </div>
            ))}
            {data.services.map((row) => (
              <div key={row.node_id} className="compare-grid">
                <span className="compare-label">{row.name || row.node_id}</span>
                {row.only_in ? (
                  <>
                    <span className="compare-value">{row.only_in === "a" ? "Used" : "Not used"}</span>
                    <span className="compare-value">{row.only_in === "b" ? "Used" : "Not used"}</span>
                  </>
                ) : (
                  <>
                    <span className="compare-value">v{row.a_version || "?"}<div className="ae-mono muted">{row.a_image}</div></span>
                    <span className="compare-value">v{row.b_version || "?"}<div className="ae-mono muted">{row.b_image}</div></span>
                  </>
                )}
              </div>
            ))}
          </section>

          <section className="section">
            <h2 className="section__title">Results</h2>
            <ol className="run-steps">
              {data.steps.map((step) => (
                <li key={step.node_key} className="ae-card compare-step">
                  <div className="compare-step__head">
                    <h3>{stepName(step.node_key)}</h3>
                    {step.same_result === true && <span className="ae-badge ae-badge--success"><Equal size={12} aria-hidden="true" /> Same result</span>}
                    {step.same_result === false && <span className="ae-badge ae-badge--warning"><TriangleAlert size={12} aria-hidden="true" /> Different result</span>}
                    {step.same_result === null && <span className="ae-badge">Result not available for both</span>}
                  </div>
                  <div className="compare-grid compare-grid--results">
                    <pre className="ae-mono compare-value compare-result">{step.a_status ? show(step.a_result) : "Not in this run"}</pre>
                    <pre className="ae-mono compare-value compare-result">{step.b_status ? show(step.b_result) : "Not in this run"}</pre>
                  </div>
                </li>
              ))}
            </ol>
          </section>
        </>
      )}
    </div>
  );
}
