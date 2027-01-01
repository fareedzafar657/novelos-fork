"use client";

import { useRouteParams } from "@/lib/route-params";
import Characters from "@/components/universes/relationship-graph";

export default function CharactersPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = useRouteParams("/p/[id]", params);
  return <Characters key={id} id={id} />;
}
