import { Link } from "react-router-dom";
import { Anchor, Code, Group, Stack, Table, Text, Title } from "@mantine/core";
import { IconArrowLeft } from "@tabler/icons-react";
import { apiBase, claudeCodeAdd, CodeSnippet, mcpConfig, mcpUrl, searchCurl } from "../components/KeyUsage";
import { DocsLink } from "../components/DocsLink";

/**
 * Only what a key can call. The /docs of FastAPI also contains the admin API used by the
 * console, which confuses people building an agent. Only routes that take a key
 * (current_principal) are listed here.
 */
export default function KeysGuide() {
  const base = apiBase();
  return (
    <Stack gap="xl" maw="var(--prose-max)">
      <div>
        <Anchor component={Link} to="/keys" size="sm">
          <Group gap={4}><IconArrowLeft size={14} /> Agent keys</Group>
        </Anchor>
        <Title order={1} mt="xs">Using agent keys</Title>
        <Text size="sm" c="dimmed" mt={4}>
          Send the key with every call. A call only sees what the key can read — nothing else.
          Call it from your code (API), or add a key for an agent to an AI app (MCP).
        </Text>
        {/* This page shows how to connect with this installation's address. Details of the
            tools and responses are in the reference docs. */}
        <Group gap="md" mt="xs">
          <DocsLink page="mcp/">MCP reference</DocsLink>
          <DocsLink page="http-api/">HTTP API reference</DocsLink>
        </Group>
      </div>

      <Section title="Connect">
        <Text size="sm">
          Address: <Code>{base}</Code>
        </Text>
        <Text size="sm">
          Header: <Code>Authorization: Bearer &lt;your key&gt;</Code>
        </Text>
        <Text size="sm" c="dimmed">
          Keep the key on your agent's server. Anything that reaches a browser can be copied.
        </Text>
      </Section>

      <Section title="Search">
        <Text size="sm">
          The main call. You get back the best-matching passage from each document, with where it came from.
        </Text>
        <CodeSnippet code={searchCurl("sgk_…")} />
        <Table withTableBorder={false} verticalSpacing={4} fz="sm">
          <Table.Tbody>
            <Row k="query" v="What to look for — plain words or a question" />
            <Row k="limit" v="How many documents to return (default 10)" />
            <Row k="filter" v="Narrow it: folder_ids, document_ids" />
          </Table.Tbody>
        </Table>
        <Text size="sm" c="dimmed">
          Each result in <Code>results</Code> has <Code>document</Code> (its <Code>id</Code>, <Code>name</Code>{" "}
          and <Code>folder_path</Code>), <Code>excerpt</Code> (the passage) and <Code>page</Code>.
        </Text>
      </Section>

      <Section title="Read a document">
        <Table withTableBorder={false} verticalSpacing={4} fz="sm">
          <Table.Tbody>
            <Row k="GET /documents/{id}" v="Its name, folder and status" />
            <Row k="GET /documents/{id}/chunks?page=1" v="Its text, page by page" />
            <Row k="GET /documents/{id}/original" v="The file as it was uploaded" />
          </Table.Tbody>
        </Table>
      </Section>

      <Section title="Upload">
        <Text size="sm">
          Only with a personal key that can read and write. Send the file as form data. Without a
          folder it goes to your My documents; a folder's id is in the address when you open it
          (<Code>?folder=…</Code>) and in its details.
        </Text>
        <CodeSnippet code={[
          `curl -X POST ${base}/documents \\`,
          `  -H "Authorization: Bearer sgk_uw_…" \\`,
          `  -F "file=@handbook.pdf" -F "folder_id=<folder id>" -F "preset_id=basic"`,
        ].join("\n")} />
        <Table withTableBorder={false} verticalSpacing={4} fz="sm">
          <Table.Tbody>
            <Row k="preset_id" v="Process it as it arrives. Without one it waits as Not processed until someone picks a preset in the console" />
            <Row k="model_id" v="When the preset reads this file with a language model — which model" />
            <Row k="max_credits" v="With model_id: the most this file may cost. If the estimate is higher it isn't processed, and the document says why" />
          </Table.Tbody>
        </Table>
        <Text size="sm" c="dimmed">
          <Code>GET /presets</Code> lists the presets you can use, by id, with what each does for each file type;{" "}
          <Code>GET /models</Code> lists the models and their prices.
        </Text>
      </Section>

      <Section title="Say who's asking">
        <Text size="sm">
          If your agent answers people, add <Code>X-Sergo-End-User: &lt;their name or id&gt;</Code>.
          It's only written to the audit log — it doesn't change what the key can read.
        </Text>
      </Section>

      <Section title="Use with AI apps (MCP)">
        <Text size="sm">
          A key for an agent also works in AI apps like Claude or Cursor — same key, same access.
          Personal keys don't work here.
        </Text>
        <Text size="sm">
          Address: <Code>{mcpUrl()}</Code>
        </Text>
        <CodeSnippet code={mcpConfig("hr-handbook", "sgk_s_…")} />
        <Text size="sm" c="dimmed">Or in Claude Code:</Text>
        <CodeSnippet code={claudeCodeAdd("hr-handbook", "sgk_s_…")} />
        <Text size="sm" c="dimmed">
          The model gets the key's name and description, so it knows when to use it, and four tools:{" "}
          <Code>search</Code>, <Code>list_documents</Code>, <Code>read_document</Code> and{" "}
          <Code>view_page</Code>. Name it after what the documents are
          (hr-handbook rather than hr-bot), and say in the description what they cover and when to use them.
          Names use lowercase letters, numbers and dashes, because apps put them in front of the tool names.
          The API doesn't use the name or description.
        </Text>
      </Section>

      <Section title="Replace a key">
        <Text size="sm">
          Roll the key in Agent keys to get a new value. You pick how long the old value keeps working —
          right away, or up to 7 days — so you can move the agent to the new one first. Until then the
          key's details show when the old value was last used; end it early once nothing uses it.
        </Text>
      </Section>

      <Section title="When something's wrong">
        <Table withTableBorder={false} verticalSpacing={4} fz="sm">
          <Table.Tbody>
            <Row k="401" v="The key is wrong, was revoked, or is an old value that has stopped working" />
            <Row k="404" v="The document doesn't exist, or the key can't read it" />
            <Row k="422 empty_scope" v="Everything the key could read was deleted — edit what it can read" />
            <Row k="403 personal_key" v="MCP only takes a key for an agent" />
          </Table.Tbody>
        </Table>
      </Section>
    </Stack>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Stack gap={8}>
      <Text fw={600}>{title}</Text>
      {children}
    </Stack>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <Table.Tr>
      <Table.Td w={260} style={{ verticalAlign: "top" }}><Code>{k}</Code></Table.Td>
      <Table.Td><Text size="sm" c="dimmed">{v}</Text></Table.Td>
    </Table.Tr>
  );
}
