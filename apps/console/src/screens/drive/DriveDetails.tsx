import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Alert, Anchor, Avatar, Badge, Button, Group, Popover, Stack, Text, Tooltip, UnstyledButton,
} from "@mantine/core";
import {
  IconAlertCircle, IconArrowRight, IconFolder, IconFolderFilled, IconHelpCircle, IconInfoCircle, IconKey,
  IconTrash, IconUsers, IconUserPlus,
} from "@tabler/icons-react";
import { api, session } from "../../api/client";
import { byTime, bytes, dateTime, plainMarkdown, refName } from "../../lib/format";
import { folderLabel, folderPath, isRoot } from "../../components/FolderTree";
import { Head, InfoRow, Section } from "../../components/Details";
import { FileIcon } from "../../components/FileIcon";
import { KeyChip } from "../../components/KeyChip";
import { initials, peopleText, principalName } from "../../components/Principal";
import { TimeAgo } from "../../components/TimeAgo";
import type { AgentKeyReader, ChunkItem, Chunks, Doc, Folder, Manager, TrashItem } from "../../api/types";
import { useShell } from "../../components/ShellContext";
import { type DriveStatus, STATUS, statusNote } from "../../lib/status";
import { trashCountText } from "./words";

/**
 * What the details pane describes. As in Google Drive, it reads top to bottom in sections
 * divided by rules: header → (for a document) open card → managers → keys that read it → Details
 */
export type DetailsSubject =
  | { kind: "folder"; folder: Folder; scopes: AgentKeyReader[] | null; onManage: () => void }
  | { kind: "doc"; doc: Doc; status: DriveStatus; folder: Folder | undefined; managers: Manager[] | null;
      scopes: AgentKeyReader[] | "denied" | null; onManage: () => void }
  | { kind: "multi"; count: number; note?: string }
  | { kind: "trash"; items: TrashItem[] }
  | { kind: "shared"; count: number };

export function DriveDetails({ subject, onClose }: { subject: DetailsSubject; onClose: () => void }) {
  return (
    <aside className="details-pane" aria-label="Details">
      {subject.kind === "folder" && <FolderDetails {...subject} onClose={onClose} />}
      {subject.kind === "doc" && <DocDetails {...subject} onClose={onClose} />}
      {subject.kind === "multi" && (
        <Stack gap="lg">
          <Head icon={<IconInfoCircle size={20} stroke={1.6} />} name={`${subject.count} items selected`}
            onClose={onClose} />
          {subject.note && <Text size="sm" c="dimmed">{subject.note}</Text>}
        </Stack>
      )}
      {subject.kind === "trash" && <TrashDetails items={subject.items} onClose={onClose} />}
      {subject.kind === "shared" && <SharedDetails count={subject.count} onClose={onClose} />}
    </aside>
  );
}

/**
 * Title of the managers section. It lists everyone who can manage, inherited managers included,
 * so it is worded as a question, not as the name of a list.
 */
const MANAGE_TITLE = "Who can manage";

/**
 * The open card at the top: shows the first chunk and opens the document screen on click. It
 * shows a chunk, not a thumbnail, because this app is about what search finds, not about the
 * file. With no chunks, it says why.
 */
function OpenCard({ doc, status }: { doc: Doc; status: DriveStatus }) {
  const [first, setFirst] = useState<ChunkItem | null | "none">(null);
  useEffect(() => {
    if (doc.chunk_count === 0) { setFirst("none"); return; }
    let live = true;
    setFirst(null);
    api<Chunks>(`/documents/${doc.id}/chunks?page=1`)
      .then((c) => { if (live) setFirst(c.items[0] ?? "none"); })
      .catch(() => { if (live) setFirst("none"); });
    return () => { live = false; };
  }, [doc.id, doc.chunk_count]);
  const st = STATUS[status];
  return (
    <Link to={`/documents/${doc.id}`} className="open-card" aria-label={`Open ${doc.name}`}>
      <div className="open-card-body">
        {first === null ? (
          <Text size="xs" c="dimmed">Loading the first chunk…</Text>
        ) : first === "none" ? (
          <Text size="xs" c="dimmed">
            No chunks yet — {statusNote(doc) ?? st.hint.charAt(0).toLowerCase() + st.hint.slice(1)}
          </Text>
        ) : (
          <div className="open-card-text">{plainMarkdown(first.text)}</div>
        )}
      </div>
      <div className="open-card-foot">
        <Text size="xs" c="dimmed">
          {first && first !== "none"
            ? `Chunk 1 of ${doc.chunk_count}${first.page != null ? ` · page ${first.page}` : ""}`
            : st.label}
        </Text>
        <Text size="xs" fw={600} className="open-card-go">
          Open <IconArrowRight size={13} stroke={2} />
        </Text>
      </div>
    </Link>
  );
}

