"use client";

import type { ReactNode } from "react";
import { IS_DESKTOP } from "@/lib/desktop-build";
import { useHydrated } from "@/lib/use-hydrated";

/**
 * Desktop build only: the static export has no real ids or pathname at build time, so the
 * app renders after mount, when the URL is known. Web and Docker render straight away.
 */
export function DesktopMountGate({ children }: { children: ReactNode }) {
  const mounted = useHydrated();
  if (IS_DESKTOP && !mounted) return null;
  return <>{children}</>;
}
