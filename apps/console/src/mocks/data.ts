import type {
  AdminPreset, AuditEntry, Doc, Folder, JobQueue, Manager, PersonalKey, PersonRef, PresetRule, PreviousValue,
  Processing, Processor, ProcessorInstance, ProviderKindInfo, TrashItem, User,
} from "../api/types";
import type { IndexDef, Orphans } from "../api/types";

// Times are produced in the server's shape (ISO 8601 with an offset): if the mocks returned
// display strings, the console's date handling could not be checked. They are computed at load
// time, because with fixed values "10 minutes ago" would be wrong a day later.
const MIN = 60_000, HOUR = 60 * MIN, DAY = 24 * HOUR;
const ago = (ms: number) => new Date(Date.now() - ms).toISOString();
const ahead = (ms: number) => new Date(Date.now() + ms).toISOString();

// ── People ──────────────────────────────────────────────
export const users: User[] = [
  { id: "admin", username: "admin", name: "Site Admin", role: "admin", title: "Bootstrap admin" },
  { id: "ava-hr", username: "ava-hr", name: "Ava Bennett", role: "user", title: "People team · HR document manager" },
  { id: "noah-developer", username: "noah-developer", name: "Noah Carter", role: "user", title: "Engineering · builds the agents" },
  { id: "mia-sales", username: "mia-sales", name: "Mia Torres", role: "user", title: "Sales · contracts" },
  // Waiting for approval, so the pending section of Admin › Users shows in mock mode too.
  // Right after sign-up the display name equals the username, as on the server.
  { id: "leo-finance", username: "leo-finance", name: "leo-finance", role: "user", title: "" },
  // Someone who left: deactivated, and the admin took over legacy-bot ("Owner left" in
  // Admin › All keys).
  { id: "ethan-wu", username: "ethan-wu", name: "Ethan Wu", role: "user", title: "Sales · left in July" },
];

// ── Folders (only direct grants are listed; effective managers are computed) ────────
interface RawFolder {
  id: string; name: string; parent_id: string | null;
  synced?: boolean; personal?: boolean; direct: PersonRef[];
}
const rawFolders: RawFolder[] = [
  { id: "f-hr", name: "HR", parent_id: "f-p-ava-hr", direct: [
    { username: "ava-hr", name: "Ava Bennett" },
  ]},
  { id: "f-hr-rules", name: "Rules", parent_id: "f-hr", direct: [] },
  { id: "f-hr-eval", name: "Reviews", parent_id: "f-hr", direct: [
    { username: "ava-hr", name: "Ava Bennett" },
  ]},
  { id: "f-sales", name: "Sales", parent_id: "f-p-mia-sales", direct: [] },
  { id: "f-sales-prop", name: "Proposals", parent_id: "f-sales", direct: [] },
  { id: "f-sales-contract", name: "Contracts", parent_id: "f-sales", direct: [
    { username: "mia-sales", name: "Mia Torres" },
  ]},
  { id: "f-policy", name: "Company policies", parent_id: "f-p-admin", direct: [
    { username: "ava-hr", name: "Ava Bennett" },
    { username: "noah-developer", name: "Noah Carter" },
  ]},
  { id: "f-product", name: "Product", parent_id: "f-p-noah-developer", direct: [
    { username: "noah-developer", name: "Noah Carter" },
  ]},
  { id: "f-product-spec", name: "Specs", parent_id: "f-product", direct: [] },
  { id: "f-wiki", name: "Wiki (synced)", parent_id: "f-p-noah-developer", synced: true, direct: [
    { username: "noah-developer", name: "Noah Carter" },
  ]},
  // Personal roots: one per user, named after the user and managed by them.
  { id: "f-p-ava-hr", name: "Ava Bennett", parent_id: null, personal: true, direct: [
    { username: "ava-hr", name: "Ava Bennett" },
  ]},
  { id: "f-p-noah-developer", name: "Noah Carter", parent_id: null, personal: true, direct: [
    { username: "noah-developer", name: "Noah Carter" },
  ]},
  { id: "f-p-mia-sales", name: "Mia Torres", parent_id: null, personal: true, direct: [
    { username: "mia-sales", name: "Mia Torres" },
  ]},
  { id: "f-p-admin", name: "Site Admin", parent_id: null, personal: true, direct: [
    { username: "admin", name: "Site Admin" },
  ]},
  // The root of the person who left (Ethan). Nobody manages it. It is handed over in
  // Admin › All documents (Hand over).
  { id: "f-p-ethan-wu", name: "Ethan Wu", parent_id: null, personal: true, direct: [
    { username: "ethan-wu", name: "Ethan Wu" },
  ]},
  { id: "f-ethan-clients", name: "Client files", parent_id: "f-p-ethan-wu", direct: [] },
];

