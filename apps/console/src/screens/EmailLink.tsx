import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Alert, Anchor, Button, Stack, Text } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { api, ApiError, setSession } from "../api/client";
import { messageFor } from "../lib/messages";
import { forgetUpdates, rememberedUpdates } from "../lib/auth";
import { AuthCard, WaitingForApproval } from "../components/AuthCard";
import { NameStep } from "./EmailSignIn";
import type { EmailCodeResult } from "../api/types";

/**
 * The link in the email code mail (`/login/link#<token>`): signs in the browser that opened
 * the link, without the code. The link is not used on open but on a button click: a mail
 * security scanner that opens links ahead of time would use it up (same reason as
 * ConfirmEmail).
 */
export default function EmailLink() {
  const token = useLocation().hash.slice(1);
  const nav = useNavigate();
  const [error, setError] = useState<string | null>(null);
  // For an expired or used link, also show the way to get a new code
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<"confirm" | "name" | "pending">("confirm");

  async function go(name?: string) {
    setBusy(true);
    setError(null);
    try {
      const res = await api<EmailCodeResult>("/auth/email-code/verify", {
        // A new account gets update emails only if chosen in this browser when requesting the
        // code: for the link of a code someone else requested it stays off
        method: "POST", body: JSON.stringify({ token, name, subscribed: rememberedUpdates() }),
      });
      forgetUpdates();
      if (res.status === "active" && res.token && res.user) {
        setSession(res.token, res.user);
        nav("/documents", { replace: true });
      } else if (res.status === "name_required") {
        setStep("name");
      } else {
        setStep("pending");
      }
    } catch (err) {
      setError(messageFor(err));
      const dead = err instanceof ApiError && err.code === "bad_link";
      setStale(dead);
      if (dead) setStep("confirm");
    } finally {
      setBusy(false);
    }
  }

  if (step === "pending") return <WaitingForApproval />;
  if (step === "name") return <NameStep busy={busy} error={error} onSubmit={go} />;

  return (
    <AuthCard
      title="Sign in to Sergo"
      subtitle="One click and you're in."
      footer={
        <Anchor component={Link} to="/login" inherit fw={500}>
          Back to sign in
        </Anchor>
      }
    >
      <Stack gap="md" mt="xl">
        {!token ? (
          <Text size="sm" c="dimmed">
            This link is missing its last part. Open it again from the email, or enter the code instead.
          </Text>
        ) : (
          <Button fullWidth onClick={() => go()} loading={busy} disabled={stale}>
            Continue
          </Button>
        )}
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
            {stale && (
              <>
                {" "}
                <Anchor component={Link} to="/login" inherit fw={500}>
                  Get a new code
                </Anchor>
                .
              </>
            )}
          </Alert>
        )}
      </Stack>
    </AuthCard>
  );
}
