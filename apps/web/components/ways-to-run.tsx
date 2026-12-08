"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Boxes, Cloud, Copy, Download, Laptop, Play, Server, Share2, Terminal, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { useAuth } from "./auth-context";

type Step = { node_id: string; service_id: string | null; name: string; version: string | null; problems: string[] };
type Check = { ready: boolean; steps: Step[]; problems: string[]; warnings: string[] };
type FullCheck = Check & { kubernetes: Check };

function blockers(check: Check) {
  return [...check.problems, ...check.steps.filter((s) => s.problems.length).map((s) => `${s.name} ${s.problems.join("; ")}.`)];
}

function Option({ icon, title, where, children, action }: { icon: React.ReactNode; title: string; where: string; children: React.ReactNode; action: React.ReactNode }) {
  return (
    <div className="ways__option">
      <div className="ways__head">
        <span className="ways__icon" aria-hidden="true">{icon}</span>
        <div>
          <h3 className="ways__title">{title}</h3>
          <p className="ways__where">{where}</p>
        </div>
      </div>
      <div className="ways__body">{children}</div>
      <div className="ways__action">{action}</div>
    </div>
  );
}

function Blocked({ items }: { items: string[] }) {
  return (
    <ul className="ways__blocked">
      {items.map((item) => <li key={item}>{item}</li>)}
    </ul>
  );
}

