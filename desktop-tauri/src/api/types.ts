// Tipurile contractului cu nucleul (API local HTTP JSON + SSE; portul fix e
// în ./port.ts, oglinda lui CORE_PORT din Rust).
// Forma datelor = instantaneul complet din docs/api-local.md (GET /api/v1/sesiuni/{s}/stare),
// același obiect pe care îl consumă interfața web din /api/state — câmpurile de mai jos
// acoperă tot ce afișează web-ul (culori participanți, istoric sarcini, DoD, subagenți,
// rulări active, setări, reguli) plus extensiile ACP. Adaptorul HTTP mapează aici;
// componentele nu văd niciodată JSON brut.

export type Preset = "claude" | "antigravity" | "opencode" | "zcode" | "codex" | "gemini" | "custom";

export interface ModelInfo { id: string; label: string; context?: string; note?: string; current?: boolean }
export interface ConfigOption {
  id: string; label: string;
  type: "select" | "boolean";
  value: string | boolean;
  options: { value: string; label: string; group?: string }[];
}
export interface SlashCommand { name: string; description: string; inputHint?: string }

export interface AppInfo {
  preset: Preset; name: string; command: string; description: string;
  installed: boolean; version?: string;
  auth: "conectat" | "neautentificat" | "necunoscut";
  authMethods: string[]; capabilities: string[]; probed: boolean;
  models: ModelInfo[]; slashCommands: SlashCommand[]; configOptions: ConfigOption[];
}

export type AgentStatus = "pornire" | "liber" | "lucreaza" | "asteapta-permisiune" | "asteapta-raspuns" | "autentificare" | "oprit" | "eroare" | "mort";

export interface ToolCall {
  id: string; title: string; kind: string;
  status: "pending" | "in_progress" | "completed" | "failed";
  location?: string;
  diff?: { path: string; added: number; removed: number; preview: string };
  at: string;
}
export interface PlanStep { text: string; status: "pending" | "in_progress" | "completed" }
/**
 * Semantica reală a API-ului (ACP usage_update, review pct. 23): `used`/`size`
 * sunt ocuparea CURENTĂ a ferestrei de context, NU consum cumulat
 * input/output — de aceea nu există inputTokens/outputTokens aici. Costul,
 * unde agentul îl raportează, e cumulat. Procentul de buget vine calculat de
 * nucleu (budgetPercent) tot din ocuparea curentă raportată la bugetul din
 * contract; frontendul nu-l recalculează și nu-l etichetează drept consum.
 */
export interface Usage { contextUsed?: number; contextSize?: number; costUsd?: number }
export interface AgentEvent { id: number; type: string; text: string; at: string }

export interface AgentInstance {
  handle: string; preset: Preset; appName: string; model: string;
  role: string; cwd?: string;
  status: AgentStatus; acpSessionId?: string; task?: string; startedAt?: string;
  configOptions: ConfigOption[]; slashCommands: SlashCommand[];
  plan: PlanStep[]; toolCalls: ToolCall[]; thought?: string;
  usage: Usage; budgetPercent?: number; budgetWarning?: string;
  permissionMode?: PermissionMode;
  capabilities?: string[];
  authMethods?: { id: string; name: string; type?: string }[];
  acpModes?: { id: string; name: string }[];
  currentAcpMode?: string;
  events?: AgentEvent[];
}

export interface SessionInfo {
  id: string; name: string; goal: string; phase: string; mode: string;
  projectDir: string; closed: boolean; participants: number; messages: number; updatedAt?: string;
}

export interface Participant {
  handle: string; kind: string; role: string; status: string; color: string;
  lastSeen?: string; lastReadN?: number; lastBoardN?: number;
  contract?: { tip?: string; incredere?: string; buget?: string; durata?: string } | null;
}

export type MessageType = "propunere" | "întrebare" | "decizie" | "info" | "blocaj";

export interface Message {
  n: number; from: string; to: string; type: MessageType | string;
  text: string; at: string; replyTo?: number;
  acks: { by: string; note?: string }[];
}

export interface BoardEvent {
  n: number; at: string; by: string; type: string;
  task?: string; state?: string; verdict?: string; text?: string; title?: string;
}

