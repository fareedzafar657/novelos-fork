"use client";

import { useSyncExternalStore } from "react";

const subscribe = () => () => {};

// Client navigations are ready immediately. During hydration, match the
// server until React has attached the handlers for this part of the tree.
export function useHydrated() {
  return useSyncExternalStore(subscribe, () => true, () => false);
}
