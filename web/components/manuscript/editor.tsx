"use client";

import { ModeSwitcher, type Writing } from "@/components/write/mode-switcher";
import Placeholder from "@tiptap/extension-placeholder";
import { EditorContent, useEditor, type JSONContent } from "@tiptap/react";
import { BlockIdentity } from "./block-identity";
import StarterKit from "@tiptap/starter-kit";
import { originEdit, type OriginEdit } from "@/lib/span-origins";
import { useEffect, useRef, useState } from "react";
import { EvidenceDrawer } from "@/components/research/evidence-drawer";
import type { SelectionRef } from "@/lib/api/evidence";
import { type Highlight, SUGGESTION_CLICK, SuggestionHighlights, suggestionCss, suggestionKey } from "./suggestions";

/** Tiptap prose editor. Loaded with next/dynamic (ssr:false) by the writing screen. */

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** Markdown-ish text to editor HTML (used when a chapter has text but no saved doc). */
export function textToHtml(text: string): string {
  return text
    .split(/\n{2,}/)
    .map((block) => block.trim())
    .filter(Boolean)
    .map((b) => {
      const h = b.match(/^(#{1,3})\s+(.*)$/);
      if (h) return `<h${h[1].length + 1}>${esc(h[2])}</h${h[1].length + 1}>`;
      if (b.startsWith("> ")) return `<blockquote><p>${esc(b.replace(/^>\s?/gm, ""))}</p></blockquote>`;
      // Scene break before the list check: "* * *" also starts with "* ".
      if (b === "* * *" || b === "---") return "<hr>";
      if (/^[-*] /.test(b)) return `<ul>${b.split("\n").map((l) => `<li><p>${esc(l.replace(/^[-*]\s+/, ""))}</p></li>`).join("")}</ul>`;
      return `<p>${esc(b).replace(/\n/g, "<br>")}</p>`;
    })
    .join("");
}

function inline(node: JSONContent): string {
  if (node.type === "text") {
    let t = node.text ?? "";
    for (const m of node.marks ?? []) {
      if (m.type === "bold") t = `**${t}**`;
      else if (m.type === "italic") t = `*${t}*`;
    }
    return t;
  }
  if (node.type === "hardBreak") return "\n";
  return (node.content ?? []).map(inline).join("");
}

/** Editor JSON to the canonical Markdown-ish chapter text. */
export function docToText(doc: JSONContent): string {
  const blocks: string[] = [];
  for (const node of doc.content ?? []) {
    switch (node.type) {
      case "heading": blocks.push(`${"#".repeat(Math.max(1, (node.attrs?.level ?? 2) - 1))} ${inline(node)}`); break;
      case "blockquote": blocks.push((node.content ?? []).map(inline).join("\n").split("\n").map((l) => `> ${l}`).join("\n")); break;
      case "bulletList":
      case "orderedList":
        blocks.push((node.content ?? []).map((li, i) => `${node.type === "orderedList" ? `${i + 1}.` : "-"} ${inline(li)}`).join("\n"));
        break;
      case "horizontalRule": blocks.push("* * *"); break;
      default: blocks.push(inline(node));
    }
  }
  return blocks.filter((b) => b.trim()).join("\n\n");
}

export default function ProseEditor({
  initialDoc, initialText, onChange, placeholder = "Begin the chapter…",
  writing, evidence, highlights, activeHighlight = null, onHighlightClick,
}: {
  writing?: Writing;
  evidence?: { id: string; number: number; revision: number; ready: boolean };
  initialDoc: Record<string, unknown>;
  initialText: string;
  onChange: (doc: JSONContent, text: string, edits: OriginEdit[]) => void;
  placeholder?: string;
  /** Editor suggestions to mark in the prose (track-changes style). */
  highlights?: Highlight[];
  activeHighlight?: string | null;
  onHighlightClick?: (id: string) => void;
}) {
  const [review, setReview] = useState<{ anchor: SelectionRef; from: number; to: number; scroll: number }>();
  const [problem, setProblem] = useState("");
  const [marked, setMarked] = useState(false);
  const stale = !!review && (!evidence?.ready || review.anchor.revision !== evidence.revision);
  const previous = useRef(initialText);
  const hasDoc = initialDoc && (initialDoc as JSONContent).type === "doc";
  const editor = useEditor({
    immediatelyRender: false,
    extensions: [BlockIdentity, StarterKit.configure({ heading: { levels: [2, 3, 4] } }), Placeholder.configure({ placeholder }), SuggestionHighlights],
    content: hasDoc ? (initialDoc as JSONContent) : textToHtml(initialText),
    editorProps: { attributes: { class: "prose-book outline-none min-h-[60vh] pb-[30vh]", spellcheck: "true" } },
    onUpdate: ({ editor: e, transaction }) => {
      const doc = e.getJSON();
      const next = docToText(doc);
      const edits = originEdit(previous.current, next, transaction);
      previous.current = next;
      onChange(doc, next, edits);
    },
  });
  useEffect(() => {
    if (!editor || editor.isDestroyed) return;
    const items = marked && review && !stale
      ? [...(highlights ?? []), { id: "evidence", quote: review.anchor.quote }]
      : highlights ?? [];
    editor.view.dispatch(editor.state.tr.setMeta(suggestionKey, { items, active: activeHighlight }));
    if (activeHighlight) {
      editor.view.dom.querySelector(`[data-suggestion-id="${activeHighlight}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [editor, highlights, activeHighlight, marked, review, stale]);
  useEffect(() => {
    if (!editor || !onHighlightClick) return;
    const dom = editor.view.dom;
    const fn = (e: Event) => {
      const id = (e as CustomEvent<string>).detail;
      if (id !== "evidence") onHighlightClick(id);
    };
    dom.addEventListener(SUGGESTION_CLICK, fn);
    return () => dom.removeEventListener(SUGGESTION_CLICK, fn);
  }, [editor, onHighlightClick]);
  return (
    <>
      <style>{suggestionCss}</style>
      <style>{`
        .prose-book p.is-editor-empty:first-child::before { content: attr(data-placeholder); float: left; height: 0; pointer-events: none; color: var(--color-muted); }
        .prose-book h2, .prose-book h3, .prose-book h4 { font-weight: 600; margin: 1.4em 0 .5em; }
        .prose-book blockquote { border-left: 2px solid var(--color-rule-strong); padding-left: 1em; color: var(--color-body); }
        .prose-book ul { list-style: disc; padding-left: 1.4em; } .prose-book ol { list-style: decimal; padding-left: 1.4em; }
        .prose-book hr { border: 0; text-align: center; margin: 2em 0; } .prose-book hr::after { content: "* * *"; color: var(--color-muted); }
      `}</style>
      {editor && evidence && writing && <ModeSwitcher editor={editor} serialize={docToText} text={initialText} {...evidence} {...writing} />}
      {editor && evidence && <div className="sticky top-0 z-10 mb-3 bg-sheet py-1 text-[13px]">
        <button type="button" className="rounded-lg border border-rule px-3 py-1.5 font-semibold"
          onMouseDown={e => e.preventDefault()} onClick={() => {
            const { from, to } = editor.state.selection;
            const quote = editor.state.doc.textBetween(from, to, "\n\n", "\n");
            const offset = initialText.indexOf(quote);
            if (!evidence.ready) return setProblem("Wait for the chapter to save.");
            if (!quote.trim() || quote.length > 2000 || offset < 0 || initialText.lastIndexOf(quote) !== offset)
              return setProblem("Select a unique saved passage of up to 2,000 characters.");
            setProblem("");
            setMarked(false);
            const scroll = editor.view.dom.closest(".overflow-y-auto")?.scrollTop ?? 0;
            setReview({ from, to, scroll, anchor: { number: evidence.number, revision: evidence.revision,
              start: Array.from(initialText.slice(0, offset)).length, quote } });
          }}>Inspect selection</button>
        {problem && <span role="alert" className="ml-2 text-fail">{problem}</span>}
        {review && <div className="fixed right-3 bottom-3 z-40 max-h-[48vh] w-[min(94vw,25rem)] overflow-auto shadow-xl xl:top-24 xl:max-h-[78vh]">
          <EvidenceDrawer key={JSON.stringify(review.anchor)} id={evidence.id} anchor={review.anchor} stale={stale} mark={setMarked}
            close={() => {
              setReview(undefined);
              setMarked(false);
              if (stale || editor.isDestroyed) return;
              const checked = editor.state.doc;
              requestAnimationFrame(() => {
                if (editor.isDestroyed || editor.state.doc !== checked) return;
                editor.commands.setTextSelection({ from: review.from, to: review.to });
                editor.view.focus();
                const pane = editor.view.dom.closest(".overflow-y-auto");
                if (pane) pane.scrollTop = review.scroll;
              });
            }} />
        </div>}
      </div>}
      <EditorContent editor={editor} />
    </>
  );
}
