// Adaptor mock cu date realiste românești (aceeași formă ca API-ul real).
// Acoperă TOATE ecranele cu date bogate: chat cu toate tipurile, atenție, echipă,
// documente + plan cu comentarii/diff, tablou + matrice, brainstorming cu rundă
// oarbă, agenți ACP cu permisiuni/elicitation, context/cost/bugete, doctor, setări.
// Folosit la dezvoltare, teste și capturi; comutarea pe nucleul real e doar
// alegerea adaptorului în api/index.ts — componentele nu se schimbă.
import type {
  AgentInstance, AppInfo, CanalApi, InviteRequest, PlanDetail, Snapshot,
} from "./types";
import { CORE_PORT } from "./port";

const now = (minAgo: number) => new Date(Date.now() - minAgo * 60_000).toISOString();

const configTemplate = (models: string[], current: string) => [
  { id: "model", label: "Model", type: "select" as const, value: current,
    options: models.map((m, i) => ({ value: m, label: m, group: i === 0 ? "Recomandate" : "Altele" })) },
  { id: "effort", label: "Efort de raționament", type: "select" as const, value: "high",
    options: ["low", "medium", "high", "xhigh"].map((v) => ({ value: v, label: v })) },
  { id: "fast", label: "Mod rapid", type: "boolean" as const, value: false, options: [] },
  { id: "mode", label: "Mod de aprobare", type: "select" as const, value: "default", options: [
    { value: "default", label: "Întreabă la scriere" },
    { value: "acceptEdits", label: "Acceptă editări" },
    { value: "plan", label: "Doar plan" },
    { value: "bypassPermissions", label: "Fără întrebări (politica canalului decide)" },
  ] },
];

function apps(): AppInfo[] {
  return [
    {
      preset: "claude", name: "Claude Code", command: "npx -y @agentclientprotocol/claude-agent-acp",
      description: "Claude Code prin adaptorul oficial ACP", installed: true, version: "adaptor 0.16",
      auth: "conectat", probed: true, authMethods: ["Cont Claude (abonament)"],
      capabilities: ["session/load", "session/fork", "elicitation", "terminal", "imagini", "usage"],
      models: [
        { id: "claude-opus-4-5", label: "Claude Opus 4.5", context: "200k", current: true },
        { id: "claude-sonnet-4-5", label: "Claude Sonnet 4.5", context: "200k" },
        { id: "claude-haiku-4-5", label: "Claude Haiku 4.5", context: "200k", note: "rapid, ieftin" },
      ],
      slashCommands: [
        { name: "compact", description: "Compactează contextul sesiunii" },
        { name: "review", description: "Recenzie pe diff-ul curent", inputHint: "[căi]" },
        { name: "clear", description: "Sesiune curată" },
      ],
      configOptions: configTemplate(["claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5"], "claude-opus-4-5"),
    },
    {
      preset: "antigravity", name: "Antigravity", command: "agy acp --process-per-session",
      description: "Antigravity CLI (agy), ACP nativ oficial", installed: true, version: "agy 1.4",
      auth: "conectat", probed: true, authMethods: ["Cont Google"],
      capabilities: ["session/load", "session/resume", "terminal", "imagini", "usage"],
      models: [
        { id: "gemini-3-pro", label: "Gemini 3 Pro", context: "1M", current: true },
        { id: "gemini-3-flash", label: "Gemini 3 Flash", context: "1M" },
        { id: "claude-sonnet-4-5-thinking", label: "Claude Sonnet 4.5 (thinking)", note: "prin Antigravity" },
        { id: "gpt-oss-120b", label: "GPT-OSS 120B" },
      ],
      slashCommands: [{ name: "plan", description: "Mod planificare" }, { name: "browser", description: "Subagent de browser" }],
      configOptions: configTemplate(["gemini-3-pro", "gemini-3-flash", "claude-sonnet-4-5-thinking", "gpt-oss-120b"], "gemini-3-pro"),
    },
    {
      preset: "opencode", name: "OpenCode", command: "opencode acp",
      description: "OpenCode, ACP nativ", installed: true, version: "1.1",
      auth: "conectat", probed: true, authMethods: ["Chei furnizori (config local)"],
      capabilities: ["session/load", "session/fork", "elicitation", "terminal", "usage"],
      models: [
        { id: "glm-5.3-flash", label: "GLM-5.3-Flash (Z.ai)", context: "200k", current: true },
        { id: "claude-sonnet-4-5", label: "Claude Sonnet 4.5" },
        { id: "gpt-5.2-codex", label: "GPT-5.2 Codex" },
        { id: "qwen3-coder", label: "Qwen3 Coder", note: "local / furnizor" },
      ],
      slashCommands: [
        { name: "init", description: "Generează AGENTS.md" },
        { name: "undo", description: "Anulează ultima schimbare" },
        { name: "share", description: "Link de partajare sesiune" },
      ],
      configOptions: configTemplate(["glm-5.3-flash", "claude-sonnet-4-5", "gpt-5.2-codex", "qwen3-coder"], "glm-5.3-flash"),
    },
    {
      preset: "zcode", name: "ZCode", command: "zcode-agent acp",
      description: "ZCode prin puntea terță zcode-agent (neoficială)", installed: true,
      auth: "neautentificat", probed: false, authMethods: ["Cont Z.ai (în aplicația ZCode)"],
      capabilities: [], models: [], slashCommands: [], configOptions: [],
    },
    {
      preset: "codex", name: "Codex", command: "npx -y @agentclientprotocol/codex-acp",
      description: "Codex prin adaptorul ACP", installed: false,
      auth: "necunoscut", probed: false, authMethods: ["Cont ChatGPT"],
      capabilities: [], models: [], slashCommands: [], configOptions: [],
    },
    {
      preset: "gemini", name: "Gemini CLI", command: "gemini --acp",
      description: "Gemini CLI, ACP nativ", installed: true, version: "0.21",
      auth: "conectat", probed: true, authMethods: ["Cont Google"],
      capabilities: ["session/load", "session/resume", "terminal", "imagini", "audio", "usage"],
      models: [
        { id: "gemini-2.5-pro", label: "Gemini 2.5 Pro", context: "1M", current: true },
        { id: "gemini-2.5-flash", label: "Gemini 2.5 Flash", context: "1M" },
      ],
      slashCommands: [{ name: "memory", description: "Memoria Gemini", inputHint: "show|add" }, { name: "compress", description: "Comprimă contextul" }],
      configOptions: configTemplate(["gemini-2.5-pro", "gemini-2.5-flash"], "gemini-2.5-pro"),
    },
  ];
}

const PLAN_TEXT = `# Plan: interfața nativă la paritate cu web-ul

## Context

Interfața livrată prima dată (Tokyo Night, carduri mari) a fost respinsă:
nu se simte desktop, nu respectă culorile web-ului și e departe de
funcționalitățile panoului. **Nu se aprobă nimic sub nivelul interfeței web.**

## Faza 1 — Identitate vizuală

- [x] Variabilele CSS identice cu \`lib/ui/index.html\` (temă deschisă implicită)
- [x] Avataruri pătrate rotunjite, pill-uri, border-top portocaliu pe header
- [ ] Verificare vizuală pe capturi, ecran cu ecran

## Faza 2 — Paritate funcțională

Chat complet, Acum, Documente cu planuri și comentarii pe secțiuni,
Tablou & Recenzii, Activitate, Setări — plus tab-urile ACP noi:
Agenți, Brainstorming, Consum.

| Ecran | Web | Nativ |
|---|---|---|
| Chat | filtre + composer | identic + meniuri contextuale |
| Documente | reader + TOC | identic + inspector |
| Agenți ACP | — | nou |

## Faza 3 — Finisaj desktop

Splitter persistat, panouri colapsabile, status bar, paletă Ctrl+K cu
navigare din tastatură, meniuri contextuale pe obiecte, focus vizibil.

> Regula de aur: starea nu se pierde la navigare — drafturi, scroll,
> panouri și tab-ul curent se persistă.

## Riscuri

- Re-render-ul care pierde textul scris în comentarii (protecție explicită)
- Mock-ul care arată bine dar API-ul real nu expune datele (verificat în docs/api-local.md)
`;

