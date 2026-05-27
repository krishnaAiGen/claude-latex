// Thin wrapper around Razorpay's Standard Checkout. Loads the global
// checkout.js on demand (we don't preload it on every page) and exposes a
// typed `openRazorpayCheckout` so call-sites don't deal with `window` casts.

import { createRazorpayOrder, verifyRazorpayPayment, type VerifyRazorpayPaymentResponse } from "@/lib/api";

const CHECKOUT_SRC = "https://checkout.razorpay.com/v1/checkout.js";

export interface RazorpaySuccessHandlerArgs {
  razorpay_payment_id: string;
  razorpay_order_id: string;
  razorpay_signature: string;
}

// Subset of Razorpay's options we actually pass. The library accepts more;
// extend this as new fields are needed rather than widening to `any`.
interface RazorpayOptions {
  key: string;
  amount: number;
  currency: string;
  order_id: string;
  name?: string;
  description?: string;
  prefill?: { name?: string; email?: string; contact?: string };
  notes?: Record<string, string>;
  theme?: { color?: string };
  handler: (response: RazorpaySuccessHandlerArgs) => void;
  modal?: { ondismiss?: () => void };
}

interface RazorpayInstance {
  open: () => void;
  on: (event: "payment.failed", cb: (resp: { error: { description?: string; reason?: string } }) => void) => void;
}

type RazorpayCtor = new (options: RazorpayOptions) => RazorpayInstance;

declare global {
  interface Window {
    Razorpay?: RazorpayCtor;
  }
}

let _loadPromise: Promise<void> | null = null;

function loadCheckoutScript(): Promise<void> {
  if (typeof window === "undefined") return Promise.reject(new Error("Razorpay can only load in the browser"));
  if (window.Razorpay) return Promise.resolve();
  if (_loadPromise) return _loadPromise;

  _loadPromise = new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[src="${CHECKOUT_SRC}"]`);
    if (existing) {
      existing.addEventListener("load", () => resolve(), { once: true });
      existing.addEventListener("error", () => reject(new Error("Failed to load Razorpay checkout")), { once: true });
      return;
    }
    const script = document.createElement("script");
    script.src = CHECKOUT_SRC;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      _loadPromise = null; // allow retry on the next click
      reject(new Error("Failed to load Razorpay checkout"));
    };
    document.body.appendChild(script);
  });
  return _loadPromise;
}

export interface StartCheckoutInput {
  plan_id: "plus" | "pro";
  billing_cycle: "monthly" | "annual";
  name?: string;             // shown in the modal header
  description?: string;
  prefill?: { name?: string; email?: string; contact?: string };
  themeColor?: string;
}

// End-to-end: create the order on our server, open the Razorpay modal,
// verify the signature on success. Resolves with the verify-payment response
// (containing the granted credits and new plan), rejects on dismiss / failure
// / verification mismatch.
export async function startCheckout(input: StartCheckoutInput): Promise<VerifyRazorpayPaymentResponse> {
  const publicKey = process.env.NEXT_PUBLIC_RAZORPAY_KEY_ID;
  // The order response also carries `key_id`, so this env var is mainly a
  // sanity check that the integration was set up — we still prefer the
  // server-supplied key below.

  await loadCheckoutScript();
  if (!window.Razorpay) throw new Error("Razorpay failed to initialize");

  const order = await createRazorpayOrder({
    plan_id: input.plan_id,
    billing_cycle: input.billing_cycle,
  });

  return new Promise<VerifyRazorpayPaymentResponse>((resolve, reject) => {
    const rzp = new window.Razorpay!({
      key: order.key_id || publicKey || "",
      amount: order.amount,
      currency: order.currency,
      order_id: order.order_id,
      name: input.name,
      description: input.description,
      prefill: input.prefill,
      notes: { plan_id: order.plan_id, billing_cycle: order.billing_cycle },
      theme: input.themeColor ? { color: input.themeColor } : undefined,
      handler: async (response) => {
        try {
          const verified = await verifyRazorpayPayment({
            razorpay_order_id: response.razorpay_order_id,
            razorpay_payment_id: response.razorpay_payment_id,
            razorpay_signature: response.razorpay_signature,
          });
          resolve(verified);
        } catch (e) {
          reject(e instanceof Error ? e : new Error("Payment verification failed"));
        }
      },
      modal: {
        ondismiss: () => reject(new Error("Payment cancelled")),
      },
    });

    rzp.on("payment.failed", (resp) => {
      const msg = resp?.error?.description || resp?.error?.reason || "Payment failed";
      reject(new Error(msg));
    });

    rzp.open();
  });
}