/** Size and pages: "1.2 MB · 14 pages". Pages only if a PDF (original or copy) was measured. */
function fileFacts(doc: Doc): string {
  return [bytes(doc.size_bytes), doc.page_count != null && `${doc.page_count} page${doc.page_count === 1 ? "" : "s"}`]
    .filter(Boolean).join(" · ");
}

/**
 * The ? next to a manager inherited from a folder above. Clicking shows that folder with a link
 * (only its name if I cannot see the folder). The owner and people assigned here directly get
 * none: the owner shows as Owner, and no mark means direct. A word ("inherited") read like a
 * kind of permission and confused people.
 */
function AccessTag({ from, folders }: { from: { id: string; name: string | null }; folders: Folder[] }) {
  const visible = folders.find((f) => f.id === from.id);
  // My root is physically named after the person, so a visible folder uses its display name
  // (My documents)
  const label = visible ? folderLabel(visible) : from.name ?? from.id;
  // This row survives the navigation, so the popover would stay open: close it on click
  const [opened, setOpened] = useState(false);
  return (
    <Popover position="bottom-start" withArrow shadow="md" width={220} opened={opened} onChange={setOpened}>
      <Popover.Target>
        <UnstyledButton className="inherited-tag" onClick={() => setOpened((o) => !o)}
          aria-label={`Inherited from ${label}`}>
          <IconHelpCircle size={16} stroke={1.8} />
        </UnstyledButton>
      </Popover.Target>
      <Popover.Dropdown>
        <Text size="xs" c="dimmed" mb={4}>Inherited from</Text>
        <Group gap={6} wrap="nowrap">
          <IconFolder size={15} stroke={1.6} className="folder-picker-icon" />
          {visible ? (
            // Opens the folder that holds it, with it selected: there this person shows as directly
            // assigned. If the parent is not visible (top level, or someone else's), opens the
            // folder itself.
            <Anchor component={Link} size="sm" truncate onClick={() => setOpened(false)}
              to={visible.parent_id && folders.some((f) => f.id === visible.parent_id)
                ? `/documents?folder=${visible.parent_id}&select=${visible.id}`
                : `/documents?folder=${visible.id}&select=${visible.id}`}>
              {label}
            </Anchor>
          ) : (
            <Text size="sm" truncate>{label}</Text>
          )}
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}

/**
 * Managers: avatar and name. Without a name (a fresh account) the ID stands in, and the ID
 * otherwise shows only on hover. The server sets the order (owner → direct → inherited). One
 * column on the right says how each one is a manager: Owner for the owner, ? for inherited,
 * empty for direct. Same rule as the managers dialog. The button below opens that dialog.
 */
function Managers({ managers, onManage }: { managers: Manager[] | null; onManage: () => void }) {
  const me = session().user?.username;
  const { folders } = useShell();
  return (
    <Stack gap={10}>
      {managers === null ? (
        <Text size="sm" c="dimmed">Checking…</Text>
      ) : managers.length === 0 ? (
        <Text size="sm" c="dimmed">No managers</Text>
      ) : (
        <Stack gap={8}>
          {managers.map((m, i) => {
            const name = principalName(m) ?? m.username;
            const mine = m.username === me;
            return (
              <Group key={i} gap={8} wrap="nowrap" justify="space-between" className="manager-row">
                <Tooltip withArrow position="top-start" openDelay={300} label={m.username}>
                  <Group gap={10} wrap="nowrap" style={{ minWidth: 0 }}>
                    <Avatar size={28} radius="xl" color="gray">
                      <Text size="xs" fw={600}>{initials(name)}</Text>
                    </Avatar>
                    <Text size="sm" truncate>
                      {name}
                      {mine && <Text span size="sm" c="dimmed"> (me)</Text>}
                    </Text>
                  </Group>
                </Tooltip>
                {m.owner ? (
                  <Text size="xs" c="dimmed" style={{ flex: "none" }}>Owner</Text>
                ) : m.inherited_from ? (
                  <AccessTag from={m.inherited_from} folders={folders} />
                ) : null}
              </Group>
            );
          })}
        </Stack>
      )}
      <Button variant="default" radius="xl" size="xs" leftSection={<IconUserPlus size={15} stroke={1.8} />}
        onClick={onManage} style={{ alignSelf: "center" }}>
        Edit managers
      </Button>
    </Stack>
  );
}

/**
 * API keys that can read this item. "search scope" is not a word users know, so the pane speaks
 * of keys. A key of mine links to that key's screen; someone else's key (they manage this
 * folder too) only says whose it is. The button below goes to the keys screen. A folder lists
 * only keys that include it (possibly through a folder above): a key that includes just one
 * file inside it is listed on that file.
 */
function Keys({ scopes, subject }: {
  scopes: AgentKeyReader[] | "denied" | null; subject: "folder" | "document";
}) {
  const nav = useNavigate();
  return (
    <Stack gap={10}>
      {scopes === null ? (
        <Text size="sm" c="dimmed">Checking…</Text>
      ) : scopes === "denied" ? (
        <Text size="sm" c="dimmed">Hidden — you don't manage this folder.</Text>
      ) : scopes.length === 0 ? (
        <Text size="sm" c="dimmed">No agent key can read this {subject}</Text>
      ) : (
        <Stack gap={4}>
          {scopes.map((r, i) => {
            const how = subject === "folder" ? undefined
              : r.via === "document" ? "Added as a single file" : "Through its folder";
            const body = (
              <>
                <IconKey size={16} stroke={1.6} className="key-row-icon" />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <Text size="sm" truncate>{r.name}</Text>
                  {!r.mine && (
                    <Text size="xs" c="dimmed" truncate>{peopleText(r.managers.map((m) => m.name))}'s key</Text>
                  )}
                </div>
              </>
            );
            // Someone else's key is not on my keys screen: say whose it is, without a link
            return r.mine ? (
              <Link key={i} to={`/keys?select=${r.id}`} className="key-row" title={how}>{body}</Link>
            ) : (
              <div key={i} className="key-row key-row-static" title={how}>{body}</div>
            );
          })}
        </Stack>
      )}
      <Button variant="default" radius="xl" size="xs" leftSection={<IconKey size={15} stroke={1.8} />}
        onClick={() => nav("/keys")} style={{ alignSelf: "center" }}>
        Edit agent keys
      </Button>
    </Stack>
  );
}

// ── The variants ────────────────────────────────────────────

function DocDetails({ doc, status, folder, managers, scopes, onManage, onClose }: {
  doc: Doc; status: DriveStatus; folder: Folder | undefined; managers: Manager[] | null;
  scopes: AgentKeyReader[] | "denied" | null;
  onManage: () => void; onClose: () => void;
}) {
  const p = doc.processing;
  // Status and chunk count are not in the header: the list badge and the line under the open
  // card already say them
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<FileIcon name={doc.name} />} name={doc.name} onClose={onClose} />

      {p.status === "failed" && p.error && (
        <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs" mt="sm">
          <Text size="xs">{p.error}</Text>
        </Alert>
      )}
      {p.warnings.map((w, i) => (
        <Alert key={i} color="orange" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs" mt="sm">
          <Text size="xs">{w}</Text>
        </Alert>
      ))}

      {/* No rule between header, card and managers: the card's border already separates them */}
      <Section rule={false}>
        <OpenCard doc={doc} status={status} />
      </Section>

      <Section title={MANAGE_TITLE} rule={false}>
        {/* That managers belong to the folder, not the document, only matters when changing
            them, so the Edit managers dialog says it. Here: only who manages. */}
        <Managers managers={managers} onManage={onManage} />
      </Section>

      <Section title="Which keys can read">
        <Keys scopes={scopes} subject="document" />
      </Section>

      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Uploaded by"><Text size="sm">{doc.uploaded_by.name}</Text></InfoRow>
          <InfoRow label="Uploaded"><Text size="sm">{dateTime(doc.uploaded_at)}</Text></InfoRow>
          <InfoRow label="Size"><Text size="sm">{fileFacts(doc)}</Text></InfoRow>
          <InfoRow label="Preset"
            hint={["What the latest processing ran with — a preset picks a processor per file type"]}>
            <Text size="sm">{refName(p.preset) ?? "—"}</Text>
            {p.processor && <Text size="xs" c="dimmed">{refName(p.processor)}</Text>}
          </InfoRow>
          <InfoRow label="Processed">
            <Text size="sm">{p.changed_at ? dateTime(p.changed_at) : "—"}</Text>
          </InfoRow>
        </Stack>
      </Section>
    </Stack>
  );
}

