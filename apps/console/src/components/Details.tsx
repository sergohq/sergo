import { ActionIcon, Divider, Group, Stack, Text } from "@mantine/core";
import { IconX } from "@tabler/icons-react";
import { InfoHint } from "./InfoHint";

/**
  * The frame of a details pane: a head, sections separated by rules, and labeled values. Every
  * screen with a list and a details pane (Drive, keys, search, Admin) uses it. Styles are in
  * list.css.
 */

export function Head({ icon, name, meta, onClose }: {
  icon: React.ReactNode; name: string; meta?: React.ReactNode; onClose: () => void;
}) {
  return (
    <Stack gap={8}>
      <Group gap={8} wrap="nowrap" align="flex-start">
        <span className="details-icon">{icon}</span>
        {/* A name with spaces (a notice title) wraps between words; a long name without spaces (a
            file name, an id) wraps anywhere. */}
        <Text fw={600} size="md" title={name} style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>
          {name}
        </Text>
        <ActionIcon variant="subtle" color="gray" radius="xl" aria-label="Close details" onClick={onClose}>
          <IconX size={18} stroke={1.8} />
        </ActionIcon>
      </Group>
      {meta && <Group gap={6} wrap="wrap" pl={28}>{meta}</Group>}
    </Stack>
  );
}

/**
 * One section, separated by a rule. Titles are in sentence case: an uppercase label on every
 * section would make the whole pane shout.
 */
export function Section({ title, rule = true, children }: {
  title?: string; rule?: boolean; children: React.ReactNode;
}) {
  return (
    <>
      {rule && <Divider className="details-rule" />}
      <section className="details-section">
        {title && <Text size="sm" fw={600} mb={10}>{title}</Text>}
        {children}
      </section>
    </>
  );
}

export function InfoRow({ label, hint, children }: {
  label: string; hint?: string[]; children: React.ReactNode;
}) {
  return (
    <div>
      <Group gap={4} mb={2} wrap="nowrap">
        <Text size="xs" c="dimmed">{label}</Text>
        {hint && <InfoHint what={label} lines={hint} />}
      </Group>
      {children}
    </div>
  );
}
