/** The details pane of the Agent keys screen: one agent key, or one personal key. */

import { useState } from "react";
import { Link } from "react-router-dom";
import { Button, Group, Modal, Stack, Text, UnstyledButton } from "@mantine/core";
import { IconCode, IconFolder, IconKey, IconPencil, IconRefresh, IconRobot } from "@tabler/icons-react";
import { dateTime } from "../../lib/format";
import { FileIcon } from "../../components/FileIcon";
import { KeyChip } from "../../components/KeyChip";
import { TimeAgo } from "../../components/TimeAgo";
import { KeyUsage } from "../../components/KeyUsage";
import { OldValue, liveOld } from "../../components/KeyRoll";
import { folderLabel } from "../../components/FolderTree";
import type { AgentKey, Folder, PersonalKey, PreviousValue, ScopeItem } from "../../api/types";
import { Head, InfoRow, Section } from "../../components/Details";

/** Users do not know the term "search scope": the screen speaks of agent and personal keys. */
export const ACCESS: Record<PersonalKey["access"], { label: string; note: string }> = {
  read: { label: "Read", note: "Reads everything you can read." },
  read_write: {
    label: "Read and write", note: "Reads everything you can read, and can upload files to folders you manage.",
  },
};

/**
 * Where to go to see that folder: opens the folder that holds it with it selected (the same
 * "show location" as the manager source link). If the parent is not visible (top level, or a
 * folder shared with me), opens the folder itself. null for a folder no longer visible.
 */
function folderLocation(folders: Folder[], id: string): string | null {
  const f = folders.find((x) => x.id === id);
  if (!f) return null;
  const parent = f.parent_id && folders.some((x) => x.id === f.parent_id) ? f.parent_id : f.id;
  return `/documents?folder=${parent}&select=${f.id}`;
}

/** One row of Can read: a link if there is somewhere to go, the name only if not visible now. */
function ReadsRow({ to, icon, name, title }: {
  to: string | null; icon: React.ReactNode; name: string; title?: string;
}) {
  const body = (
    <>
      {icon}
      <Text size="sm" truncate>{name}</Text>
    </>
  );
  return to ? (
    <Link to={to} className="key-row" title={title ?? `Show ${name}`}>{body}</Link>
  ) : (
    <Group gap={8} wrap="nowrap" className="reads-plain" title={title ?? "You can't open this anymore"}>
      {body}
    </Group>
  );
}

const deletedLabel = (x: ScopeItem) => (x.type === "folder" ? "(deleted folder)" : "(deleted document)");

export function AgentDetails({ a, folders, onEdit, onName, onRoll, onEndOld, onClose }: {
  a: AgentKey;
  folders: Folder[];
  onEdit: () => void;
  onName: () => void;
  onRoll: () => void;
  onEndOld: (old: PreviousValue) => void;
  onClose: () => void;
}) {
  const live = a.scope.filter((x) => !x.deleted);
  const gone = a.scope.filter((x) => x.deleted);
  const old = liveOld(a.previous);
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconRobot size={20} stroke={1.6} />} name={a.name} onClose={onClose} />

      {/* The introduction MCP sends to the AI app. Right under the header it needs no title. */}
      <Section rule={false}>
        <Stack gap={10}>
          {a.description ? (
            <Text size="sm" style={{ whiteSpace: "pre-line" }}>{a.description}</Text>
          ) : (
            <Text size="sm" c="dimmed">No description. Over MCP, it tells AI apps when to use this key.</Text>
          )}
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            onClick={onName} style={{ alignSelf: "center" }}>
            Rename and describe
          </Button>
        </Stack>
      </Section>

      <Section title="Can read">
        <Stack gap={10}>
          {live.length === 0 ? (
            <Text size="sm" c="red">Nothing — what it could read was deleted, so its searches fail.</Text>
          ) : (
            <div className="reads-box">
              {live.map((x) => {
                if (x.type === "folder") {
                  const f = folders.find((y) => y.id === x.id);
                  return (
                    <ReadsRow key={x.id} to={folderLocation(folders, x.id)} name={f ? folderLabel(f) : x.name}
                      icon={<IconFolder size={16} stroke={1.6} className="key-row-icon" />} />
                  );
                }
                // The folder that holds a file is not known here: go straight to the document
                return (
                  <ReadsRow key={x.id} to={`/documents/${x.id}`} title={x.path} name={x.name}
                    icon={<FileIcon name={x.name} size={16} className="key-row-icon" />} />
                );
              })}
            </div>
          )}
          {/* More than 4 rows scroll inside the box. The count shows that there is more below. */}
          {live.length > 4 && <Text size="xs" c="dimmed">{live.length} items</Text>}
          {gone.length > 0 && (
            <Text size="xs" c="dimmed">Deleted since: {gone.map(deletedLabel).join(", ")}</Text>
          )}
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            onClick={onEdit} style={{ alignSelf: "center" }}>
            Edit what it can read
          </Button>
        </Stack>
      </Section>

      <Section title="Key">
        <Stack gap={10}>
          {a.masked ? (
            <div className="manager-row">
              <KeyChip value={a.masked} size="xs" />
              <Text size="xs" c="dimmed" mt={2}>
                {a.last_used_at ? <>Used <TimeAgo iso={a.last_used_at} /></> : "Never used"}
                {a.issuer_lost_manager && a.issued_by
                  && ` · issued by ${a.issued_by.name}, who doesn't manage it anymore`}
              </Text>
            </div>
          ) : (
            <Text size="sm" c="dimmed">
              No value — an admin revoked it, so nothing can use it. Roll it to get a new one; what it
              reads stays the same.
            </Text>
          )}
          {old && <OldValue old={old} onEnd={() => onEndOld(old)} />}
          {/* No second roll while the old value is alive (a key has at most two values): end it
              first or wait until it expires */}
          {!old && (
            <Button variant="default" radius="xl" size="xs" onClick={onRoll} style={{ alignSelf: "center" }}
              leftSection={<IconRefresh size={15} stroke={1.8} />}>
              Roll key…
            </Button>
          )}
        </Stack>
      </Section>

      {a.masked && (
        <Section>
          <UsageLink name={a.name} agent keyValue={a.masked} masked />
        </Section>
      )}
    </Stack>
  );
}

