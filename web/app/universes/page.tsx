import type { Metadata } from "next";
import { Suspense } from "react";
import { UniverseManager } from "@/components/universes/manager";

export const metadata: Metadata = { title: "Universes" };

export default function UniversesPage() {
  return <Suspense><UniverseManager /></Suspense>;
}
