import type { components } from "../openapi.d";
import type { CreditAccount, CreditEntry, Person, PersonList, PublicSettings, StorageUse } from "./accounts";
import type { AdminAgentKey, AdminAgentKeyDetail, AdminBrowse, AdminBrowseDocument, AdminBrowseFolder, AdminDocument, AdminPerson, AdminPersonalKey, AdminUser, AdminUserDetail, AuditEntry, AuditPage, DeactivateResult, HandOverResult, InstallSettings, Orphans, StaleAgentKey } from "./admin";
import type { AdminModel, AdminPreset, DefaultRule, JobQueue, ModelProvider, ModelProviderList, PresetRule, Processor, ProcessorInstance, ProcessorList, TokenCounts, TokenEstimate } from "./adminProcessing";
import type { EmbeddingModel, IndexDef, IndexDefList, OpenSearchConnection, RerankerModel } from "./adminSearch";
import type { List, PersonRef, Ref } from "./base";
import type { ChunkItem, Chunks, Doc, Processing, ProcessingJob, Rendition } from "./documents";
import type { AgentKeyReader, BatchResult, Folder, Manager, MoveResult, TrashItem } from "./folders";
import type { AgentKey, AgentKeyWithValue, ExpireOld, PersonalKey, PersonalKeyWithValue, PreviousValue, ScopeItem } from "./keys";
import type { AdminNotice, Notice } from "./notices";
import type { AiModel, AiModelList, Measurement, ModelEstimate, Preset, PresetList, ProcessResult, ProcessTarget, Rule } from "./processing";
import type { Feedback, SearchPassage, SearchResponse, SearchResult } from "./search";

// ── Contract check: verifies at compile time that the API responses (the generated
// openapi.d.ts) fit the handwritten types above ──
// Only types with the same name are checked. A mismatch is a type error here; whether to fix the
// type above or the API is for a person to decide.
// To regenerate: update contracts/openapi.json and run `npm run types`.

// `username` is null only for calls made with a key (a key is shown names only). The console
// uses a session and always receives it, so the check leaves that null out.
type Session<T> = T extends readonly (infer U)[] ? Session<U>[]
  : T extends object ? { [K in keyof T]: K extends "username" ? Exclude<T[K], null> : Session<T[K]> }
  : T;

type Api = Session<components["schemas"]>;

type Fits<_T extends U, U> = true;