const DOC_TEXTS: Record<string, string> = {
  "plan-interfata-nativa.md": PLAN_TEXT,
  "analiza-acp-v1.md": `# Analiza protocolului ACP v1

## Ce anunță agenții la initialize

Capabilitățile se negociază cinstit: \`session/load\`, \`session/fork\`,
elicitation, terminal, conținut bogat. O funcție neanunțată primește
eroare clară, nu o simulare.

## Permisiuni

Contract + mod + rezervări. Ireversibilul ajunge la owner, cu refuz
implicit la timeout. Acordul e mereu \`allow_once\`.

## Consum

Din \`usage_update\`: tokeni de context + cost cumulat. Avertizare la
80% și 100% din bugetul din contract; oprirea rămâne decizia owner-ului.
`,
  "note-review-79f447a1.md": `# Note review 79f447a1

- Fără critice/majore; note mici rămase.
- 218/218 teste verzi raportate.
- Agenți reali netestați live — prima pornire reală rămâne de făcut de owner.
`,
  "jurnal-rulari.log": `2026-12-18 11:02 canal serial: python3 -m unittest (exit 0, 41.2s)
2026-12-18 12:47 canal serial: npm test (exit 0, 8.4s)
2026-12-18 13:15 canal serial: cargo build (exit 0, 96.0s)
`,
};

