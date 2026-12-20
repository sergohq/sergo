import { Table } from "@mantine/core";

/** A header cell without sorting, styled like the sortable headers in Drive. */
/** A header cell without sorting, styled like the sortable headers in Drive. */
export function PlainTh({ label, w, className }: { label: string; w?: number; className?: string }) {
  return (
    <Table.Th style={w ? { width: w } : undefined} className={className}>
      <span className="th-sort" style={{ cursor: "default" }}>{label}</span>
    </Table.Th>
  );
}
