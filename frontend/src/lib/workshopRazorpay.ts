// Workshop checkout — same Razorpay Standard Checkout widget as the billing
// flow, but a different merchant account and a public (unauthenticated) API.
//
// Kept separate from lib/razorpay.ts on purpose: that module's helpers assume a
// logged-in user and the subscription account's endpoints. Only the script
// loader is shared, so the page never downloads checkout.js twice.

import {
  registerForWorkshop,
  verifyWorkshopPayment,
  type WorkshopParticipantInput,
  type WorkshopVerifyResponse,
} from "@/lib/api";
import { loadCheckoutScript } from "@/lib/razorpay";

export interface WorkshopCheckoutInput {
  workshopCode: string;
  seats: number;
  participants: WorkshopParticipantInput[];
  /** The batch the user was shown; the server validates it's still the open one. */
  batchId?: string | null;
  /** ?src= attribution from the inbound link (e.g. "banner"). */
  source?: string | null;
  workshopTitle?: string;
  themeColor?: string;
}

/**
 * End-to-end: create the order on our server, open the Razorpay modal, then
 * verify the signature server-side. Resolves with every attendee's code.
 *
 * The `key` comes from the order response, not an env var — the workshop
 * account's key is server-owned, so a stale NEXT_PUBLIC_* value can never send
 * a customer to the wrong merchant.
 */
export async function startWorkshopCheckout(
  input: WorkshopCheckoutInput,
): Promise<WorkshopVerifyResponse> {
  await loadCheckoutScript();
  if (!window.Razorpay) throw new Error("Razorpay failed to initialize");

  const order = await registerForWorkshop(input.workshopCode, {
    seats: input.seats,
    participants: input.participants,
    batch_id: input.batchId ?? null,
    source: input.source ?? null,
  });

  const lead = input.participants[0];

  return new Promise<WorkshopVerifyResponse>((resolve, reject) => {
    const rzp = new window.Razorpay!({
      key: order.key_id,
      amount: order.amount,
      currency: order.currency,
      order_id: order.order_id,
      name: input.workshopTitle || order.workshop_title,
      description:
        order.seats > 1 ? `${order.seats} seats · workshop registration` : "Workshop registration",
      prefill: lead
        ? { name: lead.name, email: lead.email, contact: lead.whatsapp }
        : undefined,
      notes: {
        workshop: input.workshopCode,
        seats: String(order.seats),
        batch: order.batch_label || "",
      },
      theme: input.themeColor ? { color: input.themeColor } : undefined,
      handler: async (response) => {
        try {
          resolve(
            await verifyWorkshopPayment({
              razorpay_order_id: response.razorpay_order_id,
              razorpay_payment_id: response.razorpay_payment_id,
              razorpay_signature: response.razorpay_signature,
            }),
          );
        } catch (e) {
          // The money may well have been taken — the webhook confirms the
          // registration server-side either way, so say so rather than implying
          // the payment failed.
          reject(
            e instanceof Error
              ? e
              : new Error("We could not confirm the payment. Check your email for your codes."),
          );
        }
      },
      modal: { ondismiss: () => reject(new Error("Payment cancelled")) },
    });

    rzp.on("payment.failed", (resp) => {
      reject(new Error(resp?.error?.description || resp?.error?.reason || "Payment failed"));
    });

    rzp.open();
  });
}