function effectiveManagers(f: RawFolder): Manager[] {
  const own: Manager[] = f.direct.map((m) => ({ ...m, inherited_from: null, owner: false }));
  if (!f.parent_id) return own;
  const parent = rawFolders.find((p) => p.id === f.parent_id)!;
  const inherited = effectiveManagers(parent).map((m) => ({
    ...m, inherited_from: m.inherited_from ?? { id: parent.id, name: parent.name },
  }));
  // A person who is both direct and inherited is listed once, as in the server's
  // effective_managers.
  const all = [...own, ...inherited];
  return all.filter((m, i) => all.findIndex((x) => x.username === m.username) === i);
}

/**
 * The owner (username) of the personal root the folder is in. Used for the ownership transfer
 * in the move preview.
 */
export function folderRootOwner(id: string): string | undefined {
  // Walks up `folders`, which also holds folders created during the mock session.
  let top = folders.find((x) => x.id === id);
  while (top?.parent_id) top = folders.find((x) => x.id === top!.parent_id);
  return top?.personal ? (top.managers.find((m) => m.owner) ?? top.managers[0])?.username : undefined;
}

/**
 * The owner of the personal root the folder is in. The same rule as the server's root_owners
 * (it does not depend on where inheritance is cut).
 */
function rootOwner(f: RawFolder): string | undefined {
  let top = f;
  while (top.parent_id) top = rawFolders.find((p) => p.id === top.parent_id)!;
  return top.personal ? top.direct[0]?.username : undefined;
}

/** own_root depends on the viewer, so it is filled in on output (folderOut in handlers). */
export type MockFolder = Omit<Folder, "own_root">;

export const folders: MockFolder[] = rawFolders.map((f) => {
  const owner = rootOwner(f);
  const managers = effectiveManagers(f).map((m) => ({ ...m, owner: m.username === owner }));
  const maker = users.find((u) => u.username === owner);
  return {
    id: f.id, name: f.name, parent_id: f.parent_id, synced: !!f.synced, personal: !!f.personal,
    // The owner comes first, in the same order as the server.
    managers: [...managers].sort((a, b) => Number(b.owner) - Number(a.owner)),
    created_at: "2026-07-01T09:00:00+09:00",
    created_by: maker ? { username: maker.username, name: maker.name } : null,
  };
});

/** The canonical path, with physical names as they are (as in the server's folder_path). */
export const folderPath = (id: string): string => folderPathFor(id, null);

/**
 * The same rule as the server's folder_path_for: in paths for display, a personal root is not
 * shown under the person's bare name.
 */
export function folderPathFor(id: string, viewerId: string | null): string {
  // Folders created during the mock session are only in `folders`. Only the name and the
  // parent are used to join the path.
  const f = rawFolders.find((x) => x.id === id) ?? folders.find((x) => x.id === id);
  if (!f) return "(deleted)";
  if (f.parent_id) return `${folderPathFor(f.parent_id, viewerId)}/${f.name}`;
  // "" means no viewer (a key): as in the server's key_folder_path, a root is always
  // "<name>'s documents".
  if (viewerId !== null && f.personal) {
    return viewerId && f.id === `f-p-${viewerId}` ? "My documents" : `${f.name}'s documents`;
  }
  return f.name;
}

