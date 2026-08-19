import { ImageResponse } from "next/og";

// Social link-preview image (X, LinkedIn, WhatsApp, Slack, …). Generated at
// build time from this JSX — no static asset needed. Next wires the resulting
// og:image tags into <head> automatically.

export const alt = "Sagitra, building the autonomous research loop for scientists";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function Image() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          padding: "96px",
          color: "#FFFFFF",
          fontFamily: "sans-serif",
          // Subtle indigo-tinted dark gradient (linear is the satori-safe choice).
          backgroundColor: "#0A0A0B",
          backgroundImage: "linear-gradient(135deg, #0A0A0B 0%, #141433 100%)",
        }}
      >
        <div
          style={{
            display: "flex",
            fontSize: 30,
            letterSpacing: 6,
            color: "#8B90A0",
            marginBottom: 28,
          }}
        >
          BUILDING THE AUTONOMOUS RESEARCH LOOP
        </div>
        <div style={{ display: "flex", fontSize: 150, fontWeight: 700, letterSpacing: -2 }}>
          Sagitra
        </div>
        <div
          style={{
            display: "flex",
            fontSize: 44,
            color: "#B9BEC9",
            marginTop: 24,
            maxWidth: 920,
          }}
        >
          The research workspace is live today. The loop is what we build next.
        </div>
        <div style={{ display: "flex", fontSize: 32, color: "#7D7FE6", marginTop: 56 }}>
          sagitra.com
        </div>
      </div>
    ),
    { ...size },
  );
}
