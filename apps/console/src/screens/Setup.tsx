import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { Alert, Button, PasswordInput, Stack, TextInput } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { api, setSession } from "../api/client";
import { setupDone, useSignupPolicy } from "../lib/auth";
import { messageFor } from "../lib/messages";
import { AuthCard, FIELD_STYLES } from "../components/AuthCard";
import { toast } from "../lib/toast";
import type { User } from "../api/types";


/**
 * The first visit to a fresh install: there is no admin yet, so the visitor creates it by choosing
 * its password. The api offers this only for a few minutes after it starts (GET /settings
 * `setup`); anywhere else this screen goes back to sign-in.
 */
export default function Setup() {
  const { setup, ready } = useSignupPolicy();
  const nav = useNavigate();
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (ready && setup !== "open") return <Navigate to="/login" replace />;

  const short = password.length > 0 && password.length < 8;
  const mismatch = again.length > 0 && again !== password;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ token: string; user: User }>("/auth/setup", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      setupDone();
      setSession(res.token, res.user);
      toast("Admin account created.", "ok");
      nav("/documents", { replace: true });
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      component="form"
      onSubmit={submit}
      title="Create the admin account"
      subtitle="Sergo has no admin yet. Choose a password for it — you'll sign in with it from now on."
    >
      <Stack gap="md" mt="xl">
        {/* Shown so the password manager saves the pair, and so the name to sign in with is known */}
        <TextInput label="Username" value="admin" readOnly autoComplete="username" styles={FIELD_STYLES} />
        <PasswordInput label="Password" autoComplete="new-password" value={password} autoFocus
          styles={FIELD_STYLES} description="At least 8 characters."
          error={short ? "Use at least 8 characters." : undefined}
          onChange={(e) => setPassword(e.currentTarget.value)} />
        <PasswordInput label="Password again" autoComplete="new-password" value={again} styles={FIELD_STYLES}
          error={mismatch ? "The two don't match." : undefined}
          onChange={(e) => setAgain(e.currentTarget.value)} />
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
          </Alert>
        )}
        <Button type="submit" fullWidth loading={busy} mt={4}
          disabled={password.length < 8 || again !== password}>
          Create admin
        </Button>
      </Stack>
    </AuthCard>
  );
}
