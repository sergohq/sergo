import { Link } from "react-router-dom";
import { Anchor, Center, Checkbox, Paper, Stack, Text, ThemeIcon, Title } from "@mantine/core";
import { IconClockHour4 } from "@tabler/icons-react";
import { SergoMark } from "./SergoMark";

/**
 * Shell shared by every signed-out screen — sign in, sign up, and the
 * post-signup notices. Keeping one shell is what makes those screens read as
 * one flow instead of three pages that happen to be centered.
 */
// Below 16px, iOS Safari zooms in on focus and keeps that zoom after sign-in. Every field of the
// sign-in screens takes this.
export const FIELD_STYLES = { input: { fontSize: 16 } };

export function AuthCard({
  title,
  subtitle,
  children,
  footer,
  component,
  onSubmit,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  component?: "form";
  onSubmit?: (e: React.FormEvent) => void;
}) {
  return (
    <Center mih="100vh" p="md">
      <Stack w={400} maw="100%" gap="lg">
        <Paper
          component={component}
          onSubmit={onSubmit}
          radius="lg"
          p={32}
          bg="var(--surface-panel)"
          style={{
            border: "1px solid var(--surface-border)",
            boxShadow: "0 1px 2px rgba(17,19,23,.04), 0 8px 24px rgba(17,19,23,.06)",
          }}
        >
          <SergoMark size={32} />
          <Title order={1} mt="lg" fz={20}>
            {title}
          </Title>
          {subtitle && (
            <Text size="sm" c="dimmed" mt={4}>
              {subtitle}
            </Text>
          )}
          {children}
        </Paper>
        {footer && (
          <Text size="xs" c="dimmed" ta="center">
            {footer}
          </Text>
        )}
      </Stack>
    </Center>
  );
}

/**
  * The consent line under the sign-up button (the email code screen says "By continuing"). Shown
  * only when the install sets a terms or privacy URL (SERGO_TERMS_URL, SERGO_PRIVACY_URL). The
  * links open in a new tab so the half-filled form stays.
 */
export function LegalNote({ terms, privacy, lead = "By creating an account" }: {
  terms: string | null; privacy: string | null; lead?: string;
}) {
  if (!terms && !privacy) return null;
  const link = (href: string, label: string) => (
    <Anchor href={href} target="_blank" rel="noopener" inherit>{label}</Anchor>
  );
  return (
    <Text size="xs" c="dimmed" ta="center">
      {lead}, you {terms && <>agree to the {link(terms, "Terms of Service")}</>}
      {terms && privacy && " and "}
      {privacy && <>acknowledge the {link(privacy, "Privacy Policy")}</>}.
    </Text>
  );
}

/**
 * The updates checkbox of the sign-up screen. Off by default: mail goes only to those who opt in.
 */
export function UpdatesCheckbox({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <Checkbox
      size="sm"
      checked={checked}
      onChange={(e) => onChange(e.currentTarget.checked)}
      label="Email me occasional product updates"
    />
  );
}

/**
 * Signed up and waiting for an admin's approval. Password sign-up, the confirmation link and the
 * email code all end here.
 */
export function WaitingForApproval() {
  return (
    <AuthCard
      title="Almost there"
      subtitle="Your account is waiting for approval."
      footer={
        <Anchor component={Link} to="/login" inherit fw={500}>
          Back to sign in
        </Anchor>
      }
    >
      <Stack gap="sm" mt="xl">
        <ThemeIcon variant="light" color="gray" radius="md" size={36}>
          <IconClockHour4 size={20} stroke={1.6} />
        </ThemeIcon>
        <Text size="sm" c="dimmed">
          An admin reviews new accounts. You'll be able to sign in once yours is
          approved — there's nothing else you need to do.
        </Text>
      </Stack>
    </AuthCard>
  );
}
