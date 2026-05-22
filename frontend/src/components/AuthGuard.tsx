"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { getToken, getStoredUser } from "@/lib/auth";
import { fetchMe } from "@/lib/api";

// Paths exempt from the "free + signup_bonus → /billing" redirect. The
// billing page itself is the destination, invite landing pages need to be
// reachable so invited users can accept their invitation before being
// pushed to billing (invited users don't get the bonus anyway), and login
// is needed for sign-out flows. Static + onboarding pages also bypass.
const BILLING_EXEMPT_PREFIXES = [
  "/billing",
  "/invite",
  "/login",
  "/verify",
  "/onboarding",
  "/docs",
  "/demo",
];

function isBillingExempt(pathname: string): boolean {
  return BILLING_EXEMPT_PREFIXES.some((p) => pathname === p || pathname.startsWith(p + "/"));
}

export default function AuthGuard({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const { user, setAuth, token } = useEditorStore();
  const [checked, setChecked] = useState(false);
  // Guard for the one-shot /auth/me refresh below — keeps strict-mode
  // double-mounts and any cascading re-renders from firing the request twice.
  const refreshedRef = useRef(false);

  useEffect(() => {
    // Skip auth check on public routes
    if (pathname === "/login" || pathname === "/docs" || pathname === "/demo") {
      const token = getToken();
      const storedUser = getStoredUser();
      if (token && storedUser && !user) setAuth(storedUser, token);
      setChecked(true);
      return;
    }

    const token = getToken();
    const storedUser = getStoredUser();

    if (token && storedUser && !user) {
      setAuth(storedUser, token);
      setChecked(true);
    } else if (!token) {
      router.replace("/login");
    } else {
      setChecked(true);
    }
  }, [pathname, user, setAuth, router]);

  // Self-heal stale localStorage caches. Users who logged in before
  // migration 021 have a cached `user` object missing `plan`, `credits_limit`,
  // etc. Without this refresh, useEntitlements treats them as `plan="free",
  // credits=0` and disables AI even when they have a paid plan or coupon
  // credits on the server. We detect the stale-cache marker (missing `plan`
  // field) and call /auth/me once to repopulate. After the refresh the gate
  // short-circuits so we never call again. Failures are swallowed — user can
  // still recover by logging out and back in.
  useEffect(() => {
    if (refreshedRef.current) return;
    if (!user || !token) return;
    if ((user as { plan?: string }).plan !== undefined) return;
    refreshedRef.current = true;
    fetchMe()
      .then((data) => {
        if (data?.user && token) setAuth(data.user, token);
      })
      .catch(() => {
        // Silent — see comment above.
      });
  }, [user, token, setAuth]);

  // Force direct-signup free users to /billing until they pick a plan or
  // redeem a coupon. Two-condition gate:
  //   - plan === "free" (still hasn't paid or redeemed)
  //   - signup_bonus_granted === true (proves they came via direct signup,
  //     not an invite — invited users get signup_bonus_granted=false and
  //     are allowed to roam the dashboard normally)
  // We exempt the billing page itself and the invite-acceptance pages so
  // the user can actually GET to billing and so invited users can land
  // on their invite without being bounced. The /billing page has its own
  // `?force=true` UX (no back button).
  useEffect(() => {
    if (!user) return;
    if (user.plan !== "free") return;
    if (!user.signup_bonus_granted) return;
    if (isBillingExempt(pathname)) return;
    router.replace("/billing?force=true");
  }, [user, pathname, router]);

  if (!checked) return null;

  return <>{children}</>;
}