function FolderDetails({ folder, scopes, onManage, onClose }: {
  folder: Folder; scopes: AgentKeyReader[] | null; onManage: () => void; onClose: () => void;
}) {
  const { folders } = useShell();
  // Path up to the parent folder; its own name is in the header. Other people's folders start
  // from Shared with me.
  const location = folder.parent_id && folders.some((f) => f.id === folder.parent_id)
    ? folderPath(folders, folder.parent_id)
    : isRoot(folder) ? "" : "Shared with me";
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconFolderFilled size={20} className="folder-icon" />} name={folderLabel(folder)} onClose={onClose}
        meta={folder.synced && (
          <>
            {folder.synced && (
              <Badge size="sm" variant="light" color="gray"
                title="Structure is owned by the source — it can't be changed here">
                Synced
              </Badge>
            )}
          </>
        )} />

      {/* In the document pane the preview card separates header and managers. The folder pane
          has no card, so a rule does it. */}
      <Section title={MANAGE_TITLE}>
        <Managers managers={folder.managers} onManage={onManage} />
      </Section>

      <Section title="Which keys can read">
        <Keys scopes={scopes} subject="folder" />
      </Section>

      {/* The Inheritance off badge in the header and the ? next to managers already cover
          inheritance. Only facts about the folder itself go here. */}
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Location">
            <Text size="sm">{location || "Top level"}</Text>
          </InfoRow>
          {folder.created_by && (
            <InfoRow label="Created by"><Text size="sm">{folder.created_by.name}</Text></InfoRow>
          )}
          {folder.created_at && (
            <InfoRow label="Created"><Text size="sm">{dateTime(folder.created_at)}</Text></InfoRow>
          )}
          <InfoRow label="Id" hint={["What the API calls this folder — send it as folder_id when uploading with a key."]}>
            <KeyChip value={folder.id} />
          </InfoRow>
        </Stack>
      </Section>
    </Stack>
  );
}

