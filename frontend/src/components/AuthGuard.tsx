"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { getToken, getStoredUser } from "@/lib/auth";
import { fetchMe } from "@/lib/api";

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
    if (pathname === "/login" || pathname === "/docs" || pathname === "/demo" || pathname === "/pricing") {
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

  // Billing wall removed: AI access is purely credit-based now. Free users
  // with credits use AI normally; users at 0 credits are redirected to
  // /billing at the moment they actually try to spend (handled in
  // useWebSocket + lib/api on backend rejection with code="out_of_credits").

  if (!checked) return null;

  return <>{children}</>;
}
