import { Button, Center, Group, Loader, Stack, Text } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";

export type LoadState = "loading" | "ready" | "error";

/**
 * The one shape for "nothing to show yet" across the console: loading, empty,
 * and error. Having three ad-hoc versions per screen is how a screen ends up
 * showing the *previous* folder's contents while the next one loads — the
 * loading case is the one everyone forgets to render.
 */
export function ScreenState({
  status,
  title,
  hint,
  icon,
  action,
  onRetry,
  plain,
}: {
  status: "loading" | "empty" | "error";
  /** No dashed box. Dashes read as a drop target, so they are off where nothing can be dropped. */
  plain?: boolean;
  title?: string;
  hint?: React.ReactNode;
  icon?: React.ReactNode;
  action?: React.ReactNode;
  onRetry?: () => void;
}) {
  if (status === "loading") {
    return (
      <Center py={48}>
        <Group gap={10}>
          <Loader size="sm" color="gray" />
          <Text size="sm" c="dimmed">{title ?? "Loading…"}</Text>
        </Group>
      </Center>
    );
  }

  if (status === "error") {
    return (
      <Center py={44}>
        <Stack align="center" gap={6} maw={380}>
          <IconAlertCircle size={26} stroke={1.4} color="var(--mantine-color-red-6)" />
          <Text size="sm" fw={500}>{title ?? "Something went wrong"}</Text>
          {hint && <Text size="xs" c="dimmed" ta="center">{hint}</Text>}
          {onRetry && (
            <Button size="xs" variant="default" mt={6} onClick={onRetry}>
              Try again
            </Button>
          )}
        </Stack>
      </Center>
    );
  }

  return (
    <div className={plain ? "state-empty state-empty--plain" : "state-empty"}>
      <Stack align="center" gap={6}>
        {icon}
        {title && <Text size="sm">{title}</Text>}
        {hint && <Text size="xs" c="dimmed">{hint}</Text>}
        {action}
      </Stack>
    </div>
  );
}