export interface TaskHistory {
  at: string; by: string; state: string; text?: string; step?: string;
  runExit?: number; files?: string; testState?: string; bugs?: string;
}

export interface Task {
  id: string; title: string; owner?: string; lane?: string; state: string;
  text?: string; at?: string;
  dependsOn: string[]; blockedBy: string[];
  handoff?: { to: string };
  reviewNs: number[];
  history: TaskHistory[];
  notes: { by: string; text: string; at: string }[];
}

export interface Review {
  id: number; by: string; about: string; verdict: string;
  text: string; task?: string; at: string; resolved: boolean;
}

export interface Reservation { handle: string; path: string; scope: string; at: string }
export interface DocInfo { name: string; size: number; mtime: string; mtimeNs?: number; isPlan: boolean }

export interface PlanComment {
  id: number; author: string; sectionAnchor: string; sectionTitle: string;
  text: string; quote?: string; status: string; at: string;
  replyText?: string; resolvedBy?: string;
}

export interface PlanInfo {
  doc: string; title: string; version: number; status: string; author: string;
  openComments: number; resolvedComments: number; versions: number; updatedAt?: string;
  comments: PlanComment[];
}

export interface PlanDetail {
  doc: string; version: number; status: string; title: string; author: string;
  content: string; openComments: number; resolvedComments: number;
  approvedBy?: string; approvedAt?: string; approvedNote?: string;
  versions: { version: number; status: string }[];
  comments: PlanComment[];
  diff?: { from: number; to: number; added: number; removed: number; text: string; hasChanges: boolean };
  parsedTasks: { task: string; title?: string }[];
}

export interface MemoryItem { id: number; kind: string; title: string; text: string; author: string; at: string }

export interface RunInfo {
  id: number; by: string; name: string; command: string; status: string;
  exitCode?: number; durationS?: number; at: string; endedAt?: string;
}

export interface ActiveRun { source: string; who: string; what: string; cmd: string; since: string; pid?: number }
export interface Subagent { by: string; name: string; task?: string; files: string[]; at: string }

export interface Dod {
  ready: boolean;
  checks: { label: string; ok: boolean; detail?: string; count?: number }[];
  unreservedDirty: { path: string; gitStatus: string }[];
}

export interface PermissionRequest {
  /** id întreg din SQLite (acp_permissions.id), nu string. */
  id: number; handle: string; title: string; kind: string; detail: string;
  options: { id: string; label: string; kind: "allow_once" | "allow_always" | "reject_once" | "reject_always" }[];
  at: string;
}

export interface ElicitationField {
  name: string; label: string;
  type: "text" | "select" | "boolean" | "number" | "integer";
  options?: { value: string | number | boolean; label: string }[];
  required?: boolean;
  defaultValue?: string | number | boolean;
  description?: string;
}
export interface Elicitation {
  /** id întreg din SQLite (acp_elicitations.id), nu string. */
  id: number; handle: string; message: string; mode: "form" | "url"; url?: string;
  fields: ElicitationField[];
  at: string;
}

export interface Approval {
  id: number; by: string; actionKind: string; scope: string;
  reason: string; status: string; at: string;
}

export interface BrainstormItem {
  id: number; author: string; type: string; text: string;
  family?: string; sealed: boolean; target?: number; parents?: number[];
  convictionEvidence?: string; at?: string;
}

export interface Prediction {
  id: number; author: string; text: string; probability: number; due: string; outcome?: boolean;
}

export interface Brainstorm {
  id: number; title: string; problem: string; constraints: string; criteria: string;
  phase: string; threshold?: number; anonymous?: boolean;
  counter?: Record<string, number>;
  items: BrainstormItem[]; predictions: Prediction[];
  calibration: { author: string; brier: number; scored: number; avgProb?: number; realFreq?: number }[];
  decision?: string;
}

export interface BrainstormSummary { id: number; title: string; phase: string; at?: string }
export interface Launcher { binary: string; installed: boolean; path?: string; preset?: string }
export interface LocalSkill { id: string; name: string; description: string; path: string }
export interface RoutingRule {
  taskType: string; preset: string; model?: string; role?: string;
  trust?: string; permissionMode?: PermissionMode; budget?: string;
}
export interface DoctorCheck { name: string; ok: boolean | null; detail: string }