export function PersonalDetails({ k, folders, onRoll, onEndOld, onRevoke, onClose }: {
  k: PersonalKey;
  folders: Folder[];
  onRoll: () => void;
  onEndOld: (old: PreviousValue) => void;
  onRevoke: () => void;
  onClose: () => void;
}) {
  const access = ACCESS[k.access];
  const old = liveOld(k.previous);
  // A narrowed key reads only inside those folders. Folders no longer visible show as their id.
  const within = k.folder_ids.map((id) => {
    const f = folders.find((x) => x.id === id);
    return f ? folderLabel(f) : id;
  });
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconKey size={20} stroke={1.6} />} name={k.masked} onClose={onClose} />
      <Section title="Access" rule={false}>
        <Text size="sm">{access.label}</Text>
        <Text size="sm" c="dimmed" mt={4}>{access.note}</Text>
        {within.length > 0 && <Text size="sm" c="dimmed" mt={4}>Only within: {within.join(", ")}</Text>}
      </Section>
      <Section title="Details">
        <Stack gap={12}>
          <InfoRow label="Made"><Text size="sm">{dateTime(k.created_at)}</Text></InfoRow>
          <InfoRow label="Last used">
            <Text size="sm">{k.last_used_at ? dateTime(k.last_used_at) : "Never"}</Text>
          </InfoRow>
          {old && <OldValue old={old} onEnd={() => onEndOld(old)} />}
        </Stack>
      </Section>
      <Section>
        <Group justify="center" gap="xs">
          {!old && (
            <Button variant="default" radius="xl" size="xs" onClick={onRoll}
              leftSection={<IconRefresh size={15} stroke={1.8} />}>
              Roll key…
            </Button>
          )}
          <Button variant="light" color="red" radius="xl" size="xs" onClick={onRevoke}>Revoke key</Button>
        </Group>
      </Section>
      <Section>
        <UsageLink name={k.masked} keyValue={k.masked} masked />
      </Section>
    </Stack>
  );
}

/**
 * Usage is read once, when wiring the key up, so the details pane does not keep it expanded: a
 * separate link row at the bottom opens a dialog. As a button it read like an action that
 * "connects" something. Shows the real key if it was just created, the masked value otherwise.
 * Agent keys get both API and MCP.
 */
function UsageLink({ name, keyValue, masked, agent }: {
  name: string; keyValue: string; masked: boolean; agent?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      {/* Underline only, so it reads as a link. The wording (examples) says what opens. */}
      <UnstyledButton className="usage-link" onClick={() => setOpen(true)}>
        <IconCode size={16} stroke={1.7} className="key-row-icon" />
        <Text size="sm" td="underline" className="usage-link-title">How to use this key</Text>
      </UnstyledButton>
      <Modal opened={open} onClose={() => setOpen(false)} title={`Use ${name}`} size="lg">
        <KeyUsage keyValue={keyValue} masked={masked} agent={agent ? name : undefined} />
      </Modal>
    </>
  );
}
