"use client";

import { useRouteParams } from "@/lib/route-params";
import Timeline from "@/components/universes/timeline";

export default function TimelinePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = useRouteParams("/p/[id]", params);
  return <Timeline key={id} id={id} />;
}
