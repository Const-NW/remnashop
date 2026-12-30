import { UserCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { AudienceFilterRows } from "@entities/audience/AudienceFilterRows";
import { EMPTY_AUDIENCE } from "@entities/broadcasts/api";
import type { BroadcastAudience } from "@entities/broadcasts/api";
import type { AdLink } from "@entities/advertising/api";
import type { Plan } from "@entities/plans/api";
import type { Locale } from "@entities/translations/api";
import { listUsers } from "@entities/user/api";
import { userLabel } from "@entities/user/display";
import { normalizePositiveInt } from "@shared/lib/chip-normalizers";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { useDebouncedValue } from "@shared/lib/use-debounced-value";
import { ChipsInput } from "@shared/ui/ChipsInput";
import { DialogCard } from "@shared/ui/glass/DialogCard";
import { Field } from "@shared/ui/glass/Field";
import { Input } from "@shared/ui/glass/Input";
import { Section, SectionRows } from "@shared/ui/glass/Section";
import { PillTabs } from "@shared/ui/PillTabs";
import { UserRow } from "@shared/ui/UserRow";

export type AudienceMode = "filters" | "users";

const SEARCH_DEBOUNCE_MS = 300;
const SEARCH_LIMIT = 6;

function UserPicker({
  userIds,
  onChange,
  disabled,
}: {
  userIds: number[];
  onChange: (ids: number[]) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const search = useDebouncedValue(query, SEARCH_DEBOUNCE_MS).trim();
  const [resultsState] = useAsyncResource(
    (signal) => (search ? listUsers({ search, pageSize: SEARCH_LIMIT }, signal) : Promise.resolve(null)),
    { deps: [search] },
  );
  const results = resultsState.kind === "ready" && resultsState.data ? resultsState.data.items : [];

  // ChipsInput has no disabled state: read-only shows the ids as text
  if (disabled) {
    return (
      <Field label={t("broadcasts.editor.audience.userIds")}>
        <span className="text-sm tabular-nums text-foreground">
          {userIds.length > 0 ? userIds.map((id) => `#${id}`).join(", ") : t("common.none")}
        </span>
      </Field>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <Field label={t("broadcasts.editor.audience.search")} htmlFor="broadcast-user-search">
        <Input
          id="broadcast-user-search"
          type="search"
          value={query}
          placeholder={t("broadcasts.editor.audience.searchPlaceholder")}
          onChange={(event) => setQuery(event.target.value)}
        />
      </Field>
      {results.length > 0 && (
        <DialogCard>
          {results.map((user) => (
            <UserRow
              key={user.id}
              name={userLabel(user, user.id, t)}
              unnamed={!user.name && !user.login}
              subtitle={[`#${user.id}`, user.username ? `@${user.username}` : null].filter(Boolean).join(" · ")}
              onClick={
                userIds.includes(user.id)
                  ? undefined
                  : () => {
                      onChange([...userIds, user.id]);
                      setQuery("");
                    }
              }
            />
          ))}
        </DialogCard>
      )}
      <Field
        label={t("broadcasts.editor.audience.userIds")}
        htmlFor="broadcast-user-ids"
        hint={t("broadcasts.editor.audience.userIdsHint")}
      >
        <ChipsInput
          id="broadcast-user-ids"
          values={userIds.map(String)}
          onChange={(ids) => onChange(ids.map(Number))}
          normalize={normalizePositiveInt}
          inputMode="numeric"
          placeholder={t("broadcasts.editor.audience.userIdsPlaceholder")}
        />
      </Field>
    </div>
  );
}

interface AudienceEditorProps {
  audience: BroadcastAudience;
  onChange: (audience: BroadcastAudience) => void;
  mode: AudienceMode;
  onModeChange: (mode: AudienceMode) => void;
  plans: Plan[];
  adLinks: AdLink[];
  botLocales: Locale[];
  disabled: boolean;
}

export function AudienceEditor({
  audience,
  onChange,
  mode,
  onModeChange,
  plans,
  adLinks,
  botLocales,
  disabled,
}: AudienceEditorProps) {
  const { t } = useTranslation();

  return (
    <Section
      icon={UserCheck}
      title={t("broadcasts.editor.audience.title")}
      description={t("broadcasts.editor.audience.description")}
      aside={
        <PillTabs
          items={[
            { key: "filters" as const, label: t("broadcasts.editor.audience.byFilters") },
            { key: "users" as const, label: t("broadcasts.editor.audience.byUsers") },
          ]}
          activeKey={mode}
          disabled={disabled}
          onSelect={(next) => {
            onModeChange(next);
            onChange(next === "users" ? { ...EMPTY_AUDIENCE, user_ids: audience.user_ids } : EMPTY_AUDIENCE);
          }}
        />
      }
    >
      {mode === "users" ? (
        <div className="mt-5 flex flex-col gap-3 px-3.5 pb-2">
          <UserPicker userIds={audience.user_ids} onChange={(user_ids) => onChange({ ...audience, user_ids })} disabled={disabled} />
        </div>
      ) : (
        <SectionRows>
          <AudienceFilterRows
            audience={audience}
            onChange={onChange}
            plans={plans}
            adLinks={adLinks}
            botLocales={botLocales}
            disabled={disabled}
          />
        </SectionRows>
      )}
    </Section>
  );
}
