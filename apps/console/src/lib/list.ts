import type { MouseEvent } from "react";

/**
 * A click handler for a list's scroll area that runs `clear` only when the click lands on empty
 * space: not on a row, and not on a control in or around the rows. The screens with a list and a
 * details pane use it to drop the selection, so the pane goes back to what it shows for nothing
 * selected.
 */
export function onEmptySpace(clear: () => void) {
  return (e: MouseEvent<HTMLElement>) => {
    if (!(e.target as HTMLElement).closest("tr.drive-row, button, a, input")) clear();
  };
}
