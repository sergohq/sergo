import { useEffect, useState } from "react";
import { Button, Divider, Stack } from "@mantine/core";
import { IconBrandGithub } from "@tabler/icons-react";
import { V1 } from "../api/client";
import type { OAuthProvider } from "../api/types";

export const OAUTH_LABELS: Record<OAuthProvider, string> = { github: "GitHub", google: "Google" };

/** The four-color Google G. A single-color icon does not meet Google's button guidelines. */
function GoogleMark() {
  return (
    <svg width="16" height="16" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

/**
  * The GitHub and Google sign-in buttons and the "or" under them. Only providers the install has
  * an OAuth app for are shown (`oauth` of `GET /settings`). A click sends the top window to the
  * API's start URL; it comes back through the provider to /login/oauth (OAuthReturn).
  * `next` is where to go after sign-in. `subscribed` is the updates checkbox of the sign-up screen,
  * used only when this sign-in creates the account.
 */
export function OAuthButtons({ providers, next, subscribed }: {
  providers: OAuthProvider[]; next?: string | null; subscribed?: boolean;
}) {
  const [going, setGoing] = useState<OAuthProvider | null>(null);
  // Coming back from the provider with Back, the browser restores this page as it was (bfcache).
  // Stop the spinning button.
  useEffect(() => {
    const back = (e: PageTransitionEvent) => { if (e.persisted) setGoing(null); };
    window.addEventListener("pageshow", back);
    return () => window.removeEventListener("pageshow", back);
  }, []);
  if (!providers.length) return null;
  const go = (p: OAuthProvider) => {
    setGoing(p);
    const q = new URLSearchParams();
    if (next) q.set("next", next);
    if (subscribed) q.set("subscribed", "true");
    window.location.assign(`${V1}/auth/oauth/${p}/start${q.size ? `?${q}` : ""}`);
  };
  return (
    <Stack gap="xs">
      {providers.map((p) => (
        <Button key={p} variant="default" fullWidth loading={going === p} disabled={!!going && going !== p}
          leftSection={p === "github" ? <IconBrandGithub size={17} stroke={1.8} /> : <GoogleMark />}
          onClick={() => go(p)}>
          Continue with {OAUTH_LABELS[p]}
        </Button>
      ))}
      <Divider label="or" labelPosition="center" my={4} />
    </Stack>
  );
}
