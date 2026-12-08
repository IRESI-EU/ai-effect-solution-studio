"use client";

import Link from "next/link";
import { ArrowRight, Boxes, CircleCheck, CircleDashed, CircleX, Cloud, Laptop, MapPin, Server, Terminal } from "lucide-react";
import { useEffect, useState } from "react";

type Step = {
  node_id: string;
  name: string;
  title?: string;
  operation?: string;
  owner_node: string | null;
  runs_at: string;
  site: string | null;
  via_gateway: boolean;
};
type LastRun = { status: string; started_at: string; updated_at: string } | null;
type Showcase = {
  id: string;
  name: string;
  description: string | null;
  summary: string | null;
  steps: Step[];
  nodes?: string[];
  last_run?: LastRun;
  options: { hosted: boolean; api: boolean; node: boolean; docker: boolean; kubernetes: boolean; cloud_vm: boolean };
};

const NODE_NAMES: Record<string, string> = { germany: "German node", denmark: "Danish node", dutch: "Dutch node", portugal: "Portuguese node" };

const OPTIONS: { key: keyof Showcase["options"]; label: string; icon: typeof Server }[] = [
  { key: "hosted", label: "On AI-EFFECT", icon: Server },
  { key: "api", label: "From a script", icon: Terminal },
  { key: "docker", label: "Your computer", icon: Laptop },
  { key: "kubernetes", label: "Kubernetes", icon: Boxes },
  { key: "cloud_vm", label: "A cloud VM", icon: Cloud },
];

function place(step: Step) {
  if (step.runs_at === "node") return `${step.site || "At the node"}${step.via_gateway ? ", through the hub gateway" : ""}`;
  if (step.runs_at === "external") return step.site || "Outside AI-EFFECT";
  return "AI-EFFECT servers";
}

function ago(iso: string) {
  const then = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`).getTime();
  const minutes = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  return days === 1 ? "yesterday" : `${days} days ago`;
}

function LastRunLine({ run }: { run: LastRun | undefined }) {
  if (!run) return <p className="showcase__run is-none"><CircleDashed size={14} aria-hidden="true" /> Not run yet</p>;
  const status = run.status.toLowerCase();
  const done = status === "completed";
  const failed = ["failed", "error", "cancelled"].includes(status);
  const Icon = done ? CircleCheck : failed ? CircleX : CircleDashed;
  return (
    <p className={`showcase__run ${done ? "is-good" : failed ? "is-bad" : ""}`}>
      <Icon size={14} aria-hidden="true" /> Last run {status}, {ago(run.updated_at || run.started_at)}
    </p>
  );
}

function ShowcaseCard({ item }: { item: Showcase }) {
  const places = Array.from(new Set(item.steps.map(place)));
  // The node is shown above the title unless the title already starts with it.
  const nodes = (item.nodes || []).map((n) => NODE_NAMES[n] || n).filter((n) => !item.name.toLowerCase().startsWith(n.toLowerCase()));
  const available = OPTIONS.filter((o) => item.options[o.key]);
  const missing = OPTIONS.filter((o) => !item.options[o.key]);

  return (
    <article className="card showcase">
      <div className="showcase__top">
        {nodes.length > 0 && <p className="showcase__eyebrow">{nodes.join(" · ")}</p>}
        <h2 className="showcase__title">{item.name}</h2>
        <p className="showcase__summary">{item.summary || item.description || ""}</p>
      </div>

      <div className="showcase__body">
        <p className="showcase__where">
          <MapPin size={13} aria-hidden="true" />
          {places.length === 1 ? `All ${item.steps.length} steps run on ${places[0]}` : `${item.steps.length} steps, in ${places.length} places`}
        </p>
        <ol className="showcase__steps">
          {item.steps.map((step) => (
            <li key={step.node_id}>
              <span className="showcase__step-title">
                {step.title || step.name}
                {step.operation ? <span className="showcase__step-op"> · {step.operation}</span> : null}
              </span>
              {places.length > 1 && <span className="showcase__step-place">{place(step)}</span>}
            </li>
          ))}
        </ol>
      </div>

      <div className="showcase__foot">
        <p className="showcase__ways" title={available.map((o) => o.label).join(", ")}>
          <span className="showcase__ways-icons" aria-hidden="true">
            {available.map(({ key, icon: Icon }) => <Icon key={key} size={14} />)}
          </span>
          {missing.length === 0 ? `Runs ${available.length} ways` : `Runs ${available.length} ways · not ${missing.map((o) => o.label).join(", ")}`}
        </p>
        <LastRunLine run={item.last_run} />
        <Link className="ae-btn ae-btn--primary showcase__open" href={`/solutions/${item.id}`}>
          Open <ArrowRight size={15} aria-hidden="true" />
        </Link>
      </div>
    </article>
  );
}

export default function ShowcasesPage() {
  const [items, setItems] = useState<Showcase[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch("/api/showcases", { credentials: "include", cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`Could not load the showcases (HTTP ${res.status}).`);
        setItems(await res.json());
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the showcases."));
  }, []);

  return (
    <div className="page">
      <header className="page-header">
        <div className="page-header__text">
          <h1 className="page-header__title">Showcases</h1>
          <p className="page-header__lead">
            Solutions designed in the Builder from catalogue services, shared by the AI-EFFECT team. Each one runs on the platform, from your
            own scripts, on your computer, on a Kubernetes cluster or on a VM in any cloud: open one to try any of these.
          </p>
        </div>
      </header>

      {error && <section className="card" style={{ padding: 24 }} role="alert">{error}</section>}
      {!items && !error && <section className="card" style={{ padding: 24 }}>Loading showcases...</section>}
      {items && items.length === 0 && <section className="card" style={{ padding: 24 }}>No showcases have been shared yet.</section>}

      <div className="showcases">
        {items?.map((item) => <ShowcaseCard key={item.id} item={item} />)}
      </div>
    </div>
  );
}