"use client";

// Public workshop registration. No account needed — the whole page runs
// unauthenticated, and identity afterwards is (email, attendee code).
//
// Two stages, exactly as the flow was specified: fill the form(s), then pay.
// Group size (1-3) decides how many identical forms render, and the per-person
// price drops as the group grows. Every price shown here comes from the server;
// nothing about the amount is computed client-side.

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { Check, Copy, Loader2, Users } from "lucide-react";

import { CommunityButtons } from "@/components/CommunityButtons";
import {
  getWorkshop,
  type WorkshopInfo,
  type WorkshopParticipantInput,
  type WorkshopVerifyResponse,
} from "@/lib/api";
import { startWorkshopCheckout } from "@/lib/workshopRazorpay";

type Role = "undergraduate" | "masters" | "phd" | "other";

const ROLES: { value: Role; label: string }[] = [
  { value: "undergraduate", label: "Undergraduate" },
  { value: "masters", label: "Master" },
  { value: "phd", label: "PhD" },
  { value: "other", label: "Other" },
];

const MENTORSHIP_MAX = 500;

// Where batch-scheduling requests go. Split into wire and display forms because
// wa.me rejects spaces and the "+", while the number is only readable to a human
// with them. Change both together.
const BATCH_CONTACT_EMAIL = "krishna@sagitra.com";
const BATCH_CONTACT_WHATSAPP = "916299207265";
const BATCH_CONTACT_WHATSAPP_DISPLAY = "+91 62992 07265";

interface FormPerson {
  name: string;
  email: string;
  university: string;
  preferred_topic: string;
  whatsapp: string;
  role: Role | "";
  role_other: string;
  challenge: string;
  mentorship_reason: string;
}

const emptyPerson = (): FormPerson => ({
  name: "",
  email: "",
  university: "",
  preferred_topic: "",
  whatsapp: "",
  role: "",
  role_other: "",
  challenge: "",
  mentorship_reason: "",
});

type Errors = Partial<Record<keyof FormPerson, string>>;

function validate(p: FormPerson): Errors {
  const e: Errors = {};
  if (!p.name.trim()) e.name = "Required";
  if (!p.email.trim()) e.email = "Required";
  else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(p.email.trim())) e.email = "Enter a valid email";
  if (!p.university.trim()) e.university = "Required";
  const digits = (p.whatsapp.match(/\d/g) || []).length;
  if (!p.whatsapp.trim()) e.whatsapp = "Required";
  else if (digits < 7 || digits > 15) e.whatsapp = "Include the country code";
  if (!p.role) e.role = "Required";
  if (p.mentorship_reason.length > MENTORSHIP_MAX) e.mentorship_reason = `Max ${MENTORSHIP_MAX} characters`;
  return e;
}

function toPayload(p: FormPerson): WorkshopParticipantInput {
  return {
    name: p.name.trim(),
    email: p.email.trim(),
    university: p.university.trim(),
    whatsapp: p.whatsapp.trim(),
    role: p.role as Role,
    preferred_topic: p.preferred_topic.trim() || null,
    role_other: p.role === "other" ? p.role_other.trim() || null : null,
    challenge: p.challenge.trim() || null,
    mentorship_reason: p.mentorship_reason.trim() || null,
  };
}

// Sessions run 2–3 PM IST on every batch day. Kept in sync with BATCH_TIME in
// backend/app/routers/workshops.py, which stamps the same time onto the
// checkout summary and confirmation emails.
const BATCH_TIME = "2–3 PM IST";

