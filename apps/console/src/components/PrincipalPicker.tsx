/**
 * Managers are picked from a search, not typed from memory — identifiers
 * can't be recalled reliably. Both shapes share one lookup: GET /people, debounced.
 * Some installs only find a whole username (people_search: exact) — then the
 * prompts ask for that instead of a name.
 */
import { useEffect, useRef, useState } from "react";
import {
  Avatar, Combobox, Group, Loader, Pill, PillsInput, Text, TextInput, useCombobox,
} from "@mantine/core";
import { IconPlus, IconSearch } from "@tabler/icons-react";
import { api } from "../api/client";
import { initials, principalName } from "./Principal";
import type { Person, PersonList } from "../api/types";

const EXACT_PLACEHOLDER = "Full username or email";

function useHits(query: string) {
  const [hits, setHits] = useState<Person[]>([]);
  const [busy, setBusy] = useState(false);
  const [exact, setExact] = useState(false);
  const seq = useRef(0);
  // The server says whether the lookup is exact even for an empty q (which is not counted against
  // the rate limit), so the prompt is right before the user types.
  useEffect(() => {
    api<PersonList>("/people").then((r) => setExact(r.exact)).catch(() => {});
  }, []);
  useEffect(() => {
    const term = query.trim();
    const mine = ++seq.current; // a late response must not overwrite newer input
    if (!term) {
      setHits([]);
      setBusy(false);
      return;
    }
    setBusy(true);
    const t = setTimeout(() => {
      api<PersonList>(`/people?q=${encodeURIComponent(term)}`)
        .then((r) => {
          if (seq.current === mine) { setHits(r.items); setExact(r.exact); setBusy(false); }
        })
        .catch(() => { if (seq.current === mine) { setHits([]); setBusy(false); } });
    }, exact ? 500 : 200); // exact: a partly typed name cannot match, so wait longer
    return () => clearTimeout(t);
  }, [query, exact]);
  return { hits, busy, exact };
}

/**
  * People already added are locked instead of removed from the results, so it is clear why a
  * found person cannot be picked. A row looks like a row of the managers list (avatar, name,
  * username below). A selectable row has a + on the right and is filled on hover: with text alone
  * it could not be told apart from the hint line at the bottom of the dropdown.
 */
function HitOptions({ hits, busy, exact, query, taken, takenNote }: {
  hits: Person[];
  busy: boolean;
  exact: boolean;
  query: string;
  taken: Set<string>;
  takenNote: string;
}) {
  if (!query.trim()) {
    return (
      <Combobox.Empty>{exact ? "Type their whole username or email" : "Type a name or username"}</Combobox.Empty>
    );
  }
  if (busy && hits.length === 0) return <Combobox.Empty><Loader size={12} color="gray" /></Combobox.Empty>;
  if (hits.length === 0) {
    return (
      <Combobox.Empty>{exact ? "No one with exactly that username" : "No one matches"}</Combobox.Empty>
    );
  }
  return (
    <>
      {hits.map((h) => {
        const held = taken.has(h.username);
        const name = principalName(h);
        return (
          <Combobox.Option key={h.username} value={h.username} disabled={held} className="hit-option">
            <Group gap={10} wrap="nowrap">
              <Avatar size={28} radius="xl" color="gray">
                <Text size="xs" fw={600}>{initials(name ?? h.username)}</Text>
              </Avatar>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm" truncate>{name ?? h.username}</Text>
                <Text size="xs" c="dimmed" truncate>
                  {[h.username, held ? takenNote : h.title].filter(Boolean).join(" · ")}
                </Text>
              </div>
              {!held && <IconPlus size={16} stroke={1.8} className="hit-add" />}
            </Group>
          </Combobox.Option>
        );
      })}
    </>
  );
}