type _contract = [
  Fits<Api["Person"], Person>,
  Fits<Api["PersonList"], PersonList>,
  Fits<Api["Manager"], Manager>,
  Fits<Api["ManagerList"], List<Manager>>,
  Fits<Api["Folder"], Folder>,
  Fits<Api["FolderList"], List<Folder>>,
  Fits<Api["Processing"], Processing>,
  Fits<Api["Document"], Doc>,
  Fits<Api["ProcessingJob"], ProcessingJob>,
  Fits<Api["ChunkItem"], ChunkItem>,
  Fits<Api["Chunks"], Chunks>,
  Fits<Api["Rendition"], Rendition>,
  Fits<Api["ScopeItem"], ScopeItem>,
  Fits<Api["PreviousValue"], PreviousValue>,
  Fits<Api["Roll"]["expire_old"], ExpireOld>,
  Fits<Api["AgentKey"], AgentKey>,
  Fits<Api["AgentKeyWithValue"], AgentKeyWithValue>,
  Fits<Api["AgentKeyList"], List<AgentKey>>,
  Fits<Api["PersonalKey"], PersonalKey>,
  Fits<Api["PersonalKeyWithValue"], PersonalKeyWithValue>,
  Fits<Api["PersonalKeyList"], List<PersonalKey>>,
  Fits<Api["AgentKeyReader"], AgentKeyReader>,
  Fits<Api["AgentKeyReaderList"], List<AgentKeyReader>>,
  Fits<Api["SearchPassage"], SearchPassage>,
  Fits<Api["SearchResult"], SearchResult>,
  Fits<Api["SearchResponse"], SearchResponse>,
  Fits<Api["TrashItem"], TrashItem>,
  Fits<Api["AuditEntry"], AuditEntry>,
  Fits<Api["AuditPage"], AuditPage>,
  Fits<Api["Feedback"], Feedback>,
  Fits<Api["Processor"], Processor>,
  Fits<Api["ProcessorInstance"], ProcessorInstance>,
  Fits<Api["ProcessorList"], ProcessorList>,
  Fits<Api["JobQueue"], JobQueue>,
  Fits<Api["PresetRule"], PresetRule>,
  Fits<Api["DefaultRule"], DefaultRule>,
  Fits<Api["AdminPreset"], AdminPreset>,
  Fits<Api["AdminPresetList"], List<AdminPreset>>,
  Fits<Api["TokenCounts"], TokenCounts>,
  Fits<Api["TokenEstimate"], TokenEstimate>,
  Fits<Api["TokenEstimateList"], List<TokenEstimate>>,
  Fits<Api["ProcessTarget"], ProcessTarget>,
  Fits<Api["ProcessResult"], ProcessResult>,
  Fits<Api["BatchResult"], BatchResult>,
  Fits<Api["MoveResult"], MoveResult>,
  Fits<Api["TrashList"], List<TrashItem>>,
  Fits<Api["MeasurementList"], List<Measurement>>,
  Fits<Api["AdminModel"], AdminModel>,
  Fits<Api["AdminModelList"], List<AdminModel>>,
  Fits<Api["ModelProvider"], ModelProvider>,
  Fits<Api["ModelProviderList"], ModelProviderList>,
  Fits<Api["EmbeddingModel"], EmbeddingModel>,
  Fits<Api["EmbeddingModelList"], List<EmbeddingModel>>,
  Fits<Api["RerankerModel"], RerankerModel>,
  Fits<Api["RerankerModelList"], List<RerankerModel>>,
  Fits<Api["AvailableModels"], List<string>>,
  Fits<Api["Measurement"], Measurement>,
  Fits<Api["CreditEntry"], CreditEntry>,
  Fits<Api["CreditAccount"], CreditAccount>,
  Fits<Api["Ref"], Ref>,
  Fits<Api["PersonRef"], PersonRef>,
  Fits<Api["DocumentList"], List<Doc>>,
  Fits<Api["JobList"], List<ProcessingJob>>,
  Fits<Api["FeedbackList"], List<Feedback>>,
  Fits<Api["Rule"], Rule>,
  Fits<Api["Preset"], Preset>,
  Fits<Api["PresetList"], PresetList>,
  Fits<Api["ModelEstimate"], ModelEstimate>,
  Fits<Api["AiModel"], AiModel>,
  Fits<Api["AiModelList"], AiModelList>,
  Fits<Api["PublicSettings"], PublicSettings>,
  Fits<Api["StorageUse"], StorageUse>,
  Fits<Api["Notice"], Notice>,
  Fits<Api["NoticeList"], List<Notice>>,
  Fits<Api["AdminNotice"], AdminNotice>,
  Fits<Api["AdminNoticeList"], List<AdminNotice>>,
  Fits<Api["AdminPerson"], AdminPerson>,
  Fits<Api["AdminAgentKey"], AdminAgentKey>,
  Fits<Api["AdminAgentKeyList"], List<AdminAgentKey>>,
  Fits<Api["AdminAgentKeyDetail"], AdminAgentKeyDetail>,
  Fits<Api["AdminPersonalKey"], AdminPersonalKey>,
  Fits<Api["AdminPersonalKeyList"], List<AdminPersonalKey>>,
  Fits<Api["AdminBrowseFolder"], AdminBrowseFolder>,
  Fits<Api["AdminBrowseDocument"], AdminBrowseDocument>,
  Fits<Api["AdminBrowse"], AdminBrowse>,
  Fits<Api["AdminDocument"], AdminDocument>,
  Fits<Api["AdminUser"], AdminUser>,
  Fits<Api["AdminUserList"], List<AdminUser>>,
  Fits<Api["AdminUserDetail"], AdminUserDetail>,
  Fits<Api["DeactivateResult"], DeactivateResult>,
  Fits<Api["HandOverResult"], HandOverResult>,
  Fits<Api["InstallSettings"], InstallSettings>,
  Fits<Api["IndexDef"], IndexDef>,
  Fits<Api["IndexDefList"], IndexDefList>,
  Fits<Api["RebuildStarted"], { id: string }>,
  Fits<Api["OpenSearchConnection"], OpenSearchConnection>,
  Fits<Api["StaleAgentKey"], StaleAgentKey>,
  Fits<Api["Orphans"], Orphans>,
];
