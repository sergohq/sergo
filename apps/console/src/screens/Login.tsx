import { useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { Alert, Anchor, Button, Group, PasswordInput, Stack, TextInput } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { api, setSession } from "../api/client";
import { useSignupPolicy } from "../lib/auth";
import { messageFor } from "../lib/messages";
import { AuthCard, FIELD_STYLES } from "../components/AuthCard";
import { OAuthButtons } from "../components/OAuthButtons";
import { DocsFoot } from "../components/DocsLink";
import EmailSignIn from "./EmailSignIn";
import type { User } from "../api/types";


/**
 * Where to go after sign-in. After being sent here by an ended session, return to the previous
 * place only if the same person signs in again; anyone else starts fresh. Admin screens are for
 * admins only (others would just see Not found).
 */
export function nextFor(user: User, from: string | null, by: string | undefined): string {
  if (!inAppPath(from) || (by && by !== user.id)) return "/documents";
  if (from.startsWith("/admin") && user.role !== "admin") return "/documents";
  return from;
}

/** Only paths inside this app. Browsers read "//" and a backslash ("/\evil") as another host,
 *  so both are blocked whatever the router version does. */
function inAppPath(p: string | null | undefined): p is string {
  return !!p && p.startsWith("/") && !p.startsWith("//") && !p.includes("\\");
}

/** The address the user was sent here from, if it was a protected one. In-app paths only. */
export function useCameFrom(): string | null {
  const from = (useLocation().state as { from?: string } | null)?.from;
  return inAppPath(from) ? from : null;
}

/** After sign-in: stores the session and goes to where the user came from (nextFor). Shared by
 *  password and email code. */
function useSignedIn(): (token: string, user: User) => void {
  const nav = useNavigate();
  const state = useLocation().state as { by?: string } | null;
  const from = useCameFrom();
  return (token, user) => {
    setSession(token, user);
    nav(nextFor(user, from, state?.by), { replace: true });
  };
}

/** Follows the installation's sign-in method: the code screen for email code (password is a
 *  button below it), otherwise password. */
export default function Login() {
  const { signIn, setup } = useSignupPolicy();
  const signedIn = useSignedIn();
  // A fresh install has nobody to sign in as yet: the first visitor creates the admin
  if (setup === "open") return <Navigate to="/setup" replace />;
  if (signIn === "email") {
    return (
      <EmailSignIn entry="login" onSignedIn={signedIn}
        password={(back) => <PasswordSignIn onUseCode={back} />} />
    );
  }
  return <PasswordSignIn />;
}

/**
 * Sign-in by password. With onUseCode, it is the route chosen on an installation that uses
 * email codes: the title differs, and a link back to the code replaces Forgot password (sign in
 * by code, then change the password in Account).
 */
function PasswordSignIn({ onUseCode }: { onUseCode?: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { mode: signupMode, passwordReset, oauth, setup } = useSignupPolicy();
  const signedIn = useSignedIn();
  const from = useCameFrom();
  // reset: back from setting a new password through the reset link. expired: sent here because
  // the session ended.
  const state = useLocation().state as { expired?: boolean; reset?: boolean } | null;

  async function login(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const res = await api<{ token: string; user: User }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      signedIn(res.token, res.user);
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      component="form"
      onSubmit={login}
      title={onUseCode ? "Sign in with a password" : "Sign in to Sergo"}
      subtitle={onUseCode ? undefined : "The document store your agents read from."}
      footer={
        onUseCode ? (
          <Anchor component="button" type="button" inherit fw={500} onClick={onUseCode}>
            Use an email code instead
          </Anchor>
        ) : // Only a server that says "off" hides the link. Boot warms the policy
        // and the answer is remembered per browser, so an off workspace is
        // already showing the admin line at first paint — no swap to watch.
        signupMode === "off" ? (
          <>
            Trouble signing in? Ask your workspace admin.
            <DocsFoot />
          </>
        ) : (
          <>
            New here?{" "}
            <Anchor component={Link} to="/signup" inherit fw={500}>
              Create an account
            </Anchor>
            <DocsFoot />
          </>
        )
      }
    >
      <Stack gap="md" mt="xl">
        {/* As the password route chosen on the email code screen, the buttons are already on
            the previous screen */}
        {!onUseCode && <OAuthButtons providers={oauth} next={from} />}
        <TextInput
          label={onUseCode ? "Email or username" : "Username"}
          placeholder={onUseCode ? "you@company.com" : "Username or email"}
          value={username}
          onChange={(e) => setUsername(e.currentTarget.value)}
          autoComplete="username"
          autoFocus
          required
          withAsterisk={false}
          styles={FIELD_STYLES}
        />
        <PasswordInput
          label="Password"
          placeholder="Your password"
          value={password}
          onChange={(e) => setPassword(e.currentTarget.value)}
          autoComplete="current-password"
          required
          withAsterisk={false}
          styles={FIELD_STYLES}
        />
        {passwordReset && !onUseCode && (
          <Group justify="flex-end" mt={-8}>
            <Anchor component={Link} to="/reset-password" size="xs" fw={500}>
              Forgot password?
            </Anchor>
          </Group>
        )}
        {setup === "expired" && !error && (
          <Alert color="yellow" variant="light" radius="md" py="xs">
            No admin account yet, and the time to create one has passed. Restart the api
            (<code>docker compose restart api</code>) and reload this page.
          </Alert>
        )}
        {state?.reset && !error && (
          <Alert color="gray" variant="light" radius="md" py="xs">
            Password changed. Sign in with your new one.
          </Alert>
        )}
        {state?.expired && !error && (
          <Alert color="gray" variant="light" radius="md" py="xs">
            Your session ended. Sign in again to go back where you were.
          </Alert>
        )}
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
          </Alert>
        )}
        <Button type="submit" fullWidth loading={busy} mt={4}>
          Sign in
        </Button>
      </Stack>
    </AuthCard>
  );
}
