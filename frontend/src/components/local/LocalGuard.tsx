"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { openLocalSession, useLocalSettings } from "@/lib/localApi";

/**
 * AuthGuard's counterpart in the local edition. There is no sign-in: it opens the
 * one local session, then sends a new install to Settings to choose a model.
 */
export default function LocalGuard({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const setAuth = useEditorStore((s) => s.setAuth);
  const [ready, setReady] = useState(false);
  const { data: settings } = useLocalSettings(ready);

  useEffect(() => {
    let retry: ReturnType<typeof setTimeout>;
    let gone = false;
    const open = () =>
      openLocalSession().then(
        ({ user, token }) => {
          if (gone) return;
          setAuth(user, token);
          setReady(true);
        },
        // Right after a start or an update the server may not be answering yet.
        () => { if (!gone) retry = setTimeout(open, 1500); },
      );
    open();
    return () => { gone = true; clearTimeout(retry); };
  }, [setAuth]);

  const needsSetup = settings !== undefined && !settings.configured && pathname !== "/settings";
  useEffect(() => {
    if (needsSetup) router.replace("/settings");
  }, [needsSetup, router]);

  if (!ready || !settings || needsSetup) {
    return (
      <div style={{ height: "100vh", display: "grid", placeItems: "center", background: "var(--bg)", color: "var(--ink-3)", fontSize: 13 }}>
        Starting Sagitra…
      </div>
    );
  }
  return <>{children}</>;
}
