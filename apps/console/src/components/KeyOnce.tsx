import { Button, CopyButton, Group, Stack, Text } from "@mantine/core";
import { IconCheck, IconCopy, IconKey } from "@tabler/icons-react";

/**
  * A key in full, once. The server keeps only a hash, so there is no
  * second chance to read it, so it has to stand out — a tinted, outlined panel with
 * an accent heading. Inside it stays like the rest of the console (the key in the
 * same box as the usage examples, round default buttons) instead of a Mantine
 * alert, which looked like a different app.
 */
export function KeyOnce({ value, onDone }: { value: string; onDone?: () => void }) {
  return (
    <Stack gap={8} className="key-once-panel">
      <div>
        <Group gap={6} wrap="nowrap">
          <IconKey size={16} stroke={1.8} className="key-once-icon" />
          <Text size="sm" fw={600} className="key-once-title">Copy your new key</Text>
        </Group>
        <Text size="xs" c="dimmed" mt={2}>You won't see it again. Keep it on your agent's server, never in a browser.</Text>
      </div>
      <div className="key-once">{value}</div>
      <Group gap="xs">
        <CopyButton value={value}>
          {({ copied, copy }) => (
            <Button variant="default" radius="xl" size="xs" onClick={copy}
              leftSection={copied ? <IconCheck size={15} stroke={2} /> : <IconCopy size={15} stroke={1.8} />}>
              {copied ? "Copied" : "Copy"}
            </Button>
          )}
        </CopyButton>
        {onDone && (
          <Button variant="subtle" color="gray" radius="xl" size="xs" onClick={onDone}>
            Done
          </Button>
        )}
      </Group>
    </Stack>
  );
}