function formatBatchDates(b: { starts_on: string | null; ends_on: string | null }): string {
  if (!b.starts_on) return "Dates to be announced";
  const fmt = (iso: string, opts: Intl.DateTimeFormatOptions) =>
    new Date(iso + "T00:00:00").toLocaleDateString("en-GB", opts);
  let dates: string;
  if (!b.ends_on || b.ends_on === b.starts_on) {
    dates = fmt(b.starts_on, { day: "numeric", month: "long", year: "numeric" });
  } else {
    const sameMonth = b.starts_on.slice(0, 7) === b.ends_on.slice(0, 7);
    // "1–3 September 2026" when both ends share a month; otherwise spell both out.
    dates = sameMonth
      ? `${fmt(b.starts_on, { day: "numeric" })}–${fmt(b.ends_on, { day: "numeric", month: "long", year: "numeric" })}`
      : `${fmt(b.starts_on, { day: "numeric", month: "long" })} – ${fmt(b.ends_on, { day: "numeric", month: "long", year: "numeric" })}`;
  }
  return `${dates}, ${BATCH_TIME}`;
}

function money(symbol: string, minorUnits: number): string {
  // Whole amounts read better without ".00" on a pricing card.
  const major = minorUnits / 100;
  return `${symbol}${Number.isInteger(major) ? major : major.toFixed(2)}`;
}

