/** The name and description fields of an agent key, shared by the dialogs that make and edit one. */

import { TextInput, Textarea } from "@mantine/core";

/**
 * Description field, shared by the create dialog and the rename dialog. Optional, but AI apps
 * use it to decide when to use the key.
 */
export function DescriptionInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <Textarea label="What it's for" autosize minRows={2} maxRows={5} mb="md"
      description={"Sent to the AI model over MCP so it knows when to use this key. If it reads several "
        + "folders, give each a line on what it holds. The API doesn't use it. Optional."}
      placeholder="Company HR policies, leave and benefits. Use it to answer employees' HR questions."
      value={value} onChange={(e) => onChange(e.currentTarget.value)} />
  );
}

/** Same rule as keys.AGENT_NAME on the server. It becomes the MCP server name, the prefix of
 *  the tool names. */
const AGENT_NAME = /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/;

export const agentNameOk = (n: string) => n.length >= 2 && n.length <= 32 && AGENT_NAME.test(n);

/**
 * Agent name field. Lowercases as you type and turns spaces into dashes ("HR Handbook" →
 * "hr-handbook"). If the name still breaks the rule, the rule is shown right there.
 */
export function AgentNameInput({ value, onChange, mb }: { value: string; onChange: (v: string) => void; mb?: string }) {
  const bad = value.length > 0 && !agentNameOk(value);
  return (
    <TextInput label="Agent name" placeholder="hr-handbook" data-autofocus mb={mb}
      description="Lowercase letters, numbers and dashes. AI apps see it over MCP."
      error={bad ? "Use 2–32 lowercase letters, numbers and dashes, starting with a letter" : undefined}
      value={value} onChange={(e) => onChange(e.currentTarget.value.toLowerCase().replace(/\s+/g, "-"))} />
  );
}
