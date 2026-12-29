import { act, renderHook } from "@testing-library/react";
import { usePreviewCheck } from "@/lib/use-preview-check";

afterEach(() => { vi.useRealTimers(); });

it("coalesces repeated events, ignores other books and discards late results", async () => {
  const dismiss = vi.fn();
  let resolve!: (valid: boolean) => void;
  const verify = vi.fn().mockReturnValueOnce(new Promise<boolean>(done => { resolve = done; }))
    .mockResolvedValue(false);
  const { rerender } = renderHook((key: string) => usePreviewCheck("a", key, verify, dismiss),
    { initialProps: "first" });
  const event = (detail: string) => window.dispatchEvent(new CustomEvent("novelos:scope-changed", { detail }));
  event("b");
  expect(verify).not.toHaveBeenCalled();
  event("a");
  event("a");
  expect(verify).toHaveBeenCalledTimes(1);
  rerender("second");
  await act(async () => resolve(false));
  expect(dismiss).not.toHaveBeenCalled();
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  expect(dismiss).toHaveBeenCalledWith(false);
});

it("hides unverifiable results on timeout and stops checking after unmount", async () => {
  vi.useFakeTimers();
  const dismiss = vi.fn();
  const verify = vi.fn().mockReturnValue(new Promise<boolean>(() => {}));
  const { unmount } = renderHook(() => usePreviewCheck("a", "result", verify, dismiss));
  await act(() => vi.advanceTimersByTimeAsync(25000));
  expect(dismiss).toHaveBeenCalledWith(true);
  unmount();
  await act(() => vi.advanceTimersByTimeAsync(30000));
  expect(verify).toHaveBeenCalledTimes(1);
});
