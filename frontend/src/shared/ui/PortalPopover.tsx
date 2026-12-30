import { AnimatePresence, motion, type HTMLMotionProps } from "motion/react";
import { useEffect, useLayoutEffect, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

import {
  anchorFor,
  leftAnchorFor,
  rightAnchorFor,
  type LeftPopoverAnchor,
  type PopoverAnchor,
  type RightPopoverAnchor,
} from "@shared/lib/popover-anchor";
import { typedFieldIn } from "@shared/lib/use-close-on-scroll";
import { GLASS_POPOVER_CLASS, POPOVER_CLASS, POPOVER_EDGE_CLASS } from "@shared/ui/classes";
import { FieldRequiredContext } from "@shared/ui/field-context";

interface PortalPopoverProps extends Omit<HTMLMotionProps<"div">, "ref" | "className" | "children"> {
  children?: ReactNode;
  open: boolean;
  triggerRef: RefObject<HTMLElement | null>;
  /** pass it to useClickOutside / useCloseOnScroll next to the trigger's ref */
  popoverRef: RefObject<HTMLDivElement | null>;
  /** the trigger edge the popover lines up with, keeping its own width; stretch: as wide as the trigger */
  align: "left" | "right" | "stretch";
  /** opens upward when this much room is missing below the trigger */
  maxHeight: number;
  /** Extra space beyond the standard 8px gap from the trigger. */
  extraGap?: number;
  /** size and padding only (w-80 p-1.5...) */
  className: string;
  /** no backdrop blur: for content that repaints every frame (animated emoji), which a blur re-renders */
  solid?: boolean;
  /** the glass design's material (the header's capsule menus) */
  glass?: boolean;
  /** false: no click-catching layer under the open popover, for one that stays open while its trigger is used (a search
   * field) or opens on hover (the layer would take the pointer off the trigger and close it) */
  modal?: boolean;
}

// glass-dialog's edge and shadow on an opaque fill, no blur
const SOLID_GLASS_POPOVER_CLASS =
  "rounded-popover bg-popover shadow-[inset_0_1px_0_color-mix(in_srgb,var(--color-tint)_20%,transparent),inset_0_0_0_1px_color-mix(in_srgb,var(--color-tint)_12%,transparent),0_0_0_1px_rgb(0_0_0/0.35),0_40px_80px_-24px_rgb(0_0_0/0.7)]";
const SOLID_POPOVER_CLASS = `${POPOVER_EDGE_CLASS} bg-popover`;
const VIEWPORT_MARGIN = 8;

function anchorWith(align: PortalPopoverProps["align"], trigger: DOMRect, maxHeight: number) {
  if (align === "stretch") return anchorFor(trigger, maxHeight);
  return align === "right" ? rightAnchorFor(trigger, maxHeight) : leftAnchorFor(trigger, maxHeight);
}

// Portalled to the body: rendered in place, the dashboard panel's
// backdrop-filter becomes the popover's backdrop root, and its glass stops
// blurring anything behind the panel.
// measured on open; when the trigger moves, useCloseOnScroll closes it, or it follows (the phone keyboard).
export function PortalPopover({
  open,
  triggerRef,
  popoverRef,
  align,
  maxHeight,
  extraGap = 0,
  className,
  solid = false,
  glass = false,
  modal = true,
  style,
  children,
  ...motionProps
}: PortalPopoverProps) {
  const [anchor, setAnchor] = useState<PopoverAnchor | LeftPopoverAnchor | RightPopoverAnchor | null>(null);

  useLayoutEffect(() => {
    const trigger = open ? triggerRef.current?.getBoundingClientRect() : undefined;
    if (trigger) {
      const next = anchorWith(align, trigger, maxHeight + extraGap);
      setAnchor("top" in next ? { ...next, top: next.top + extraGap } : { ...next, bottom: next.bottom + extraGap });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- measured once per open
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const follow = (event: Event) => {
      const popover = popoverRef.current;
      const trigger = triggerRef.current?.getBoundingClientRect();
      if (!popover || !trigger) return;
      const field = typedFieldIn(popover);
      if (event.type === "scroll" && !field) return;
      const next = anchorWith(align, trigger, maxHeight + extraGap);
      const height = popover.offsetHeight;
      const wanted = "top" in next ? next.top + extraGap : window.innerHeight - next.bottom - extraGap - height;
      let top = wanted;
      if (field) {
        // above the keyboard; a popover taller than what's left shows at least the field
        const floor = window.innerHeight - VIEWPORT_MARGIN;
        const fieldBottom = field.getBoundingClientRect().bottom - popover.getBoundingClientRect().top;
        top = Math.min(Math.max(VIEWPORT_MARGIN, Math.min(wanted, floor - height)), floor - fieldBottom);
      }
      setAnchor({ ...next, bottom: undefined, top });
    };
    window.addEventListener("resize", follow);
    window.addEventListener("scroll", follow, true);
    return () => {
      window.removeEventListener("resize", follow);
      window.removeEventListener("scroll", follow, true);
    };
  }, [open, align, maxHeight, extraGap, triggerRef, popoverRef]);

  return createPortal(
    <>
      {/* a click outside only closes the popover, nothing behind it reacts; same z, earlier in the DOM: under it */}
      {modal && open && <div className="fixed inset-0 z-60" />}
      <AnimatePresence>
        {open && anchor && (
          <motion.div
            ref={popoverRef}
            {...motionProps}
            style={{
              transformOrigin: `${"top" in anchor ? "top" : "bottom"} ${align === "stretch" ? "center" : align}`,
              ...anchor,
              ...style,
            }}
            // above Modal's z-50, so a popover opened inside a dialog draws over it
            className={`${solid ? (glass ? SOLID_GLASS_POPOVER_CLASS : SOLID_POPOVER_CLASS) : glass ? GLASS_POPOVER_CLASS : POPOVER_CLASS} fixed z-60 ${className}`}
          >
            {/* a popover opened from a required Field has fields of its own */}
            <FieldRequiredContext.Provider value={false}>{children}</FieldRequiredContext.Provider>
          </motion.div>
        )}
      </AnimatePresence>
    </>,
    document.body,
  );
}
