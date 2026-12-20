import { useState } from "react";
import { Link } from "react-router-dom";
import {
  ActionIcon, Badge, Button, Checkbox, Divider, Group, Menu, Table, Text, Tooltip,
} from "@mantine/core";
import {
  IconChevronRight, IconFolderFilled, IconInfoCircle, IconPlus, IconTrash,
  IconUsers, IconX,
} from "@tabler/icons-react";
import { date as formatDate, bytes } from "../../lib/format";
import { FileIcon } from "../../components/FileIcon";
import { ScreenState } from "../../components/ScreenState";
import { TimeAgo } from "../../components/TimeAgo";
import type { Doc, Folder, Manager, TrashItem } from "../../api/types";
import { type Action, ActionMenuItems, RowMenu, ToolbarIcon } from "../../components/ActionMenu";
import { type DriveStatus, STATUS, isBusy, statusNote } from "../../lib/status";

export type SortKey = "name" | "status" | "uploaded_at";
export type Sort = { key: SortKey; dir: 1 | -1 };

export function SortTh({ label, k, sort, onSort, w, className }: {
  label: string; k: SortKey; sort: Sort; onSort: (k: SortKey) => void; w?: number; className?: string;
}) {
  return (
    <Table.Th style={w ? { width: w } : undefined} className={className}>
      <button className="th-sort" onClick={() => onSort(k)}>
        {label}
        {sort.key === k && <span className="th-sort-dir">{sort.dir === 1 ? "▲" : "▼"}</span>}
      </button>
    </Table.Th>
  );
}

/**
 * Whether sharing starts here: a manager other than me is assigned directly to this item.
 * Inherited managers do not count: a mark on every row inside a shared folder would hide where
 * the sharing started. The same test applies to files that have managers.
 */
export function sharedHere(managers: Manager[], me: string | undefined): boolean {
  return managers.some((m) => !m.inherited_from && m.username !== me);
}

/** Shared mark next to the name. The details pane says who manages it. */
export function SharedMark() {
  return (
    <Tooltip label="Shared — someone else also manages this" withArrow>
      <IconUsers size={15} stroke={1.7} className="shared-mark" aria-label="Shared" />
    </Tooltip>
  );
}

/** One breadcrumb entry (the current place excluded): a folder, or a view like "Shared with me" */
export interface Crumb { key: string; label: string; go: () => void }

/**
 * List header. The current place is the title; inside a subfolder the ancestor path sits on a
 * small line above it. With the path on the title line, deep folders overflowed and the header
 * broke into up to three lines. The path line truncates from the ancestors when it overflows,
 * so the header is at most two lines. Once anything is selected, the selection toolbar takes
 * its place. New and the details pane toggle ⓘ sit on the right and stay during selection.
 */
export function ListHead({ path, title, folder, selectionCount, onClear, toolbar, newActions,
  detailsOpen, onToggleDetails }: {
  path: Crumb[];
  title: string;
  folder: Folder | undefined;
  selectionCount: number;
  onClear: () => void;
  toolbar: Action[];
  /** null draws no New: views with nowhere to create things (Trash, Shared with me) */
  newActions: Action[] | null;
  detailsOpen: boolean;
  onToggleDetails: () => void;
}) {
  return (
    <div className="list-head">
      {selectionCount > 0 ? (
        <Group gap={4} wrap="nowrap" className="sel-bar">
          <ActionIcon variant="subtle" color="gray" radius="xl" size="lg" aria-label="Clear selection"
            onClick={onClear}>
            <IconX size={18} stroke={1.8} />
          </ActionIcon>
          <Text size="sm" fw={500} mr={8} style={{ whiteSpace: "nowrap" }}>{selectionCount} selected</Text>
          {toolbar.flatMap((a, i) => [
            ...(a.divide && i > 0 ? [<Divider key={`${a.key}-div`} orientation="vertical" my={6} />] : []),
            <ToolbarIcon key={a.key} action={a} />,
          ])}
        </Group>
      ) : (
        <div className="head-titles">
          {path.length > 0 && (
            <nav className="crumbs" aria-label="Breadcrumb">
              {/* A trailing › too, so the title below reads as the next entry */}
              {path.map((c) => (
                <span key={c.key} className="crumb">
                  <a onClick={c.go}>{c.label}</a>
                  <IconChevronRight size={12} stroke={2} className="sep" />
                </span>
              ))}
            </nav>
          )}
          <div className="head-title-row">
            <h1 className="list-title">{title}</h1>
            {folder?.synced && (
              <Badge size="sm" variant="light" color="gray" className="crumb-badge"
                title="Structure is owned by the source — it can't be changed here">
                Synced
              </Badge>
            )}
          </div>
        </div>
      )}
      <div style={{ flex: 1 }} />
      {newActions && (
        <Menu position="bottom-end" width={240} shadow="md">
          <Menu.Target>
            <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button">
              New
            </Button>
          </Menu.Target>
          <Menu.Dropdown><ActionMenuItems actions={newActions} /></Menu.Dropdown>
        </Menu>
      )}
      <Tooltip label={detailsOpen ? "Hide details" : "Show details"} withArrow>
        <ActionIcon variant={detailsOpen ? "light" : "subtle"} color="gray" radius="xl" size="lg"
          aria-label="Toggle details" aria-pressed={detailsOpen} onClick={onToggleDetails}>
          <IconInfoCircle size={20} stroke={1.6} />
        </ActionIcon>
      </Tooltip>
    </div>
  );
}

