import { useEffect, useState } from "react";
import { ActionIcon, Badge, Button, Group, Popover, Text, TextInput, Tooltip } from "@mantine/core";
import { IconThumbDown } from "@tabler/icons-react";
import { api } from "../api/client";
import { messageFor } from "../lib/messages";
import { toast } from "../lib/toast";
import type { ChunkItem, Doc } from "../api/types";

/** The excerpt stored with a missed passage. It identifies the chunk on a later visit. */
export const missExcerpt = (c: ChunkItem) => c.text.slice(0, 90).trim();

/**
  * Records the question that should have found this chunk, as 👎 feedback. It is kept as an
  * excerpt and a page, so it survives reprocessing. It is attached to a chunk instead of the whole document
  * because the passage is what an evaluation needs as the expected answer.
 */
export function MissedFor({ doc, chunk, recorded }: { doc: Doc; chunk: ChunkItem; recorded: boolean }) {
  const [opened, setOpened] = useState(false);
  const [q, setQ] = useState("");
  const [sent, setSent] = useState(recorded);
  useEffect(() => { if (recorded) setSent(true); }, [recorded]);
  async function send() {
    try {
      await api("/feedback", {
        method: "POST",
        body: JSON.stringify({
          query: q.trim(), document_id: doc.id, excerpt: missExcerpt(chunk),
          page: chunk.page ?? 1, verdict: "down",
        }),
      });
      setSent(true);
      setOpened(false);
    } catch (e) { toast(messageFor(e)); }
  }
  if (sent)
    return <Badge size="xs" variant="light" color="orange" leftSection={<IconThumbDown size={10} />}>Recorded</Badge>;
  return (
    <Popover opened={opened} onChange={setOpened} position="bottom-end" withArrow shadow="md" width={320} trapFocus>
      <Popover.Target>
        <Tooltip label="A search should have found this" withArrow disabled={opened}>
          <ActionIcon variant="subtle" color="gray" size="sm" radius="xl" className="wb-chunk-act"
            aria-label="A search should have found this" onClick={() => setOpened((o) => !o)}>
            <IconThumbDown size={14} stroke={1.7} />
          </ActionIcon>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown>
        <form onSubmit={(e) => { e.preventDefault(); if (q.trim()) void send(); }}>
          <TextInput size="xs" label="The question that missed this passage" data-autofocus
            placeholder="Does unused annual leave carry over?" value={q}
            onChange={(e) => setQ(e.currentTarget.value)} />
          <Text size="xs" c="dimmed" mt={6}>Kept as an excerpt and a page, so it survives reprocessing.</Text>
          <Group justify="flex-end" mt="sm">
            <Button size="xs" type="submit" disabled={!q.trim()}>Record</Button>
          </Group>
        </form>
      </Popover.Dropdown>
    </Popover>
  );
}
