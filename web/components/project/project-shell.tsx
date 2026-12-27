"use client";

import type { ReactNode } from "react";
import { useReviewClock } from "@/components/settings/review-controls";
import { useProjectEvents } from "@/lib/events";
import { useRouteParams } from "@/lib/route-params";

/** Everything under /p/[id] stays live: server events invalidate cached queries. */
export function ProjectShell({ children, params }: { children: ReactNode; params: Promise<{ id: string }> }) {
  const { id } = useRouteParams("/p/[id]", params);
  const reviewSaved = useReviewClock(id);
  useProjectEvents(id, event => {
    if (["chapter.updated", "codex.updated", "voice.updated"].includes(event.type)) reviewSaved();
  });
  return children;
}
