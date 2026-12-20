import { useEffect, useRef, useState } from "react";
import type { Action } from "../../components/ActionMenu";
import type { RowBind } from "./DriveList";

/** One row of the list. Folders and documents share one list, so selection, ranges and keyboard
 *  handling all work on this. */
export type RowRef = { kind: "doc" | "folder"; id: string };

const rowKey = (r: RowRef) => `${r.kind}:${r.id}`;
const REFOCUS_MS = 3000;

/**
 * Selection in the list, by Drive's rules: a plain click replaces the selection, the checkbox
 * and ⌘ or ⇧ add to it. Enter opens, Space checks, ↑↓ move and select. Tab stops in the list
 * only once (roving tabindex).
 *
 * rows is what the current page shows (folders first): range selection and arrows follow that
 * order.
 */
export function useRowSelection({ rows, onOpen, onContextMenu }: {
  rows: RowRef[];
  onOpen: (r: RowRef) => void;
  onContextMenu: (at: { x: number; y: number }, actions: Action[]) => void;
}) {
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [checkedFolders, setCheckedFolders] = useState<Set<string>>(new Set());
  const [activeRow, setActiveRow] = useState<string | null>(null);
  const anchor = useRef<RowRef | null>(null);
  const rowEls = useRef(new Map<string, HTMLTableRowElement>());
  // Opening a folder with Enter removes that row, and focus drops to body: move it to the
  // first row of the new list so the keyboard keeps working. Subfolder rows arrive first and
  // documents after, redrawing the table, so for a moment (REFOCUS_MS) repeat this every time
  // focus drops.
  const refocus = useRef(0);

  const rowAt = (r: RowRef) => rows.findIndex((x) => x.kind === r.kind && x.id === r.id);
  const isSelected = (r: RowRef) => (r.kind === "doc" ? checked : checkedFolders).has(r.id);
  const count = checked.size + checkedFolders.size;

  function clear() { setChecked(new Set()); setCheckedFolders(new Set()); }
  function selectOnly(r: RowRef) {
    setChecked(r.kind === "doc" ? new Set([r.id]) : new Set());
    setCheckedFolders(r.kind === "folder" ? new Set([r.id]) : new Set());
    anchor.current = r;
    setActiveRow(rowKey(r));
  }
  function toggle(r: RowRef) {
    const [now, apply] = r.kind === "doc"
      ? ([checked, setChecked] as const) : ([checkedFolders, setCheckedFolders] as const);
    const next = new Set(now);
    if (next.has(r.id)) next.delete(r.id); else next.add(r.id);
    apply(next);
    anchor.current = r;
    setActiveRow(rowKey(r));
  }
  function selectRange(to: RowRef) {
    const a = anchor.current ? rowAt(anchor.current) : -1;
    const b = rowAt(to);
    if (a < 0 || b < 0) return selectOnly(to);
    const span = rows.slice(Math.min(a, b), Math.max(a, b) + 1);
    setChecked(new Set(span.filter((r) => r.kind === "doc").map((r) => r.id)));
    setCheckedFolders(new Set(span.filter((r) => r.kind === "folder").map((r) => r.id)));
    setActiveRow(rowKey(to));
  }
  function selectAll(on: boolean) {
    if (!on) return clear();
    setChecked(new Set(rows.filter((r) => r.kind === "doc").map((r) => r.id)));
    setCheckedFolders(new Set(rows.filter((r) => r.kind === "folder").map((r) => r.id)));
  }
  /** The row a menu was opened on. On a selected row the menu applies to the whole selection,
   *  otherwise only that row gets selected. */
  const focus = (r: RowRef) => { if (!isSelected(r)) selectOnly(r); };
  /** Selects and scrolls into view (?select=, a newly created folder). */
  function reveal(r: RowRef) {
    selectOnly(r);
    setTimeout(() => rowEls.current.get(rowKey(r))?.scrollIntoView({ block: "nearest" }), 0);
  }

  function onRowClick(e: React.MouseEvent, r: RowRef) {
    if ((e.target as HTMLElement).closest("input,button")) return;
    if (e.shiftKey) selectRange(r);
    else if (e.metaKey || e.ctrlKey) toggle(r);
    else selectOnly(r);
  }
  function onRowKey(e: React.KeyboardEvent<HTMLTableRowElement>, r: RowRef) {
    const t = e.target as HTMLElement;
    if (t !== e.currentTarget && t.closest("input,button,a")) return;
    if (e.key === "Enter") { e.preventDefault(); refocus.current = Date.now(); onOpen(r); return; }
    if (e.key === " ") { e.preventDefault(); toggle(r); return; }
    if (e.key === "Escape") { clear(); return; }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const next = rows[rowAt(r) + (e.key === "ArrowDown" ? 1 : -1)];
    if (!next) return;
    if (e.shiftKey) selectRange(next); else selectOnly(next);
    rowEls.current.get(rowKey(next))?.focus();
  }

  const tabRow = activeRow && rows.some((r) => rowKey(r) === activeRow)
    ? activeRow : rows.length ? rowKey(rows[0]) : null;

  useEffect(() => {
    if (Date.now() - refocus.current > REFOCUS_MS || !tabRow || document.activeElement !== document.body) return;
    rowEls.current.get(tabRow)?.focus();
  }, [rows, tabRow]);

  /** What to attach to one row. actions is computed at right-click time, since the selection
   *  may have changed. */
  const bind = (r: RowRef, label: string, actions: () => Action[]): RowBind => ({
    tabIndex: tabRow === rowKey(r) ? 0 : -1,
    "aria-selected": isSelected(r),
    "aria-label": label,
    ref: (el: HTMLTableRowElement | null) => {
      if (el) rowEls.current.set(rowKey(r), el); else rowEls.current.delete(rowKey(r));
    },
    onClick: (e: React.MouseEvent) => onRowClick(e, r),
    onDoubleClick: () => onOpen(r),
    onKeyDown: (e: React.KeyboardEvent<HTMLTableRowElement>) => onRowKey(e, r),
    onContextMenu: (e: React.MouseEvent) => {
      e.preventDefault();
      focus(r);
      onContextMenu({ x: e.clientX, y: e.clientY }, actions());
    },
  });

  return {
    checked, setChecked, checkedFolders, count, isSelected,
    clear, selectOnly, toggle, selectAll, focus, reveal, bind,
  };
}
