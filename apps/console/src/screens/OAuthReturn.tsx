import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Anchor, Center, Loader, Text } from "@mantine/core";
import { bearer, setSession, V1 } from "../api/client";
import { messageForCode } from "../lib/messages";
import { AuthCard, WaitingForApproval } from "../components/AuthCard";
import { OAUTH_LABELS } from "../components/OAuthButtons";
import { nextFor } from "./Login";
import type { OAuthProvider, User } from "../api/types";

/** Failure messages. The ones that name the provider are here, the rest come from messages. */
function failure(code: string, provider: string, email: string | null): string {
  switch (code) {
    case "bad_state":
      return "That sign-in took too long or started in another browser. Try again.";
    case "oauth_denied":
      return `You cancelled signing in with ${provider}.`;
    case "oauth_failed":
      return `${provider} didn't sign you in. Try again in a moment.`;
    case "oauth_no_email":
      return `Your ${provider} account has no verified email address. Verify one with ${provider}, or sign in with your email.`;
    case "no_account":
      return `There's no account for ${email ?? "that email"} here. Ask your workspace admin.`;
    default:
      return messageForCode(code);
  }
}

/**
 * Where GitHub and Google return to (`/login/oauth#…`). The api's callback passes the result
 * after the #: token (and next), pending, or error. It is removed from the URL as soon as it
 * is read, so the session token does not stay in the browser history.
 */
export default function OAuthReturn() {
  const nav = useNavigate();
  const [params] = useState(() => new URLSearchParams(window.location.hash.slice(1)));
  const [error, setError] = useState<string | null>(null);
  const provider = OAUTH_LABELS[params.get("provider") as OAuthProvider] ?? "The provider";
  const token = params.get("token");
  const code = params.get("error") ?? (token || params.get("pending") ? null : "oauth_failed");

  useEffect(() => {
    window.history.replaceState(null, "", window.location.pathname);
    if (!token) return;
    // Find out who this is before storing the session. api() calls with the stored session, so
    // fetch directly here.
    fetch(`${V1}/me`, { headers: bearer(token) })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((m: { user?: User }) => {
        if (!m.user) throw new Error("no user");
        setSession(token, m.user);
        nav(nextFor(m.user, params.get("next") || null, undefined), { replace: true });
      })
      .catch(() => setError(messageForCode("offline")));
  }, []);

  if (params.get("pending")) return <WaitingForApproval />;
  if (token && !error) {
    return (
      <Center mih="100vh">
        <Loader size="sm" color="gray" />
      </Center>
    );
  }
  return (
    <AuthCard
      title="Couldn't sign you in"
      footer={
        <Anchor component={Link} to="/login" inherit fw={500}>
          Back to sign in
        </Anchor>
      }
    >
      <Text size="sm" c="dimmed" mt="md">
        {error ?? failure(code ?? "oauth_failed", provider, params.get("email"))}
      </Text>
    </AuthCard>
  );
}