// Whether the person is among the effective managers of the folder, as in the server's
// effective_managers.
export function isManagerOf(userId: string, folderId: string): boolean {
  const u = users.find((x) => x.id === userId);
  if (!u) return false;
  const f = folders.find((x) => x.id === folderId);
  return !!f && f.managers.some((m) => m.username === u.username);
}

// Visibility on the everyday screens (documents, search): an admin too sees only what they
// manage. All metadata is visible on the admin screens only, and content is not by default.
export function visibleFolderIds(userId: string): string[] {
  return folders.filter((f) => isManagerOf(userId, f.id)).map((f) => f.id);
}

// ── Documents ───────────────────────────────────────────
const OFFICE = ["pptx", "docx", "xlsx", "ppt", "doc", "xls", "odt", "odp", "ods"];
const rule = (formats: string[], read_as: string | null, processor_id: string, processor_name: string,
  uses_model = false): PresetRule =>
  ({ formats, read_as, processor: { id: processor_id, name: processor_name }, uses_model, options: {},
    missing: false, not_running: false, source: "default", default: null });
/** The rules of Basic that the install suggests, in the shape of the server's preset_defaults. */
export const basicRules: PresetRule[] = [
  rule(["pdf"], null, "read-pdf.pypdfium2", "PDF text layer"),
  rule(["md", "txt"], null, "read-text.plain", "Plain text"),
  rule(["docx"], null, "read-docx.python-docx", "Word text"),
  rule(OFFICE.filter((f) => f !== "docx").sort(), "pdf", "read-pdf.pypdfium2", "PDF text layer"),
];
/**
 * The rule that reads a format in a preset. The same rule as the server's
 * presets.plan_format.
 */
export const ruleOf = (p: AdminPreset | undefined, ext: string) => p?.rules.find((r) => r.formats.includes(ext));

/**
 * The processing status without a job: a document that was never processed, or one removed
 * from search.
 */
export const NOT_PROCESSED: Processing = {
  status: "none", waiting_for: null, stalled: false, retry_at: null, preset: null, processor: null,
  error: null, warnings: [], changed_at: null, rendition_format: null, done_page_count: null,
};
const BASIC = { id: "basic", name: "Basic" };

/**
 * A reference to a person by name. For people not in `users` (someone who left, the sync)
 * a username is made up from the name.
 */
function personByName(name: string): PersonRef {
  const u = users.find((x) => x.name === name);
  return u ? { username: u.username, name: u.name }
    : { username: name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""), name };
}

/**
 * Document id to the original preview and the text of the first chunk. Doc has no such
 * fields; the mock original, chunks and search read them.
 */
export const docText: Record<string, { original: string; extract: string }> = {};

/**
 * Makes one mock document. The processing status is written in the shape the server derives
 * from the latest job.
 */
function doc(
  id: string, folder_id: string, name: string, uploaded_by: string, uploaded_at: string,
  original: string, extract: string,
  extra: Partial<Omit<Doc, "processing">> & { processing?: Partial<Processing> } = {},
): Doc {
  const ext = name.split(".").pop()!.toLowerCase();
  const r = basicRules.find((x) => x.formats.includes(ext));
  docText[id] = { original, extract };
  const { processing, ...rest } = extra;
  return {
    id, folder_id, name, format: ext, size_bytes: null, page_count: null, pages_estimated: ext === "docx",
    processing: { ...NOT_PROCESSED, status: "done", preset: r ? BASIC : null,
      processor: r ? r.processor : null,
      rendition_format: r?.read_as ?? null, changed_at: uploaded_at, ...processing },
    chunk_count: 12, indexed: true, deferred_approval: null, shared_with: [],
    uploaded_by: personByName(uploaded_by), uploaded_at, ...rest,
  };
}

