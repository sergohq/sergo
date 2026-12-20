import { Badge } from "@mantine/core";

/**
 * A masked key, shown the way it has to be read — character by character, `l`
 * against `1`, `O` against `0`. Hence monospace, and never uppercased: a mask
 * shouted back in caps is not the string anyone copied.
 */
export function KeyChip({ value, size = "sm" }: { value: string; size?: "xs" | "sm" }) {
  return (
    <Badge
      variant="light" color="gray" size={size} className="mono"
      fz={size === "xs" ? 10.5 : 11.5} fw={500}
    >
      {value}
    </Badge>
  );
}
