import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import {
  Alert,
  Anchor,
  Button,
  Center,
  Loader,
  PasswordInput,
  Stack,
  Text,
  TextInput,
  ThemeIcon,
} from "@mantine/core";
import { IconAlertCircle, IconMail } from "@tabler/icons-react";
import { api, setSession } from "../api/client";
import { rememberUpdates, useSignupPolicy } from "../lib/auth";
import { messageFor } from "../lib/messages";
import { AuthCard, LegalNote, UpdatesCheckbox, WaitingForApproval } from "../components/AuthCard";
import { OAuthButtons } from "../components/OAuthButtons";
import { DocsFoot } from "../components/DocsLink";
import EmailSignIn from "./EmailSignIn";
import type { User } from "../api/types";

export type SignupResult = { status: "unconfirmed" | "pending" | "active"; token?: string; user?: User };

export default function Signup() {
  const { mode, ready, signIn } = useSignupPolicy();
  const nav = useNavigate();
  // Don't flash a form the workspace may not allow — but only while the answer
  // is still coming. A server that never answers leaves the form up; the POST
  // is what actually decides, and it says so in words.
  if (mode === null && !ready)
    return (
      <Center mih="100vh">
        <Loader size="sm" color="gray" />
      </Center>
    );
  if (mode === "off") return <Navigate to="/login" replace />;
  if (signIn === "email") {
    return (
      <EmailSignIn entry="signup" onSignedIn={(token, user) => {
        setSession(token, user);
        nav("/documents");
      }} />
    );
  }
  return <PasswordSignup />;
}

/**
 * Sign-up by password: name, email (or username), password. The name is required only when the
 * installation requires it (require_name). There is no confirm-password field: the show button
 * is how to check what was typed. Installations that confirm email take no password here; it
 * is set on the screen the link opens (ConfirmEmail), because whoever sent the form may not
 * own the address. That screen asks about update emails again too.
 */
function PasswordSignup() {
  const { mode, confirmEmail, requireName, oauth, termsUrl, privacyUrl } = useSignupPolicy();
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [subscribed, setSubscribed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const nav = useNavigate();

  const send = () => {
    if (confirmEmail) rememberUpdates(username, subscribed);
    return api<SignupResult>("/auth/signup", {
      method: "POST",
      body: JSON.stringify(confirmEmail
        ? { username, name: name.trim() || undefined }
        : { username, password, name: name.trim() || undefined, subscribed }),
    });
  };

  async function signup(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const res = await send();
      if (res.status === "active" && res.token && res.user) {
        setSession(res.token, res.user);
        nav("/documents");
        return;
      }
      if (res.status === "unconfirmed") setSentTo(username.trim().toLowerCase());
      else setPending(true);
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  // Resend is the same sign-up once more: the server ends the earlier link and sends a new one
  if (sentTo) return <CheckEmail address={sentTo} resend={async () => { await send(); }} />;
  if (pending) return <WaitingForApproval />;

  return (
    <AuthCard
      component="form"
      onSubmit={signup}
      title="Create your account"
      subtitle={
        confirmEmail
          ? mode === "approval"
            ? "Confirm your email, then an admin approves your account."
            : "We'll email you a link to confirm your address and choose a password."
          : mode === "approval"
            ? "An admin approves new accounts."
            : undefined
      }
      footer={
        <>
          Already have an account?{" "}
          <Anchor component={Link} to="/login" inherit fw={500}>
            Sign in
          </Anchor>
          <DocsFoot />
        </>
      }
    >
      <Stack gap="md" mt="xl">
        <OAuthButtons providers={oauth} subscribed={subscribed} />
        <TextInput
          label={requireName ? "Name" : "Name (optional)"}
          placeholder="Olivia Park"
          value={name}
          onChange={(e) => setName(e.currentTarget.value)}
          autoComplete="name"
          autoFocus
          required={requireName}
          withAsterisk={false}
          maxLength={80}
        />
        <TextInput
          label={confirmEmail ? "Email" : "Username"}
          placeholder={confirmEmail ? "you@company.com" : "you@company.com or a handle"}
          type={confirmEmail ? "email" : "text"}
          value={username}
          onChange={(e) => setUsername(e.currentTarget.value)}
          autoComplete="username"
          required
          withAsterisk={false}
        />
        {!confirmEmail && (
          <PasswordInput
            label="Password"
            description="At least 8 characters."
            placeholder="Choose a password"
            value={password}
            onChange={(e) => setPassword(e.currentTarget.value)}
            autoComplete="new-password"
            required
            withAsterisk={false}
          />
        )}
        <UpdatesCheckbox checked={subscribed} onChange={setSubscribed} />
        {error && (
          <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
            {error}
          </Alert>
        )}
        <Button type="submit" fullWidth loading={busy} mt={4}>
          Create account
        </Button>
        <LegalNote terms={termsUrl} privacy={privacyUrl} />
      </Stack>
    </AuthCard>
  );
}

/** After the confirmation mail is sent. Opening the link continues in ConfirmEmail. */
function CheckEmail({ address, resend }: { address: string; resend: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  async function again() {
    setBusy(true);
    setNote(null);
    try {
      await resend();
      setNote({ ok: true, text: "Sent a new link. The earlier one no longer works." });
    } catch (err) {
      setNote({ ok: false, text: messageFor(err) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <AuthCard
      title="Check your email"
      subtitle={`We sent a link to ${address}.`}
      footer={
        <Anchor component={Link} to="/login" inherit fw={500}>
          Back to sign in
        </Anchor>
      }
    >
      <Stack gap="sm" mt="xl">
        <ThemeIcon variant="light" color="gray" radius="md" size={36}>
          <IconMail size={20} stroke={1.6} />
        </ThemeIcon>
        <Text size="sm" c="dimmed">
          Open it within 24 hours to choose a password and finish creating your account. Nothing there? Check your spam folder,
          or send it again.
        </Text>
        {note && (
          <Alert color={note.ok ? "gray" : "red"} variant="light" radius="md" py="xs">
            {note.text}
          </Alert>
        )}
        <Button variant="default" onClick={again} loading={busy} mt={4}>
          Send it again
        </Button>
      </Stack>
    </AuthCard>
  );
}
