import { useTranslation } from "react-i18next";
import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";

import { PREMIUM_EMOJI_RE } from "@entities/dialogs/api";

const VARIABLE_RE = /\{\s*\$([a-z_]+)\s*\}/g;
const CODE_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~|^ {0,3}(?:```|~~~)[\s\S]*|``[^\n]*?``|`[^`\n]*`)/m;
const PUNCTUATION_RE = /[!-/:-@[-`{-~]/g;

// mirrors the backend: a value is escaped but in code, where entities stay visible; the shop's link never is
function withSamples(text: string, values: Record<string, string>): string {
  return text
    .replace(PREMIUM_EMOJI_RE, "$1")
    .split(CODE_RE)
    .map((part, index) =>
      part.replace(VARIABLE_RE, (token, name: string) => {
        if (!Object.hasOwn(values, name)) return token;
        const isRaw = index % 2 === 1 || name === "referral_link";
        return isRaw ? values[name] : values[name].replace(PUNCTUATION_RE, (char) => `&#${char.charCodeAt(0)};`);
      }),
    )
    .join("");
}

/** A Markdown text close to how Telegram's rich message shows it; raw HTML blocks are left out. */
export function RichPreview({ value, values }: { value: string; values: Record<string, string> }) {
  const { t } = useTranslation();
  return (
    <div className="[&_a]:text-sky-400 [&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-sky-400 [&_blockquote]:pl-2 [&_code]:font-mono [&_code]:text-sky-300 [&_h1]:mb-2 [&_h1]:text-lg [&_h1]:font-semibold [&_h2]:mb-2 [&_h2]:text-base [&_h2]:font-semibold [&_h3]:mb-2 [&_h3]:font-semibold [&_hr]:my-3 [&_hr]:border-tint/[0.12] [&_li]:ml-5 [&_ol]:mb-2 [&_ol]:list-decimal [&_p]:mb-2 [&_pre]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-black/20 [&_pre]:p-2 [&_td]:border [&_td]:border-tint/[0.12] [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:border-tint/[0.12] [&_th]:px-2 [&_th]:py-1 [&_ul]:mb-2 [&_ul]:list-disc">
      <Markdown
        skipHtml
        remarkPlugins={[remarkGfm]}
        // the default drops Telegram's own links
        urlTransform={(url) => (url.startsWith("tg://") ? url : defaultUrlTransform(url))}
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
          // not loaded: the preview must not call an address from the text
          img: ({ alt }) => <span className="text-muted-foreground">[{alt || t("broadcasts.media.PHOTO")}]</span>,
          table: ({ children }) => (
            <div className="my-2 overflow-x-auto">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {withSamples(value, values)}
      </Markdown>
    </div>
  );
}