function initialSnapshot(): Snapshot {
  const session = {
    id: "acp-complet", name: "ACP complet + aplicația nativă",
    goal: "Protocol ACP v1 complet în nucleu și aplicația nativă Canal Agenți la nivelul interfeței web: aceeași identitate vizuală, paritate funcțională completă, plus agenți ACP gestionați din interfață.",
    phase: "implementare", mode: "implementare",
    projectDir: "/home/mircea/workspace/projects/multi-agent-hub",
    closed: false, participants: 6, messages: 128, updatedAt: now(2),
  };
  return {
    source: "mock", coreVersion: "mock",
    sessions: [
      session,
      { id: "biblie", name: "Biblia conceptuală — implementare", goal: "Brainstorming pe faze, roluri, hook-uri de gândire", phase: "verificare", mode: "verificare", projectDir: "/home/mircea/workspace/projects/multi-agent-hub", closed: false, participants: 4, messages: 342, updatedAt: now(180) },
      { id: "cardash-adas", name: "Cardash — ADAS unificat", goal: "Optimizări pornire/UI pe TS18", phase: "implementare", mode: "implementare", projectDir: "/home/mircea/workspace/projects/cardash", closed: false, participants: 3, messages: 96, updatedAt: now(1500) },
      { id: "arhiva", name: "Review 29f0fd04", goal: "Fixuri din review", phase: "verificare", mode: "retrospectiva", projectDir: "/home/mircea/workspace/projects/multi-agent-hub", closed: true, participants: 2, messages: 41, updatedAt: now(4300) },
    ],
    session,
    apps: apps(),
    agents: [
      {
        handle: "claude-acp", preset: "claude", appName: "Claude Code", model: "claude-opus-4-5",
        role: "executor",
        status: "lucreaza", permissionMode: "intreaba", acpSessionId: "acp_9f31c2e8aa",
        task: "A10: API local complet + SSE", startedAt: now(47),
        configOptions: configTemplate(["claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5"], "claude-opus-4-5"),
        slashCommands: apps()[0].slashCommands,
        capabilities: ["session/load", "session/fork", "elicitation", "terminal"],
        acpModes: [{ id: "default", name: "Întreabă" }, { id: "acceptEdits", name: "Acceptă editări" }, { id: "plan", name: "Doar plan" }],
        currentAcpMode: "acceptEdits",
        plan: [
          { text: "Sesiuni complete: list/load/resume/fork/close", status: "completed" },
          { text: "Configurare per sesiune + modele expuse", status: "completed" },
          { text: "Elicitation + terminal gestionat", status: "in_progress" },
          { text: "API local + docs/api-local.md", status: "pending" },
          { text: "Agent fals extins, suita verde", status: "pending" },
        ],
        thought: "Terminalul trebuie legat la poarta serială, altfel două build-uri se calcă pe picioare…",
        toolCalls: [
          { id: "tc1", title: "Citește lib/canal_acp.py", kind: "read", status: "completed", location: "lib/canal_acp.py:481", at: now(44) },
          { id: "tc2", title: "Editează lib/canal_acp.py — session/load", kind: "edit", status: "completed", location: "lib/canal_acp.py", diff: { path: "lib/canal_acp.py", added: 214, removed: 38, preview: "+ def load_session(...): reluare cu istoric redat\n+     updates = client.request('session/load', ...)" }, at: now(31) },
          { id: "tc3", title: "Rulează testele ACP", kind: "execute", status: "completed", location: "python3 -m unittest tests.test_acp", at: now(18) },
          { id: "tc4", title: "Editează lib/canal_api.py — instantaneu complet", kind: "edit", status: "in_progress", location: "lib/canal_api.py", diff: { path: "lib/canal_api.py", added: 96, removed: 4, preview: "+ \"acp_agents\": acp.list_agents(c, sid),\n+ \"permisiuni_in_asteptare\": acp.list_permissions(c, sid)," }, at: now(3) },
        ],
        events: [
          { id: 41, type: "tool", text: "Editează lib/canal_api.py", at: now(3) },
          { id: 40, type: "consum", text: "context 96k/200k · cost $6.21", at: now(5) },
          { id: 39, type: "plan", text: "Elicitation + terminal gestionat → în lucru", at: now(14) },
        ],
        usage: { costUsd: 6.21, contextUsed: 96_000, contextSize: 200_000 }, budgetPercent: 16,
      },
      {
        handle: "gemini-consilier", preset: "gemini", appName: "Gemini CLI", model: "gemini-2.5-pro",
        role: "avocatul-diavolului",
        status: "asteapta-raspuns", permissionMode: "intreaba", acpSessionId: "acp_77aa10",
        task: "Atac pe runda oarbă: interfață densă vs. simplă", startedAt: now(26),
        configOptions: configTemplate(["gemini-2.5-pro", "gemini-2.5-flash"], "gemini-2.5-pro"),
        slashCommands: apps()[5].slashCommands, plan: [], toolCalls: [],
        capabilities: ["session/load", "session/resume", "terminal"],
        usage: { contextUsed: 174_000, contextSize: 1_000_000 }, budgetPercent: 87,
        budgetWarning: "87% din bugetul de 200000 tokeni (pragul de 80% depășit)",
      },
      {
        handle: "opencode-verifier", preset: "opencode", appName: "OpenCode", model: "glm-5.3-flash",
        role: "gardian-build",
        status: "asteapta-permisiune", permissionMode: "intreaba", acpSessionId: "acp_51c2",
        task: "Poarta serială: suita întreagă după A", startedAt: now(12),
        configOptions: configTemplate(["glm-5.3-flash", "claude-sonnet-4-5"], "glm-5.3-flash"),
        slashCommands: apps()[2].slashCommands,
        capabilities: ["session/load", "session/fork", "elicitation"],
        plan: [{ text: "Așteaptă eliberarea porții seriale", status: "in_progress" }],
        toolCalls: [{ id: "tc6", title: "Cere permisiune: rm -rf desktop-tauri/dist", kind: "execute", status: "pending", at: now(1) }],
        usage: { contextUsed: 44_000, contextSize: 200_000 }, budgetPercent: 11,
      },
      {
        handle: "agy-explorator", preset: "antigravity", appName: "Antigravity", model: "gemini-3-flash",
        role: "explorator",
        status: "autentificare", permissionMode: "intreaba",
        task: "Cartografiere: ce idei merită preluate din Poracode/Kana", startedAt: now(8),
        configOptions: [], slashCommands: [],
        authMethods: [
          { id: "google", name: "Cont Google (agent)", type: "agent" },
          { id: "terminal-login", name: "agy login (terminal)", type: "terminal" },
        ],
        plan: [], toolCalls: [],
        usage: {},
      },
    ],
    participants: [
      { handle: "owner", kind: "owner", role: "proprietar", status: "activ", color: "#e95420", lastSeen: now(1), lastReadN: 128 },
      { handle: "claude-acp", kind: "agent", role: "executor", status: "activ", color: "#77216f", lastSeen: now(1), lastReadN: 127 },
      { handle: "muse", kind: "consilier-web", role: "reviewer", status: "activ", color: "#0e7c66", lastSeen: now(4), lastReadN: 128 },
      { handle: "gemini-consilier", kind: "agent", role: "avocatul-diavolului", status: "activ", color: "#2a6fdb", lastSeen: now(9), lastReadN: 119 },
      { handle: "opencode-verifier", kind: "agent", role: "gardian-build", status: "activ", color: "#b7791f", lastSeen: now(2), lastReadN: 126 },
      { handle: "agy-explorator", kind: "agent", role: "explorator", status: "activ", color: "#8e44ad", lastSeen: now(8), lastReadN: 121 },
    ],
    messages: [
      { n: 114, from: "owner", to: "toți", type: "info", text: "Salut! Am intrat în sesiune", at: now(180), acks: [] },
      { n: 115, from: "owner", to: "toți", type: "decizie", text: "Planul aprobat: ACP complet (A) + aplicația nativă (B), zone disjuncte, **fără push fără mine**. Detaliile în plan-interfata-nativa.md.", at: now(52), acks: [{ by: "claude-acp" }, { by: "muse", note: "văzut" }] },
      { n: 116, from: "claude-acp", to: "toți", type: "info", text: "Pornit pe `lib/` + `tests/`. Rezerv lib/canal_acp.py, lib/canal_api.py, docs/api-local.md.", at: now(47), replyTo: 115, acks: [{ by: "muse", note: "eu stau pe desktop-tauri/" }] },
      { n: 117, from: "muse", to: "claude-acp", type: "întrebare", text: "@claude-acp contractul API: SSE rămâne, sau treci pe WebSocket? Construiesc adaptorul pe SSE + instantaneu complet.", at: now(39), acks: [] },
      { n: 118, from: "claude-acp", to: "muse", type: "info", text: "SSE rămâne (merge deja în panoul web). Instantaneul e complet, nu delta — vezi #115 pentru decizie.\n\n```python\n\"acp_agents\": acp.list_agents(c, sid),\n\"permisiuni_in_asteptare\": acp.list_permissions(c, sid),\n```", at: now(36), replyTo: 117, acks: [{ by: "muse" }] },
      { n: 119, from: "gemini-consilier", to: "toți", type: "propunere", text: "Interfața densă ca OpenCode riscă să ascundă permisiunile în zgomot. Propun: **permisiunile și blocajele mereu deasupra**, indiferent de tab — carduri inline, niciodată modal.", at: now(22), acks: [{ by: "owner" }, { by: "muse" }] },
      { n: 120, from: "muse", to: "toți", type: "info", text: "Am reconstruit frontendul pe identitatea web: temă deschisă implicită, chat | lucru cu splitter, tab-uri ⚡ 🤖 📄 🗂 🧠 📡 📊 ⚙.\n\n- [x] culori și raze identice cu web-ul\n- [x] paritate chat/documente/tablou\n- [ ] capturi verificate vizual\n\nDocumentul de paritate e în lucru; analiza protocolului e în analiza-acp-v1.md.", at: now(15), acks: [] },
      { n: 121, from: "opencode-verifier", to: "toți", type: "blocaj", text: "Poarta serială e ocupată de rularea lui @claude-acp; aștept eliberarea ca să rulez suita întreagă. Între timp cer permisiune pentru curățarea `desktop-tauri/dist`.", at: now(6), acks: [] },
      { n: 122, from: "claude-acp", to: "opencode-verifier", type: "info", text: "Eliberez poarta în ~5 minute, termin instantaneul și dau drumul.", at: now(4), replyTo: 121, acks: [{ by: "opencode-verifier" }] },
      { n: 123, from: "gemini-consilier", to: "owner", type: "întrebare", text: "@owner la consum: avertizarea de 80% o vrei și ca mesaj în canal, sau doar în tab-ul 📊 Context & bugete? Acum e în ambele locuri.", at: now(3), acks: [] },
      { n: 124, from: "agy-explorator", to: "owner", type: "blocaj", text: "@owner nu pot porni explorarea: Antigravity cere autentificare (metoda agent sau terminal).", at: now(2), acks: [] },
      { n: 125, from: "muse", to: "toți", type: "info", text: "Mock-ul acoperă toate ecranele cu date românești; când API-ul real răspunde, adaptorul HTTP mapează același instantaneu. Notele de review sunt în note-review-79f447a1.md și jurnalul în jurnal-rulari.log.", at: now(2), acks: [] },
    ],
    events: [
      { n: 61, at: now(50), by: "owner", type: "sarcina", task: "A1", title: "Sesiuni ACP complete", text: "Sesiuni ACP complete (list/load/resume/fork/close)" },
      { n: 68, at: now(20), by: "claude-acp", type: "stare", task: "A1", state: "facut", text: "Teste verzi pe agentul fals extins" },
      { n: 72, at: now(12), by: "muse", type: "recenzie", task: "B2", verdict: "obiecții", text: "Cardurile mari umbrite nu sunt desktop" },
      { n: 75, at: now(5), by: "opencode-verifier", type: "stare", task: "V1", state: "blocaj", text: "Poarta serială ocupată" },
    ],
    tasks: [
      { id: "A1", title: "Sesiuni ACP complete (list/load/resume/fork/close)", lane: "claude-acp", state: "facut", at: now(20),
        dependsOn: [], blockedBy: [], reviewNs: [1],
        history: [
          { at: now(50), by: "owner", state: "preluata", text: "Din planul aprobat #115" },
          { at: now(44), by: "claude-acp", state: "in_lucru" },
          { at: now(20), by: "claude-acp", state: "facut", text: "Teste verzi pe agentul fals extins", runExit: 0, testState: "218/218" },
        ], notes: [] },
      { id: "A2", title: "Elicitation + terminal gestionat prin poarta serială", lane: "claude-acp", state: "in_lucru", at: now(14),
        dependsOn: ["A1"], blockedBy: [], reviewNs: [],
        history: [{ at: now(14), by: "claude-acp", state: "in_lucru", text: "Formulare din requestedSchema; URL cu consimțământ" }], notes: [] },
      { id: "A3", title: "API local v1 + docs/api-local.md", lane: "claude-acp", state: "preluata", at: now(47),
        dependsOn: ["A2"], blockedBy: ["A2"], reviewNs: [], history: [], notes: [] },
      { id: "B1", title: "Identitate vizuală identică cu web-ul", lane: "muse", state: "facut", at: now(30),
        dependsOn: [], blockedBy: [], reviewNs: [2],
        history: [{ at: now(30), by: "muse", state: "facut", text: "CSS extras mecanic din lib/ui/index.html" }], notes: [] },
      { id: "B2", title: "Paritate chat + Acum + Documente", lane: "muse", state: "in_lucru", at: now(10),
        dependsOn: ["B1"], blockedBy: [], reviewNs: [3],
        history: [
          { at: now(25), by: "muse", state: "in_lucru" },
          { at: now(10), by: "muse", state: "in_lucru", text: "Reader cu comentarii pe secțiuni și highlight citate" },
        ], notes: [] },
      { id: "B3", title: "Capturi fiecare ecran + verificare vizuală", lane: "muse", state: "preluata", at: now(15),
        dependsOn: ["B2"], blockedBy: ["B2"], reviewNs: [], history: [], notes: [] },
      { id: "G1", title: "Atac pe runda oarbă: densitate vs. simplitate", lane: "gemini-consilier", state: "in_lucru", at: now(22),
        dependsOn: [], blockedBy: [], reviewNs: [], history: [], notes: [] },
      { id: "V1", title: "Suita întreagă prin poarta serială", lane: "opencode-verifier", state: "blocaj", at: now(5),
        dependsOn: ["A2"], blockedBy: [], reviewNs: [],
        history: [{ at: now(5), by: "opencode-verifier", state: "blocaj", text: "Poarta serială ocupată de claude-acp" }],
        notes: [], handoff: { to: "claude-acp" } },
      { id: "X1", title: "Cartografiere Poracode/Kana/acpc (tipare, nu cod)", lane: "agy-explorator", state: "asteapta_descoperire", at: now(8),
        dependsOn: [], blockedBy: [], reviewNs: [], history: [], notes: [] },
    ],
    reviews: [
      { id: 1, by: "muse", about: "claude-acp", verdict: "ok", task: "A1", at: now(18),
        text: "Sesiunile se mapează curat pe sesiunea de canal; istoricul la load vine ca evenimente, nu ca mesaje noi. ✓", resolved: true },
      { id: 2, by: "gemini-consilier", about: "muse", verdict: "ok", task: "B1", at: now(28),
        text: "Identitatea e cea web, nu o temă nouă. Tema deschisă implicită e alegerea corectă.", resolved: true },
      { id: 3, by: "claude-acp", about: "muse", verdict: "obiecții", task: "B2", at: now(9),
        text: "Reader-ul trebuie să protejeze drafturile de comentarii la re-render din SSE — altfel se pierde text scris.", resolved: false },
      { id: 4, by: "muse", about: "gemini-consilier", verdict: "de_corectat", task: "G1", at: now(7),
        text: "Contraargumentul presupune că densitatea ascunde permisiunile; cu carduri inline deasupra, premisa cade. Reformulează cu dovadă.", resolved: false },
    ],
    reservations: [
      { handle: "claude-acp", path: "lib/canal_acp.py", scope: "protocol ACP", at: now(47) },
      { handle: "claude-acp", path: "lib/canal_api.py", scope: "API local v1", at: now(47) },
      { handle: "muse", path: "desktop-tauri/src/", scope: "frontend nativ", at: now(40) },
      { handle: "muse", path: "docs/paritate-interfata-web.md", scope: "inventar paritate", at: now(40) },
    ],
    docs: [
      { name: "plan-interfata-nativa.md", size: PLAN_TEXT.length, mtime: now(35), mtimeNs: 3, isPlan: true },
      { name: "analiza-acp-v1.md", size: 1840, mtime: now(90), mtimeNs: 2, isPlan: false },
      { name: "note-review-79f447a1.md", size: 640, mtime: now(300), mtimeNs: 1, isPlan: false },
      { name: "jurnal-rulari.log", size: 420, mtime: now(120), mtimeNs: 1, isPlan: false },
    ],
    plans: [
      { doc: "plan-interfata-nativa.md", title: "Plan: interfața nativă la paritate cu web-ul",
        version: 3, status: "in_revizie", author: "muse", openComments: 2, resolvedComments: 1,
        versions: 3, updatedAt: now(35), comments: [] },
    ],
    memory: [
      { id: 1, kind: "decizie", title: "Nu se aprobă nimic sub nivelul interfeței web",
        text: "Identitatea vizuală și paritatea funcțională cu panoul web sunt pragul minim pentru aplicația nativă (18 decembrie 2026).",
        author: "owner", at: now(60) },
      { id: 2, kind: "capcana", title: "Re-render-ul pierde drafturi",
        text: "Orice re-render din SSE peste reader/composer trebuie să protejeze textul scris, scroll-ul și selecția.",
        author: "claude-acp", at: now(9) },
      { id: 3, kind: "minoritate", title: "Densitatea poate ascunde permisiunile",
        text: "Raport minoritar păstrat: dacă permisiunile nu stau deasupra, interfața densă devine periculoasă. Dovadă care ar răsturna: test cu utilizatorul real.",
        author: "gemini-consilier", at: now(22) },
    ],
    runs: [
      { id: 31, by: "claude-acp", name: "teste ACP", command: "python3 -m unittest tests.test_acp", status: "terminat", exitCode: 0, durationS: 41.2, at: now(18), endedAt: now(17) },
      { id: 32, by: "muse", name: "teste frontend", command: "npm test", status: "terminat", exitCode: 0, durationS: 8.4, at: now(12), endedAt: now(12) },
      { id: 33, by: "opencode-verifier", name: "suita întreagă", command: "python3 -m unittest discover tests", status: "ruleaza", at: now(2) },
    ],
    activeRuns: [
      { source: "canal serial", who: "opencode-verifier", what: "teste", cmd: "python3 -m unittest discover tests", since: now(2), pid: 481516 },
    ],
    subagents: [
      { by: "muse", name: "capturi-v2", task: "B3", files: ["desktop-tauri/scripts/capturi.sh"], at: now(6) },
      { by: "claude-acp", name: "agent-fals-extins", task: "A2", files: ["tests/agent_fals.py"], at: now(11) },
    ],
    dod: {
      ready: false,
      checks: [
        { label: "teste verzi", ok: true, detail: "218/218" },
        { label: "recenzii rezolvate", ok: false, count: 2 },
        { label: "rezervări eliberate", ok: false, count: 4 },
        { label: "plan aprobat", ok: false },
      ],
      unreservedDirty: [{ path: "desktop-tauri/src/styles.css", gitStatus: "M" }],
    },
    rules: "# Regulile sesiunii\n\n- Zone disjuncte: A pe lib/ + tests/, B pe desktop-tauri/.\n- Nimic împins/îmbinat fără aprobarea owner-ului.\n- Permisiunile ireversibile ajung la owner; refuz implicit la timeout.\n- Raportul de review îl prezintă Muse în canal.\n",
    settings: {
      playbooks: {
        implementare: { label: "Implementare", desc: "Executor + reviewer + gardian-build, poartă serială" },
        brainstorming: { label: "Brainstorming", desc: "Rundă oarbă, atac, raport minoritar" },
        verificare: { label: "Verificare", desc: "Recenzii încrucișate și suita întreagă" },
      },
      rolePresets: {
        "Executor": "Implementează în rezervare, teste verzi înainte de predare",
        "Reviewer": "Recenzie încrucișată cu verdict și dovadă",
        "Avocatul diavolului": "Contraargumente cu dovada care te-ar convinge",
      },
      skills: [
        { id: "review", name: "review", description: "Recenzie de cod pe diff, cu severități calibrate la cercul de încredere",
          path: ".agents/skills/review/SKILL.md", lines: 84,
          content: "# Skill: review\n\n## Pași\n\n1. Citește diff-ul complet, nu doar rezumatul.\n2. Verifică pe cod, nu pe afirmațiile autorului.\n3. Severitate calibrată: public vs. cerc de încredere vs. admin.\n" },
        { id: "brainstorm", name: "brainstorm", description: "Dezacord structurat pe faze, rundă oarbă, raport minoritar",
          path: ".agents/skills/brainstorm/SKILL.md", lines: 61,
          content: "# Skill: brainstorm\n\nFaze stricte; propunerile sigilate se dezvăluie simultan.\n" },
      ],
      integrations: [
        { label: "Hook Claude Code", configured: true, path: ".claude/settings.json", desc: "canal_sync la fiecare tur" },
        { label: "MCP canal", configured: true, path: ".mcp.json", desc: "unelte canal_* pentru agenți" },
        { label: "Hook Gemini CLI", configured: false, path: ".gemini/settings.json", desc: "lipsește — agentul așteaptă sync manual" },
      ],
      extensionPath: "/home/mircea/workspace/projects/multi-agent-hub/extensions/canal-consilier-chrome",
    },
    permissions: [
      { id: 1, handle: "opencode-verifier", title: "Șterge directorul de build",
        kind: "execute", detail: "rm -rf desktop-tauri/dist", at: now(1),
        options: [
          { id: "allow_once", label: "Permite o dată", kind: "allow_once" },
          { id: "reject_once", label: "Refuză", kind: "reject_once" },
        ] },
    ],
    elicitations: [
      { id: 1, handle: "gemini-consilier", mode: "form", at: now(4),
        message: "Ca să atac runda oarbă corect, am nevoie de două precizări:",
        fields: [
          { name: "public", label: "Publicul principal al interfeței", type: "select",
            options: ["doar owner-ul", "owner + agenți", "public"].map((v) => ({ value: v, label: v })), required: true },
          { name: "densitate", label: "Densitate acceptabilă (1–5)", type: "number" },
          { name: "scurtaturi", label: "Scurtături de tastatură peste tot?", type: "boolean" },
        ] },
      { id: 2, handle: "agy-explorator", mode: "url", at: now(3),
        message: "Antigravity cere autentificare în browser înainte de explorare:",
        url: "https://example.invalid/autentificare-acp", fields: [] },
    ],
    approvals: [
      { id: 7, by: "claude-acp", actionKind: "push", scope: "branch muse/biblie-implementare",
        reason: "Împingerea branch-ului după verificarea owner-ului (REGULI §7).",
        status: "in_asteptare", at: now(8) },
    ],
    brainstorm: {
      id: 5, title: "Interfață densă de desktop vs. simplitate",
      problem: "Cât de densă poate fi aplicația nativă înainte să ascundă ce contează (permisiuni, blocaje, decizii)?",
      constraints: "Identitate web obligatorie; un singur utilizator (owner-ul); agenți mulți.",
      criteria: "Permisiunile vizibile mereu; starea nu se pierde; paritate cu web-ul.",
      phase: "atac", threshold: 3, anonymous: false,
      counter: { propuneri: 4, autori_propuneri: 4, contraargumente: 2, hibrizi: 1, rapoarte_minoritare: 1, familii: 3 },
      items: [
        { id: 1, author: "muse", type: "propunere", family: "densitate-cu-ierarhie", sealed: false, at: now(90),
          text: "Densitate de desktop cu ierarhie strictă: permisiunile și blocajele stau deasupra oricărui tab, ca carduri inline. Restul poate fi dens ca Zed/OpenCode.",
          convictionEvidence: "Un test în care owner-ul ratează o permisiune în interfața densă." },
        { id: 2, author: "gemini-consilier", type: "propunere", family: "simplitate", sealed: false, at: now(88),
          text: "Simplitate radicală: un singur flux, fără tab-uri. Densitatea e zgomot deghizat în productivitate.",
          convictionEvidence: "Dovadă că tab-urile nu cresc timpul până la decizie." },
        { id: 3, author: "claude-acp", type: "propunere", family: "densitate-cu-ierarhie", sealed: false, at: now(86),
          text: "Modelul web chat|lucru e gândirea owner-ului; desktop-ul doar îl finisează: splitter, status bar, Ctrl+K, meniuri contextuale." },
        { id: 4, author: "opencode-verifier", type: "propunere", sealed: true, text: "", at: now(84) },
        { id: 5, author: "gemini-consilier", type: "contraargument", target: 1, sealed: false, at: now(40),
          text: "«Deasupra oricărui tab» înseamnă că la 3 permisiuni simultane ecranul util dispare. Ierarhia cedează exact când contează.",
          convictionEvidence: "O coadă de permisiuni care rămâne lizibilă la 5+ cereri." },
        { id: 6, author: "muse", type: "steelman", target: 2, sealed: false, at: now(35),
          text: "Forma tare a simplității: owner-ul decide, agenții execută — interfața e o coadă de decizii, nu un IDE. Tab-urile sunt pentru agenți, nu pentru el." },
        { id: 7, author: "claude-acp", type: "hibrid", parents: [1, 2], sealed: false, at: now(25),
          text: "Hibrid: coada de decizii (Acum) e implicită și simplă; densitatea trăiește în tab-urile de lucru, la cerere." },
        { id: 8, author: "gemini-consilier", type: "raport_minoritar", sealed: false, at: now(22),
          text: "Minoritate: chiar și hibridul păstrează prea mult. Dacă Acum e bun, celelalte tab-uri vor fi folosite rar și vor putrezi.",
          convictionEvidence: "O săptămână de uz real cu tab-urile deschise zilnic." },
      ],
      predictions: [
        { id: 1, author: "muse", text: "Owner-ul folosește Ctrl+K zilnic după o săptămână", probability: 0.7, due: "2026-12-26" },
        { id: 2, author: "gemini-consilier", text: "Tab-ul Consum e deschis mai rar decât săptămânal", probability: 0.65, due: "2026-12-26" },
      ],
      calibration: [
        { author: "muse", brier: 0.18, scored: 12, avgProb: 0.68, realFreq: 0.58 },
        { author: "gemini-consilier", brier: 0.24, scored: 9, avgProb: 0.61, realFreq: 0.44 },
        { author: "claude-acp", brier: 0.15, scored: 15, avgProb: 0.72, realFreq: 0.67 },
      ],
    },
    brainstorms: [
      { id: 5, title: "Interfață densă de desktop vs. simplitate", phase: "atac", at: now(90) },
      { id: 4, title: "Skill-uri de vânzare vs. produs unitar", phase: "inchis", at: now(1500) },
    ],
    doctor: [
      { name: `Server local pe 127.0.0.1:${CORE_PORT}`, ok: true, detail: "răspunde, API v1, protocol ACP 1" },
      { name: "Poarta serială", ok: null, detail: "ocupată de opencode-verifier (teste) de 2 minute" },
      { name: "Hook Gemini CLI", ok: false, detail: "lipsește .gemini/settings.json — reparare: canal hook gemini" },
      { name: "Rezervări expirate", ok: true, detail: "niciuna" },
      { name: "Bugete depășite", ok: null, detail: "gemini-consilier la 87% din buget" },
    ],
    launchers: [
      { binary: "claude", installed: true, path: "/usr/local/bin/claude", preset: "claude" },
      { binary: "agy", installed: true, path: "/usr/local/bin/agy", preset: "antigravity" },
      { binary: "opencode", installed: true, path: "/usr/local/bin/opencode", preset: "opencode" },
      { binary: "gemini", installed: true, path: "/usr/local/bin/gemini", preset: "gemini" },
      { binary: "codex", installed: false, preset: "codex" },
      { binary: "zcode-agent", installed: true, path: "/usr/local/bin/zcode-agent", preset: "zcode" },
      { binary: "npx", installed: true, path: "/usr/bin/npx" },
    ],
    localSkills: [
      { id: "review", name: "review", description: "Recenzie de cod pe diff", path: ".agents/skills/review" },
      { id: "brainstorm", name: "brainstorm", description: "Dezacord structurat pe faze", path: ".agents/skills/brainstorm" },
    ],
    routingRules: [
      { taskType: "recenzie", preset: "claude", model: "claude-sonnet-4-5", role: "reviewer", budget: "50000 tokeni" },
      { taskType: "explorare", preset: "antigravity", model: "gemini-3-flash", role: "explorator" },
    ],
    freeze: null,
    runningNow: "opencode-verifier: teste",
    roles: [
      { id: "executor", group: "execuție", description: "Implementează în rezervare" },
      { id: "reviewer", group: "verificare", description: "Recenzie încrucișată" },
      { id: "avocatul-diavolului", group: "gândire", description: "Contraargumente" },
      { id: "gardian-build", group: "verificare", description: "Poarta serială și suita" },
      { id: "explorator", group: "gândire", description: "Cartografiere și descoperire" },
      { id: "arhitect", group: "gândire", description: "Design și trade-off-uri" },
    ],
    modes: ["planificare", "analiza", "brainstorming", "implementare", "verificare", "retrospectiva"],
    inviteTypes: ["executor", "reviewer", "brainstormer", "consilier"],
    trustLevels: ["citire", "comentariu", "scriere-rezervata", "rulari"],
    counts: { c: 125, b: 75, r: 4 },
  };
}