export default function WorkshopRegistrationPage() {
  const params = useParams<{ code: string }>();
  const search = useSearchParams();
  const code = params?.code ?? "";
  const source = search?.get("src") ?? null;

  const [workshop, setWorkshop] = useState<WorkshopInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [seats, setSeats] = useState(1);
  // Which batch the group joins. Only one batch is ever selectable, so this is
  // pre-filled from the server's answer; the click is a confirmation, not a
  // choice. It's still sent so the server can 409 a form left open too long.
  const [batchId, setBatchId] = useState<string | null>(null);
  const [people, setPeople] = useState<FormPerson[]>([emptyPerson()]);
  const [activeTab, setActiveTab] = useState(0);
  const [errors, setErrors] = useState<Errors[]>([{}]);
  const [showErrors, setShowErrors] = useState(false);

  const [paying, setPaying] = useState(false);
  const [payError, setPayError] = useState<string | null>(null);
  const [result, setResult] = useState<WorkshopVerifyResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getWorkshop(code)
      .then((w) => {
        if (cancelled) return;
        setWorkshop(w);
        setBatchId(w?.batches.find((b) => b.status === "open")?.id ?? null);
        setLoadError(w ? null : "This workshop link isn't active.");
      })
      .catch(() => !cancelled && setLoadError("We couldn't load this workshop. Please refresh."))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [code]);

  // Growing/shrinking the group keeps whatever people have already typed.
  const changeSeats = useCallback((next: number) => {
    setSeats(next);
    setPeople((prev) => {
      const copy = prev.slice(0, next);
      while (copy.length < next) copy.push(emptyPerson());
      return copy;
    });
    setErrors((prev) => {
      const copy = prev.slice(0, next);
      while (copy.length < next) copy.push({});
      return copy;
    });
    setActiveTab((t) => Math.min(t, next - 1));
  }, []);

  const update = useCallback((index: number, field: keyof FormPerson, value: string) => {
    setPeople((prev) => prev.map((p, i) => (i === index ? { ...p, [field]: value } : p)));
    setErrors((prev) => prev.map((e, i) => (i === index ? { ...e, [field]: undefined } : e)));
  }, []);

  const priceRow = useMemo(
    () => workshop?.prices.find((r) => r.seats === seats) ?? null,
    [workshop, seats],
  );

  const selectedBatch = useMemo(
    () => workshop?.batches.find((b) => b.id === batchId) ?? null,
    [workshop, batchId],
  );

  const symbol = workshop?.symbol ?? "₹";
  const isEarly = priceRow?.tier === "early";

  const handlePay = async () => {
    if (!workshop) return;
    const nextErrors = people.map(validate);
    setErrors(nextErrors);
    setShowErrors(true);

    const firstBad = nextErrors.findIndex((e) => Object.keys(e).length > 0);
    if (firstBad !== -1) {
      setActiveTab(firstBad);
      setPayError(null);
      return;
    }

    const emails = people.map((p) => p.email.trim().toLowerCase());
    if (new Set(emails).size !== emails.length) {
      setPayError("Each person needs a different email address.");
      return;
    }

    setPaying(true);
    setPayError(null);
    try {
      const verified = await startWorkshopCheckout({
        workshopCode: workshop.code,
        seats,
        participants: people.map(toPayload),
        batchId,
        source,
        workshopTitle: workshop.title,
      });
      setResult(verified);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Payment failed";
      // Dismissing the modal isn't an error worth shouting about.
      setPayError(msg === "Payment cancelled" ? null : msg);
    } finally {
      setPaying(false);
    }
  };

  // ── States ────────────────────────────────────────────────────────────────

  if (loading) {
    return (
      <Shell>
        <div className="ws-center">
          <Loader2 size={20} className="ws-spin" />
        </div>
      </Shell>
    );
  }

  if (loadError || !workshop) {
    return (
      <Shell>
        <div className="ws-center">
          <div className="ws-card" style={{ textAlign: "center", maxWidth: 420 }}>
            <h1 className="ws-h1" style={{ fontSize: 22 }}>Workshop unavailable</h1>
            <p className="ws-muted" style={{ marginTop: 8 }}>{loadError}</p>
          </div>
        </div>
      </Shell>
    );
  }

  if (result) {
    return (
      <Shell>
        <SuccessPanel result={result} />
      </Shell>
    );
  }

  const closed = workshop.status !== "open";

  return (
    <Shell>
      <div className="ws-wrap">
        {/* No "N of 100 seats left" counter: before the workshop fills, that
            line advertises how few people have signed up. The early price is
            still communicated by the seat cards and the order summary. */}
        <header className="ws-head">
          <h1 className="ws-h1">{workshop.title}</h1>
          {workshop.subtitle && <p className="ws-sub">{workshop.subtitle}</p>}
          {workshop.starts_at && (
            <p className="ws-muted" style={{ marginTop: 10 }}>
              {new Date(workshop.starts_at).toLocaleString(undefined, {
                weekday: "long", day: "numeric", month: "long", year: "numeric",
                hour: "numeric", minute: "2-digit",
              })}
            </p>
          )}
        </header>

        {closed ? (
          <div className="ws-card" style={{ textAlign: "center" }}>
            <h2 className="ws-h2">Registration is closed</h2>
            <p className="ws-muted" style={{ marginTop: 8 }}>
              This workshop isn&apos;t taking new registrations. Watch for the next one.
            </p>
          </div>
        ) : (
          <>
            {/* ── Stage 1: which batch ─────────────────────────────────── */}
            {workshop.batches.length > 0 && (
              <section className="ws-card">
                <div className="ws-step">
                  <span className="ws-step-n">1</span>
                  <div>
                    <h2 className="ws-h2">Pick your batch</h2>
                    <p className="ws-muted">
                      Batches run in order — the next one opens once the current batch fills
                      or its start date gets close (registration shuts 2 days before a batch starts).
                    </p>
                  </div>
                </div>

                <div className="ws-batches">
                  {workshop.batches.map((b) => {
                    const selectable = b.status === "open";
                    return (
                      <button
                        key={b.id}
                        type="button"
                        // Every batch is shown so the whole schedule is visible,
                        // but only the open one can be chosen.
                        disabled={!selectable}
                        aria-pressed={batchId === b.id}
                        onClick={() => selectable && setBatchId(b.id)}
                        className={`ws-batch is-${b.status} ${batchId === b.id ? "is-selected" : ""}`}
                      >
                        <span className="ws-batch-head">
                          <span className="ws-batch-label">{b.label}</span>
                          <span className={`ws-batch-tag is-${b.status}`}>
                            {b.status === "open"
                              ? "Open now"
                              : b.status === "full"
                                ? "Full"
                                : b.status === "closed"
                                  ? "Closed"
                                  : "Locked"}
                          </span>
                        </span>
                        <span className="ws-batch-dates">{formatBatchDates(b)}</span>
                        {/* No remaining-seat count: like the workshop-level
                            counter above, it advertises how few people have
                            signed up. Locked batches still explain themselves. */}
                        {b.status === "locked" && (
                          <span className="ws-batch-meta">
                            Opens when the batch before it fills
                          </span>
                        )}
                        {b.status === "closed" && (
                          <span className="ws-batch-meta">
                            Registration closed — starts too soon to join
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>

                {/* The batch queue is rigid by design — only one batch is ever
                    open. This is the escape hatch for anyone whose schedule
                    doesn't fit it, so it sits with the cards rather than in a
                    footer nobody reads. */}
                <p className="ws-batch-help">
                  Need a custom batch, or want to be placed in a specific one? Email{" "}
                  <a href={`mailto:${BATCH_CONTACT_EMAIL}`}>{BATCH_CONTACT_EMAIL}</a> or WhatsApp{" "}
                  <a href={`https://wa.me/${BATCH_CONTACT_WHATSAPP}`} target="_blank" rel="noopener noreferrer">
                    {BATCH_CONTACT_WHATSAPP_DISPLAY}
                  </a>
                  .
                </p>
              </section>
            )}

            {/* ── Stage 1: how many people ─────────────────────────────── */}
            <section className="ws-card">
              <div className="ws-step">
                <span className="ws-step-n">2</span>
                <div>
                  <h2 className="ws-h2">How many people are registering?</h2>
                  <p className="ws-muted">The more you bring, the less each seat costs.</p>
                </div>
              </div>

              <div className="ws-seats">
                {workshop.prices.map((row) => (
                  <button
                    key={row.seats}
                    type="button"
                    onClick={() => changeSeats(row.seats)}
                    className={`ws-seat ${seats === row.seats ? "is-active" : ""}`}
                    aria-pressed={seats === row.seats}
                  >
                    <span className="ws-seat-top">
                      <Users size={14} aria-hidden />
                      {row.seats === 1 ? "Just me" : `${row.seats} people`}
                    </span>
                    <span className="ws-seat-price">{money(symbol, row.unit_amount)}</span>
                    <span className="ws-seat-unit">per person</span>
                    {row.seats > 1 && (
                      <span className="ws-seat-total">{money(symbol, row.total_amount)} total</span>
                    )}
                  </button>
                ))}
              </div>
            </section>

            {/* ── Stage 2: the form(s) ─────────────────────────────────── */}
            <section className="ws-card">
              <div className="ws-step">
                <span className="ws-step-n">3</span>
                <div>
                  <h2 className="ws-h2">{seats > 1 ? "Everyone's details" : "Your details"}</h2>
                  <p className="ws-muted">
                    {seats > 1
                      ? "Each person fills in the same details. Fields marked * are required."
                      : "Fields marked * are required."}
                  </p>
                </div>
              </div>

              {seats > 1 && (
                <div className="ws-tabs" role="tablist">
                  {people.map((p, i) => {
                    const bad = showErrors && Object.keys(errors[i] || {}).length > 0;
                    return (
                      <button
                        key={i}
                        role="tab"
                        type="button"
                        aria-selected={activeTab === i}
                        onClick={() => setActiveTab(i)}
                        className={`ws-tab ${activeTab === i ? "is-active" : ""} ${bad ? "has-error" : ""}`}
                      >
                        {p.name.trim() || `Person ${i + 1}`}
                        {bad && <span className="ws-tab-dot" aria-label="has errors" />}
                      </button>
                    );
                  })}
                </div>
              )}

              <PersonForm
                person={people[activeTab]}
                errors={showErrors ? errors[activeTab] || {} : {}}
                onChange={(field, value) => update(activeTab, field, value)}
                index={activeTab}
                total={seats}
              />
            </section>

            {/* ── Stage 3: pay ─────────────────────────────────────────── */}
            <section className="ws-card">
              <div className="ws-step">
                <span className="ws-step-n">4</span>
                <div>
                  <h2 className="ws-h2">Confirm and pay</h2>
                  <p className="ws-muted">
                    You&apos;ll get a registration code per person by email, right after payment.
                  </p>
                </div>
              </div>

              <div className="ws-summary">
                {selectedBatch && (
                  <div className="ws-summary-line" style={{ marginBottom: 8 }}>
                    <span>{selectedBatch.label}</span>
                    <strong style={{ fontWeight: 500 }}>{formatBatchDates(selectedBatch)}</strong>
                  </div>
                )}
                <div className="ws-summary-line">
                  <span>
                    {seats} × seat{seats > 1 ? "s" : ""} at {money(symbol, priceRow?.unit_amount ?? 0)}
                    {isEarly && <span className="ws-tag">early price</span>}
                  </span>
                  <strong>{money(symbol, priceRow?.total_amount ?? 0)}</strong>
                </div>
                <div className="ws-summary-total">
                  <span>Total</span>
                  <strong>{money(symbol, priceRow?.total_amount ?? 0)}</strong>
                </div>
              </div>

              {payError && <p className="ws-error-banner">{payError}</p>}

              <button type="button" className="ws-pay" onClick={handlePay} disabled={paying}>
                {paying ? (
                  <>
                    <Loader2 size={16} className="ws-spin" /> Opening checkout…
                  </>
                ) : (
                  <>Pay {money(symbol, priceRow?.total_amount ?? 0)}</>
                )}
              </button>
              <p className="ws-fineprint">
                Secure payment via Razorpay. UPI, cards and netbanking accepted.
              </p>
            </section>

            {/* Deliberately after the pay button, and unnumbered: this is not a
                registration step, and putting a free alternative above the CTA
                would give anyone still deciding a reason to leave. The
                confirmation screen shows these again post-payment. */}
            <section className="ws-card">
              <h2 className="ws-h2">Join our research community for Q&amp;A</h2>
              <p className="ws-muted" style={{ marginTop: 4, marginBottom: 14 }}>
                Ask questions, get help with your work, and hear about upcoming
                workshops. Open to everyone — you don&apos;t have to register first.
              </p>
              <CommunityButtons />
            </section>
          </>
        )}
      </div>
    </Shell>
  );
}

// The root layout locks the body to h-full/overflow-hidden, so every page owns
// its own scroll container (same approach as LandingPage).
function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="ws-shell">
      {children}
    </div>
  );
}

function PersonForm({
  person,
  errors,
  onChange,
  index,
  total,
}: {
  person: FormPerson;
  errors: Errors;
  onChange: (field: keyof FormPerson, value: string) => void;
  index: number;
  total: number;
}) {
  const remaining = MENTORSHIP_MAX - person.mentorship_reason.length;
  return (
    <div className="ws-form">
      {total > 1 && <p className="ws-form-caption">Person {index + 1} of {total}</p>}

      <Field label="Name" required error={errors.name}>
        <input
          className="ws-input"
          value={person.name}
          onChange={(e) => onChange("name", e.target.value)}
          autoComplete="name"
          placeholder="Full name"
        />
      </Field>

      <Field label="Email" required error={errors.email}>
        <input
          className="ws-input"
          type="email"
          value={person.email}
          onChange={(e) => onChange("email", e.target.value)}
          autoComplete="email"
          placeholder="you@university.edu"
        />
      </Field>

      <Field label="University" required error={errors.university}>
        <input
          className="ws-input"
          value={person.university}
          onChange={(e) => onChange("university", e.target.value)}
          placeholder="Where you study or work"
        />
      </Field>

      <Field label="Preferred topic" hint="Optional">
        <input
          className="ws-input"
          value={person.preferred_topic}
          onChange={(e) => onChange("preferred_topic", e.target.value)}
          placeholder="What you'd most like covered"
        />
      </Field>

      <Field
        label="WhatsApp number"
        required
        hint="For workshop updates"
        error={errors.whatsapp}
      >
        <input
          className="ws-input"
          inputMode="tel"
          value={person.whatsapp}
          onChange={(e) => onChange("whatsapp", e.target.value)}
          placeholder="+91 98765 43210"
        />
      </Field>

      <Field label="Role" required error={errors.role}>
        <div className="ws-roles">
          {ROLES.map((r) => (
            <button
              key={r.value}
              type="button"
              className={`ws-role ${person.role === r.value ? "is-active" : ""}`}
              aria-pressed={person.role === r.value}
              onClick={() => onChange("role", r.value)}
            >
              {r.label}
            </button>
          ))}
        </div>
        {person.role === "other" && (
          <input
            className="ws-input"
            style={{ marginTop: 8 }}
            value={person.role_other}
            onChange={(e) => onChange("role_other", e.target.value)}
            placeholder="Tell us your role"
          />
        )}
      </Field>

      <Field
        label="What's your biggest challenge in academic writing or literature review?"
        hint="Optional"
      >
        <textarea
          className="ws-input ws-textarea"
          rows={3}
          value={person.challenge}
          onChange={(e) => onChange("challenge", e.target.value)}
          placeholder="The part that slows you down most"
        />
      </Field>

      <Field
        label="Why would you like personal mentorship?"
        hint="Optional"
        error={errors.mentorship_reason}
      >
        <textarea
          className="ws-input ws-textarea"
          rows={3}
          maxLength={MENTORSHIP_MAX}
          value={person.mentorship_reason}
          onChange={(e) => onChange("mentorship_reason", e.target.value)}
          placeholder="A few lines is plenty"
        />
        <span className={`ws-counter ${remaining < 50 ? "is-low" : ""}`}>
          {remaining} characters left
        </span>
      </Field>
    </div>
  );
}

function Field({
  label,
  required,
  hint,
  error,
  children,
}: {
  label: string;
  required?: boolean;
  hint?: string;
  error?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="ws-field">
      <span className="ws-label">
        {label}
        {required && <span className="ws-req" aria-hidden> *</span>}
        {hint && <span className="ws-hint">{hint}</span>}
      </span>
      {children}
      {error && <span className="ws-error">{error}</span>}
    </label>
  );
}

function SuccessPanel({ result }: { result: WorkshopVerifyResponse }) {
  const [copied, setCopied] = useState<string | null>(null);

  const copy = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(code);
      setTimeout(() => setCopied((c) => (c === code ? null : c)), 1600);
    } catch {
      // Clipboard permissions vary; the code is on screen and in the email.
    }
  };

  return (
    <div className="ws-wrap">
      <div className="ws-card ws-success">
        <span className="ws-success-mark"><Check size={20} aria-hidden /></span>
        <h1 className="ws-h1" style={{ fontSize: 26 }}>You&apos;re registered</h1>
        <p className="ws-muted" style={{ marginTop: 8 }}>
          {result.seats > 1
            ? `${result.seats} seats confirmed for ${result.workshop_title}.`
            : `Your seat at ${result.workshop_title} is confirmed.`}{" "}
          We&apos;ve emailed {result.seats > 1 ? "each person" : "you"} a copy.
        </p>

        {result.batch_label && (
          <p className="ws-chip" style={{ marginTop: 14 }}>
            {result.batch_label}
            {result.batch_dates ? ` · ${result.batch_dates}` : ""}
          </p>
        )}

        <div className="ws-codes">
          {result.attendees.map((a) => (
            <div key={a.code} className="ws-code-row">
              <div>
                <div className="ws-code-name">{a.name}</div>
                <div className="ws-code-email">{a.email}</div>
              </div>
              <button type="button" className="ws-code" onClick={() => copy(a.code)} title="Copy code">
                <span>{a.code}</span>
                {copied === a.code ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />}
              </button>
            </div>
          ))}
        </div>

        {/* Straight after payment is the highest-intent moment there is for a
            group join — before they close the tab and wait for an email. */}
        <div className="ws-community">
          <h2 className="ws-h2" style={{ marginBottom: 4 }}>One last step — join the group</h2>
          <p className="ws-muted" style={{ marginBottom: 14 }}>
            Session links, materials and reminders go out here.
          </p>
          <CommunityButtons />
        </div>

        <p className="ws-fineprint" style={{ marginTop: 20 }}>
          Keep your code — it&apos;s how you&apos;ll join the session and the workshop group.
        </p>
      </div>
    </div>
  );
}
