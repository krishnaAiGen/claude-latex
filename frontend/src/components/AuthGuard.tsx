"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { getToken, getStoredUser } from "@/lib/auth";
import { fetchMe } from "@/lib/api";
import { LOCAL_MODE } from "@/lib/env";
import LocalGuard from "@/components/local/LocalGuard";

export default function AuthGuard({ children }: { children: React.ReactNode }) {
  const Guard = LOCAL_MODE ? LocalGuard : HostedGuard;
  return <Guard>{children}</Guard>;
}

function HostedGuard({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const { user, setAuth, token } = useEditorStore();
  const [checked, setChecked] = useState(false);
  // Guard for the one-shot /auth/me refresh below — keeps strict-mode
  // double-mounts and any cascading re-renders from firing the request twice.
  const refreshedRef = useRef(false);

  useEffect(() => {
    // Skip auth check on public routes. /workshop/* and /blog/* are
    // prefix-matched: they have sub-routes, and their visitors (announcement
    // banner, shared blog links) are logged out by definition — bouncing them
    // to /login would make those pages unreachable for their entire audience.
    if (
      pathname === "/" || pathname === "/scripta" ||
      pathname === "/login" || pathname === "/docs" || pathname === "/demo" ||
      pathname === "/pricing" || pathname.startsWith("/workshop") ||
      pathname === "/blog" || pathname.startsWith("/blog/") ||
      pathname === "/founder"
    ) {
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

  // Revalidate the cached user against the server ONCE per app load.
  //
  // `setAuth` persists the whole user object (including `plan`) to
  // localStorage, and every feature gate reads `user.plan` via
  // useEntitlements. So any plan change made server-side — a plan-granting
  // coupon, a subscription webhook, lazy paid-access expiry, an admin edit —
  // is invisible to an already-logged-in client until this refresh runs.
  //
  // This used to fire only when `plan` was *missing* (the pre-migration-021
  // stale-cache marker). That meant a cache holding a stale but PRESENT plan
  // (e.g. "free" after redeeming a Pro coupon) short-circuited the check and
  // stayed wrong until the user logged out and back in. Revalidating
  // unconditionally costs one /auth/me per load and makes `user.plan`
  // self-correcting. Failures are swallowed — the cached value keeps working.
  useEffect(() => {
    if (refreshedRef.current) return;
    if (!user || !token) return;
    refreshedRef.current = true;
    fetchMe()
      .then((data) => {
        if (data?.user && token) setAuth(data.user, token);
      })
      .catch(() => {
        // Silent — see comment above.
      });
  }, [user, token, setAuth]);

  // Billing wall removed: AI access is purely credit-based now. Free users
  // with credits use AI normally; users at 0 credits are redirected to
  // /billing at the moment they actually try to spend (handled in
  // useWebSocket + lib/api on backend rejection with code="out_of_credits").

  if (!checked) return null;

  return <>{children}</>;
}