/** One-shot picker — choosing someone is the action (add manager panels). */
export function PrincipalSearch({ onPick, taken = [], takenNote = "Already a manager",
  ariaLabel, placeholder = "Search by name or username", size = "xs", style }: {
  onPick: (hit: Person) => void;
  taken?: string[];
  takenNote?: string;
  ariaLabel: string;
  placeholder?: string;
  size?: string;
  style?: React.CSSProperties;
}) {
  const combobox = useCombobox({ onDropdownClose: () => combobox.resetSelectedOption() });
  const [query, setQuery] = useState("");
  const { hits, busy, exact } = useHits(query);
  const takenSet = new Set(taken);

  return (
    <Combobox store={combobox} withinPortal shadow="md"
      onOptionSubmit={(val) => {
        const h = hits.find((x) => x.username === val);
        if (!h || takenSet.has(h.username)) return;
        onPick(h);
        setQuery("");
        combobox.closeDropdown();
      }}>
      <Combobox.Target>
        <TextInput size={size} style={style} aria-label={ariaLabel}
          placeholder={exact ? EXACT_PLACEHOLDER : placeholder}
          leftSection={<IconSearch size={13} stroke={1.6} />}
          rightSection={busy ? <Loader size={12} color="gray" /> : undefined}
          value={query}
          onChange={(e) => {
            setQuery(e.currentTarget.value);
            combobox.openDropdown();
            combobox.updateSelectedOptionIndex();
          }}
          onFocus={() => combobox.openDropdown()}
          onBlur={() => combobox.closeDropdown()} />
      </Combobox.Target>
      <Combobox.Dropdown>
        <Combobox.Options>
          <HitOptions hits={hits} busy={busy} exact={exact} query={query} taken={takenSet}
            takenNote={takenNote} />
        </Combobox.Options>
      </Combobox.Dropdown>
    </Combobox>
  );
}

/** Pill collector — for forms that take the list now and submit later. */
export function PrincipalMultiPick({ value, onChange, label, description, placeholder = "Search by name or username" }: {
  value: Person[];
  onChange: (next: Person[]) => void;
  label?: string;
  description?: string;
  placeholder?: string;
}) {
  const combobox = useCombobox({ onDropdownClose: () => combobox.resetSelectedOption() });
  const [query, setQuery] = useState("");
  const { hits, busy, exact } = useHits(query);
  const takenSet = new Set(value.map((v) => v.username));

  return (
    <Combobox store={combobox} withinPortal shadow="md"
      onOptionSubmit={(val) => {
        const h = hits.find((x) => x.username === val);
        if (!h || takenSet.has(h.username)) return;
        onChange([...value, h]);
        setQuery("");
      }}>
      <Combobox.DropdownTarget>
        <PillsInput label={label} description={description} onClick={() => combobox.openDropdown()}>
          <Pill.Group>
            {value.map((v) => (
              <Pill key={v.username} withRemoveButton
                onRemove={() => onChange(value.filter((x) => x.username !== v.username))}>
                <span className="mono">{v.username}</span>
              </Pill>
            ))}
            <Combobox.EventsTarget>
              <PillsInput.Field
                value={query}
                placeholder={value.length === 0 ? (exact ? EXACT_PLACEHOLDER : placeholder) : undefined}
                onFocus={() => combobox.openDropdown()}
                onBlur={() => combobox.closeDropdown()}
                onChange={(e) => {
                  setQuery(e.currentTarget.value);
                  combobox.openDropdown();
                  combobox.updateSelectedOptionIndex();
                }}
                onKeyDown={(e) => {
                  if (e.key === "Backspace" && query.length === 0) {
                    e.preventDefault();
                    onChange(value.slice(0, -1));
                  }
                }} />
            </Combobox.EventsTarget>
          </Pill.Group>
        </PillsInput>
      </Combobox.DropdownTarget>
      <Combobox.Dropdown>
        <Combobox.Options>
          <HitOptions hits={hits} busy={busy} exact={exact} query={query} taken={takenSet}
            takenNote="Already picked" />
        </Combobox.Options>
      </Combobox.Dropdown>
    </Combobox>
  );
}