export interface SettingsData {
  playbooks: Record<string, { label: string; desc?: string }>;
  rolePresets: Record<string, string>;
  skills: { id: string; name: string; description: string; path: string; lines: number; content: string }[];
  integrations: { label: string; configured: boolean; path: string; desc: string }[];
  extensionPath: string;
}

export interface Snapshot {
  sessions: SessionInfo[]; session: SessionInfo;
  apps: AppInfo[]; agents: AgentInstance[]; participants: Participant[];
  messages: Message[]; events: BoardEvent[];
  tasks: Task[]; reviews: Review[]; reservations: Reservation[];
  docs: DocInfo[]; plans: PlanInfo[]; memory: MemoryItem[];
  runs: RunInfo[]; activeRuns: ActiveRun[]; subagents: Subagent[];
  dod: Dod | null; rules: string; rulesLoaded?: boolean; warnings?: string[];
  settings: SettingsData | null;
  permissions: PermissionRequest[]; elicitations: Elicitation[]; approvals: Approval[];
  brainstorm: Brainstorm | null; brainstorms: BrainstormSummary[];
  doctor: DoctorCheck[]; launchers: Launcher[]; localSkills: LocalSkill[];
  routingRules: RoutingRule[];
  freeze: string | null; runningNow: string | null;
  roles: { id: string; group: string; description: string }[];
  modes: string[]; inviteTypes: string[]; trustLevels: string[];
  counts: { c: number; b: number; r: number };
  source: "real" | "mock"; coreVersion?: string;
}

/** Legea permisiunilor (decizie owner, 18 dec 2026): doar două stări.
 *  «deplin» = lege — acces absolut, fără nicio întrebare; altfel owner-ul decide totul. */
export type PermissionMode = "intreaba" | "deplin";
export const PERMISSION_MODES: { id: PermissionMode; label: string; hint: string }[] = [
  { id: "intreaba", label: "Întreabă", hint: "owner-ul aprobă fiecare operație, în chat" },
  { id: "deplin", label: "Acces deplin", hint: "lege: nicio aprobare, fără excepții" },
];

export interface AgentSessionInfo {
  acpSessionId: string; title: string; source: string; active: boolean; updatedAt?: string;
}

export interface InviteRequest {
  /** Legea permisiunilor (18 dec): „deplin” = lege (îl acordă doar owner-ul),
   *  „intreaba” = owner-ul decide fiecare operație în chat. */
  permissionMode?: PermissionMode; preset: Preset; model: string; handle: string;
  role: string; cwd?: string; task: string;
}

export interface FolderEntry { name: string; path: string; isGit: boolean }
export interface FolderListing { path: string; parent: string; dirs: FolderEntry[] }

