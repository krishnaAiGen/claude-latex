"use client";

// Admin view of a workshop's applications. The list shows every registration
// (one checkout = 1-3 people); clicking one shows the form exactly as each
// participant submitted it. The backend endpoint is admin-only, so this page
// renders an error state for anyone else — the route itself stays public like
// the rest of /workshop/*.

import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { ArrowLeft, Loader2, Users } from "lucide-react";

import {
  listWorkshopRegistrations,
  type WorkshopApplicantRow,
  type WorkshopRegistrationList,
  type WorkshopRegistrationRow,
} from "@/lib/api";

const ROLE_LABELS: Record<string, string> = {
  undergraduate: "Undergraduate",
  masters: "Master",
  phd: "PhD",
  other: "Other",
};

const STATUS_TINTS: Record<WorkshopRegistrationRow["status"], string> = {
  paid: "var(--accent)",
  pending: "var(--accent-3)",
  failed: "var(--err)",
};

function money(symbol: string, minorUnits: number): string {
  const major = minorUnits / 100;
  return `${symbol}${Number.isInteger(major) ? major : major.toFixed(2)}`;
}

function when(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function StatusBadge({ status }: { status: WorkshopRegistrationRow["status"] }) {
  const tint = STATUS_TINTS[status];
  return (
    <span style={{
      fontSize: 11, fontWeight: 600, textTransform: "uppercase", letterSpacing: ".05em",
      color: tint, padding: "2px 8px", borderRadius: 999,
      background: `color-mix(in oklab, ${tint} 12%, transparent)`,
      border: `1px solid color-mix(in oklab, ${tint} 30%, var(--rule))`,
    }}>
      {status}
    </span>
  );
}

/** One submitted answer, rendered with the same question label the form asked. */
function Answer({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="ws-field">
      <span className="ws-label">{label}</span>
      <div
        className="ws-input"
        style={{
          minHeight: 38, whiteSpace: "pre-wrap",
          color: value ? "var(--ink)" : "var(--ink-4)",
          background: "color-mix(in oklab, var(--bg-2) 55%, transparent)",
        }}
      >
        {value || "—"}
      </div>
    </div>
  );
}

function ApplicationForm({ p }: { p: WorkshopApplicantRow }) {
  const role = ROLE_LABELS[p.role] ?? p.role;
  return (
    <div className="ws-form">
      <Answer label="Name" value={p.name} />
      <Answer label="Email" value={p.email} />
      <Answer label="University" value={p.university} />
      <Answer label="Preferred topic" value={p.preferred_topic} />
      <Answer label="WhatsApp number" value={p.whatsapp} />
      <Answer label="Role" value={p.role === "other" && p.role_other ? `${role} — ${p.role_other}` : role} />
      <Answer label="What's your biggest challenge in academic writing or literature review?" value={p.challenge} />
      <Answer label="Why would you like personal mentorship?" value={p.mentorship_reason} />
      {p.answers && Object.keys(p.answers).length > 0 &&
        Object.entries(p.answers).map(([k, v]) => (
          <Answer key={k} label={k} value={String(v)} />
        ))}
      {p.code && (
        <p className="ws-muted">Attendee code: <strong style={{ color: "var(--ink)" }}>{p.code}</strong></p>
      )}
    </div>
  );
}

function RegistrationDetail({ reg, onBack }: { reg: WorkshopRegistrationRow; onBack: () => void }) {
  const [tab, setTab] = useState(0);
  const p = reg.participants[tab] ?? reg.participants[0];
  return (
    <>
      <button
        type="button"
        onClick={onBack}
        style={{
          display: "inline-flex", alignItems: "center", gap: 6, marginBottom: 14,
          background: "none", border: "none", cursor: "pointer",
          color: "var(--ink-3)", fontSize: 13, padding: 0,
        }}
      >
        <ArrowLeft size={14} /> All applications
      </button>

      <div className="ws-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
          <div>
            <h2 className="ws-h2">{reg.contact_name}</h2>
            <p className="ws-muted">{reg.contact_email} · {reg.contact_phone}</p>
          </div>
          <StatusBadge status={reg.status} />
        </div>

        <div className="ws-summary" style={{ marginTop: 16 }}>
          <div className="ws-summary-line"><span>Applied</span><span>{when(reg.created_at)}</span></div>
          {reg.paid_at && <div className="ws-summary-line"><span>Paid</span><span>{when(reg.paid_at)}</span></div>}
          <div className="ws-summary-line">
            <span>Seats</span>
            <span>{reg.seats} · {reg.price_tier} tier · {money(reg.symbol, reg.unit_amount)} each</span>
          </div>
          <div className="ws-summary-line"><span>Total</span><span>{money(reg.symbol, reg.total_amount)}</span></div>
          {reg.batch_label && <div className="ws-summary-line"><span>Batch</span><span>{reg.batch_label}</span></div>}
          {reg.source && <div className="ws-summary-line"><span>Source</span><span>{reg.source}</span></div>}
        </div>
      </div>

      <div className="ws-card" style={{ marginTop: 16 }}>
        {reg.participants.length > 1 && (
          <div className="ws-tabs">
            {reg.participants.map((person, i) => (
              <button
                key={person.id}
                type="button"
                className={`ws-tab ${i === tab ? "is-active" : ""}`}
                onClick={() => setTab(i)}
              >
                {person.name || `Person ${i + 1}`}
              </button>
            ))}
          </div>
        )}
        {p ? <ApplicationForm p={p} /> : <p className="ws-muted">No participant details.</p>}
      </div>
    </>
  );
}

type Filter = "all" | "paid" | "pending" | "failed";

export default function WorkshopApplicationsPage() {
  const params = useParams<{ code: string }>();
  const code = params?.code ?? "";

  const [data, setData] = useState<WorkshopRegistrationList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    listWorkshopRegistrations(code)
      .then((d) => !cancelled && (setData(d), setError(null)))
      .catch((e: Error) => !cancelled && setError(e.message))
      .finally(() => !cancelled && setLoading(false));
    return () => { cancelled = true; };
  }, [code]);

  const rows = useMemo(() => {
    const regs = data?.registrations ?? [];
    return filter === "all" ? regs : regs.filter((r) => r.status === filter);
  }, [data, filter]);

  const selected = rows.find((r) => r.id === selectedId)
    ?? data?.registrations.find((r) => r.id === selectedId)
    ?? null;

  const counts = data?.status_counts ?? {};
  const filters: { key: Filter; label: string; n: number }[] = [
    { key: "all", label: "All", n: data?.total ?? 0 },
    { key: "paid", label: "Paid", n: counts.paid ?? 0 },
    { key: "pending", label: "Pending", n: counts.pending ?? 0 },
    { key: "failed", label: "Failed", n: counts.failed ?? 0 },
  ];

  return (
    <div className="ws-shell">
      <div className="ws-wrap" style={{ maxWidth: 720 }}>
        <div className="ws-head">
          <span className="ws-chip"><Users size={13} /> Applications</span>
          <h1 className="ws-h1">{data?.workshop_title ?? code}</h1>
          {data && (
            <p className="ws-muted">
              {data.total} application{data.total === 1 ? "" : "s"} · workshop {data.workshop_code}
            </p>
          )}
        </div>

        {loading && (
          <div className="ws-card" style={{ display: "flex", justifyContent: "center", padding: 40 }}>
            <Loader2 size={20} className="animate-spin" style={{ color: "var(--ink-3)" }} />
          </div>
        )}

        {!loading && error && (
          <div className="ws-card">
            <p className="ws-error-banner" style={{ margin: 0 }}>{error}</p>
          </div>
        )}

        {!loading && !error && data && (selected ? (
          <RegistrationDetail reg={selected} onBack={() => setSelectedId(null)} />
        ) : (
          <>
            <div className="ws-tabs" style={{ marginBottom: 14 }}>
              {filters.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  className={`ws-tab ${filter === f.key ? "is-active" : ""}`}
                  onClick={() => setFilter(f.key)}
                >
                  {f.label} ({f.n})
                </button>
              ))}
            </div>

            {rows.length === 0 ? (
              <div className="ws-card"><p className="ws-muted" style={{ margin: 0 }}>No applications here yet.</p></div>
            ) : (
              <div className="ws-codes" style={{ marginTop: 0 }}>
                {rows.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    className="ws-code-row"
                    onClick={() => setSelectedId(r.id)}
                    style={{ cursor: "pointer", textAlign: "left", width: "100%", font: "inherit" }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div className="ws-code-name">
                        {r.contact_name}
                        {r.seats > 1 && (
                          <span style={{ color: "var(--ink-4)", fontWeight: 400 }}> +{r.seats - 1}</span>
                        )}
                      </div>
                      <div className="ws-code-email">{r.contact_email} · {when(r.created_at)}</div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 10, flexShrink: 0 }}>
                      <span style={{ fontSize: 12, color: "var(--ink-3)" }}>{money(r.symbol, r.total_amount)}</span>
                      <StatusBadge status={r.status} />
                    </div>
                  </button>
                ))}
              </div>
            )}
          </>
        ))}
      </div>
    </div>
  );
}