/**
 * What can be dragged within the list: documents and folders. Dropping on a folder row moves
 * them there (through the move preview).
 */
export const DRAG_MIME = "application/x-sergo-items";
export interface DragItems { ids: string[]; folderIds: string[] }
/** Drag of a row. items is computed when the drag starts: a selected row takes the selection. */
export interface RowDrag { items: () => DragItems; onStart: () => void; onEnd: () => void }

function startDrag(e: React.DragEvent, drag: RowDrag) {
  drag.onStart();
  e.dataTransfer.setData(DRAG_MIME, JSON.stringify(drag.items()));
  e.dataTransfer.effectAllowed = "move";
}

/** What every row gets. Drive decides selection, opening and keyboard; rows only receive it. */
export interface RowBind {
  tabIndex: number;
  "aria-selected": boolean;
  "aria-label": string;
  ref: (el: HTMLTableRowElement | null) => void;
  onClick: (e: React.MouseEvent) => void;
  onDoubleClick: () => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTableRowElement>) => void;
  onContextMenu: (e: React.MouseEvent) => void;
}

/** Renaming inside the row. The caller passes it only while that row is being renamed. */
export interface NameEdit {
  draft: string;
  /** Why the server rejected this name. Cleared on edit. */
  error?: string;
  onDraft: (v: string) => void;
  onCommit: () => void;
  onCancel: () => void;
}

/** Name field. For a file only the part before the extension is selected: the format stays. */
function NameEditor({ edit, label, keepExtension }: { edit: NameEdit; label: string; keepExtension?: boolean }) {
  return (
    // The error is a floating tooltip: text under the field would make the row taller and the
    // list jump
    <Tooltip label={edit.error} opened={!!edit.error} color="red" position="bottom-start"
      withArrow multiline maw={320}>
      <input className="rename-input" value={edit.draft} autoFocus aria-label={label}
        aria-invalid={!!edit.error || undefined} spellCheck={false}
        onFocus={(e) => {
          const dot = keepExtension ? e.currentTarget.value.lastIndexOf(".") : -1;
          e.currentTarget.setSelectionRange(0, dot > 0 ? dot : e.currentTarget.value.length);
        }}
        onChange={(e) => edit.onDraft(e.currentTarget.value)}
        onClick={(e) => e.stopPropagation()}
        onDoubleClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          e.stopPropagation(); // Enter commits the name; it must not open the row
          // An Enter that ends an IME composition (Korean) is part of the input: committing then
          // would cut the name in half
          if (e.key === "Enter" && !e.nativeEvent.isComposing) edit.onCommit();
          if (e.key === "Escape") edit.onCancel();
        }}
        // Leaving the field with a rejected name cancels, so the field does not stay open
        onBlur={edit.error ? edit.onCancel : edit.onCommit} />
    </Tooltip>
  );
}

