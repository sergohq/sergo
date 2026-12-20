import { Checkbox, NumberInput, Select, SimpleGrid, Stack, Text, Textarea, TextInput } from "@mantine/core";
import type { OptionSchema } from "../api/types";

const typeOf = (s: OptionSchema): string => {
  const t = Array.isArray(s.type) ? s.type.find((x) => x !== "null") : s.type;
  return t ?? "string";
};

/** Turns an option key into a readable label: "chunk_size" gives "Chunk size". */
export const optionLabel = (k: string) => {
  const words = k.replace(/[_-]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

/**
 * A processor's options, drawn from the JSON Schema it announced — so a new option on
 * the processor side shows up here without a console change. Only the flat shapes appear
 * (number · boolean · string · enum); anything deeper is left as the processor's default.
 * An empty field means the processor's default, and is left out of the value.
 */
export function OptionFields({ schema, value, onChange, base, cols = 1 }: {
  schema: OptionSchema | undefined;
  value: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
  /**
   * What an empty field falls back to: the value a rule sets, or the processor's default when
   * there is none. Shown as the field's placeholder.
   */
  base?: Record<string, unknown>;
  /** How many short fields sit side by side. Long text (a prompt) always takes a full row. */
  cols?: number;
}) {
  const props = Object.entries(schema?.properties ?? {});
  if (props.length === 0) return <Text size="xs" c="dimmed">This processor takes no options.</Text>;

  const setOpt = (k: string, v: unknown) => {
    const next = { ...value };
    if (v === undefined || v === "" || v === null) delete next[k]; else next[k] = v;
    onChange(next);
  };

  // Long text does not fit a one-line field. Use a growing textarea when the default is long or
  // has line breaks.
  const long = (s: OptionSchema, k: string) => typeOf(s) === "string" && !s.enum
    && [s.default, base?.[k]].some((d) => typeof d === "string" && (d.length > 80 || d.includes("\n")));
  const fields = props.map(([k, s]) => {
    const t = typeOf(s);
    const v = value[k];
    const from = base && base[k] !== undefined ? base[k] : s.default;
    const placeholder = from !== undefined
      ? `${base && base[k] !== undefined ? "" : "default "}${String(from)}` : undefined;
    if (long(s, k)) {
      return (
        <Textarea key={k} label={optionLabel(k)} description={s.description} size="xs" autosize minRows={2}
          maxRows={8} value={typeof v === "string" ? v : ""} style={{ gridColumn: "1 / -1" }}
          onChange={(e) => setOpt(k, e.currentTarget.value || undefined)}
          placeholder={placeholder} />
      );
    }
    if (s.enum) {
      return (
        <Select key={k} label={optionLabel(k)} description={s.description} size="xs"
          data={s.enum.map((e) => String(e))}
          value={v === undefined ? null : String(v)}
          onChange={(x) => setOpt(k, x ?? undefined)} placeholder={placeholder}
          clearable comboboxProps={{ withinPortal: true }} />
      );
    }
    if (t === "boolean") {
      return (
        <Checkbox key={k} label={optionLabel(k)} description={s.description} size="xs"
          checked={Boolean(v ?? base?.[k] ?? s.default ?? false)}
          onChange={(e) => setOpt(k, e.currentTarget.checked)} />
      );
    }
    if (t === "integer" || t === "number") {
      return (
        <NumberInput key={k} label={optionLabel(k)} description={s.description} size="xs"
          value={typeof v === "number" ? v : ""}
          onChange={(x) => setOpt(k, x === "" ? undefined : Number(x))}
          min={s.minimum} max={s.maximum} allowDecimal={t === "number"}
          placeholder={placeholder} />
      );
    }
    return (
      <TextInput key={k} label={optionLabel(k)} description={s.description} size="xs"
        value={typeof v === "string" ? v : ""}
        onChange={(e) => setOpt(k, e.currentTarget.value || undefined)}
        placeholder={placeholder} />
    );
  });
  return cols > 1
    ? <SimpleGrid cols={cols} spacing="xs" verticalSpacing="xs">{fields}</SimpleGrid>
    : <Stack gap="xs">{fields}</Stack>;
}
