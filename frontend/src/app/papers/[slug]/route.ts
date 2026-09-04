const S3_BASE = "https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers";

// slug -> URL-encoded S3 object name; only allowlisted papers are served
const PAPERS: Record<string, string> = {
  "verifying-the-verifier.pdf": "Verifying+the+Verifier.pdf",
  "severity-is-signal-confidence-is-noise.pdf": "Severity+Is+Signal%2C+Confidence+Is+Noise.pdf",
  "measure-the-instrument-first.pdf": "Measure+the+Instrument+First.pdf",
};

export async function GET(_req: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const object = PAPERS[slug];
  if (!object) {
    return new Response("Not found", { status: 404 });
  }

  // The bucket only allows reads that carry a sagitra.com referer (same
  // hotlink protection as the demo video), so we attach it server-side.
  let upstream: Response;
  try {
    upstream = await fetch(`${S3_BASE}/${object}`, {
      headers: { Referer: "https://sagitra.com/" },
      cache: "no-store",
    });
  } catch {
    return new Response("Paper temporarily unavailable", { status: 502 });
  }
  if (!upstream.ok || !upstream.body) {
    return new Response("Paper temporarily unavailable", { status: 502 });
  }

  return new Response(upstream.body, {
    headers: {
      "Content-Type": "application/pdf",
      "Content-Disposition": `inline; filename="${slug}"`,
      "Cache-Control": "public, max-age=3600",
    },
  });
}