export function FolderRow({ f, checked, bind, onToggle, actions, onMenuOpen, edit, drag, onDropItems, shared }: {
  f: Folder;
  /** Shared mark. The caller turns it off where everything is shared, as in Shared with me. */
  shared: boolean;
  checked: boolean;
  bind: RowBind;
  onToggle: () => void;
  actions: Action[];
  onMenuOpen: () => void;
  edit: NameEdit | null;
  /** null means not draggable: root, the top of a shared folder, a synced folder */
  drag: RowDrag | null;
  onDropItems: (items: DragItems) => void;
}) {
  const [over, setOver] = useState(false);
  return (
    <Table.Tr className={"drive-row" + (checked ? " checked" : "") + (over ? " drop-target" : "")}
      {...(edit ? { "aria-label": bind["aria-label"] } : bind)}
      draggable={!!drag && !edit}
      onDragStart={drag ? (e) => startDrag(e, drag) : undefined}
      onDragEnd={drag?.onEnd}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes(DRAG_MIME)) return;
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        setOver(false);
        const d = e.dataTransfer.getData(DRAG_MIME);
        if (!d) return;
        e.preventDefault(); e.stopPropagation();
        onDropItems(JSON.parse(d));
      }}>
      <Table.Td onClick={(e) => e.stopPropagation()}>
        <Checkbox size="xs" className="row-check" checked={checked} tabIndex={-1}
          aria-label={`Select ${f.name} and everything under it`} onChange={onToggle} />
      </Table.Td>
      <Table.Td>
        {edit ? (
          <Group gap={10} wrap="nowrap">
            <IconFolderFilled size={20} className="row-icon folder-icon" />
            <NameEditor edit={edit} label={`Rename ${f.name}`} />
          </Group>
        ) : (
          <Group gap={10} wrap="nowrap">
            {/* Filled icon: with outline icons only, files and folders are hard to tell apart */}
            <IconFolderFilled size={20} className="row-icon folder-icon" />
            <Text size="sm" fw={500} truncate>{f.name}</Text>
            {shared && <SharedMark />}
            {f.synced && <Badge size="xs" variant="light" color="gray">Synced</Badge>}
          </Group>
        )}
      </Table.Td>
      {/* Folders are not processed or indexed, so they have no status */}
      <Table.Td className="col-status" />
      <Table.Td className="col-uploaded" />
      <Table.Td className="col-size"><Text size="sm" c="dimmed">—</Text></Table.Td>
      <Table.Td onClick={(e) => e.stopPropagation()}>
        <RowMenu label={`Actions for ${f.name}`} actions={actions} onOpen={onMenuOpen} skipTab />
      </Table.Td>
    </Table.Tr>
  );
}

export function DocRow({ d, status, checked, bind, onToggle, actions, onMenuOpen, drag, docHref, shared, edit }: {
  d: Doc;
  status: DriveStatus;
  /** This file is shared directly with someone other than me, not inherited from the folder. */
  shared: boolean;
  checked: boolean;
  bind: RowBind;
  onToggle: () => void;
  actions: Action[];
  onMenuOpen: () => void;
  drag: RowDrag;
  docHref: string;
  edit: NameEdit | null;
}) {
  const st = STATUS[status];
  return (
    <Table.Tr className={"drive-row" + (checked ? " checked" : "")} draggable={!edit}
      {...(edit ? { "aria-label": bind["aria-label"] } : bind)}
      onDragStart={(e) => startDrag(e, drag)} onDragEnd={drag.onEnd}>
      <Table.Td onClick={(e) => e.stopPropagation()}>
        <Checkbox size="xs" className="row-check" checked={checked} tabIndex={-1} aria-label={`Select ${d.name}`}
          onChange={onToggle} />
      </Table.Td>
      <Table.Td>
        <Group gap={10} wrap="nowrap">
          <FileIcon name={d.name} className="row-icon" />
          {edit ? <NameEditor edit={edit} label={`Rename ${d.name}`} keepExtension /> : (
            <>
              {/* It stays a link for ⌘+click into a new tab and "Copy link address". A plain click
                  is prevented, so the row does its own job (selecting). */}
              <Link to={docHref} className="doc-link" tabIndex={-1}
                onClick={(e) => { if (!e.metaKey && !e.ctrlKey) e.preventDefault(); }}>
                {d.name}
              </Link>
              {shared && <SharedMark />}
              {/* Shown only at narrow widths, where the status column is hidden. Searchable stays
                  quiet; only statuses that need attention show. */}
              {status !== "searchable" && (
                <Badge size="xs" variant={st.variant} color={st.color} className="name-status">{st.label}</Badge>
              )}
            </>
          )}
        </Group>
      </Table.Td>
      <Table.Td className="col-status">
        <Tooltip withArrow multiline maw={260}
          label={isBusy(d.processing) ? statusNote(d)
            : [st.hint, statusNote(d)].filter(Boolean).join(" · ")}>
          <Badge size="sm" variant={st.variant} color={st.color}>{st.label}</Badge>
        </Tooltip>
      </Table.Td>
      {/* A column for scanning answers "how long ago"; the exact time is one hover away */}
      <Table.Td className="col-uploaded">
        <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}><TimeAgo iso={d.uploaded_at} /></Text>
      </Table.Td>
      <Table.Td className="col-size">
        <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>{bytes(d.size_bytes)}</Text>
      </Table.Td>
      <Table.Td onClick={(e) => e.stopPropagation()}>
        <RowMenu label={`Actions for ${d.name}`} actions={actions} onOpen={onMenuOpen} skipTab />
      </Table.Td>
    </Table.Tr>
  );
}