/** Solution page: every way this solution can run, from the platform to a cluster or cloud VM. */
export function WaysToRun({ solutionId, canRun = true }: { solutionId: string; canRun?: boolean }) {
  const router = useRouter();
  const [check, setCheck] = useState<FullCheck | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [origin, setOrigin] = useState("");
  const id = encodeURIComponent(solutionId);

  useEffect(() => {
    setOrigin(window.location.origin);
    fetch(`/api/solutions/${id}/bundle/check`, { credentials: "include", cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then(setCheck)
      .catch(() => setCheck(null));
  }, [id]);

  async function runNow() {
    setStarting(true);
    setError("");
    try {
      const res = await fetch(`/api/solutions/${id}/runs`, {
        method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Could not start the run (HTTP ${res.status}).`);
      router.push(`/deployments/${encodeURIComponent(data.workflow_id)}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the run.");
      setStarting(false);
    }
  }

  const snippet = [
    `export AIE_TOKEN=<your access token>`,
    `curl -s -X POST \\`,
    `  "${origin}/api/solutions/${solutionId}/runs" \\`,
    `  -H "Authorization: Bearer $AIE_TOKEN" \\`,
    `  -H "Content-Type: application/json" -d '{}'`,
  ].join("\n");

  const download = (path: string, label: string, ready: boolean) =>
    ready ? (
      <a className="ae-btn ae-btn--secondary" href={`/api/solutions/${id}/bundle${path}`} download>
        <Download size={15} aria-hidden="true" /> {label}
      </a>
    ) : (
      <button type="button" className="ae-btn ae-btn--secondary" disabled><Download size={15} aria-hidden="true" /> {label}</button>
    );

  const docker = check?.ready ?? false;
  const kube = check?.kubernetes?.ready ?? false;

  return (
    <section className="card ways" style={{ padding: 30, marginTop: 20 }} aria-label="Ways to run this">
      <h2 style={{ margin: 0 }}>Ways to run this</h2>
      <p style={{ color: "var(--ink-600)", margin: "6px 0 0" }}>
        The same solution, with the same services and settings, can run on the AI-EFFECT platform, from your own scripts, on your
        computer, on a Kubernetes cluster or on a virtual machine in any cloud.
      </p>

      <h3 className="ways__group">On the platform</h3>
      <div className="ways__grid ways__grid--two">
        <Option icon={<Server size={18} />} title="On AI-EFFECT" where="The platform's servers; node-hosted steps through the hub gateway"
          action={canRun ? (
            <button type="button" className="ae-btn ae-btn--primary" disabled={starting} onClick={runNow}>
              <Play size={15} aria-hidden="true" /> {starting ? "Starting..." : "Run now"}
            </button>
          ) : null}>
          Nothing to install. Results, run history and comparisons stay under Runs.
          {error && <p role="alert" className="ae-field__error" style={{ margin: "6px 0 0" }}>{error}</p>}
        </Option>

        <Option icon={<Terminal size={18} />} title="From a script" where="The run API, with a personal access token"
          action={<Link className="ae-btn ae-btn--secondary" href="/account">Create a token</Link>}>
          <pre className="ways__code">{snippet}</pre>
          <button type="button" className="ae-btn ae-btn--ghost ways__copy" onClick={() => { navigator.clipboard?.writeText(snippet); setCopied(true); }}>
            <Copy size={14} aria-hidden="true" /> {copied ? "Copied" : "Copy"}
          </button>
        </Option>
      </div>

      <h3 className="ways__group">On your own infrastructure</h3>
      <p className="ways__group-lead">Download everything needed to run it yourself. Nothing stays connected to AI-EFFECT.</p>
      <div className="ways__grid ways__grid--three">
        <Option icon={<Laptop size={18} />} title="Your computer" where="Docker Desktop on Windows or macOS, or Docker on Linux"
          action={download("", "Docker bundle", docker)}>
          {docker ? "One command (run.sh or run.ps1) starts the services and the orchestrator, runs the workflow and saves the results." : <Blocked items={check ? blockers(check) : ["Checking..."]} />}
        </Option>

        <Option icon={<Boxes size={18} />} title="Kubernetes" where="Any cluster: AKS, EKS, GKE, OpenShift, k3s, kind"
          action={download("/kubernetes", "Kubernetes manifests", kube)}>
          {kube ? "Plain manifests and a run script: the services as Deployments, the workflow as a Job, results copied back." : <Blocked items={check?.kubernetes ? blockers(check.kubernetes) : ["Checking..."]} />}
        </Option>

        <Option icon={<Cloud size={18} />} title="A cloud VM" where="Ubuntu on AWS, Azure, Google Cloud, Hetzner, OVHcloud, ..."
          action={download("/cloud-init", "cloud-init file", docker)}>
          {docker ? "Give the file as the VM's user data. The VM installs Docker, runs the solution and keeps the results." : <Blocked items={check ? blockers(check) : ["Checking..."]} />}
        </Option>
      </div>

      {check && check.warnings.length > 0 && (docker || kube) && (
        <div className="ways__notes">
          <p>Before you download:</p>
          <ul className="solution-bundle__warnings">
            {check.warnings.map((w) => <li key={w}><TriangleAlert size={14} aria-hidden="true" /> {w}</li>)}
          </ul>
        </div>
      )}
    </section>
  );
}

/** Administrators: share a solution with every signed-in user as a showcase. */
export function ShowcaseShare({ solutionId }: { solutionId: string }) {
  const { user } = useAuth();
  const [state, setState] = useState<{ showcase: boolean; summary: string | null } | null>(null);
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const id = encodeURIComponent(solutionId);

  useEffect(() => {
    fetch(`/api/solutions/${id}/showcase`, { credentials: "include", cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => { setState(data); setSummary(data?.summary || ""); })
      .catch(() => setState(null));
  }, [id]);

  if (user?.role !== "platform_admin" || !state) return null;

  async function save(share: boolean) {
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`/api/solutions/${id}/showcase`, {
        method: share ? "PUT" : "DELETE", credentials: "include",
        headers: { "Content-Type": "application/json" }, body: share ? JSON.stringify({ summary }) : undefined,
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `Could not save (HTTP ${res.status}).`);
      setState(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" style={{ padding: 24, marginTop: 20 }} aria-label="Showcase">
      <h2 style={{ margin: 0, display: "flex", gap: 8, alignItems: "center" }}><Share2 size={18} aria-hidden="true" /> Showcase</h2>
      <p style={{ color: "var(--ink-600)", margin: "6px 0 10px" }}>
        {state.showcase
          ? "Shared: every signed-in user sees this solution under Showcases and can run or download it. Only its owner and administrators can change it."
          : "Share this solution with every signed-in user under Showcases, so nodes can see it run and take it away."}
      </p>
      <textarea className="ae-input" rows={2} maxLength={600} value={summary} onChange={(e) => setSummary(e.target.value)}
        placeholder="One or two sentences for the showcase card: what it does and for whom." aria-label="Showcase summary" />
      <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
        <button type="button" className="ae-btn ae-btn--primary" disabled={busy} onClick={() => save(true)}>{state.showcase ? "Save summary" : "Share as showcase"}</button>
        {state.showcase && <button type="button" className="ae-btn ae-btn--ghost" disabled={busy} onClick={() => save(false)}>Stop sharing</button>}
      </div>
      {error && <p role="alert" className="ae-field__error">{error}</p>}
    </section>
  );
}