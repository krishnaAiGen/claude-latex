"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";

import CodeWorkspace from "@/components/code/CodeWorkspace";
import { type CodeProject, fetchProjectMeta } from "@/lib/codeApi";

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
      <div className="flex h-screen items-center justify-center bg-[var(--bg)] p-6">
        <div className="text-center">
          <p className="text-sm font-semibold text-[var(--ink)]">Couldn&apos;t open this project</p>
          <p className="mt-2 text-xs text-[var(--ink-3)]">{error}</p>
          <button
            onClick={() => router.push("/dashboard")}
            className="mt-4 rounded bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white"
          >
            Back to dashboard
          </button>
        </div>
      </div>
    );
  }

  if (!project) {
    return (
      <div className="flex h-screen items-center justify-center bg-[var(--bg)]">
        <Loader2 className="h-5 w-5 animate-spin text-[var(--ink-3)]" />
      </div>
    );
  }

  return (
    <div className="h-screen overflow-hidden">
      <CodeWorkspace key={projectId} projectId={projectId} projectName={project.name} />
    </div>
  );
}
