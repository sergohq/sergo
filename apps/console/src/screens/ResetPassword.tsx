import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Alert, Anchor, Button, PasswordInput, Stack, Text, TextInput, ThemeIcon } from "@mantine/core";
import { IconAlertCircle, IconMail } from "@tabler/icons-react";
import { api, ApiError } from "../api/client";
import { messageFor } from "../lib/messages";
import { AuthCard, FIELD_STYLES } from "../components/AuthCard";


const backToSignIn = (
  <Anchor component={Link} to="/login" inherit fw={500}>
    Back to sign in
  </Anchor>
);

/**
 * Forgot password. Without `#<token>` it asks where to send the link; from the link in the mail
 * (`/reset-password#<token>`) it sets a new password. The token is in the fragment so that it
 * does not end up in the access logs of the server or the proxy in front of it.
 */
export default function ResetPassword() {
  const token = useLocation().hash.slice(1);
  return token ? <NewPassword token={token} /> : <AskForLink />;
}

function AskForLink() {
  const [username, setUsername] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/password-reset", { method: "POST", body: JSON.stringify({ username }) });
      setSent(true);
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  // The server answers the same whether or not the account exists, so the screen says "sent
  // if it exists", not "sent"
  if (sent)
    return (
      <AuthCard title="Check your email" subtitle={`If ${username.trim()} has an account here, a link is on its way.`}
        footer={backToSignIn}>
        <Stack gap="sm" mt="xl">
          <ThemeIcon variant="light" color="gray" radius="md" size={36}>
            <IconMail size={20} stroke={1.6} />
          </ThemeIcon>
          <Text size="sm" c="dimmed">
            Open it within an hour to choose a new password. Nothing there? Check your spam folder. Accounts
            with a username that isn't an email address can't get a link — ask your workspace admin instead.
          </Text>
        </Stack>
      </AuthCard>
    );

  return (
    <AuthCard component="form" onSubmit={submit} title="Reset your password"
      subtitle="We'll email you a link to choose a new one." footer={backToSignIn}>
      <Stack gap="md" mt="xl">
        <TextInput label="Email" placeholder="you@company.com" type="email" value={username} autoFocus
          autoComplete="username" required withAsterisk={false} styles={FIELD_STYLES}
          onChange={(e) => setUsername(e.currentTarget.value)} />
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
          </Alert>
        )}
        <Button type="submit" fullWidth loading={busy} mt={4}>
          Send link
        </Button>
      </Stack>
    </AuthCard>
  );
}

function NewPassword({ token }: { token: string }) {
  const nav = useNavigate();
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);

  const short = next.length > 0 && next.length < 8;
  const mismatch = again.length > 0 && again !== next;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/password-reset/confirm", {
        method: "POST", body: JSON.stringify({ token, new_password: next }),
      });
      nav("/login", { replace: true, state: { reset: true } });
    } catch (err) {
      setError(messageFor(err));
      setStale(err instanceof ApiError && err.code === "bad_link");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard component="form" onSubmit={submit} title="Choose a new password"
      subtitle="You'll be signed out everywhere else." footer={backToSignIn}>
      <Stack gap="md" mt="xl">
        <PasswordInput label="New password" autoComplete="new-password" value={next} autoFocus
          styles={FIELD_STYLES} description="At least 8 characters."
          error={short ? "Use at least 8 characters." : undefined}
          onChange={(e) => setNext(e.currentTarget.value)} />
        <PasswordInput label="New password again" autoComplete="new-password" value={again}
          styles={FIELD_STYLES} error={mismatch ? "The two don't match." : undefined}
          onChange={(e) => setAgain(e.currentTarget.value)} />
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
            {stale && (
              <>
                {" "}
                <Anchor component={Link} to="/reset-password" inherit fw={500}>
                  Ask for a new one
                </Anchor>
                .
              </>
            )}
          </Alert>
        )}
        <Button type="submit" fullWidth loading={busy} mt={4} disabled={next.length < 8 || again !== next}>
          Set password
        </Button>
      </Stack>
    </AuthCard>
  );
}