/** Shared with me is a view too, not a folder: what lands here and how to handle it. */
function SharedDetails({ count, onClose }: { count: number; onClose: () => void }) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconUsers size={20} stroke={1.6} />} name="Shared with me" onClose={onClose}
        meta={count > 0 && (
          <Text size="xs" c="dimmed">{count} {count === 1 ? "item" : "items"}</Text>
        )} />
      <Section title="Details">
        <Stack gap={8}>
          <Text size="sm" c="dimmed">
            Files and folders others share with you. You can manage them, but they stay where
            their owner keeps them, not in My documents.
          </Text>
          <Text size="sm" c="dimmed">
            Select one to see who else manages it and which keys can read it.
          </Text>
        </Stack>
      </Section>
    </Stack>
  );
}

/** Trash is a view across the whole account, not a folder: it says what a folder pane cannot. */
function TrashDetails({ items, onClose }: { items: TrashItem[]; onClose: () => void }) {
  const nextPurge = useMemo(
    () => (items.length ? [...items].sort((a, b) => byTime(a.purge_at, b.purge_at))[0].purge_at : null),
    [items],
  );
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconTrash size={20} stroke={1.6} />} name="Trash" onClose={onClose}
        meta={items.length > 0 && (
          <Text size="xs" c="dimmed">{trashCountText(items)}</Text>
        )} />
      <Section title="Details">
        <Stack gap={8}>
          <Text size="sm" c="dimmed">
            Deleted files and folders from every folder you manage. They're already out of search
            results.
          </Text>
          <Text size="sm" c="dimmed">
            Restore returns one to the folder it was deleted from, with that folder's access, and
            puts it back in the index.
          </Text>
          {nextPurge && (
            <Text size="sm" c="dimmed">Next purge <TimeAgo iso={nextPurge} /> — purging is permanent.</Text>
          )}
        </Stack>
      </Section>
    </Stack>
  );
}