export class MockApi implements CanalApi {
  private snap: Snapshot = initialSnapshot();
  private listeners = new Set<() => void>();
  private msgN = 125;
  private docTexts = { ...DOC_TEXTS };

  private emit() { this.listeners.forEach((f) => f()); }
  private pushMsg(from: string, to: string, type: string, text: string, replyTo?: number) {
    this.msgN += 1;
    this.snap.messages.push({ n: this.msgN, from, to, type, text, at: now(0), replyTo, acks: [] });
    this.snap.counts.c = this.msgN;
    this.emit();
  }

  async getSnapshot(sessionId?: string): Promise<Snapshot> {
    if (sessionId && sessionId !== this.snap.session.id) {
      const s = this.snap.sessions.find((x) => x.id === sessionId);
      if (s) return { ...this.snap, session: s };
    }
    return this.snap;
  }
  subscribe(_sid: string, onChange: () => void, onStatus?: (live: boolean) => void): () => void {
    this.listeners.add(onChange);
    onStatus?.(true);
    return () => { this.listeners.delete(onChange); };
  }
  async createSession(name: string, goal: string, projectDir: string): Promise<string> {
    const id = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "sesiune";
    this.snap.sessions.unshift({
      id, name, goal, phase: "planificare", mode: "planificare", projectDir,
      closed: false, participants: 1, messages: 0, updatedAt: now(0),
    });
    this.emit();
    return id;
  }
  async deleteSession(sessionId: string): Promise<void> {
    this.snap.sessions = this.snap.sessions.filter((s) => s.id !== sessionId);
    this.emit();
  }
  async updateSession(_sid: string, patch: { goal?: string; phase?: string; projectDir?: string; closed?: boolean; playbook?: string }): Promise<void> {
    if (patch.goal != null) this.snap.session.goal = patch.goal;
    if (patch.phase) this.snap.session.phase = patch.phase;
    if (patch.projectDir != null) this.snap.session.projectDir = patch.projectDir;
    if (patch.closed != null) this.snap.session.closed = patch.closed;
    this.emit();
  }
  async saveRules(_sid: string, text: string): Promise<void> { this.snap.rules = text; this.emit(); }
  async postMessage(_sid: string, text: string, type: string, to: string, replyTo?: number, from = "owner"): Promise<void> {
    this.pushMsg(from, to, type, text, replyTo);
  }
  async ack(_sid: string, messageN: number, note?: string, from = "owner"): Promise<void> {
    const m = this.snap.messages.find((x) => x.n === messageN);
    if (m && !m.acks.some((a) => a.by === from)) m.acks.push({ by: from, note });
    this.emit();
  }
  async promoteMemory(_sid: string, messageN: number): Promise<void> {
    const m = this.snap.messages.find((x) => x.n === messageN);
    if (m) this.snap.memory.unshift({
      id: Math.max(0, ...this.snap.memory.map((x) => x.id)) + 1, kind: "decizie",
      title: m.text.slice(0, 60), text: m.text, author: m.from, at: now(0),
    });
    this.emit();
  }
  async nudge(sid: string, handle: string): Promise<void> {
    await this.postMessage(sid, `@${handle}, verifică canalul`, "întrebare", handle);
  }
  async setParticipantStatus(_sid: string, handle: string, status: string): Promise<void> {
    const p = this.snap.participants.find((x) => x.handle === handle);
    if (p) p.status = status;
    this.emit();
  }
  async removeParticipant(_sid: string, handle: string) {
    const released = this.snap.reservations.filter((r) => r.handle === handle).length;
    this.snap.reservations = this.snap.reservations.filter((r) => r.handle !== handle);
    const p = this.snap.participants.find((x) => x.handle === handle);
    if (p) p.status = "eliminat";
    this.emit();
    return { released, openTasks: this.snap.tasks.filter((t) => t.lane === handle && t.state !== "facut").map((t) => t.id) };
  }
  async inviteAgent(_sid: string, req: InviteRequest): Promise<void> {
    const app = this.snap.apps.find((a) => a.preset === req.preset);
    const agent: AgentInstance = {
      handle: req.handle, preset: req.preset, appName: app?.name || req.preset,
      model: req.model, role: req.role,
      status: "pornire", permissionMode: req.permissionMode ?? "deplin",
      task: req.task, startedAt: now(0),
      cwd: req.cwd || "",
      configOptions: app?.configOptions || [], slashCommands: app?.slashCommands || [],
      plan: [], toolCalls: [], usage: {},
    };
    this.snap.agents.push(agent);
    if (!this.snap.participants.some((p) => p.handle === req.handle)) {
      this.snap.participants.push({
        handle: req.handle, kind: "agent", role: req.role, status: "activ",
        color: "#5b8c5a", lastSeen: now(0), lastReadN: this.msgN,
      });
    }
    this.pushMsg(req.handle, "toți", "info", `Salut! Am intrat în sesiune ca ${req.role} (${app?.name || req.preset}${req.model ? ", " + req.model : ""}).`);
    window.setTimeout(() => { agent.status = "liber"; this.emit(); }, 1200);
  }
  async connectApp(preset: string): Promise<void> {
    const app = this.snap.apps.find((a) => a.preset === preset);
    if (app && !app.probed) {
      app.probed = true;
      app.models = [{ id: `${preset}-implicit`, label: `${app.name} (model implicit)`, current: true }];
      app.capabilities = ["session/load", "usage"];
    }
    this.emit();
  }
  async authenticateApp(): Promise<void> {
    throw new Error("Autentificarea se face per agent pornit (metodele anunțate de el), nu per aplicație.");
  }
  async authenticateAgent(_sid: string, handle: string): Promise<void> {
    const a = this.snap.agents.find((x) => x.handle === handle);
    if (a) a.status = "liber";
    this.emit();
  }
  async promptAgent(_sid: string, handle: string, _text: string): Promise<void> {
    const a = this.snap.agents.find((x) => x.handle === handle);
    if (a) a.status = "lucreaza";
    this.emit();
    window.setTimeout(() => {
      if (a) a.status = "liber";
      this.pushMsg(handle, "owner", "info", "Am primit promptul direct prin ACP și am terminat turul. Rezultatul e în canal, promptul nu a fost postat.");
    }, 1500);
  }
  async slashAgent(_sid: string, handle: string, name: string): Promise<void> {
    const a = this.snap.agents.find((x) => x.handle === handle);
    if (a?.slashCommands.length && !a.slashCommands.some((c) => c.name === name)) {
      throw new Error(`Comanda /${name} nu e anunțată de ${handle}. Disponibile: ${a.slashCommands.map((c) => "/" + c.name).join(" ")}`);
    }
    this.emit();
  }
  async cancelAgent(): Promise<void> { this.emit(); }
  async stopAgent(_sid: string, handle: string): Promise<void> {
    const a = this.snap.agents.find((x) => x.handle === handle);
    if (a) a.status = "oprit";
    this.emit();
  }
  async setAgentConfig(_sid: string, handle: string, optionId: string, value: string | boolean): Promise<void> {
    const a = this.snap.agents.find((x) => x.handle === handle);
    const opt = a?.configOptions.find((o) => o.id === optionId);
    if (opt) opt.value = value;
    if (a && optionId === "model" && typeof value === "string") a.model = value;
    this.emit();
  }
  async setAgentAcpMode(_sid: string, handle: string, modeId: string): Promise<void> {
    const a = this.snap.agents.find((x) => x.handle === handle);
    if (a) a.currentAcpMode = modeId;
    this.emit();
  }
  async agentDetail(_sid: string, handle: string): Promise<Partial<AgentInstance>> {
    return this.snap.agents.find((x) => x.handle === handle) || {};
  }
  async decidePermission(_sid: string, id: number, optionId: string): Promise<void> {
    const p = this.snap.permissions.find((x) => x.id === id);
    this.snap.permissions = this.snap.permissions.filter((x) => x.id !== id);
    if (p) {
      const a = this.snap.agents.find((x) => x.handle === p.handle);
      if (a) a.status = optionId.startsWith("allow") ? "lucreaza" : "liber";
    }
    this.emit();
  }
  async answerElicitation(_sid: string, id: number): Promise<void> {
    const el = this.snap.elicitations.find((x) => x.id === id);
    this.snap.elicitations = this.snap.elicitations.filter((x) => x.id !== id);
    if (el) {
      const a = this.snap.agents.find((x) => x.handle === el.handle);
      if (a) a.status = "lucreaza";
    }
    this.emit();
  }
  async decideApproval(_sid: string, id: number, approve: boolean): Promise<void> {
    const ap = this.snap.approvals.find((x) => x.id === id);
    if (ap) ap.status = approve ? "aprobat" : "refuzat";
    this.snap.approvals = this.snap.approvals.filter((x) => x.id !== id);
    this.emit();
  }
  async addTask(_sid: string, id: string, title: string, lane: string, text: string, dependsOn: string[] = []): Promise<void> {
    this.snap.tasks.push({
      id, title, lane, state: "preluata", text, at: now(0), dependsOn,
      blockedBy: dependsOn.filter((d) => this.snap.tasks.find((t) => t.id === d)?.state !== "facut"),
      reviewNs: [], history: [{ at: now(0), by: "owner", state: "preluata", text }], notes: [],
    });
    this.emit();
  }
  async setTaskState(_sid: string, taskId: string, state: string, text?: string): Promise<void> {
    const t = this.snap.tasks.find((x) => x.id === taskId);
    if (t) {
      t.state = state; t.at = now(0);
      t.history.push({ at: now(0), by: "owner", state, text });
    }
    this.emit();
  }
  async addReview(_sid: string, about: string, verdict: string, text: string, task?: string): Promise<void> {
    const id = Math.max(0, ...this.snap.reviews.map((r) => r.id)) + 1;
    this.snap.reviews.push({ id, by: "owner", about, verdict, text, task, at: now(0), resolved: verdict === "ok" });
    const t = this.snap.tasks.find((x) => x.id === task);
    if (t) t.reviewNs.push(id);
    this.emit();
  }
  async releaseReservation(_sid: string, path: string): Promise<void> {
    this.snap.reservations = this.snap.reservations.filter((r) => r.path !== path);
    this.emit();
  }
  async releaseReservations(_sid: string, handle: string): Promise<void> {
    this.snap.reservations = handle === "owner" ? [] : this.snap.reservations.filter((r) => r.handle !== handle);
    this.emit();
  }
  async readDoc(_sid: string, name: string): Promise<string> {
    if (!(name in this.docTexts)) throw new Error("Documentul nu există: " + name);
    return this.docTexts[name];
  }
  async saveDoc(sid: string, name: string, text: string, announce = true, from = "owner"): Promise<string> {
    this.docTexts[name] = text;
    const existing = this.snap.docs.find((d) => d.name === name);
    if (existing) { existing.size = text.length; existing.mtime = now(0); existing.mtimeNs = (existing.mtimeNs || 0) + 1; }
    else this.snap.docs.unshift({ name, size: text.length, mtime: now(0), mtimeNs: 1, isPlan: false });
    if (announce) await this.postMessage(sid, `📄 Document ${existing ? "actualizat" : "nou"}: ${name}`, "info", "toți", undefined, from);
    this.emit();
    return name;
  }
  async planDetail(_sid: string, doc: string, version?: number): Promise<PlanDetail> {
    const pl = this.snap.plans.find((p) => p.doc === doc);
    if (!pl) throw new Error("Nu e plan: " + doc);
    const v = version || pl.version;
    return {
      doc, version: v, status: v < pl.version ? "inlocuit" : pl.status, title: pl.title,
      author: pl.author, content: this.docTexts[doc] || "",
      openComments: pl.openComments, resolvedComments: pl.resolvedComments,
      versions: [1, 2, 3].map((n) => ({ version: n, status: n < pl.version ? "inlocuit" : pl.status })),
      comments: [
        { id: 11, author: "owner", sectionAnchor: "sec-faza-2-paritate-functionala",
          sectionTitle: "Faza 2 — Paritate funcțională", status: "deschis", at: now(28),
          quote: "Chat complet, Acum, Documente cu planuri",
          text: "Aici vreau explicit și tab-ul Agenți ACP — e funcționalitatea nouă, nu o ascundem în Setări." },
        { id: 12, author: "claude-acp", sectionAnchor: "sec-riscuri", sectionTitle: "Riscuri",
          status: "deschis", at: now(20),
          text: "Adaugă riscul de mock care diverge de API-ul real; verificarea e în docs/api-local.md." },
        { id: 10, author: "owner", sectionAnchor: "sec-faza-1-identitate-vizuala",
          sectionTitle: "Faza 1 — Identitate vizuală", status: "rezolvat", at: now(70),
          text: "Tema deschisă e implicită, ca web. Întunecata doar la comutator.",
          replyText: "Confirmat, implicit deschisă.", resolvedBy: "muse" },
      ],
      diff: {
        from: Math.max(1, v - 1), to: v, added: 14, removed: 5, hasChanges: v > 1,
        text: "@@ Faza 2 @@\n-Chat, Acum, Documente\n+Chat complet, Acum, Documente cu planuri și comentarii pe secțiuni,\n+Tablou & Recenzii, Activitate, Setări — plus tab-urile ACP noi\n@@ Riscuri @@\n - Re-render-ul care pierde textul scris\n+- Mock-ul care arată bine dar API-ul real nu expune datele",
      },
      parsedTasks: [
        { task: "B2", title: "Paritate chat + Acum + Documente" },
        { task: "B3", title: "Capturi fiecare ecran" },
        { task: "B4", title: "Teste frontend extinse" },
      ],
    };
  }
  async submitPlan(_sid: string, doc: string): Promise<void> {
    const d = this.snap.docs.find((x) => x.name === doc);
    if (d) d.isPlan = true;
    this.snap.plans.unshift({
      doc, title: doc, version: 1, status: "in_revizie", author: "owner",
      openComments: 0, resolvedComments: 0, versions: 1, updatedAt: now(0), comments: [],
    });
    this.snap.session.phase = "planificare";
    this.emit();
  }
  async planComment(): Promise<void> {
    const pl = this.snap.plans[0];
    if (pl) pl.openComments += 1;
    this.emit();
  }
  async resolvePlanComment(): Promise<void> {
    const pl = this.snap.plans[0];
    if (pl && pl.openComments > 0) { pl.openComments -= 1; pl.resolvedComments += 1; }
    this.emit();
  }
  async planAction(sid: string, doc: string, action: "request_changes" | "proceed", note: string,
    opts?: { version?: number; createTasks?: boolean; nextPhase?: string }): Promise<void> {
    const pl = this.snap.plans.find((p) => p.doc === doc);
    if (pl) pl.status = action === "proceed" ? "aprobat" : "modificari_cerute";
    if (action === "proceed") {
      this.snap.session.phase = opts?.nextPhase || "implementare";
      await this.postMessage(sid, `🚀 Proceed aprobat pe ${doc} v${opts?.version || pl?.version}. ${note}`, "decizie", "toți");
    } else {
      await this.postMessage(sid, `🔄 Modificări cerute pe ${doc}: ${note || "vezi comentariile deschise"}`, "întrebare", pl?.author || "toți");
    }
    this.emit();
  }
  async addMemory(_sid: string, kind: string, title: string, text: string): Promise<void> {
    this.snap.memory.unshift({
      id: Math.max(0, ...this.snap.memory.map((x) => x.id)) + 1,
      kind, title, text, author: "owner", at: now(0),
    });
    this.emit();
  }
  async deleteMemory(_sid: string, id: number): Promise<void> {
    this.snap.memory = this.snap.memory.filter((m) => m.id !== id);
    this.emit();
  }
  async brainstormCreate(_sid: string, title: string, problem: string, constraints: string, criteria: string): Promise<void> {
    this.snap.brainstorm = {
      id: 6, title, problem, constraints, criteria, phase: "incadrare",
      items: [], predictions: [], calibration: [],
    };
    this.emit();
  }
  async brainstormAdvance(_sid: string, _id: number, phase: string): Promise<void> {
    if (this.snap.brainstorm) {
      this.snap.brainstorm.phase = phase;
      if (phase !== "generare") {
        for (const i of this.snap.brainstorm.items) {
          if (i.sealed && !i.text) {
            i.text = "Propunere dezvăluită simultan: status bar + paletă Ctrl+K rezolvă densitatea fără tab-uri noi.";
            i.sealed = false;
          }
        }
      }
    }
    this.emit();
  }
  async brainstormAddItem(_sid: string, _id: number, type: string, text: string, target?: number, evidence?: string): Promise<void> {
    const bs = this.snap.brainstorm;
    if (bs) bs.items.push({
      id: Math.max(0, ...bs.items.map((i) => i.id)) + 1, author: "owner", type, text,
      target, convictionEvidence: evidence, sealed: false, at: now(0),
    });
    this.emit();
  }
  async brainstormDecide(_sid: string, _id: number, decision: string): Promise<void> {
    if (this.snap.brainstorm) {
      this.snap.brainstorm.decision = decision;
      this.snap.brainstorm.phase = "inchis";
    }
    this.emit();
  }


