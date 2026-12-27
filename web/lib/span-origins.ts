import { isHistoryTransaction } from "@tiptap/pm/history";
import type { Transaction } from "@tiptap/pm/state";

export type OriginEdit = { start: number; end: number; insert: string; kind: "typing" | "paste" | "history" };

// Canonical text offsets count Unicode code points. Anchor the common prefix to the
// actual selection where possible so repeated words don't move a paste to the end.
export function originEdit(before: string, after: string, tr: Transaction): OriginEdit[] {
  const kind = isHistoryTransaction(tr) ? "history" :
    tr.getMeta("paste") || ["paste", "drop"].includes(tr.getMeta("uiEvent")) ? "paste" : "typing";
  if (before === after && kind === "typing") return [];
  const old = Array.from(before);
  const next = Array.from(after);
  const change = tr.mapping.maps[0];
  let limit = old.length;
  let tail = old.length;
  change?.forEach((from, to) => {
    const prefix = tr.before.textBetween(0, from, "\n\n", "\n");
    const fragment = tr.before.textBetween(from, to, "\n\n", "\n");
    if (before.startsWith(prefix + fragment)) {
      limit = Math.min(limit, Array.from(prefix).length);
      tail = Math.min(tail, old.length - Array.from(prefix + fragment).length);
    }
  });
  let start = 0;
  while (start < limit && old[start] === next[start]) start++;
  let suffix = 0;
  while (suffix < tail && suffix < Math.min(old.length, next.length) - start &&
    old[old.length - suffix - 1] === next[next.length - suffix - 1]) suffix++;
  return [{ start, end: old.length - suffix, insert: next.slice(start, next.length - suffix).join(""), kind }];
}

export function selectionRange(input: HTMLTextAreaElement, offset = 0) {
  const start = offset + Array.from(input.value.slice(0, input.selectionStart)).length;
  const end = offset + Array.from(input.value.slice(0, input.selectionEnd)).length;
  if (end <= start) throw Error("Highlight the passage to accept in each box.");
  return { start, end };
}
