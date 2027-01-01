"use client";

import { GoogleOAuthProvider } from "@react-oauth/google";
import { LOCAL_MODE } from "@/lib/env";

export default function GoogleAuthProvider({ children }: { children: React.ReactNode }) {
  // The provider loads a script from Google on every page.
  if (LOCAL_MODE) return <>{children}</>;
  return (
    <GoogleOAuthProvider clientId={process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID!}>
      {children}
    </GoogleOAuthProvider>
  );
}
