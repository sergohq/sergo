import { Tooltip } from "@mantine/core";
import { relative, dateTime } from "../lib/format";

/**
 * How long ago, with the exact moment one hover away. "Last used" is read to
 * answer *how stale is this* — an absolute timestamp makes the reader do the
 * subtraction themselves.
 */
export function TimeAgo({ iso, never = "Never" }: { iso: string | null; never?: string }) {
  if (!iso) return <>{never}</>;
  // An app tooltip instead of the browser's title, so it looks like and appears as fast as the
  // status badges in lists.
  return (
    <Tooltip label={dateTime(iso)} withArrow>
      <span>{relative(iso)}</span>
    </Tooltip>
  );
}
