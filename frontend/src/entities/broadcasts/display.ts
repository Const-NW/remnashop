import type { ParseKeys, TFunction } from "i18next";

import { filterParts } from "@entities/audience/display";
import { RECALL_REPEAT_AFTER_MS, RECALL_WINDOW_MS } from "@entities/broadcasts/api";
import type {
  Broadcast,
  BroadcastInput,
  BroadcastAudience,
  BroadcastRecipientStatus,
  BroadcastStatus,
} from "@entities/broadcasts/api";
import { PREMIUM_EMOJI_RE } from "@entities/dialogs/api";
import type { BadgeTone } from "@shared/ui/Badge";

export const BROADCAST_STATUS_TONE: Record<BroadcastStatus, BadgeTone> = {
  DRAFT: "neutral",
  SCHEDULED: "violet",
  SENDING: "accent",
  COMPLETED: "success",
  CANCELED: "warning",
  FAILED: "error",
};

export const RECIPIENT_STATUS_TONE: Record<BroadcastRecipientStatus, BadgeTone> = {
  PENDING: "neutral",
  SENT: "success",
  FAILED: "error",
  BLOCKED: "warning",
  CANCELED: "warning",
  RECALLED: "violet",
};

const TITLE_MAX_LENGTH = 80;

function plainText(html: string): string {
  return html
    .replace(PREMIUM_EMOJI_RE, "$1")
    .replace(/<[^>]*>/g, "")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, "&");
}

// only what a one-line title needs, not a Markdown parser
function plainMarkdown(text: string): string {
  return text
    .replace(PREMIUM_EMOJI_RE, "$1")
    .replace(/<[^>]*>/g, "")
    .replace(/^\s*(?:```|~~~).*$/gm, "")
    .replace(/^\s*[-*_|:\s]+$/gm, "")
    .replace(/^\s*(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+\.\s+)+/gm, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\*+|~~|`+|\|\||==/g, "")
    .replace(/^\s*\||\|\s*$/gm, "");
}

export function broadcastTitle(
  b: Pick<BroadcastInput, "title" | "text_format" | "contents" | "default_locale">,
  fallback: string,
): string {
  if (b.title) return b.title;
  const text = b.contents[b.default_locale]?.text ?? "";
  const line = (b.text_format === "MARKDOWN" ? plainMarkdown(text) : plainText(text))
    .split("\n")
    .map((part) => part.trim())
    .find(Boolean);
  if (!line) return fallback;
  return line.length > TITLE_MAX_LENGTH ? `${line.slice(0, TITLE_MAX_LENGTH - 1)}…` : line;
}

export function broadcastMeta(b: Broadcast, t: TFunction): string {
  const parts = [Object.keys(b.contents).map((locale) => locale.toUpperCase()).join(", ")];
  if (b.media_type) parts.push(t(`broadcasts.media.${b.media_type}` as ParseKeys));
  if (b.promocode_id !== null) parts.push(t("broadcasts.meta.promocode"));
  if (b.post_to_channel) parts.push(t("broadcasts.meta.channel"));
  return parts.join(" · ");
}

/** Each audience filter set, in words; empty for everyone. */
export function audienceParts(
  a: BroadcastAudience,
  t: TFunction,
  plans: { id: number; name: string }[],
): string[] {
  const parts = filterParts(a, t, plans);
  return a.user_ids.length ? [t("broadcasts.audience.users", { count: a.user_ids.length }), ...parts] : parts;
}

export function audienceSummary(
  a: BroadcastAudience,
  t: TFunction,
  plans: { id: number; name: string }[],
): string {
  const parts = audienceParts(a, t, plans);
  return parts.length ? parts.join(", ") : t("broadcasts.audience.all");
}

export function processedCount(b: Broadcast): number {
  return b.sent_count + b.failed_count + b.blocked_count + b.recalled_count;
}

export function isEditable(b: Broadcast): boolean {
  return (b.status === "DRAFT" || b.status === "SCHEDULED") && !b.started_at;
}

export function isRecallRunning(b: Broadcast, now: number): boolean {
  return !!b.recall_requested_at && now - new Date(b.recall_requested_at).getTime() < RECALL_REPEAT_AFTER_MS;
}

export function canRecall(b: Broadcast, now: number): boolean {
  if (isRecallRunning(b, now)) return false;
  if (!b.started_at || now - new Date(b.started_at).getTime() >= RECALL_WINDOW_MS) return false;
  // only Telegram messages come back: an email-only broadcast has nothing to recall
  if (b.delivery === "EMAIL") return false;
  const left = b.recallable_count ?? b.sent_count;
  if (left === 0 && !b.has_channel_post) return false;
  // FAILED: messages went out before the failure, or only the emails failed
  return b.status === "SENDING" || b.status === "COMPLETED" || b.status === "CANCELED" || b.status === "FAILED";
}
