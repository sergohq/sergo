import { useState } from "react";
import { Link } from "react-router-dom";
import { Anchor, CopyButton, Group, SegmentedControl, Stack, Text, UnstyledButton } from "@mantine/core";
import { IconArrowRight, IconCheck, IconCopy } from "@tabler/icons-react";
import { V1 } from "../api/client";

/**
 * The addresses agents call. The console forwards /v1 and /mcp to the API (vite proxy, nginx), so
 * they share the console's origin.
 */
export const apiBase = () => `${window.location.origin}${V1}`;
export const mcpUrl = () => `${window.location.origin}${import.meta.env.BASE_URL}mcp`;

export function searchCurl(key: string): string {
  return [
    `curl -X POST ${apiBase()}/search \\`,
    `  -H "Authorization: Bearer ${key}" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -d '{"query": "vacation policy"}'`,
  ].join("\n");
}

/** The server name for an MCP config. Keeps only the characters MCP clients accept in names. */
export const mcpName = (name: string) =>
  name.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || "sergo";

/** An mcpServers config block for apps such as Claude Desktop and Cursor. */
export function mcpConfig(name: string, key: string): string {
  return JSON.stringify({
    mcpServers: {
      [mcpName(name)]: { type: "http", url: mcpUrl(), headers: { Authorization: `Bearer ${key}` } },
    },
  }, null, 2);
}

export function claudeCodeAdd(name: string, key: string): string {
  return `claude mcp add --transport http ${mcpName(name)} ${mcpUrl()} \\\n  --header "Authorization: Bearer ${key}"`;
}

/** A block of code that can be copied. Used by the guide page and the details pane. */
export function CodeSnippet({ code, wrap }: { code: string; wrap?: boolean }) {
  // Lines wrap in a narrow container (the details pane): with horizontal scrolling, text would
  // hide under the copy button.
  return (
    <div className={"code-snippet" + (wrap ? " wrap" : "")}>
      <pre>{code}</pre>
      <CopyButton value={code}>
        {({ copied, copy }) => (
          <UnstyledButton className="code-copy" onClick={copy} aria-label="Copy">
            {copied ? <IconCheck size={14} stroke={2} /> : <IconCopy size={14} stroke={1.8} />}
          </UnstyledButton>
        )}
      </CopyButton>
    </div>
  );
}

/**
  * The first thing to try with a key. Right after a key is created it shows the real value; in
  * the details pane it shows a placeholder, because the server keeps only a hash and cannot show
  * the key again. An agent key (`agent`) gets both API and MCP: the same key, the same access. A
  * personal key gets the API only, since MCP accepts agent keys only. The guide page has the rest.
 */
export function KeyUsage({ keyValue, masked, agent }: { keyValue: string; masked?: boolean; agent?: string }) {
  const [way, setWay] = useState<"api" | "mcp">("api");
  // A config pasted with the masked value (sgk_s_Ab••••) would get 401, so show an obvious
  // placeholder to replace.
  const key = masked ? "<your key>" : keyValue;
  const showMcp = !!agent && way === "mcp";
  return (
    <Stack gap={6}>
      {agent && (
        <SegmentedControl size="xs" value={way} onChange={(v) => setWay(v as "api" | "mcp")}
          data={[{ value: "api", label: "API" }, { value: "mcp", label: "MCP" }]} />
      )}
      {showMcp ? (
        <>
          <Text size="xs" c="dimmed">
            Add it to an AI app like Claude or Cursor. Same key, same access as the API.
            {masked && " Put your key where it says <your key>."}
          </Text>
          <CodeSnippet code={mcpConfig(agent, key)} wrap />
          <Text size="xs" c="dimmed">Or in Claude Code:</Text>
          <CodeSnippet code={claudeCodeAdd(agent, key)} wrap />
        </>
      ) : (
        <>
          <Text size="xs" c="dimmed">
            {masked ? "Send the key in the Authorization header — put yours where it says <your key>:"
              : "Try it — search once with this key:"}
          </Text>
          <CodeSnippet code={searchCurl(key)} wrap />
          {!agent && <Text size="xs" c="dimmed">For MCP, make a key for an agent.</Text>}
        </>
      )}
      <Group justify="flex-end">
        <Anchor component={Link} to="/keys/guide" size="xs">
          <Group gap={2} wrap="nowrap">How to use keys <IconArrowRight size={12} stroke={2} /></Group>
        </Anchor>
      </Group>
    </Stack>
  );
}
