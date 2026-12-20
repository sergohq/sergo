import { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Alert, Anchor, Button, PasswordInput, Stack } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { api, session, setSession, signOut } from "../api/client";
import { messageFor } from "../lib/messages";
import { AuthCard, FIELD_STYLES } from "../components/AuthCard";
import { toast } from "../lib/toast";


/**
 * Where someone who signed in with a password set by someone else (for now one made up by
 * `sergo.users set-password --random` on the server)
 * sets their own. Until then the server accepts nothing but /me and the password change, so
 * Shell sends every screen here.
 */
export default function SetPassword() {
  const { token, user } = session();
  const nav = useNavigate();
  const from = (useLocation().state as { from?: string } | null)?.from;
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!token || !user) return <Navigate to="/login" replace />;
  if (!user.password_change_required) return <Navigate to={from ?? "/documents"} replace />;

  const short = next.length > 0 && next.length < 8;
  const mismatch = again.length > 0 && again !== next;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/me/password", { method: "POST", body: JSON.stringify({ current_password: current, new_password: next }) });
      setSession(token, { ...user!, password_change_required: false });
      toast("Password set.", "ok");
      nav(from ?? "/documents", { replace: true });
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
      title="Set your own password"
      subtitle="This account was set up with a password someone else knows. Choose a new one to continue."
      footer={
        <>
          Not you?{" "}
          <Anchor component="button" type="button" inherit fw={500}
            onClick={() => void signOut().then(() => nav("/login", { replace: true }))}>
            Sign out
          </Anchor>
        </>
      }
    >
      <Stack gap="md" mt="xl">
        <PasswordInput label="Password you signed in with" autoComplete="current-password" value={current}
          autoFocus styles={FIELD_STYLES} onChange={(e) => setCurrent(e.currentTarget.value)} />
        <PasswordInput label="New password" autoComplete="new-password" value={next} styles={FIELD_STYLES}
          description="At least 8 characters." error={short ? "Use at least 8 characters." : undefined}
          onChange={(e) => setNext(e.currentTarget.value)} />
        <PasswordInput label="New password again" autoComplete="new-password" value={again} styles={FIELD_STYLES}
          error={mismatch ? "The two don't match." : undefined}
          onChange={(e) => setAgain(e.currentTarget.value)} />
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
          </Alert>
        )}
        <Button type="submit" fullWidth loading={busy} mt={4}
          disabled={!current || next.length < 8 || again !== next}>
          Set password
        </Button>
      </Stack>
    </AuthCard>
  );
}