export const docs: Doc[] = [
  doc("d1", "f-hr-rules", "Employee_Handbook.pdf", "Ava Bennett", "2026-08-02T09:20:00+09:00",
    "Article 23 (Annual paid leave) ① An employee who worked at least 80% of the days in 1 year is given 15 days of paid leave.\n② An employee with 3 or more years of service is given 1 more day of paid leave for every 2 years of continuous service beyond the first 1 year.",
    "Article 23 (Annual paid leave) An employee who worked at least 80% of the days in 1 year is given 15 days of paid leave. An employee with 3 or more years of service gets 1 more day for every 2 years.",
  ),
  doc("d2", "f-hr-rules", "Parental_Leave_Guidelines.docx", "Ava Bennett", "2026-08-03T09:20:00+09:00",
    "Parental leave is open to employees with a child aged 8 or under, for up to 1 year. Pay follows the employment insurance rules.",
    "Parental leave is open to employees with a child aged 8 or under, for up to 1 year."),
  doc("d3", "f-hr-rules", "2026_Salary_Table.xlsx", "Sofia Reyes", "2026-08-05T09:20:00+09:00",
    "[Table] Salary bands by grade — includes 3 merged cells",
    "Grade | Min | Max\nAssociate | 3,800 | 4,600\nSenior | 4,400 | 5,400",
    { page_count: 8,
      processing: { warnings: ["2 of 8 pages have no text"], changed_at: "2026-08-05T09:21:00+09:00" } }),
  doc("d4", "f-hr-eval", "2025_Performance_Review_Criteria.pdf", "Ava Bennett", "2026-07-28T09:20:00+09:00",
    "A review covers results (60%) and competencies (40%). Grades are S/A/B/C/D, 5 levels.",
    "A review covers results (60%) and competencies (40%). There are 5 grades."),
  doc("d5", "f-hr-eval", "Review_Meeting_Script.hwp", "Ava Bennett", "2026-08-10T09:20:00+09:00",
    "(HWP original)", "",
    { chunk_count: 0, indexed: false,
      processing: { status: "failed", preset: BASIC, error: "Basic can't read .hwp",
                    changed_at: "2026-08-10T09:20:01+09:00" } }),
  doc("d6", "f-policy", "Security_Policy.pdf", "Owen Fields", "2026-07-15T09:20:00+09:00",
    "Company documents must not be uploaded to outside cloud services. Exceptions need the security team's approval.",
    "Company documents must not be uploaded to outside cloud services. Exceptions need the security team's approval."),
  doc("d7", "f-policy", "Expense_Policy.pdf", "Owen Fields", "2026-07-15T09:20:00+09:00",
    "Corporate card statements are due by the 5th of the following month. Entertainment over 100,000 won needs approval in advance.",
    "Corporate card statements are due by the 5th of the following month. Entertainment over 100,000 won needs approval in advance."),
  doc("d8", "f-policy", "Remote_Work_Policy.pdf", "Owen Fields", "2026-08-14T09:20:00+09:00",
    "Remote work is allowed up to 2 days a week with the team lead's approval. The security pledge is renewed every year.",
    "Remote work is allowed up to 2 days a week with the team lead's approval. The security pledge is renewed every year."),
  doc("d9", "f-sales-prop", "Proposal_Hanbit_Industries.pptx", "Mia Torres", "2026-08-09T09:20:00+09:00",
    "(24 slides — 6 charts)", "1. Project overview… 2. Expected benefits…",
    { processing: { status: "queued", waiting_for: "conversion", changed_at: ago(2 * MIN) },
      chunk_count: 0, indexed: false }),
  doc("d10", "f-sales-contract", "Standard_Contract.docx", "Mia Torres", "2026-08-01T09:20:00+09:00",
    "Article 5 (Payment) The client pays within 30 days after acceptance is complete.",
    "Article 5 (Payment) The client pays within 30 days after acceptance is complete."),
  doc("d11", "f-product", "Architecture_Overview.md", "Noah Carter", "2026-08-11T09:20:00+09:00",
    "The search engine is fixed to OpenSearch alone. The query builder is the only enforcement point.",
    "The search engine is fixed to OpenSearch alone. The query builder is the only enforcement point."),
  doc("d12", "f-product-spec", "API_Spec.md", "Noah Carter", "2026-08-12T09:20:00+09:00",
    "Authentication is Authorization Bearer only — the sgk_ prefix tells a key from a token.",
    "Authentication is Authorization Bearer only — the sgk_ prefix tells a key from a token."),
  doc("d14", "f-p-ava-hr", "Labor_Consultation_Memo.docx", "Ava Bennett", "2026-08-16T09:20:00+09:00",
    "3 questions about parental leave — notes on whether the rules need revising.", "3 questions about parental leave — notes on whether the rules need revising."),
  doc("d15", "f-p-noah-developer", "Company_Strategy_Draft.pptx", "Noah Carter", "2026-08-15T09:20:00+09:00",
    "2027 product strategy draft — not to be shared outside.", "2027 product strategy draft — not to be shared outside."),
  doc("d18", "f-ethan-clients", "Hanbit_Industries_Meeting_Notes.md", "Ethan Wu", "2026-06-30T09:20:00+09:00",
    "Asked to reschedule the delivery — reply by the end of July.", "Asked to reschedule the delivery — reply by the end of July."),
  doc("d13", "f-wiki", "Onboarding_Guide.md", "(sync)", "2026-08-15T09:20:00+09:00",
    "Day one: accounts issued, security training. Week one: a tour of the codebase.", "Day one: accounts issued, security training. Week one: a tour of the codebase."),
  // Two documents that are not in search: one never processed, one removed from search.
  doc("d16", "f-wiki", "Meeting_Notes_Archive_2019-2024.md", "(sync)", "2026-08-15T09:20:00+09:00",
    "(6 years of meeting notes — 4,200 pages)", "",
    { chunk_count: 0, indexed: false, processing: NOT_PROCESSED }),
  doc("d17", "f-wiki", "Incident_Postmortems_All.md", "(sync)", "2026-08-15T09:20:00+09:00",
    "2023-04 search outage postmortem: the cause was connection pool exhaustion…", "2023-04 search outage postmortem: the cause was connection pool exhaustion…",
    { chunk_count: 0, indexed: false, processing: NOT_PROCESSED }),
];

