import { useEffect, useMemo, useRef, useState } from "react";
import {
  Badge, Button, Checkbox, Group, Input, Modal, Pagination, Paper, Table, Text, UnstyledButton,
} from "@mantine/core";
import { IconChevronRight, IconFile, IconFolder } from "@tabler/icons-react";
import { FileIcon } from "./FileIcon";
import { api } from "../api/client";
import { messageFor } from "../lib/messages";
import { FolderTree, SHARED_NODE, folderLabel, folderPath, isRoot } from "./FolderTree";
import { ScreenState, type LoadState } from "./ScreenState";
import {
  EMPTY_SCOPE, documentIncluded, folderCoveredByAncestor, folderIncluded, isEmptyScope,
  partialFolderIds, scopeSummary, toggleDocument, toggleFolder, type Scope,
} from "../lib/scope";
import type { Doc, Folder, List } from "../api/types";

const PAGE_SIZE = 25;

/**
 * Two panes, same as Documents: folders on the left, that folder's files on
 * the right. Ticking a folder takes its whole subtree, so everything it now
 * covers shows ticked and greyed — you can see what you got without being able
 * to poke holes in it, which is exactly what the server enforces.
 */
export function ScopePicker({
  folders,
  value,
  onChange,
  allowDocuments = true,
  height = 360,
}: {
  folders: Folder[];
  value: Scope;
  onChange: (s: Scope) => void;
  allowDocuments?: boolean;
  height?: number;
}) {
  const [browsing, setBrowsing] = useState<string | null>(null);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [state, setState] = useState<LoadState>("ready");
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  // Which folder each known file lives in, so a folder can show that one of
  // its files is ticked. Learned from what we list, filled in for the rest.
  const [docFolders, setDocFolders] = useState<Map<string, string>>(new Map());
  const asked = useRef(new Set<string>());

  const learn = (list: Doc[]) =>
    setDocFolders((m) => {
      const next = new Map(m);
      for (const d of list) next.set(d.id, d.folder_id);
      return next;
    });

  useEffect(() => {
    if (browsing || !folders.length) return;
    setBrowsing((folders.find(isRoot) ?? folders[0]).id);
  }, [folders]);

  useEffect(() => {
    if (!browsing || !allowDocuments) return;
    setDocs([]);
    setPage(1);
    setState("loading");
    // The "Shared with me" row lists items shared as single files. Items shared through a folder
    // are picked on that folder's row.
    api<List<Doc>>(browsing === SHARED_NODE ? "/documents?shared_with_me=true" : `/documents?folder_id=${browsing}`)
      .then(({ items }) => { setDocs(items); learn(items); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  }, [browsing, allowDocuments]);

  // Files ticked in folders we haven't opened — an existing scope arrives that
  // way, and its folders should still be marked. One lookup per file, once.
  useEffect(() => {
    const unknown = value.documents.filter((id) => !docFolders.has(id) && !asked.current.has(id));
    if (!unknown.length) return;
    for (const id of unknown) asked.current.add(id);
    Promise.all(unknown.map((id) => api<Doc>(`/documents/${id}`).catch(() => null)))
      .then((list) => learn(list.filter((d): d is Doc => d !== null)));
  }, [value.documents, docFolders]);

  const browsed = folders.find((f) => f.id === browsing) ?? null;
  const crumbs = useMemo(() => (browsing === SHARED_NODE ? "Shared with me — files"
    : browsed ? folderPath(folders, browsed.id) : ""), [browsing, browsed, folders]);

  const pageCount = Math.max(1, Math.ceil(docs.length / PAGE_SIZE));
  const from = (Math.min(page, pageCount) - 1) * PAGE_SIZE;
  const pageDocs = docs.slice(from, from + PAGE_SIZE);

  // A file can't be un-ticked while its folder carries it
  const folderTakesFiles = browsed ? folderIncluded(value, folders, browsed.id) : false;
  const partial = useMemo(() => partialFolderIds(value, folders, docFolders), [value, folders, docFolders]);
  const pickedHere = folderTakesFiles ? 0 : docs.filter((d) => value.documents.includes(d.id)).length;

  return (
    <div className="scope-picker" style={{ height }}>
      <div className="scope-tree">
        {folders.length === 0 ? (
          <Text size="sm" c="dimmed" p="sm">No folders you can read.</Text>
        ) : (
          <FolderTree
            folders={folders}
            selected={browsing}
            onSelect={setBrowsing}
            sharedFiles={allowDocuments}
            check={{
              isChecked: (id) => folderIncluded(value, folders, id),
              isDisabled: (id) => folderCoveredByAncestor(value, folders, id),
              isPartial: (id) => partial.has(id),
              onToggle: (id, next) => onChange(toggleFolder(value, folders, id, next, docFolders)),
            }}
          />
        )}
      </div>

      <div className="scope-files">
        <div className="scope-files-head">
          <Group gap={6} wrap="nowrap" style={{ minWidth: 0 }}>
            <IconFolder size={15} stroke={1.6} className="folder-picker-icon" />
            <Text size="xs" c="dimmed" truncate title={crumbs}>{crumbs || "—"}</Text>
          </Group>
          {folderTakesFiles ? (
            <Badge size="xs" variant="light" color="accent">Whole folder included</Badge>
          ) : pickedHere > 0 ? (
            <Badge size="xs" variant="light" color="accent">
              {pickedHere} file{pickedHere > 1 ? "s" : ""} included
            </Badge>
          ) : null}
        </div>

        <div className="scope-files-body">
          {!allowDocuments ? (
            <ScreenState status="empty"
              icon={<IconFolder size={24} stroke={1.3} color="var(--mantine-color-gray-5)" />}
              title="Only folders can be picked here"
              hint="A folder includes every file inside it, now and later." />
          ) : state === "loading" ? (
            <ScreenState status="loading" />
          ) : state === "error" ? (
            <ScreenState status="error" title="Couldn't load files" hint={error} />
          ) : docs.length === 0 ? (
            <ScreenState status="empty"
              icon={<IconFile size={24} stroke={1.3} color="var(--mantine-color-gray-5)" />}
              title="No files in this folder" />
          ) : (
            <Table verticalSpacing={6} horizontalSpacing="xs">
              <Table.Tbody>
                {pageDocs.map((d) => {
                  const checked = documentIncluded(value, folders, d.id, d.folder_id);
                  return (
                    <Table.Tr key={d.id}>
                      <Table.Td style={{ width: 30 }}>
                        <Checkbox size="xs" checked={checked} disabled={folderTakesFiles}
                          aria-label={`Include ${d.name}`}
                          onChange={(e) => onChange(toggleDocument(value, d.id, e.currentTarget.checked))} />
                      </Table.Td>
                      <Table.Td>
                        <Group gap={6} wrap="nowrap">
                          <FileIcon name={d.name} size={15} className="folder-picker-icon" />
                          <Text size="sm" truncate title={d.name}>{d.name}</Text>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          )}
        </div>

        {allowDocuments && pageCount > 1 && (
          <div className="scope-files-foot">
            <Text size="xs" c="dimmed">
              {from + 1}–{Math.min(from + PAGE_SIZE, docs.length)} of {docs.length}
            </Text>
            <Pagination size="xs" total={pageCount} value={Math.min(page, pageCount)} onChange={setPage} />
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * Toolbar-shaped wrapper: a field that names the current scope and opens the
 * picker in a modal. Two panes with pagination don't fit a dropdown.
 */
export function ScopeField({
  folders,
  value,
  onChange,
  label,
  emptyLabel = "Everything I can read",
  allowDocuments = true,
  w,
}: {
  folders: Folder[];
  value: Scope;
  onChange: (s: Scope) => void;
  label?: string;
  emptyLabel?: string;
  allowDocuments?: boolean;
  w?: number | string;
}) {
  const [opened, setOpened] = useState(false);
  const [draft, setDraft] = useState<Scope>(value);

  function open() {
    setDraft(value);
    setOpened(true);
  }

  return (
    <>
      <Input.Wrapper label={label} w={w}>
        <UnstyledButton className="folder-picker-target" onClick={open}>
          <IconFolder size={16} stroke={1.6} className="folder-picker-icon" />
          <Text size="sm" c={isEmptyScope(value) ? "dimmed" : undefined} truncate style={{ flex: 1 }}>
            {scopeSummary(value, emptyLabel)}
          </Text>
          <IconChevronRight size={14} stroke={2} className="folder-picker-icon" />
        </UnstyledButton>
      </Input.Wrapper>

      <Modal opened={opened} onClose={() => setOpened(false)} size="xl"
        title={allowDocuments ? "Choose folders and files" : "Choose folders"}>
        <Text size="sm" c="dimmed" mb="sm">
          Ticking a folder includes everything inside it, now and later.
          {allowDocuments && " Tick single files to reach into a folder you don't take whole."}
        </Text>
        <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
          <ScopePicker folders={folders} value={draft} onChange={setDraft} allowDocuments={allowDocuments} />
        </Paper>
        <Group justify="space-between" mt="md">
          <Group gap="xs">
            <Text size="sm" c="dimmed">{scopeSummary(draft, emptyLabel)}</Text>
            {!isEmptyScope(draft) && (
              <Button size="compact-xs" variant="subtle" color="gray"
                onClick={() => setDraft(EMPTY_SCOPE)}>Clear</Button>
            )}
          </Group>
          <Group gap="xs">
            <Button variant="default" onClick={() => setOpened(false)}>Cancel</Button>
            <Button onClick={() => { onChange(draft); setOpened(false); }}>Apply</Button>
          </Group>
        </Group>
      </Modal>
    </>
  );
}
