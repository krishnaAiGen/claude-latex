"use client";

import { useEffect, useRef } from "react";
import { useEditorStore } from "@/store/editorStore";
import ReviewHistory from "./ReviewHistory";
import ReviewSetup from "./ReviewSetup";
import ReviewRunning from "./ReviewRunning";
import ReviewOutput from "./ReviewOutput";

interface Props {
  projectId: string;
}

export default function ReviewModeWrapper({ projectId }: Props) {
  const { reviewPhase, reviewProjectId, reviewId, setReviewPhase } = useEditorStore();
  const effectiveProjectId = reviewProjectId || projectId;

  // Opening a review (or setup/running) only changes store state, not the URL,
  // so the browser Back button would otherwise leave the editor entirely (→
  // dashboard). Push a single guard history entry when entering a sub-view so
  // Back returns to the review list instead of exiting.
  const guardActive = useRef(false);
  useEffect(() => {
    const inSubview = reviewPhase !== "history";
    if (inSubview && !guardActive.current) {
      guardActive.current = true;
      window.history.pushState({ reviewSubview: true }, "");
    } else if (!inSubview) {
      guardActive.current = false;
    }

    const onPop = () => {
      // Back pressed while viewing a review → return to the list, staying in
      // the editor. If we're already on the list, let the browser proceed.
      guardActive.current = false;
      if (useEditorStore.getState().reviewPhase !== "history") {
        setReviewPhase("history");
      }
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [reviewPhase, setReviewPhase]);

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
