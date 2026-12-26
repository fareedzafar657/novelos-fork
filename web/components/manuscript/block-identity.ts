import { Extension } from "@tiptap/react";
import { Plugin } from "@tiptap/pm/state";
import { operationId } from "@/lib/api/book";

const blocks = ["paragraph", "heading", "horizontalRule", "codeBlock"];

// Scene boundaries and prose blocks retain identity across moves. Splits and pasted
// copies may inherit the original attribute, so repair duplicates in the same undo step.
export const BlockIdentity = Extension.create({
  name: "blockIdentity",
  addGlobalAttributes() {
    return [{ types: blocks, attributes: { blockId: { default: null, rendered: false } } }];
  },
  onCreate() {
    this.editor.view.dispatch(this.editor.state.tr.setMeta("initBlocks", true)
      .setMeta("addToHistory", false).setMeta("preventUpdate", true));
  },
  addProseMirrorPlugins() {
    return [new Plugin({
      appendTransaction(transactions, _old, state) {
        if (!transactions.some(t => t.docChanged || t.getMeta("initBlocks"))) return null;
        const seen = new Set<string>();
        const tr = state.tr;
        state.doc.descendants((node, pos) => {
          if (!blocks.includes(node.type.name)) return;
          let id = node.attrs.blockId;
          if (!id || seen.has(id)) {
            id = operationId();
            tr.setNodeAttribute(pos, "blockId", id);
          }
          seen.add(id);
        });
        return tr.docChanged ? tr : null;
      },
    })];
  },
});