/**
 * Single files shared directly: document id to recipients (usernames). They do not appear
 * through a folder; they show under Shared with me.
 */
export const docShares: Record<string, string[]> = {
  d14: ["noah-developer"], // Ava's labor consultation memo, shared with Noah only
};

// ── Agent keys: one value each; rolling replaces it ─────────────
/**
 * One row of the server's agent_keys. The scope holds ids only; names and paths are resolved
 * on output (`deleted` when the item is gone).
 */
export interface MockAgentKey {
  id: string; name: string; description: string | null; created_at: string;
  scope: { type: "folder" | "document"; id: string }[];
  managers: PersonRef[];
  /** Null: revoked by an admin. */
  masked: string | null;
  /** Who was given the current value (username). */
  issued_by: string | null;
  issued_at: string | null;
  last_used_at: string | null;
  previous: PreviousValue | null;
}
export const agentKeys: MockAgentKey[] = [
  {
    // Being rolled: the old value still works ("Old value" and "End it now" in the details
    // pane).
    id: "acc-hr", name: "hr-faq-bot", created_at: "2026-08-04T14:32:00+09:00",
    description: "Company HR rules and policies. Use it to answer employees' questions about leave and benefits.",
    scope: [{ type: "folder", id: "f-hr-rules" }, { type: "folder", id: "f-policy" }],
    managers: [{ username: "ava-hr", name: "Ava Bennett" }],
    masked: "sgk_s_a3Kd••••••••Qz4m", issued_by: "ava-hr", issued_at: ago(3 * HOUR),
    last_used_at: ago(10 * MIN),
    previous: { masked: "sgk_s_p8Wn••••••••Xc2r", expires_at: ahead(21 * HOUR), last_used_at: ago(2 * HOUR) },
  },
  {
    // The person who was given the value (Ethan) left and is no longer a manager. Nothing is
    // cut off automatically; this is only reported.
    id: "acc-sales", name: "sales-assistant", created_at: "2026-06-20T14:32:00+09:00",
    description: "Sales proposals and contract templates.",
    scope: [{ type: "folder", id: "f-sales" }],
    managers: [{ username: "mia-sales", name: "Mia Torres" }],
    masked: "sgk_s_m2Tq••••••••Vb7k", issued_by: "ethan-wu", issued_at: "2026-06-20T14:32:00+09:00",
    last_used_at: ago(3 * DAY), previous: null,
  },
  {
    id: "acc-dev", name: "dev-docs-bot", created_at: "2026-08-12T14:32:00+09:00", description: null,
    // A single document: the expense policy (d7).
    scope: [{ type: "folder", id: "f-product" }, { type: "document", id: "d7" }],
    managers: [{ username: "noah-developer", name: "Noah Carter" }],
    masked: "sgk_s_j5Rd••••••••Na9s", issued_by: "noah-developer", issued_at: "2026-08-12T14:32:00+09:00",
    last_used_at: ago(HOUR), previous: null,
  },
  {
    // An admin revoked the value. The key remains and works again once a manager rolls it.
    id: "acc-onboard", name: "onboarding-bot", created_at: "2026-08-15T14:32:00+09:00", description: null,
    scope: [{ type: "folder", id: "f-wiki" }],
    managers: [{ username: "noah-developer", name: "Noah Carter" }],
    masked: null, issued_by: "noah-developer", issued_at: "2026-08-15T14:32:00+09:00",
    last_used_at: null, previous: null,
  },
  {
    // The owner (Ethan) left and the admin took over automatically. The folder it read has been
    // deleted too, so searches fail.
    id: "acc-legacy", name: "legacy-bot", created_at: "2026-05-02T14:32:00+09:00", description: null,
    scope: [{ type: "folder", id: "f-gone" }],
    managers: [{ username: "admin", name: "Site Admin" }, { username: "ethan-wu", name: "Ethan Wu" }],
    masked: "sgk_s_z1Ub••••••••Gh3e", issued_by: "ethan-wu", issued_at: "2026-05-02T14:32:00+09:00",
    last_used_at: ago(94 * DAY), previous: null,
  },
];

