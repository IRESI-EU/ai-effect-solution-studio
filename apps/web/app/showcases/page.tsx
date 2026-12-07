"use client";

import Link from "next/link";
import { ArrowRight, Boxes, Cloud, Laptop, MapPin, Server, Terminal } from "lucide-react";
import { useEffect, useState } from "react";

type Step = { node_id: string; name: string; owner_node: string | null; runs_at: string; site: string | null; via_gateway: boolean };
type Showcase = {
  id: string;
  name: string;
  description: string | null;
  summary: string | null;
  steps: Step[];
  options: { hosted: boolean; api: boolean; node: boolean; docker: boolean; kubernetes: boolean; cloud_vm: boolean };
};

const NODE_NAMES: Record<string, string> = { germany: "German Node", denmark: "Danish Node", dutch: "Dutch Node", portugal: "Portuguese Node" };

const OPTIONS: { key: keyof Showcase["options"]; label: string; icon: typeof Server }[] = [
  { key: "hosted", label: "On AI-EFFECT", icon: Server },
  { key: "api", label: "Run API", icon: Terminal },
  { key: "docker", label: "Your computer", icon: Laptop },
  { key: "kubernetes", label: "Kubernetes", icon: Boxes },
  { key: "cloud_vm", label: "Cloud VM", icon: Cloud },
];

function place(step: Step) {
  if (step.runs_at === "node") return `${step.site || "At a node"}${step.via_gateway ? ", through the hub gateway" : ""}`;
  if (step.runs_at === "external") return step.site || "External";
  return "AI-EFFECT servers";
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
        {items?.map((item) => (
          <article key={item.id} className="card showcase">
            <h2 className="showcase__title">{item.name}</h2>
            <p className="showcase__summary">{item.summary || item.description || ""}</p>

            <ol className="showcase__steps">
              {item.steps.map((step) => (
                <li key={step.node_id}>
                  <strong>{step.name}</strong>
                  <span className="muted">
                    {step.owner_node ? `${NODE_NAMES[step.owner_node] || step.owner_node} · ` : ""}
                    <MapPin size={12} aria-hidden="true" /> {place(step)}
                  </span>
                </li>
              ))}
            </ol>

            <ul className="showcase__options" aria-label="Ways to run it">
              {OPTIONS.map(({ key, label, icon: Icon }) => (
                <li key={key} className={item.options[key] ? "is-on" : "is-off"} title={item.options[key] ? label : `${label}: not available for this solution`}>
                  <Icon size={13} aria-hidden="true" /> {label}
                </li>
              ))}
            </ul>

            <Link className="ae-btn ae-btn--primary showcase__open" href={`/solutions/${item.id}`}>
              Open <ArrowRight size={15} aria-hidden="true" />
            </Link>
          </article>
        ))}
      </div>
    </div>
  );
}