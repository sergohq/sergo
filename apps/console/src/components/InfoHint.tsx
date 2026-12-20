import { useState } from "react";
import { Stack, Text, Tooltip } from "@mantine/core";
import { IconInfoCircle } from "@tabler/icons-react";

/**
 * The explanation of a label, one hover or tap away.
 *
 * A hint rather than a line of body text: these rows are read for their values,
 * and the explanation is wanted the first few times and never again. Kept
 * controlled so a click opens it too — hover alone would leave touch and the
 * "I want to read this without holding the mouse still" case out.
 */
export function InfoHint({ what, lines, position = "left" }: {
  what: string; lines: string[]; position?: "left" | "top";
}) {
  const [opened, setOpened] = useState(false);
  return (
    <Tooltip
      opened={opened} withArrow multiline w={280}
      // Sideways by default: these hints sit in rows, and a tooltip over the
      // row above hides the value someone is comparing it with. Form labels
      // pass "top" instead — sideways would cover the field's own input.
      // Floating-ui flips it when that side has no room.
      position={position}
      label={
        <Stack gap={2}>
          {lines.map((l, i) => <Text key={i} size="xs" lh={1.45}>{l}</Text>)}
        </Stack>
      }
    >
      <span
        className="info-hint" tabIndex={0} role="button"
        aria-label={`What ${what} means`}
        onMouseEnter={() => setOpened(true)}
        onMouseLeave={() => setOpened(false)}
        onFocus={() => setOpened(true)}
        onBlur={() => setOpened(false)}
        // Click opens, never closes. A trackpad hover has usually opened it
        // already, and a click that hides what you were reaching for is the one
        // outcome worth ruling out. Leaving, blurring or Escape closes it.
        onClick={() => setOpened(true)}
        onKeyDown={(e) => {
          if (e.key === "Escape") setOpened(false);
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpened(true); }
        }}
      >
        <IconInfoCircle size={14} stroke={1.8} />
      </span>
    </Tooltip>
  );
}
