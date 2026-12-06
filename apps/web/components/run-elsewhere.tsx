"use client";

import { Download, PackageOpen, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { useAuth } from "./auth-context";

type Volume = { name: string; path: string };
type Source = { image?: string; build?: { git: string; ref: string; context?: string; dockerfile: string } };
type Sidecar = Source & { name: string; command?: string[]; privileged?: boolean; volumes?: Volume[] };
export type BundleSpec = Source & {
  environment?: Record<string, string>;
  command?: string[];
  volumes?: Volume[];
  seed?: { from: string; to: string }[];
  sidecars?: Sidecar[];
  notes?: string;
};

const TEMPLATE: BundleSpec = {
  build: { git: "https://github.com/<org>/<repo>.git", ref: "<commit>", context: "<folder>", dockerfile: "<path>/Dockerfile" },
  environment: { PORT: "8080" },
  volumes: [{ name: "shared", path: "/shared" }],
};

function sourceText(source: Source) {
  if (source.image) return source.image;
  if (source.build) return `built from ${source.build.git.replace(/^https:\/\//, "")} at ${source.build.ref.slice(0, 12)}`;
  return "";
}

/** Catalogue detail: how to run a portable service elsewhere, used for solution bundles. */
export function ServiceRunElsewhere({ serviceId, ownerNode, portable }: { serviceId: string; ownerNode: string | null; portable: boolean | null }) {
  const { user } = useAuth();
  const [spec, setSpec] = useState<BundleSpec | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const canEdit = user?.role === "platform_admin" || (user?.role === "node_manager" && !!ownerNode && user.node === ownerNode);

  useEffect(() => {
    fetch(`/api/services/${encodeURIComponent(serviceId)}/bundle`, { credentials: "include", cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => setSpec(data?.bundle ?? null))
      .finally(() => setLoaded(true));
  }, [serviceId]);

  async function save(clear = false) {
    setError("");
    let body: unknown = null;
    if (!clear) {
      try {
        body = JSON.parse(text);
      } catch {
        setError("This is not valid JSON.");
        return;
      }
    }
    setBusy(true);
    try {
      const res = await fetch(`/api/services/${encodeURIComponent(serviceId)}/bundle`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, credentials: "include", body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Could not save (HTTP ${res.status}).`);
      setSpec(data.bundle);
      setEditing(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save.");
    } finally {
      setBusy(false);
    }
  }

  if (!loaded || (!spec && !canEdit) || (portable !== true && !spec)) return null;

  return (
    <section className="ae-card service-section" aria-label="Run it elsewhere">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <h2 className="section__title"><PackageOpen size={18} aria-hidden="true" /> Run it elsewhere</h2>
        {canEdit && !editing && (
          <button type="button" className="ae-btn ae-btn--secondary"
            onClick={() => { setText(JSON.stringify(spec || TEMPLATE, null, 2)); setError(""); setEditing(true); }}>
            {spec ? "Edit" : "Declare"}
          </button>
        )}
      </div>

      {!editing && spec && (
        <dl className="kv hosting-kv">
          <dt>Container</dt><dd>{sourceText(spec)}</dd>
          {spec.volumes?.length ? (<><dt>Shared folders</dt><dd>{spec.volumes.map((v) => `${v.name} at ${v.path}`).join(", ")}</dd></>) : null}
          {spec.seed?.length ? (<><dt>Files copied in</dt><dd>{spec.seed.map((s) => `${s.from} to ${s.to}`).join(", ")}</dd></>) : null}
          {spec.sidecars?.length ? (
            <><dt>Helpers</dt><dd>{spec.sidecars.map((s) => `${s.name} (${sourceText(s)}${s.privileged ? ", privileged" : ""})`).join("; ")}</dd></>
          ) : null}
          {spec.notes && (<><dt>Notes</dt><dd>{spec.notes}</dd></>)}
        </dl>
      )}
      {!editing && !spec && (
        <p className="muted" style={{ margin: 0 }}>
          This service is marked portable, but it does not say yet how to run it elsewhere, so solutions that use it cannot be downloaded as a bundle.
        </p>
      )}

      {editing && (
        <div style={{ display: "grid", gap: 10 }}>
          <p className="muted" style={{ margin: 0 }}>
            Give a pullable <code>image</code>, or a <code>build</code> from a public git repository at a fixed commit. Add shared folders, files to copy from the source,
            and helper containers if the service needs them. Leave keys and passwords out: bundles are shared. See the bundle guide in docs/BUNDLES.md.
          </p>
          <textarea className="ae-input ae-mono" rows={14} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} aria-label="Run elsewhere declaration (JSON)" />
          {error && <div className="auth-error" role="alert">{error}</div>}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button type="button" className="ae-btn ae-btn--primary" disabled={busy} onClick={() => save(false)}>{busy ? "Saving…" : "Save"}</button>
            <button type="button" className="ae-btn ae-btn--ghost" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>
            {spec && <button type="button" className="ae-btn ae-btn--ghost" disabled={busy} onClick={() => save(true)}>Remove</button>}
          </div>
        </div>
      )}
    </section>
  );
}

type Check = {
  ready: boolean;
  steps: { node_id: string; service_id: string | null; name: string; version: string | null; problems: string[] }[];
  problems: string[];
  warnings: string[];
};

/** Solution page: download the solution as a bundle that runs on any computer with Docker. */
export function SolutionBundle({ solutionId }: { solutionId: string }) {
  const [check, setCheck] = useState<Check | null>(null);

  useEffect(() => {
    fetch(`/api/solutions/${encodeURIComponent(solutionId)}/bundle/check`, { credentials: "include", cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then(setCheck)
      .catch(() => setCheck(null));
  }, [solutionId]);

  if (!check) return null;
  const blocked = check.steps.filter((s) => s.problems.length);

  return (
    <section className="card solution-bundle" style={{ padding: 30, marginTop: 20 }} aria-label="Take it away">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0 }}>Take it away</h2>
          <p style={{ color: "var(--ink-600)", margin: "6px 0 0" }}>
            Download this solution as a bundle and run it on your own computer with Docker: the same services, settings and orchestrator, started with one command.
          </p>
        </div>
        {check.ready ? (
          <a className="ae-btn ae-btn--primary" href={`/api/solutions/${encodeURIComponent(solutionId)}/bundle`} download>
            <Download size={15} aria-hidden="true" /> Download bundle
          </a>
        ) : (
          <button type="button" className="ae-btn ae-btn--secondary" disabled>
            <Download size={15} aria-hidden="true" /> Download bundle
          </button>
        )}
      </div>

      {check.ready && check.warnings.length > 0 && (
        <ul className="solution-bundle__warnings">
          {check.warnings.map((w) => <li key={w}><TriangleAlert size={14} aria-hidden="true" /> {w}</li>)}
        </ul>
      )}
      {!check.ready && (
        <div style={{ marginTop: 14 }}>
          <p style={{ margin: "0 0 6px" }}>Not available yet. Every service in the solution must be portable and say how to run it elsewhere:</p>
          <ul className="solution-bundle__problems">
            {check.problems.map((p) => <li key={p}>{p}</li>)}
            {blocked.map((s) => <li key={s.node_id}><strong>{s.name}</strong> {s.problems.join("; ")}.</li>)}
          </ul>
        </div>
      )}
    </section>
  );
}