// Personal keys, per user id.
export const personalKeys: Record<string, PersonalKey[]> = {
  "noah-developer": [{ id: "pk-noah-developer-1", access: "read", folder_ids: [],
    masked: "sgk_u_c4Hf••••••••Wm1p", created_at: "2026-08-12T10:05:00+09:00", last_used_at: ago(4 * HOUR),
    previous: null }],
  "ava-hr": [],
  "mia-sales": [],
  admin: [],
};

// ── Trash and audit ─────────────────────────────────────
export const trash: TrashItem[] = [
  { id: "t1", name: "2024_Salary_Table(old).xlsx", kind: "document", folder_path: "HR/Rules",
    deleted_by: { username: "sofia-reyes", name: "Sofia Reyes" }, deleted_at: ago(8 * DAY), purge_at: ahead(22 * DAY) },
];

// The same wording the server records. For a key, the actor is its masked value.
const auditRows: (Omit<AuditEntry, "id" | "end_user" | "key_name" | "detail"> & Partial<Pick<AuditEntry, "detail">>)[] = [
  { created_at: ago(2 * MIN), actor: "sgk_s_a3Kd••••••••Qz4m", action: "mcp text read", target: "Employee_Handbook.pdf (page 1)" },
  { created_at: ago(3 * MIN), actor: "sgk_s_a3Kd••••••••Qz4m", action: "mcp search", target: "\"leave carryover\" → 3 results",
    detail: { query: "leave carryover", results: 3, limit: 10, index: "default" } },
  { created_at: ago(4 * MIN), actor: "sgk_s_a3Kd••••••••Qz4m", action: "details read", target: "Employee_Handbook.pdf" },
  { created_at: ago(5 * MIN), actor: "sgk_s_a3Kd••••••••Qz4m", action: "listing", target: "whole scope (11 documents)" },
  { created_at: ago(HOUR), actor: "Ava Bennett", action: "manager added", target: "HR/Reviews ← Ava Bennett" },
  { created_at: ago(2 * HOUR), actor: "sgk_s_m2Tq••••••••Vb7k", action: "search", target: "\"late delivery penalty\" → 1 result",
    detail: { query: "late delivery penalty", results: 1, limit: 10, index: "default" } },
  { created_at: ago(DAY), actor: "Sofia Reyes", action: "deleted (to trash)", target: "2024_Salary_Table(old).xlsx" },
  { created_at: ago(40 * DAY), actor: "Site Admin", action: "agent key inherited",
    target: "legacy-bot → Site Admin (automatic — its only manager was deactivated)" },
  { created_at: ago(40 * DAY), actor: "Site Admin", action: "user deactivated", target: "Ethan Wu" },
];
// Newest first; ids are increasing numbers as on the server. One row has a person reported by
// the agent (X-Sergo-End-User).
export const audit: AuditEntry[] = auditRows.map((e, i) => ({
  id: auditRows.length - i, end_user: i === 1 ? "jlee@example.com" : null, key_name: null, detail: null, ...e,
}));