/**
 * Trash list. Same columns as the document list (checkbox cell, lines starting at the name
 * column), so the title and rows stay in place when switching between the two. Selecting
 * turns the header into the selection toolbar (Restore).
 */
export function TrashTable({ items, checked, onToggle, onToggleAll, onRestore }: {
  items: TrashItem[];
  checked: Set<string>;
  onToggle: (id: string) => void;
  onToggleAll: (all: boolean) => void;
  onRestore: (id: string) => void;
}) {
  const all = items.length > 0 && items.every((t) => checked.has(t.id));
  const some = items.some((t) => checked.has(t.id));
  return (
    <Table verticalSpacing={8} horizontalSpacing="sm" className="drive-table" role="grid"
      data-selecting={checked.size > 0 || undefined}>
      <Table.Thead>
        <Table.Tr>
          <Table.Th style={{ width: 32 }}>
            {items.length > 0 && (
              <Checkbox size="xs" className="row-check" aria-label="Select everything in trash"
                checked={all} indeterminate={some && !all}
                onChange={(e) => onToggleAll(e.currentTarget.checked)} />
            )}
          </Table.Th>
          <Table.Th>Name</Table.Th>
          <Table.Th>Was in</Table.Th>
          <Table.Th>Deleted by</Table.Th>
          <Table.Th>Purged</Table.Th>
          <Table.Th style={{ width: 90 }} />
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {items.map((t) => (
          <Table.Tr key={t.id} className={"drive-row" + (checked.has(t.id) ? " checked" : "")}
            onClick={() => onToggle(t.id)}>
            <Table.Td onClick={(e) => e.stopPropagation()}>
              <Checkbox size="xs" className="row-check" checked={checked.has(t.id)}
                aria-label={`Select ${t.name}`} onChange={() => onToggle(t.id)} />
            </Table.Td>
            <Table.Td>
              <Group gap={10} wrap="nowrap">
                {t.kind === "folder"
                  ? <IconFolderFilled size={20} className="row-icon folder-icon" />
                  : <FileIcon name={t.name} className="row-icon" />}
                <Text size="sm" truncate>{t.name}</Text>
              </Group>
            </Table.Td>
            <Table.Td><Text size="sm" c="dimmed" truncate>{t.folder_path}</Text></Table.Td>
            <Table.Td><Text size="sm" c="dimmed" truncate>{t.deleted_by.name} · {formatDate(t.deleted_at)}</Text></Table.Td>
            {/* What matters is the time left, not the date: "in 22 days" */}
            <Table.Td><Text size="sm" c="dimmed"><TimeAgo iso={t.purge_at} /></Text></Table.Td>
            <Table.Td onClick={(e) => e.stopPropagation()}>
              <Button size="compact-xs" variant="default" onClick={() => onRestore(t.id)}>Restore</Button>
            </Table.Td>
          </Table.Tr>
        ))}
        {items.length === 0 && (
          <Table.Tr className="state-row">
            <Table.Td />
            <Table.Td colSpan={5}>
              <ScreenState status="empty" plain
                icon={<IconTrash size={24} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                title="Trash is empty" />
            </Table.Td>
          </Table.Tr>
        )}
      </Table.Tbody>
    </Table>
  );
}
