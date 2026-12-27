import { useId } from "react";
import { useTranslation } from "react-i18next";

import { TITLE_LIMIT, textLength, type TextDraft } from "@features/legal-documents-editor/legal-drafts";
import { MarkdownField } from "@features/markdown-editor/MarkdownField";
import { formatDate } from "@shared/lib/relative-time";
import { Field } from "@shared/ui/glass/Field";
import { Input } from "@shared/ui/glass/Input";

interface Props {
  value: TextDraft;
  onChange: (value: TextDraft) => void;
  lastReacceptanceAt: string | null;
  canSet: boolean;
  limit: number;
}

export function LegalTextEditor({
  value,
  onChange,
  lastReacceptanceAt,
  canSet,
  limit,
}: Props) {
  const { t, i18n } = useTranslation();
  const { title, body } = value;
  const length = textLength(value);

  const id = useId();

  return (
    <div className="flex flex-col gap-4">
      <Field label={t("settings.legal.titleLabel")} htmlFor={`${id}-title`} required>
        <Input
          id={`${id}-title`}
          value={title}
          maxLength={TITLE_LIMIT}
          disabled={!canSet}
          onChange={(event) => onChange({ ...value, title: event.target.value })}
        />
      </Field>
      <Field
        label={t("settings.legal.bodyLabel")}
        htmlFor={`${id}-body`}
        required
        hint={t("settings.legal.bodyHint", { limit })}
      >
        <MarkdownField
          id={`${id}-body`}
          value={body}
          disabled={!canSet}
          length={length}
          limit={limit}
          onChange={(next) => onChange({ ...value, body: next })}
        />
      </Field>
      {lastReacceptanceAt && (
        <span className="text-xs text-muted-foreground">
          {t("settings.legal.lastReaccept", { date: formatDate(lastReacceptanceAt, i18n.language) })}
        </span>
      )}
    </div>
  );
}