const SPLIT = {
  type: "object",
  properties: {
    splitter: { type: "string", enum: ["page", "window"], default: "page",
      description: "page: a page is one chunk, split at headings, paragraphs, table rows and sentences only when it is over the token cap. window: fixed-size character windows" },
    chunk_tokens: { type: "integer", default: 512, minimum: 64, maximum: 8000, description: "Max tokens per chunk (page)" },
    chunk_size: { type: "integer", default: 1200, minimum: 200, description: "Max characters per chunk (window)" },
    overlap: { type: "integer", default: 100, minimum: 0, description: "Characters shared by neighbouring chunks (window)" },
  },
  additionalProperties: false,
};

/**
 * What a container announces about itself, in the shape of the server's `processors`
 * table.
 */
const proc = (p: Pick<Processor, "id" | "version" | "kind" | "name" | "input_formats"> & Partial<Processor>): Processor => ({
  description: "", output_format: null, options_schema: {}, uses_model: false, default_input_tokens_per_page: null,
  default_output_tokens_per_page: null,
  alive: true, last_seen_at: ago(5_000), image: "baseline", ...p,
});
export const processors: Processor[] = [
  proc({ id: "read-pdf.pypdfium2", version: "1.0+pypdfium2-5.14.0", kind: "read", name: "PDF text layer", input_formats: ["pdf"],
    description: "Reads the text already in the PDF. No OCR — scanned pages come out empty.", options_schema: SPLIT }),
  proc({ id: "read-docx.python-docx", version: "1.0+python-docx1.2.0", kind: "read", name: "Word text",
    input_formats: ["docx"], options_schema: SPLIT,
    description: "Reads paragraphs, headings, lists and tables straight from the .docx — no PDF, no page numbers." }),
  proc({ id: "read-text.plain", version: "1.0", kind: "read", name: "Plain text", input_formats: ["txt", "md"],
    description: "Reads the file as text (UTF-8, then CP949).", options_schema: SPLIT }),
  proc({ id: "convert-office.libreoffice", version: "1.0+lo24.8", kind: "convert", name: "LibreOffice to PDF", input_formats: OFFICE,
    output_format: "pdf", last_seen_at: ago(9_000), image: "libreoffice" }),
  proc({ id: "read-pdf.pdfplumber", version: "1.0+pdfplumber0.11", kind: "read", name: "pdfplumber", input_formats: ["pdf"],
    options_schema: SPLIT, alive: false, last_seen_at: ago(3 * DAY), image: "pdfplumber" }),
];
/** Running instances, in the shape of the server's `processor_instances` table. */
export const processorInstances: ProcessorInstance[] = [
  { id: "a1b2c3:7", image: "baseline", processor_ids: ["read-pdf.pypdfium2", "read-text.plain"], slots: 4,
    running_count: 1, alive: true, started_at: ago(2 * DAY), last_seen_at: ago(5_000) },
  { id: "d4e5f6:7", image: "libreoffice", processor_ids: ["convert-office.libreoffice"], slots: 2,
    running_count: 0, alive: true, started_at: ago(2 * DAY), last_seen_at: ago(9_000) },
  { id: "0a9b8c:7", image: "pdfplumber", processor_ids: ["read-pdf.pdfplumber"], slots: 4,
    running_count: 0, alive: false, started_at: ago(5 * DAY), last_seen_at: ago(3 * DAY) },
];

