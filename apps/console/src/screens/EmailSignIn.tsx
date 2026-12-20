import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Alert, Anchor, Button, Group, PinInput, Stack, Text, TextInput } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { api, ApiError } from "../api/client";
import { forgetUpdates, rememberUpdates, useSignupPolicy } from "../lib/auth";
import { messageFor } from "../lib/messages";
import { AuthCard, FIELD_STYLES, LegalNote, UpdatesCheckbox, WaitingForApproval } from "../components/AuthCard";
import { OAuthButtons } from "../components/OAuthButtons";
import { DocsFoot } from "../components/DocsLink";
import type { EmailCodeResult, User } from "../api/types";

const CODE_LENGTH = 6;

type Step = "email" | "code" | "name" | "pending" | "password";

/**
 * Sign-up and sign-in by email code (setting sign_in=email): one email field → a 6-digit code
 * sent by mail → signed in. The flow is the same with or without an account, so the sign-in
 * and sign-up screens differ only in the title. If a new account needs a name (require_name),
 * it is asked after the code. The link in the mail is handled by EmailLink.
 */
export default function EmailSignIn({ entry, onSignedIn, password }: {
  entry: "login" | "signup";
  onSignedIn: (token: string, user: User) => void;
  /** The password route (sign-in screen only). Calling back returns to the email field. */
  password?: (back: () => void) => React.ReactNode;
}) {
  const { mode, termsUrl, privacyUrl, oauth } = useSignupPolicy();
  // Sent here because the session ended: same message as the password screen. from is where
  // to go after signing in with GitHub or Google.
  const loc = useLocation().state as { expired?: boolean; from?: string } | null;
  const expired = !!loc?.expired;
  const from = loc?.from?.startsWith("/") && !loc.from.startsWith("//") ? loc.from : null;
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  // Update emails: asked only on the sign-up screen
  const [subscribed, setSubscribed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // With sign-up off, no code goes to a new address: do not mention signing up then
  const signupOn = mode !== "off";

  const go = (s: Step) => { setError(null); setNote(null); setStep(s); };
  // The update-emails choice is sent when the code is used, not with the request: anyone can
  // request a code for an address they do not own. It is also remembered in this browser for
  // when the link is opened here (EmailLink).
  const wants = entry === "signup" && subscribed;
  const ask = () => {
    rememberUpdates(email, wants);
    return api("/auth/email-code", { method: "POST", body: JSON.stringify({ email }) });
  };

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await ask();
      setCode("");
      go("code");
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  async function again() {
    setBusy(true);
    setError(null);
    try {
      await ask();
      setCode("");
      setNote("Sent a new code. The earlier one no longer works.");
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  async function verify(value: string, name?: string) {
    // The sixth digit submits by itself, which can coincide with Enter
    if (busy) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const res = await api<EmailCodeResult>("/auth/email-code/verify", {
        method: "POST", body: JSON.stringify({ email, code: value, name, subscribed: wants }),
      });
      forgetUpdates();
      if (res.status === "active" && res.token && res.user) onSignedIn(res.token, res.user);
      else if (res.status === "name_required") go("name");
      else go("pending");
    } catch (err) {
      setError(messageFor(err));
      // Clear a wrong code so it can be retyped at once. If the code ended at the name step (it
      // expired), start again from the code.
      if (err instanceof ApiError && err.code === "bad_code") {
        setCode("");
        if (step === "name") go("code");
      }
    } finally {
      setBusy(false);
    }
  }

  if (step === "pending") return <WaitingForApproval />;
  if (step === "password" && password) return <>{password(() => go("email"))}</>;
  if (step === "name") {
    return <NameStep busy={busy} error={error} onSubmit={(name) => verify(code, name)} />;
  }

  if (step === "code") {
    return (
      <AuthCard
        component="form"
        onSubmit={(e) => { e.preventDefault(); verify(code); }}
        title="Check your email"
        subtitle={`We sent a ${CODE_LENGTH}-digit code to ${email}.`}
        footer={
          <Anchor component="button" type="button" inherit fw={500} onClick={() => go("email")}>
            Use a different email
          </Anchor>
        }
      >
        <Stack gap="md" mt="xl">
          <PinInput length={CODE_LENGTH} type="number" oneTimeCode autoFocus size="md" gap={8} placeholder=""
            value={code} onChange={setCode} onComplete={(v) => verify(v)} error={!!error}
            aria-label="Code" style={{ justifyContent: "space-between" }} />
          {error && <ErrorNote text={error} />}
          {note && (
            <Alert color="gray" variant="light" radius="md" py="xs">
              {note}
            </Alert>
          )}
          <Button type="submit" fullWidth loading={busy} disabled={code.length < CODE_LENGTH}>
            Continue
          </Button>
          <Text size="xs" c="dimmed">
            Didn't get it? Check your spam folder, or{" "}
            <Anchor component="button" type="button" inherit onClick={again} disabled={busy}>
              send a new code
            </Anchor>
            .
          </Text>
        </Stack>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      component="form"
      onSubmit={send}
      title={entry === "signup" ? "Get started with Sergo" : "Sign in to Sergo"}
      // No line about the code here: the next screen says where it went. With GitHub and Google
      // above the field, a line about email codes would read as if it were the only way in.
      subtitle={entry === "signup" && mode === "approval" ? "An admin approves new accounts." : undefined}
      footer={
        <>
          {!signupOn
            ? "Trouble signing in? Ask your workspace admin."
            : entry === "login"
              ? "New here? Continue the same way to create an account."
              // A link, not "continue the same way": a password account has no code to get here,
              // and only the sign-in screen offers the password. state carries where to go back.
              : <>Have an account? <Anchor component={Link} to="/login" state={loc} inherit fw={500}>Sign in</Anchor></>}
          <DocsFoot />
        </>
      }
    >
      <Stack gap="md" mt="xl">
        <OAuthButtons providers={oauth} next={from} subscribed={entry === "signup" && subscribed} />
        <TextInput
          label="Email"
          placeholder="you@company.com"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.currentTarget.value)}
          autoComplete="email"
          autoFocus
          required
          withAsterisk={false}
          styles={FIELD_STYLES}
        />
        {entry === "signup" && signupOn && <UpdatesCheckbox checked={subscribed} onChange={setSubscribed} />}
        {expired && !error && (
          <Alert color="gray" variant="light" radius="md" py="xs">
            Your session ended. Sign in again to go back where you were.
          </Alert>
        )}
        {error && <ErrorNote text={error} />}
        <Button type="submit" fullWidth loading={busy} mt={4}>
          {oauth.length > 0 ? "Continue with email" : "Continue"}
        </Button>
        {password && (
          <Group justify="center" mt={-4}>
            <Anchor component="button" type="button" size="xs" fw={500} onClick={() => go("password")}>
              Use a password instead
            </Anchor>
          </Group>
        )}
        {signupOn && <LegalNote terms={termsUrl} privacy={privacyUrl} lead="By continuing" />}
      </Stack>
    </AuthCard>
  );
}

/** Name for a new account: after the code (or link) is accepted, and only on installations
 *  that require a name (require_name). */
export function NameStep({ busy, error, onSubmit }: {
  busy: boolean; error: string | null; onSubmit: (name: string) => void;
}) {
  const [name, setName] = useState("");
  return (
    <AuthCard
      component="form"
      onSubmit={(e) => { e.preventDefault(); onSubmit(name.trim()); }}
      title="What should we call you?"
      subtitle="People who share folders with you see this name."
    >
      <Stack gap="md" mt="xl">
        <TextInput
          label="Name"
          placeholder="Olivia Park"
          value={name}
          onChange={(e) => setName(e.currentTarget.value)}
          autoComplete="name"
          autoFocus
          required
          withAsterisk={false}
          maxLength={80}
          styles={FIELD_STYLES}
        />
        {error && <ErrorNote text={error} />}
        <Button type="submit" fullWidth loading={busy} disabled={!name.trim()} mt={4}>
          Continue
        </Button>
      </Stack>
    </AuthCard>
  );
}

function ErrorNote({ text }: { text: string }) {
  return (
    <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} py="xs">
      {text}
    </Alert>
  );
}
