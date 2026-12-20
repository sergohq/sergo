import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Alert, Anchor, Button, PasswordInput, Stack, Text } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { api, ApiError, setSession } from "../api/client";
import { messageFor } from "../lib/messages";
import { forgetUpdates, rememberedUpdates, useSignupPolicy } from "../lib/auth";
import { AuthCard, LegalNote, UpdatesCheckbox, WaitingForApproval } from "../components/AuthCard";
import type { SignupResult } from "./Signup";

/**
 * The link in the sign-up confirmation mail (`/signup/confirm#<token>`): the password and the
 * update-emails choice are set here and the account is created. Whoever sent the sign-up form
 * may not own the address, so both are decided by the person who opened the mailbox. The link
 * is not used on open but on a button click: a mail security scanner that opens links ahead
 * of time would use it up, and the real person would see "link already used".
 */
export default function ConfirmEmail() {
  const token = useLocation().hash.slice(1);
  const nav = useNavigate();
  const [error, setError] = useState<string | null>(null);
  // For an expired or used link, also show the way to get a new one (sign up again)
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(false);
  const [password, setPassword] = useState("");
  // If the sign-up was made in this browser, start from the choice made then; otherwise empty
  const [subscribed, setSubscribed] = useState(() => rememberedUpdates());
  const { termsUrl, privacyUrl } = useSignupPolicy();

  async function confirm(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api<SignupResult>("/auth/signup/confirm", {
        method: "POST", body: JSON.stringify({ token, password, subscribed }),
      });
      forgetUpdates();
      if (res.status === "active" && res.token && res.user) {
        setSession(res.token, res.user);
        nav("/documents", { replace: true });
        return;
      }
      setPending(true);
    } catch (err) {
      setError(messageFor(err));
      setStale(err instanceof ApiError && err.code === "bad_link");
    } finally {
      setBusy(false);
    }
  }

  if (pending) return <WaitingForApproval />;

  return (
    <AuthCard
      component="form"
      onSubmit={confirm}
      title="Finish creating your account"
      subtitle="Your email is confirmed once you choose a password."
      footer={
        <Anchor component={Link} to="/login" inherit fw={500}>
          Back to sign in
        </Anchor>
      }
    >
      <Stack gap="md" mt="xl">
        {!token ? (
          <Text size="sm" c="dimmed">
            This link is missing its last part. Open it again from the email, or copy the whole link.
          </Text>
        ) : (
          <>
            <PasswordInput
              label="Password"
              description="At least 8 characters."
              placeholder="Choose a password"
              value={password}
              onChange={(e) => setPassword(e.currentTarget.value)}
              autoComplete="new-password"
              autoFocus
              required
              withAsterisk={false}
            />
            <UpdatesCheckbox checked={subscribed} onChange={setSubscribed} />
            <Button type="submit" fullWidth loading={busy} mt={4}>
              Create account
            </Button>
            <LegalNote terms={termsUrl} privacy={privacyUrl} />
          </>
        )}
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
            {stale && (
              <>
                {" "}
                <Anchor component={Link} to="/signup" inherit fw={500}>
                  Sign up again
                </Anchor>{" "}
                to get a new one.
              </>
            )}
          </Alert>
        )}
      </Stack>
    </AuthCard>
  );
}
