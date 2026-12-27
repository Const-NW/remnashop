import { useRef } from "react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { BROADCAST_VARIABLES } from "@entities/broadcasts/api";
import type { BroadcastTextFormat } from "@entities/broadcasts/api";
import { MAX_CAPTION_LENGTH, MAX_RICH_TEXT_LENGTH, MAX_TEXT_LENGTH, sentTextLength } from "@entities/dialogs/api";
import { EmojiPicker } from "@entities/emoji-packs/EmojiPicker";
import type { PickedEmoji } from "@entities/emoji-packs/EmojiPicker";
import { FormatToolbar } from "@features/dialog-canvas-editor/FormatToolbar";
import { RichTextField } from "@features/dialog-canvas-editor/RichTextField";
import type { RichTextFieldHandle } from "@features/dialog-canvas-editor/RichTextField";
import { VariablePicker } from "@features/dialog-canvas-editor/VariablePicker";
import { MarkdownField } from "@features/markdown-editor/MarkdownField";
import type { MarkdownFieldHandle } from "@features/markdown-editor/MarkdownField";

import { setText } from "@pages/broadcasts/editor/form";
import type { EditorForm } from "@pages/broadcasts/editor/form";
import { LocaleTabs } from "@pages/broadcasts/editor/LocaleTabs";
import { allValues } from "@shared/lib/all-values";
import { TEXT_TOOLBAR_CLASS, TEXT_TOOLBAR_DIVIDER_CLASS } from "@shared/ui/classes";
import { PillTabs } from "@shared/ui/PillTabs";

const TEXT_FORMATS = allValues<BroadcastTextFormat>()(["HTML", "MARKDOWN"]);

const formatVariable = (name: string) => `{ $${name} }`;

interface ContentEditorProps {
  form: EditorForm;
  onChange: (form: EditorForm) => void;
  activeLocale: string;
  onLocaleChange: (locale: string) => void;
  /** the bot's active locales, the ones a text can be added for */
  botLocales: string[];
  hasMedia: boolean;
  savedFormat: BroadcastTextFormat;
  disabled: boolean;
  /** the media block, under the text */
  children: ReactNode;
}

export function ContentEditor({
  form,
  onChange,
  activeLocale,
  onLocaleChange,
  botLocales,
  hasMedia,
  savedFormat,
  disabled,
  children,
}: ContentEditorProps) {
  const { t } = useTranslation();
  const fieldRef = useRef<RichTextFieldHandle>(null);
  const markdownRef = useRef<MarkdownFieldHandle>(null);
  const needsMarkupCheck =
    form.text_format !== savedFormat && Object.values(form.contents).some((content) => content.text.trim());
  const isRich = form.text_format === "MARKDOWN";
  const text = form.contents[activeLocale]?.text ?? "";
  const length = sentTextLength(text);
  const limit = hasMedia ? MAX_CAPTION_LENGTH : MAX_TEXT_LENGTH;

  const insert = (markup: string) => (isRich ? markdownRef : fieldRef).current?.insert(markup);
  const pickEmoji = (picked: PickedEmoji) =>
    insert("glyph" in picked ? picked.glyph : `[${picked.fallback}](emoji:${picked.customEmojiId})`);
  const pickers = (
    <>
      <VariablePicker
        variables={BROADCAST_VARIABLES}
        format={formatVariable}
        onPick={insert}
        disabled={disabled}
      />
      <EmojiPicker current={null} disabled={disabled} onPick={pickEmoji} onClear={() => undefined} />
    </>
  );

  return (
    // a body only: the page's content card (one Section for Telegram and email) frames it
    <div className="mt-4 flex flex-col gap-3">
      <LocaleTabs
        form={form}
        onChange={onChange}
        activeLocale={activeLocale}
        onLocaleChange={onLocaleChange}
        botLocales={botLocales}
        disabled={disabled}
      />

      <div className="flex flex-col items-start gap-2">
        <div className="w-fit max-w-full">
          <PillTabs
            items={TEXT_FORMATS.map((format) => ({ key: format, label: t(`broadcasts.editor.format.option.${format}`) }))}
            activeKey={form.text_format}
            onSelect={(text_format) => onChange({ ...form, text_format })}
            disabled={disabled}
          />
        </div>
        <p className="text-xs text-muted-foreground">
          {t(`broadcasts.editor.format.hint.${form.text_format}`)}
          {needsMarkupCheck && ` ${t("broadcasts.editor.format.switchHint")}`}
        </p>
      </div>

      {isRich ? (
        <MarkdownField
          ref={markdownRef}
          value={text}
          onChange={(value) => onChange(setText(form, activeLocale, value))}
          length={length}
          limit={MAX_RICH_TEXT_LENGTH}
          disabled={disabled}
          table
          tools={pickers}
        />
      ) : (
      <div className="glass-well relative overflow-hidden rounded-[18px] ring-inset focus-within:ring-1 focus-within:ring-primary">
        <div className={TEXT_TOOLBAR_CLASS}>
          <FormatToolbar fieldRef={fieldRef} disabled={disabled} />
          <span className={TEXT_TOOLBAR_DIVIDER_CLASS} />
          {pickers}
        </div>
        <RichTextField
          ref={fieldRef}
          value={text}
          disabled={disabled}
          onChange={(value) => onChange(setText(form, activeLocale, value))}
          className="min-h-48 w-full px-3.5 pb-10 pt-3 text-sm leading-relaxed text-foreground outline-none"
        />
        {/* the length in the field's corner, as the glass TextArea's */}
        <span
          className={`glass-control pointer-events-none absolute bottom-3 right-3 rounded-full px-2 py-0.5 text-xs tabular-nums ${
            length > limit ? "text-error" : "text-muted-foreground"
          }`}
        >
          {`${length} / ${limit}`}
          {hasMedia && ` · ${t("broadcasts.editor.withMedia")}`}
        </span>
      </div>
      )}

      {children}
    </div>
  );
}
