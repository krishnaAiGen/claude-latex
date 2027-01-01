"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";

import CodeWorkspace from "@/components/code/CodeWorkspace";
import { type CodeProject, fetchProjectMeta } from "@/lib/codeApi";
// Loaded here too, so the screens before the workspace match it.
import "@/components/code/code-mode.css";

/**
 * Code mode lives on its own route rather than inside the LaTeX editor shell.
 * The two share an activity-bar idiom but almost no panels: there is no PDF
 * preview, no compile cycle, and the file tree is backed by a live sandbox
 * rather than S3.
 */
export default function CodeProjectPage() {
  const params = useParams();
  const router = useRouter();
  const projectId = String(params?.projectId ?? "");
  const [project, setProject] = useState<CodeProject | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    (async () => {
      try {
        const loaded = await fetchProjectMeta(projectId);
        if (cancelled) return;
        if (loaded.source !== "code") {
          // A writing project opened here would render an empty sandbox tree
          // and nothing would explain why. Send it to the editor it belongs to.
          router.replace(`/editor/${projectId}`);
          return;
        }
        setProject(loaded);
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
      }
    })();
    return () => { cancelled = true; };
  }, [projectId, router]);

  if (error) {
    return (
      <div className="code-root flex h-screen items-center justify-center p-6">
        <div className="text-center">
          <p className="text-[15px] font-semibold">Couldn&apos;t open this project</p>
          <p className="mt-2 text-[13px]" style={{ color: "var(--c-dim)" }}>{error}</p>
          <button
            onClick={() => router.push("/dashboard")}
            className="c-btn-main mt-4"
          >
            Back to dashboard
          </button>
        </div>
      </div>
    );
  }

  if (!project) {
    return (
      <div className="code-root flex h-screen items-center justify-center">
        <Loader2 className="h-5 w-5 animate-spin" style={{ color: "var(--c-acc)" }} />
      </div>
    );
  }

  return (
    <div className="h-screen overflow-hidden">
      <CodeWorkspace key={projectId} projectId={projectId} projectName={project.name} />
    </div>
  );
}
