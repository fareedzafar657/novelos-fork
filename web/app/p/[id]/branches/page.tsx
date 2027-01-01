"use client";

import { useRouteParams } from "@/lib/route-params";
import Branches from "@/components/manuscript/branch-compare";

export default function BranchesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = useRouteParams("/p/[id]", params);
  return <Branches key={id} id={id} />;
}
