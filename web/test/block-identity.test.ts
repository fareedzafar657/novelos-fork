import { closeHistory } from "@tiptap/pm/history";
import { Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { expect, test } from "vitest";
import { BlockIdentity } from "@/components/manuscript/block-identity";
import { findQuote } from "@/components/manuscript/suggestions";

test("identical Unicode blocks survive split, undo, move and merge without guessing anchors", () => {
  const editor = new Editor({
    extensions: [StarterKit, BlockIdentity],
    content: "<p>雪🌲で会う</p><p>雪🌲で会う</p><hr><p>End</p>",
  });
  try {
    editor.view.dispatch(editor.state.tr.setMeta("initBlocks", true).setMeta("addToHistory", false));
    const ids = () => editor.getJSON().content!.map(n => n.attrs!.blockId);
    const initial = ids();
    expect(new Set(initial).size).toBe(4);
    expect(findQuote(editor.state.doc, "🌲で")).toBeNull();
    editor.commands.setTextSelection(4);
    editor.commands.splitBlock();
    expect(new Set(ids()).size).toBe(5);
    expect(findQuote(editor.state.doc, "🌲で")).not.toBeNull();
    editor.commands.undo();
    expect(ids()).toEqual(initial);
    const first = editor.state.doc.firstChild!;
    editor.view.dispatch(editor.state.tr.delete(0, first.nodeSize).insert(first.nodeSize, first));
    expect(ids()).toEqual([initial[1], initial[0], ...initial.slice(2)]);
    editor.view.dispatch(closeHistory(editor.state.tr));
    editor.commands.setTextSelection(first.nodeSize + 1);
    editor.commands.joinBackward();
    expect(ids()).toEqual([initial[1], ...initial.slice(2)]);
    expect(findQuote(editor.state.doc, "🌲で")).toBeNull();
    editor.commands.undo();
    expect(ids()).toEqual([initial[1], initial[0], ...initial.slice(2)]);
  } finally { editor.destroy(); }
});
