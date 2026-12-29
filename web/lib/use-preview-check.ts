import { useEffect, useEffectEvent } from "react";

// An open preview can outlive the tab that changed its inputs. Revalidate
// only while displayed. Never let a late check clear a newer preview.
export function usePreviewCheck(id: string, preview: unknown, current: () => Promise<boolean>,
  dismiss: (unavailable: boolean) => void) {
  const verify = useEffectEvent(current);
  const clear = useEffectEvent(dismiss);
  useEffect(() => {
    if (!preview) return;
    let disposed = false;
    let busy = false;
    let queued = false;
    let deadline: number;
    async function check() {
      if (document.hidden || disposed) return;
      if (busy) { queued = true; return; }
      busy = true;
      deadline = window.setTimeout(() => {
        if (!disposed) { disposed = true; clear(true); }
      }, 10000);
      try {
        const valid = await verify();
        if (!disposed && !valid) { disposed = true; clear(false); }
      } catch {
        if (!disposed) { disposed = true; clear(true); }
      } finally {
        window.clearTimeout(deadline);
        busy = false;
        if (queued) { queued = false; void check(); }
      }
    }
    function changed(e: Event) {
      if ((e as CustomEvent<string>).detail === id) void check();
    }
    const timer = window.setInterval(check, 15000);
    window.addEventListener("focus", check);
    window.addEventListener("novelos:scope-changed", changed);
    document.addEventListener("visibilitychange", check);
    return () => {
      disposed = true;
      window.clearTimeout(deadline);
      window.clearInterval(timer);
      window.removeEventListener("focus", check);
      window.removeEventListener("novelos:scope-changed", changed);
      document.removeEventListener("visibilitychange", check);
    };
  }, [id, preview]);
}