/** Processing presets: Basic, in the shape the install suggests. */
export const presets: AdminPreset[] = [{
  id: "basic", name: "Basic", uses_model: false, position: 0, availability: "all",
  description: "Reads the text already in the file. Fast and free; scanned pages come out empty.",
  rules: basicRules, builtin: true, removed: false, changed: [], dropped: [],
}];

export const indexDefs: IndexDef[] = [
  { id: "default", backend: "postgres", dense_embedder_id: "e5_small", sparse_embedder_id: null, reranker_id: null,
    applied_index_fp: "14f11703", status: "ready", building: false, build_error: null, vectors: null, in_use: true,
    df_stats: { chunk_count: 1240, built_at: "2026-10-23T03:00:00Z" },
    query_defaults: { top_k: 10, lexical: { weight: 0.6, fetch: 30, scoring: "bm25", k1: 1.2, b: 0.75 }, dense: { weight: 0.4, fetch: 30 } },
    index_config: { lexical: { config: "english", analyzer: null }, dense: { space: "cosine", m: 16, ef_construction: 64 },
      sparse: { kind: "sparsevec" } } },
];

/**
 * The index_config a new definition starts from, per backend. The same shape as the
 * sergo_search defaults.
 */
export const indexConfigDefaults: Record<string, Record<string, unknown>> = {
  postgres: indexDefs[0].index_config,
  opensearch: {
    lexical: { type: "english", stemmer: "porter2", stopwords: "_english_", synonyms: [],
      similarity: { type: "BM25", k1: 1.2, b: 0.75 } },
    dense: { method: "hnsw", engine: "lucene", space: "cosine" }, sparse: { kind: "rank_features" },
  },
};

export const jobQueue: JobQueue = {
  counts: { "read-pdf.pypdfium2": { done: 8 }, "read-text.plain": { done: 4 }, "convert-office.libreoffice": { done: 3, running: 1 }, "-": { failed: 1 } },
  running: [{ id: 41, processor_id: "convert-office.libreoffice", document: { id: "d-run", name: "Proposal_Hanbit_Industries.pptx" },
    attempts: 1,
    claimed_by: "3f9c2a1b:1", started_at: ago(130_000), lease_expired: false }],
  failures: [{ id: 17, processor_id: null, kind: "process", rendition_format: null,
    document: { id: "d5", name: "Review_Meeting_Script.hwp" }, folder_id: "f-hr-eval", uploaded_by: { username: "ava-hr", name: "Ava Bennett" },
    failed_at: ago(DAY), error: "Basic can't read .hwp" }],
};

export const adminData: { orphans: Orphans } = {
  orphans: { folders: [], stale_agent_keys: [{ id: "ak-legacy", name: "legacy-bot", last_used_at: ago(94 * DAY) }] },
};

/** Provider kinds: the same table as the server's ai_models.KINDS. */
export const providerKinds: ProviderKindInfo[] = [
  { kind: "openai", name: "OpenAI", uses: ["language", "embedding"], key_required: true, endpoint: "none" },
  { kind: "anthropic", name: "Claude", uses: ["language"], key_required: true, endpoint: "none" },
  { kind: "gemini", name: "Gemini", uses: ["language"], key_required: true, endpoint: "none" },
  { kind: "openai-compatible", name: "Custom", uses: ["language", "embedding", "rerank"], key_required: false,
    endpoint: "required" },
  { kind: "cohere", name: "Cohere", uses: ["rerank"], key_required: true, endpoint: "optional" },
  { kind: "tei", name: "TEI", uses: ["embedding", "rerank"], key_required: false, endpoint: "required" },
];
