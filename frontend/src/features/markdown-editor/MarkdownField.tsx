import { Bold, Heading2, Italic, Link, List, ListOrdered, Quote, Table } from "lucide-react";
import { forwardRef, useImperativeHandle, useRef } from "react";
import type { ComponentType, ReactNode } from "react";

import { UrlPopoverButton } from "@features/dialog-canvas-editor/UrlPopoverButton";
import { TEXT_TOOLBAR_CLASS, TEXT_TOOLBAR_DIVIDER_CLASS } from "@shared/ui/classes";
import { IconButton } from "@shared/ui/IconButton";

interface MarkdownFormat {
  key: string;
  icon: ComponentType<{ className?: string }>;
  mark: string;
}

// what Telegram's rich messages and the cabinet's react-markdown (CommonMark, no GFM) both draw
const INLINE: MarkdownFormat[] = [
  { key: "bold", icon: Bold, mark: "**" },
  { key: "italic", icon: Italic, mark: "*" },
];
const BLOCKS: MarkdownFormat[] = [
  { key: "heading", icon: Heading2, mark: "## " },
  { key: "list", icon: List, mark: "- " },
  { key: "ordered", icon: ListOrdered, mark: "1. " },
  { key: "quote", icon: Quote, mark: "> " },
];
const TABLE = "\n\n|  |  |\n|---|---|\n|  |  |\n\n";
const URL_RE = /^https?:\/\/\S+$/;

export interface MarkdownFieldHandle {
  /** Puts markup in place of the selection, the caret after it. */
  insert: (markup: string) => void;
}

interface MarkdownFieldProps {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  length: number;
  limit: number;
  rows?: number;
  disabled: boolean;
  /** a table button: GFM, so only where the text goes to Telegram alone */
  table?: boolean;
  /** more toolbar buttons, after the formatting ones */
  tools?: ReactNode;
}

/** A Markdown textarea: a toolbar over the field, the length in its corner. */
export const MarkdownField = forwardRef<MarkdownFieldHandle, MarkdownFieldProps>(function MarkdownField(
  { id, value, onChange, length, limit, rows = 16, disabled, table = false, tools },
  ref,
) {
  const fieldRef = useRef<HTMLTextAreaElement>(null);

  // edits go through onChange, then the caret goes back over what was marked
  const apply = (next: string, start: number, end: number) => {
    onChange(next);
    requestAnimationFrame(() => {
      fieldRef.current?.focus();
      fieldRef.current?.setSelectionRange(start, end);
    });
  };
  const wrap = (open: string, close: string) => {
    const field = fieldRef.current;
    if (!field) return;
    const { selectionStart: start, selectionEnd: end } = field;
    apply(value.slice(0, start) + open + value.slice(start, end) + close + value.slice(end), start + open.length, end + open.length);
  };
  // a block mark on every line the selection touches
  const prefixLines = (mark: string) => {
    const field = fieldRef.current;
    if (!field) return;
    const lineStart = value.lastIndexOf("\n", field.selectionStart - 1) + 1;
    const lines = value.slice(lineStart, field.selectionEnd).split("\n");
    const marked = lines.map((line, index) => (mark === "1. " ? `${index + 1}. ` : mark) + line).join("\n");
    apply(value.slice(0, lineStart) + marked + value.slice(field.selectionEnd), lineStart, lineStart + marked.length);
  };
  const insert = (markup: string) => {
    const field = fieldRef.current;
    if (!field) return;
    const caret = field.selectionStart + markup.length;
    apply(value.slice(0, field.selectionStart) + markup + value.slice(field.selectionEnd), caret, caret);
  };
  useImperativeHandle(ref, () => ({ insert }));

  const tool = (key: string, Icon: MarkdownFormat["icon"], onClick: () => void) => (
    <IconButton
      key={key}
      size="7"
      disabled={disabled}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
    >
      <Icon className="size-4" />
    </IconButton>
  );

  return (
    <div className="glass-well relative overflow-hidden rounded-[18px] ring-inset focus-within:ring-1 focus-within:ring-primary">
      <div className={TEXT_TOOLBAR_CLASS}>
        {INLINE.map((format) => tool(format.key, format.icon, () => wrap(format.mark, format.mark)))}
        <UrlPopoverButton
          icon={Link}
          pattern={URL_RE}
          disabled={disabled}
          onInsert={(url) => wrap("[", `](${url})`)}
        />
        <span className={TEXT_TOOLBAR_DIVIDER_CLASS} />
        {BLOCKS.map((format) => tool(format.key, format.icon, () => prefixLines(format.mark)))}
        {table && tool("table", Table, () => insert(TABLE))}
        {tools && (
          <>
            <span className={TEXT_TOOLBAR_DIVIDER_CLASS} />
            {tools}
          </>
        )}
      </div>
      <textarea
        ref={fieldRef}
        id={id}
        rows={rows}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="block w-full resize-none bg-transparent px-3.5 pb-10 pt-3 text-sm leading-relaxed text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed"
      />
      <span
        className={`glass-control pointer-events-none absolute bottom-3 right-3 rounded-full px-2 py-0.5 text-xs tabular-nums ${
          length > limit ? "text-error" : "text-muted-foreground"
        }`}
      >
        {length} / {limit}
      </span>
    </div>
  );
});
