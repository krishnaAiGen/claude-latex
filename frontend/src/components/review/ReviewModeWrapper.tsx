"use client";

import { useEditorStore } from "@/store/editorStore";
import ReviewHistory from "./ReviewHistory";
import ReviewSetup from "./ReviewSetup";
import ReviewRunning from "./ReviewRunning";
import ReviewOutput from "./ReviewOutput";

interface Props {
  projectId: string;
}

export default function ReviewModeWrapper({ projectId }: Props) {
  const { reviewPhase, reviewProjectId, reviewId } = useEditorStore();
  const effectiveProjectId = reviewProjectId || projectId;

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden", background: "var(--bg)" }}>
      {reviewPhase === "history" && <ReviewHistory projectId={effectiveProjectId} />}
      {reviewPhase === "setup"   && <ReviewSetup />}
      {reviewPhase === "running" && <ReviewRunning projectId={effectiveProjectId} />}
      {/* key on reviewId forces a clean remount when switching reviews, so a
          previously-opened review never lingers in local component state. */}
      {reviewPhase === "done"    && <ReviewOutput key={reviewId ?? "review"} />}
    </div>
  );
}