/** Contractul unic folosit de componente. Două implementări: HTTP real și mock. */
export interface CanalApi {
  getSnapshot(sessionId?: string, opts?: { light?: boolean }): Promise<Snapshot>;
  subscribe(sessionId: string, onChange: () => void, onStatus?: (live: boolean) => void): () => void;
  createSession(name: string, goal: string, projectDir: string, playbook?: string): Promise<string>;
  deleteSession(sessionId: string): Promise<void>;
  updateSession(sessionId: string, patch: { goal?: string; phase?: string; projectDir?: string; closed?: boolean; playbook?: string }): Promise<void>;
  saveRules(sessionId: string, text: string): Promise<void>;
  postMessage(sessionId: string, text: string, type: string, to: string, replyTo?: number, from?: string, idempotencyKey?: string): Promise<void>;
  ack(sessionId: string, messageN: number, note?: string, from?: string): Promise<void>;
  promoteMemory(sessionId: string, messageN: number): Promise<void>;
  nudge(sessionId: string, handle: string): Promise<void>;
  setParticipantStatus(sessionId: string, handle: string, status: string): Promise<void>;
  removeParticipant(sessionId: string, handle: string): Promise<{ released: number; openTasks: string[] }>;
  inviteAgent(sessionId: string, req: InviteRequest): Promise<void>;
  connectApp(preset: Preset): Promise<void>;
  authenticateApp(preset: Preset, method: string): Promise<void>;
  authenticateAgent(sessionId: string, handle: string, methodId: string): Promise<void>;
  promptAgent(sessionId: string, handle: string, text: string): Promise<void>;
  slashAgent(sessionId: string, handle: string, name: string, args?: string): Promise<void>;
  cancelAgent(sessionId: string, handle: string): Promise<void>;
  stopAgent(sessionId: string, handle: string): Promise<void>;
  setAgentConfig(sessionId: string, handle: string, optionId: string, value: string | boolean): Promise<void>;
  setAgentAcpMode(sessionId: string, handle: string, modeId: string): Promise<void>;
  agentDetail(sessionId: string, handle: string): Promise<Partial<AgentInstance>>;
  decidePermission(sessionId: string, id: number, optionId: string): Promise<void>;
  answerElicitation(sessionId: string, id: number, values: Record<string, unknown>, action: "accept" | "decline" | "cancel"): Promise<void>;
  decideApproval(sessionId: string, id: number, approve: boolean): Promise<void>;
  addTask(sessionId: string, id: string, title: string, lane: string, text: string, dependsOn?: string[]): Promise<void>;
  setTaskState(sessionId: string, taskId: string, state: string, text?: string): Promise<void>;
  addReview(sessionId: string, about: string, verdict: string, text: string, task?: string): Promise<void>;
  releaseReservation(sessionId: string, path: string): Promise<void>;
  releaseReservations(sessionId: string, handle: string): Promise<void>;
  readDoc(sessionId: string, name: string): Promise<string>;
  saveDoc(sessionId: string, name: string, text: string, announce?: boolean, from?: string): Promise<string>;
  planDetail(sessionId: string, doc: string, version?: number): Promise<PlanDetail>;
  submitPlan(sessionId: string, doc: string): Promise<void>;
  planComment(sessionId: string, doc: string, version: number, anchor: string, title: string, text: string, quote?: string, from?: string): Promise<void>;
  resolvePlanComment(sessionId: string, commentId: number, note?: string, reopen?: boolean): Promise<void>;
  planAction(sessionId: string, doc: string, action: "request_changes" | "proceed", note: string,
    opts?: { version?: number; createTasks?: boolean; nextPhase?: string }): Promise<void>;
  addMemory(sessionId: string, kind: string, title: string, text: string): Promise<void>;
  deleteMemory(sessionId: string, id: number): Promise<void>;
  brainstormCreate(sessionId: string, title: string, problem: string, constraints: string, criteria: string): Promise<void>;
  brainstormAdvance(sessionId: string, brainstormId: number, phase: string): Promise<void>;
  brainstormAddItem(sessionId: string, brainstormId: number, type: string, text: string, target?: number, evidence?: string): Promise<void>;
  brainstormDecide(sessionId: string, brainstormId: number, decision: string, reason?: string): Promise<void>;
  setFreeze(reason: string | null): Promise<void>;
  invitationText(sessionId: string, handle: string, role: string, withState?: boolean, takeFrom?: string): Promise<string>;
  listAgentSessions(sessionId: string, handle: string): Promise<AgentSessionInfo[]>;
  agentSessionAction(sessionId: string, handle: string, action: string, acpSessionId?: string): Promise<void>;
  transferAgent(sessionId: string, fromHandle: string, toHandle: string, preset?: string, task?: string): Promise<void>;
  browseFolders(path: string): Promise<FolderListing>;
  saveSkill(sessionId: string, skillId: string, text: string): Promise<void>;
  stopPortal(): Promise<void>;
}

export const PHASES_BRAINSTORM = ["incadrare", "generare", "cartografiere", "atac", "polenizare", "sinteza", "decizie", "inchis"] as const;

export function budgetFraction(a: AgentInstance): number | null {
  // Doar procentul calculat de nucleu. Fără el NU inventăm unul din
  // contextUsed/budgetTokens: ocuparea curentă a contextului nu e consum
  // cumulat, iar un procent derivat aici ar minți la fel ca eticheta veche.
  return a.budgetPercent != null ? a.budgetPercent / 100 : null;
}

export function budgetLevel(a: AgentInstance): "ok" | "atentie" | "depasit" | "fara-buget" {
  const f = budgetFraction(a);
  if (f === null) return "fara-buget";
  if (f >= 1) return "depasit";
  if (f >= 0.8) return "atentie";
  return "ok";
}
