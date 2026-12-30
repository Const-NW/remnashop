import { UserCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { listAdLinks } from "@entities/advertising/api";
import type { AudienceFilters } from "@entities/audience/api";
import { AudienceFilterRows } from "@entities/audience/AudienceFilterRows";
import { filterParts } from "@entities/audience/display";
import type { Plan } from "@entities/plans/api";
import { listActiveLocales } from "@entities/translations/api";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { GLASS_PLATE_CLASS } from "@shared/ui/classes";
import { Row } from "@shared/ui/glass/Row";
import { SectionRows } from "@shared/ui/glass/Section";

const PICKER_PAGE_SIZE = 100;

interface PromocodeAudienceFieldProps {
  value: AudienceFilters;
  onChange: (value: AudienceFilters) => void;
  plans: Plan[];
}

/** Who may use the code beyond its availability: the broadcast filters, folded under one row. */
export function PromocodeAudienceField({ value, onChange, plans }: PromocodeAudienceFieldProps) {
  const { t } = useTranslation();
  const [isOpen, setIsOpen] = useState(false);
  // without the permission to list ad links the source filter offers only "invited"
  const [adLinksState] = useAsyncResource((signal) => listAdLinks({ pageSize: PICKER_PAGE_SIZE }, signal));
  const [localesState] = useAsyncResource(listActiveLocales);
  const parts = filterParts(value, t, plans);

  return (
    <div className={GLASS_PLATE_CLASS}>
      <Row
        icon={UserCheck}
        label={t("promocodes.limits.audienceLabel")}
        description={parts.length > 0 ? parts.join(", ") : t("promocodes.limits.audienceNone")}
        expanded={isOpen}
        onClick={() => setIsOpen(!isOpen)}
        panel={
          <>
            <p className="text-xs text-muted-foreground">{t("promocodes.limits.audienceHint")}</p>
            <div className="-mx-3.5">
              <SectionRows flush>
                <AudienceFilterRows
                  audience={value}
                  onChange={onChange}
                  plans={plans}
                  adLinks={adLinksState.kind === "ready" ? adLinksState.data.items : []}
                  botLocales={localesState.kind === "ready" ? localesState.data.active : []}
                />
              </SectionRows>
            </div>
          </>
        }
      />
    </div>
  );
}