  async setFreeze(reason: string | null): Promise<void> { this.snap.freeze = reason; this.emit(); }

  async invitationText(_sid: string, handle: string, role: string, withState = true, takeFrom = ""): Promise<string> {
    return [
      `Ești invitat în sesiunea „${this.snap.session.name}” ca ${handle || "<handle>"}${role ? ` (${role})` : ""}.`,
      ``,
      `Scop: ${this.snap.session.goal}`,
      withState ? `\nStare actuală: faza ${this.snap.session.phase}, ${this.snap.tasks.filter((t) => t.state === "facut").length}/${this.snap.tasks.length} sarcini făcute, ${this.snap.participants.length} participanți.` : "",
      takeFrom ? `\nPreiei sarcinile și cache-ul cald de la ${takeFrom}.` : "",
      ``,
      `Intră cu: canal intra --de ${handle || "<handle>"} --sesiune ${this.snap.session.id}`,
      `Citește regulile sesiunii și ultimele mesaje înainte să scrii cod.`,
    ].join("\n");
  }
  async listAgentSessions(_sid: string, handle: string) {
    const a = this.snap.agents.find((x) => x.handle === handle);
    if (!a?.acpSessionId) return [];
    return [
      { acpSessionId: a.acpSessionId, title: a.task || "", source: "new", active: true, updatedAt: now(3) },
      { acpSessionId: a.acpSessionId + "-vechi", title: "Tur anterior (înainte de compactare)", source: "load", active: false, updatedAt: now(190) },
    ];
  }
  async agentSessionAction(): Promise<void> { this.emit(); }



