import { useEffect, type RefObject } from "react";

/** The popover's own field being typed in, if any. */
export function typedFieldIn(popover: Element | null): Element | null {
  const focused = document.activeElement;
  return popover?.contains(focused) && focused?.matches("input, textarea, [contenteditable='true']") ? focused : null;
}

/** Closes a popover when the page (or a panel under it) scrolls away from its
 * trigger. `inside` is the popover's box: scrolling its list must not
 * close it; pass an array when there is more than one popover. The phone keyboard doesn't
 * close it either: PortalPopover moves it along with its trigger. */
export function useCloseOnScroll<T extends Element>(
  active: boolean,
  inside: RefObject<T | null> | RefObject<T | null>[],
  onClose: () => void,
) {
  useEffect(() => {
    if (!active) return;

    const refList = Array.isArray(inside) ? inside : [inside];
    // the keyboard scrolls the page to the field; with a mouse a scroll is always the user's
    const isKeyboardScroll = () =>
      window.matchMedia("(pointer: coarse)").matches && refList.some((ref) => typedFieldIn(ref.current));
    // capture: scroll doesn't bubble, and what moves is usually an inner panel
    const handleScroll = (event: Event) => {
      const target = event.target as Node;
      if (refList.some((ref) => ref.current?.contains(target)) || isKeyboardScroll()) return;
      onClose();
    };
    // the keyboard changes the height only, both as it opens and as a tap outside the field hides it
    const width = window.innerWidth;
    const handleResize = () => {
      if (window.innerWidth !== width) onClose();
    };

    window.addEventListener("scroll", handleScroll, true);
    window.addEventListener("resize", handleResize);
    return () => {
      window.removeEventListener("scroll", handleScroll, true);
      window.removeEventListener("resize", handleResize);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- inside/onClose are stable across renders
  }, [active]);
}