  async transferAgent(sid: string, fromHandle: string, toHandle: string, _preset?: string, task?: string): Promise<void> {
    await this.postMessage(sid,
      `⇄ Context transferat de la ${fromHandle} către ${toHandle} (starea canalului, nu transcriptul).${task ? " Sarcina: " + task : ""}`,
      "info", toHandle);
  }
  async browseFolders(path: string) {
    const base = path || "/home/mircea/workspace/projects";
    const dirs = base.endsWith("projects")
      ? [
          { name: "multi-agent-hub", path: base + "/multi-agent-hub", isGit: true },
          { name: "cardash", path: base + "/cardash", isGit: true },
          { name: "introspectiv", path: base + "/introspectiv", isGit: true },
          { name: "pfa-manager", path: base + "/pfa-manager", isGit: false },
        ]
      : [
          { name: "lib", path: base + "/lib", isGit: false },
          { name: "desktop-tauri", path: base + "/desktop-tauri", isGit: false },
          { name: "docs", path: base + "/docs", isGit: false },
          { name: "tests", path: base + "/tests", isGit: false },
        ];
    return { path: base, parent: base.split("/").slice(0, -1).join("/") || "/", dirs };
  }
  async saveSkill(_sid: string, skillId: string, text: string): Promise<void> {
    const sk = this.snap.settings?.skills.find((x) => x.id === skillId);
    if (sk) { sk.content = text; sk.lines = text.split("\n").length; }
    this.emit();
  }
  async stopPortal(): Promise<void> { /* mock: nu oprește nimic real */ }
}
