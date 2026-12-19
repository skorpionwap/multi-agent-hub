// Adaptorul real, aliniat la contractul din docs/api-local.md:
// API v1 pe CORE_BASE (./port.ts) — instantaneu complet la
// GET /api/v1/sesiuni/{s}/stare (același obiect pe care îl consumă web-ul din
// /api/state, cu câmpurile ACP adiționale), evenimente SSE la /api/v1/evenimente,
// presetări/modele la /api/v1/acp/presetari, enum-uri la /api/v1/capabilitati,
// setări la /api/v1/setari, reguli la /api/v1/sesiuni/{s}/reguli,
// răsfoire foldere la /api/v1/rasfoieste și salvarea skill-urilor la /api/v1/skill.
// Componentele văd doar tipurile din types.ts; maparea RO→tipuri e aici.
import type {
  AgentInstance, AgentStatus, AppInfo, CanalApi, ConfigOption, Elicitation,
  ElicitationField, InviteRequest, PlanComment, PlanDetail, Snapshot,
} from "./types";

import { CORE_BASE } from "./port";

const BASE = CORE_BASE;
type Json = Record<string, unknown>;
const arr = (v: unknown): Json[] => (Array.isArray(v) ? (v as Json[]) : []);
const str = (v: unknown, d = ""): string => (typeof v === "string" ? v : v == null ? d : String(v));
const num = (v: unknown, d = 0): number => (typeof v === "number" ? v : d);
const enc = encodeURIComponent;

async function getJson(path: string): Promise<unknown> {
  const r = await fetch(BASE + path, { cache: "no-store" });
  const data = (await r.json().catch(() => ({}))) as Json;
  if (!r.ok) throw new Error(str(data.error, `${path} → ${r.status}`));
  return data;
}
async function getJsonOrNull(path: string): Promise<unknown | null> {
  try { return await getJson(path); } catch { return null; }
}
async function postJson(path: string, body: Json): Promise<unknown> {
  const r = await fetch(BASE + path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = (await r.json().catch(() => ({}))) as Json;
  if (!r.ok) throw new Error(str(data.error, `${path} → ${r.status}`));
  return data;
}

/** Opțiune de config ACP: select (opțiuni plate sau grupate {group,name,options[]})
 *  sau boolean (currentValue true/false — pleacă înapoi ca boolean, nu "true"). */
export function mapConfig(c: Json): ConfigOption {
  const type = str(c.type) === "boolean" ? "boolean" as const : "select" as const;
  const options: ConfigOption["options"] = [];
  for (const o of arr(c.options)) {
    if (Array.isArray(o.options)) { // grup de opțiuni
      const group = str(o.name ?? o.group ?? o.groupId);
      for (const sub of arr(o.options)) {
        if (sub.value == null) continue;
        options.push({ value: str(sub.value), label: str(sub.name ?? sub.label ?? sub.value), group });
      }
    } else if (o.value != null) {
      options.push({ value: str(o.value), label: str(o.name ?? o.label ?? o.value) });
    }
  }
  const raw = c.currentValue ?? c.value;
  return {
    id: str(c.id ?? c.configId), label: str(c.name ?? c.label ?? c.id ?? c.configId),
    type, value: type === "boolean" ? raw === true : str(raw), options,
  };
}

/** Elicitation ACP: mod form (requestedSchema plat) sau url (consimțământ de deschidere). */
export function mapElicitation(e: Json): Elicitation {
  const schema = (e.schema ?? {}) as Json;
  const props = (schema.properties ?? {}) as Json;
  const required = Array.isArray(schema.required) ? schema.required.map((x) => str(x)) : [];
  const mode = str(e.mod ?? e.mode) === "url" ? "url" as const : "form" as const;
  const fields: ElicitationField[] = mode === "url" ? [] : Object.entries(props).map(([name, def]) => {
    const d = (def ?? {}) as Json;
    let options: ElicitationField["options"];
    if (Array.isArray(d.enum)) {
      options = d.enum.map((x) => ({
        value: (typeof x === "number" || typeof x === "boolean") ? x : str(x),
        label: str(x),
      }));
    } else if (Array.isArray(d.oneOf) || Array.isArray(d.anyOf)) {
      options = arr(d.oneOf ?? d.anyOf)
        .filter((o) => o.const != null)
        .map((o) => ({
          value: (typeof o.const === "number" || typeof o.const === "boolean")
            ? o.const : str(o.const),
          label: str(o.title ?? o.const),
        }));
    }
    const t = str(d.type);
    return {
      name, label: str(d.title ?? name),
      type: options ? "select" as const
        : t === "boolean" ? "boolean" as const
        : t === "integer" ? "integer" as const
        : t === "number" ? "number" as const : "text" as const,
      options, required: required.includes(name),
      defaultValue: (typeof d.default === "string" || typeof d.default === "number" || typeof d.default === "boolean")
        ? d.default : undefined,
      description: d.description ? str(d.description) : undefined,
    };
  });
  return {
    id: num(e.id), handle: str(e.handle), message: str(e.mesaj ?? e.message),
    mode, url: e.url ? str(e.url) : undefined, fields, at: str(e.ts),
  };
}

/** Valorile brute din formular (string-uri din inputuri) → conținut tipizat conform
 *  schemei: boolean rămâne boolean, number/integer devin numere, golul opțional
 *  se omite. Aruncă eroare clară la obligatoriu lipsă / număr invalid. */
export function elicitationContent(
  fields: ElicitationField[], raw: Record<string, string>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    const v = raw[f.name] ?? (f.defaultValue != null ? String(f.defaultValue) : "");
    if (f.type === "boolean") {
      out[f.name] = v === "true";
    } else if (v === "") {
      if (f.required) throw new Error(`Câmpul „${f.label}” e obligatoriu.`);
    } else if (f.type === "select" && f.options) {
      const opt = f.options.find((o) => String(o.value) === v);
      out[f.name] = opt ? opt.value : v;
    } else if (f.type === "number" || f.type === "integer") {
      const n = Number(v.replace(",", "."));
      if (!Number.isFinite(n)) throw new Error(`Câmpul „${f.label}” trebuie să fie număr.`);
      out[f.name] = f.type === "integer" ? Math.trunc(n) : n;
    } else {
      out[f.name] = v;
    }
  }
  return out;
}

function capList(caps: Json): string[] {
  const out: string[] = [];
  if (caps.loadSession) out.push("session/load");
  const sc = (caps.sessionCapabilities ?? {}) as Json;
  for (const k of Object.keys(sc)) out.push(`session/${k}`);
  const pc = (caps.promptCapabilities ?? {}) as Json;
  if (pc.image) out.push("imagini");
  if (pc.audio) out.push("audio");
  if (pc.embeddedContext) out.push("context încorporat");
  if ((caps.auth as Json)?.logout) out.push("logout");
  return out;
}

function mapPreset(p: Json): AppInfo {
  const sonda = (p.sonda ?? null) as Json | null;
  return {
    preset: str(p.nume, "custom") as AppInfo["preset"],
    name: str(p.nume),
    command: Array.isArray(p.comanda) ? p.comanda.map((x) => str(x)).join(" ") : str(p.comanda),
    description: str(p.descriere),
    installed: Boolean(p.instalat),
    version: sonda?.agent_info ? str((sonda.agent_info as Json).version) : undefined,
    auth: "necunoscut",
    probed: sonda !== null,
    authMethods: arr(sonda?.metode_autentificare).map((m) => str(m.name ?? m.id)),
    capabilities: sonda ? capList((sonda.capabilitati ?? {}) as Json) : [],
    models: arr(sonda?.modele).map((m) => ({
      id: str(m.id), label: str(m.nume ?? m.id), note: m.descriere ? str(m.descriere) : undefined,
      current: Boolean(m.curent),
    })),
    slashCommands: arr(sonda?.comenzi_slash).map((c) => ({
      name: str(c.name), description: str(c.description),
      inputHint: (c.input as Json)?.hint ? str((c.input as Json).hint) : undefined,
    })),
    configOptions: arr(sonda?.optiuni_config).map(mapConfig),
  };
}

const STATUS_MAP: Record<string, AgentStatus> = {
  pornire: "pornire", activ: "liber", autentificare_necesara: "autentificare",
  oprit: "oprit", eroare: "eroare", mort: "mort",
};

export function mapAgent(a: Json, consum?: Json): AgentInstance {
  const c = (consum?.consum ?? a.consum ?? null) as Json | null;
  const cost = (c?.cost ?? null) as Json | null;
  const moduri = (a.moduri_acp ?? null) as Json | null;
  return {
    handle: str(a.handle), preset: str(a.preset, "custom") as AgentInstance["preset"],
    appName: str((a.agent_info as Json)?.title ?? (a.agent_info as Json)?.name ?? a.preset),
    model: str(arr(a.modele).find((m) => m.curent)?.id ?? ""),
    role: str(a.rol), cwd: a.cwd ? str(a.cwd) : undefined,
    status: STATUS_MAP[str(a.status)] ?? "liber",
    acpSessionId: a.acp_session_id ? str(a.acp_session_id) : undefined,
    task: a.sarcina ? str(a.sarcina) : undefined,
    startedAt: a.ts ? str(a.ts) : undefined,
    configOptions: arr(a.optiuni_config).map(mapConfig),
    slashCommands: arr(a.comenzi_slash).map((x) => ({
      name: str(x.name), description: str(x.description),
      inputHint: (x.input as Json)?.hint ? str((x.input as Json).hint) : undefined,
    })),
    plan: [], toolCalls: [], // detaliile vin din GET …/acp/agenti/{handle} la selectare
    // used/size = ocuparea curentă a contextului (usage_update), nu consum
    // cumulat — vezi comentariul Usage din types.ts
    usage: {
      costUsd: cost && str(cost.currency) === "USD" ? num(cost.amount) : undefined,
      contextUsed: c && typeof c.used === "number" ? c.used : undefined,
      contextSize: c && typeof c.size === "number" ? c.size : undefined,
    },
    budgetPercent: typeof consum?.procent === "number" ? consum.procent : undefined,
    budgetWarning: consum?.avertisment ? str(consum.avertisment) : undefined,
    permissionMode: a.mod_permisiune ? str(a.mod_permisiune) as AgentInstance["permissionMode"] : undefined,
    capabilities: a.capabilitati ? capList(a.capabilitati as Json) : [],
    authMethods: arr(a.metode_autentificare).map((m) => ({
      id: str(m.id), name: str(m.name ?? m.id), type: m.type ? str(m.type) : undefined,
    })),
    acpModes: arr(moduri?.availableModes).map((m) => ({ id: str(m.id), name: str(m.name ?? m.id) })),
    currentAcpMode: moduri?.currentModeId ? str(moduri.currentModeId) : undefined,
  };
}

function mapPlanComment(cm: Json): PlanComment {
  return {
    id: num(cm.id), author: str(cm.author),
    sectionAnchor: str(cm.section_anchor, "sec-general"),
    sectionTitle: str(cm.section_title, "General"),
    text: str(cm.text), quote: cm.quote ? str(cm.quote) : undefined,
    status: str(cm.status), at: str(cm.ts ?? cm.created_at),
    replyText: cm.reply_text ? str(cm.reply_text) : undefined,
    resolvedBy: cm.resolved_by ? str(cm.resolved_by) : undefined,
  };
}

/** Nucleul răspunde, dar baza de date nu are nicio sesiune (prima pornire): nu e eroare de conexiune. */
export class NoSessionsError extends Error {
  constructor() { super("Nu există nicio sesiune."); this.name = "NoSessionsError"; }
}

export class HttpApi implements CanalApi {
  private caps: Json | null = null;
  /** Amprenta ultimului instantaneu încărcat (sesiune + version + counts +
   *  docs_sig din /stare). Evenimentul SSE inițial la conectare anunță
   *  aceeași stare; fără dedupe, prima pornire făcea un refresh complet în
   *  plus (review pct. 20). Evenimentele cu amprentă nouă trec normal. */
  private lastMeta: { sid: string; sig: string } | null = null;
  private static metaSig(sid: string, st: Json): string {
    const counts = (st.counts ?? {}) as Json;
    return JSON.stringify([sid, st.version ?? null, counts.c ?? null,
      counts.b ?? null, counts.r ?? null, st.docs_sig ?? null]);
  }
  /** Părțile lente/statice ale instantaneului (presetări, doctor, lansatoare,
   *  rutare, setări, reguli) — la refresh-ul ușor (SSE) se refolosesc din cache
   *  20s, ca un eveniment să nu coste 11 cereri. Refresh-ul complet le reîncarcă. */
  private slowCache: { at: number; sid: string; data: Record<string, unknown> } | null = null;

  async getSnapshot(sessionId?: string, opts?: { light?: boolean }): Promise<Snapshot> {
    const sessionsRaw = arr(await getJson("/api/v1/sesiuni"));
    const sid = sessionId && sessionsRaw.some((s) => str(s.id) === sessionId)
      ? sessionId
      : str(sessionsRaw.find((s) => !s.closed_at)?.id ?? sessionsRaw[0]?.id);
    if (!sid) {
      // fără sesiuni, un sid gol ar cere /sesiuni//stare, pe care nucleul îl citește ca sesiunea «stare»
      throw new NoSessionsError();
    }
    const S = `/api/v1/sesiuni/${enc(sid)}`;
    const slowFresh = !opts?.light || !this.slowCache || this.slowCache.sid !== sid
      || Date.now() - this.slowCache.at > 20_000;
    const slow = slowFresh ? null : this.slowCache!.data;
    const [stare, presetari, consum, doctor, brainstormList, lansatoare, setari, reguli] =
      await Promise.all([
        getJson(`${S}/stare`) as Promise<Json>,
        slow ? Promise.resolve(slow.presetari) : getJsonOrNull("/api/v1/acp/presetari"),
        getJsonOrNull(`${S}/consum`) as Promise<Json | null>,
        (slow ? Promise.resolve(slow.doctor) : getJsonOrNull(`${S}/doctor?de=owner`)) as Promise<Json | null>,
        getJsonOrNull(`${S}/brainstorming`),
        (slow ? Promise.resolve(slow.lansatoare) : getJsonOrNull(`/api/v1/acp/lansatoare?s=${enc(sid)}`)) as Promise<Json | null>,
        (slow ? Promise.resolve(slow.setari) : getJsonOrNull(`/api/v1/setari?s=${enc(sid)}`)) as Promise<Json | null>,
        (slow ? Promise.resolve(slow.reguli) : getJsonOrNull(`${S}/reguli`)) as Promise<Json | null>,
      ]);
    if (slowFresh) {
      this.slowCache = { at: Date.now(), sid, data: { presetari, doctor, lansatoare, setari, reguli } };
    }
    this.lastMeta = { sid, sig: HttpApi.metaSig(sid, stare) };
    if (!this.caps) this.caps = (await getJsonOrNull("/api/v1/capabilitati")) as Json | null;
    const warnings: string[] = [];
    const parti: [string, unknown][] = [["presetări", presetari], ["consum", consum],
      ["doctor", doctor], ["brainstorming", brainstormList],
      ["lansatoare", lansatoare], ["setări", setari], ["reguli", reguli],
      ["capabilități", this.caps]];
    for (const [nume, v] of parti) if (v == null) warnings.push(nume);
    const caps = this.caps ?? {};
    const st = stare;
    const sess = (st.session ?? {}) as Json;
    const consumByHandle = new Map(arr((st.consum as Json)?.agenti ?? consum?.agenti).map((a) => [str(a.handle), a]));
    const agents = arr(st.acp_agents ?? st.agenti_acp ?? st.agenti).map((a) => mapAgent(a, consumByHandle.get(str(a.handle))));
    const perms = arr(st.permisiuni_in_asteptare ?? st.permisiuni);
    const elics = arr(st.elicitari_in_asteptare ?? st.elicitari);
    for (const a of agents) {
      if (perms.some((p) => str(p.handle) === a.handle)) a.status = "asteapta-permisiune";
      else if (elics.some((e) => str(e.handle) === a.handle)) a.status = "asteapta-raspuns";
    }
    const acksByMsg = new Map<number, { by: string; note?: string }[]>();
    for (const a of arr(st.acks)) {
      const n = num(a.mesaj);
      acksByMsg.set(n, [...(acksByMsg.get(n) ?? []), { by: str(a.de), note: a.nota ? str(a.nota) : undefined }]);
    }
    const bsActive = (st.brainstorming_activ ?? arr(brainstormList).at(-1) ?? null) as Json | null;
    let brainstorm: Snapshot["brainstorm"] = null;
    if (bsActive?.id) {
      const b = bsActive.itemi ? bsActive
        : ((await getJsonOrNull(`${S}/brainstorming/${num(bsActive.id)}?pentru=owner`)) as Json | null) ?? bsActive;
      const perAutor = ((st.calibrare as Json)?.per_autor ?? {}) as Json;
      brainstorm = {
        id: num(b.id), title: str(b.titlu), problem: str(b.problema),
        constraints: str(b.constrangeri), criteria: str(b.criterii), phase: str(b.faza),
        threshold: typeof b.prag === "number" ? b.prag : undefined,
        anonymous: Boolean(b.anonim),
        counter: (b.contor ?? undefined) as Record<string, number> | undefined,
        items: arr(b.itemi).map((i) => ({
          id: num(i.id), author: str(i.autor), type: str(i.tip),
          text: i.sigilat && !i.text ? "" : str(i.text),
          family: i.familie ? str(i.familie) : undefined,
          sealed: Boolean(i.sigilat),
          target: typeof i.tinta === "number" ? i.tinta : undefined,
          parents: Array.isArray(i.parinti) ? i.parinti.map((x) => num(x as number)) : undefined,
          convictionEvidence: i.dovada_convingere ? str(i.dovada_convingere) : undefined,
          at: i.ts ? str(i.ts) : undefined,
        })),
        predictions: arr(st.predictii_deschise).map((p) => ({
          id: num(p.id), author: str(p.autor), text: str(p.text),
          probability: num(p.probabilitate), due: str(p.termen),
          outcome: typeof p.rezultat === "boolean" ? p.rezultat : undefined,
        })),
        calibration: Object.entries(perAutor).map(([author, v]) => ({
          author, brier: num((v as Json).brier), scored: num((v as Json).punctate),
          avgProb: typeof (v as Json).probabilitate_medie === "number" ? num((v as Json).probabilitate_medie) : undefined,
          realFreq: typeof (v as Json).frecventa_reala === "number" ? num((v as Json).frecventa_reala) : undefined,
        })),
        decision: b.decizie ? str(b.decizie) : undefined,
      };
    }
    const roluri = (caps.roluri ?? {}) as Json;
    const dodRaw = (st.dod ?? null) as Json | null;
    const session = {
      id: str(sess.id, sid), name: str(sess.name), goal: str(sess.goal),
      phase: str(sess.phase, "implementare"), mode: str(sess.mode ?? st.mod, "implementare"),
      projectDir: str(sess.project_dir), closed: Boolean(sess.closed),
      participants: arr(st.participants).length, messages: num((st.counts as Json)?.c),
    };
    return {
      source: "real",
      sessions: sessionsRaw.map((s) => ({
        id: str(s.id), name: str(s.name), goal: str(s.goal), phase: str(s.phase, "implementare"),
        mode: str(s.mode ?? s.phase), projectDir: str(s.project_dir),
        closed: Boolean(s.closed_at), participants: 0, messages: num(s.mesaje),
        updatedAt: s.ultimul ? str(s.ultimul) : undefined,
      })),
      session,
      apps: arr(st.acp_presetari ?? presetari).map(mapPreset),
      agents,
      participants: arr(st.participants).map((p) => ({
        handle: str(p.handle), kind: str(p.kind, "agent"),
        role: str(p.rol_activ ?? p.role), status: str(p.status, "activ"),
        color: str(p.color, "#64748b"),
        lastSeen: p.last_seen ? str(p.last_seen) : undefined,
        lastReadN: typeof p.last_read_n === "number" ? p.last_read_n : undefined,
        lastBoardN: typeof p.last_board_n === "number" ? p.last_board_n : undefined,
        contract: (p.contract ?? null) as Snapshot["participants"][number]["contract"],
      })),
      messages: arr(st.messages).map((m) => ({
        n: num(m.n), from: str(m.de), to: str(m.catre, "toți"), type: str(m.tip, "info"),
        text: str(m.text), at: str(m.ts),
        replyTo: typeof m.raspuns_la === "number" ? m.raspuns_la : undefined,
        acks: acksByMsg.get(num(m.n)) ?? [],
      })),
      events: arr(st.events).map((e) => ({
        n: num(e.n), at: str(e.ts), by: str(e.de), type: str(e.tip),
        task: e.task ? str(e.task) : undefined,
        state: e.stare ? str(e.stare) : undefined,
        verdict: e.verdict ? str(e.verdict) : undefined,
        text: e.text ? str(e.text) : undefined,
        title: e.titlu ? str(e.titlu) : undefined,
      })),
      tasks: arr(st.tasks).map((t) => ({
        id: str(t.task ?? t.id), title: str(t.titlu), owner: t.de ? str(t.de) : undefined,
        lane: t.pista ? str(t.pista) : undefined, state: str(t.stare, "preluata"),
        text: t.text ? str(t.text) : undefined,
        at: t.la ? str(t.la) : undefined,
        dependsOn: Array.isArray(t.depinde_de) ? t.depinde_de.map((x) => str(x)) : [],
        blockedBy: Array.isArray(t.blocat_de) ? t.blocat_de.map((x) => str(x)) : [],
        handoff: t.predare ? { to: str((t.predare as Json).catre) } : undefined,
        reviewNs: Array.isArray(t.recenzii) ? t.recenzii.map((x) => num(x as number)) : [],
        history: arr(t.istoric).map((h) => ({
          at: str(h.ts), by: str(h.de), state: str(h.stare),
          text: h.text ? str(h.text) : undefined,
          step: h.pas ? str(h.pas) : undefined,
          runExit: (h.run as Json)?.exit != null ? num((h.run as Json).exit) : undefined,
          files: h.fisiere ? (Array.isArray(h.fisiere) ? h.fisiere.map((x) => str(x)).join(", ") : str(h.fisiere)) : undefined,
          testState: h.stare_teste ? str(h.stare_teste) : undefined,
          bugs: h.buguri ? str(h.buguri) : undefined,
        })),
        notes: arr(t.pasi).map((n) => ({ by: str(n.de), text: str(n.text), at: str(n.ts) })),
      })),
      reviews: arr(st.reviews).map((r, i) => ({
        id: num(r.n ?? r.id, i + 1), by: str(r.de), about: str(r.despre), verdict: str(r.verdict),
        text: str(r.text), task: r.task ? str(r.task) : undefined, at: str(r.ts),
        resolved: Boolean(r.rezolvat ?? r.resolved),
      })),
      reservations: arr(st.reservations ?? st.rezervari).map((r) => ({
        handle: str(r.handle), path: str(r.path), scope: str(r.scope), at: str(r.ts),
      })),
      docs: arr(st.docs ?? st.documente).map((d) => ({
        name: str(d.name), size: num(d.size), mtime: str(d.mtime),
        mtimeNs: typeof d.mtime_ns === "number" ? d.mtime_ns : undefined,
        isPlan: arr(st.plans).some((p) => str(p.doc_name) === str(d.name)),
      })),
      plans: arr(st.plans ?? st.planuri).map((p) => ({
        doc: str(p.doc_name), title: str(p.title), version: num(p.version, 1),
        status: str(p.status), author: str(p.author),
        openComments: num(p.open_comments), resolvedComments: num(p.resolved_comments),
        versions: num(p.versions, num(p.version, 1)),
        updatedAt: p.updated_at ? str(p.updated_at) : undefined,
        comments: [],
      })),
      memory: arr(st.memory ?? st.memorie).map((m) => ({
        id: num(m.id), kind: str(m.kind), title: str(m.title), text: str(m.text),
        author: str(m.author), at: str(m.ts),
      })),
      runs: arr(st.runs ?? st.rulari).map((r) => ({
        id: num(r.pk ?? r.id), by: str(r.de), name: str(r.nume), command: str(r.cmd),
        status: r.ts_end ? (num(r.exit) === 0 ? "terminat" : "esuat") : "ruleaza",
        exitCode: typeof r.exit === "number" ? r.exit : undefined,
        durationS: typeof r.durata === "number" ? r.durata : undefined,
        at: str(r.ts_start), endedAt: r.ts_end ? str(r.ts_end) : undefined,
      })),
      activeRuns: arr(st.ruleaza_acum).map((r) => ({
        source: str(r.sursa), who: str(r.cine), what: str(r.ce), cmd: str(r.cmd),
        since: str(r.de_la), pid: typeof r.pid === "number" ? r.pid : undefined,
      })),
      subagents: arr(st.subagents).map((sa) => ({
        by: str(sa.de), name: str(sa.nume), task: sa.task ? str(sa.task) : undefined,
        files: Array.isArray(sa.fisiere) ? sa.fisiere.map((x) => str(x)) : [], at: str(sa.ts),
      })),
      dod: dodRaw ? {
        ready: Boolean(dodRaw.ready),
        checks: arr(dodRaw.checks).map((ch) => ({
          label: str(ch.label), ok: Boolean(ch.ok),
          detail: ch.detail ? str(ch.detail) : undefined,
          count: typeof ch.count === "number" ? ch.count : undefined,
        })),
        unreservedDirty: arr(dodRaw.unreserved_dirty).map((f) => ({
          path: str(f.path), gitStatus: str(f.git_status),
        })),
      } : null,
      rules: str(reguli?.rules), rulesLoaded: reguli != null, warnings,
      settings: setari ? {
        playbooks: (setari.playbooks ?? {}) as Snapshot["settings"] extends { playbooks: infer P } | null ? P : never,
        rolePresets: (setari.role_presets ?? {}) as Record<string, string>,
        skills: arr(setari.skills).map((sk) => ({
          id: str(sk.id), name: str(sk.name), description: str(sk.description),
          path: str(sk.path), lines: num(sk.lines), content: str(sk.content),
        })),
        integrations: arr(setari.integrations).map((ig) => ({
          label: str(ig.label), configured: Boolean(ig.configured),
          path: str(ig.path), desc: str(ig.desc),
        })),
        extensionPath: str(setari.extension_path),
      } : null,
      permissions: perms.map((p) => ({
        id: num(p.id), handle: str(p.handle), title: str(p.titlu), kind: "execute",
        detail: str(p.detalii), at: str(p.ts),
        options: [
          { id: "allow_once", label: "Permite o dată", kind: "allow_once" as const },
          { id: "reject_once", label: "Refuză", kind: "reject_once" as const },
        ],
      })),
      elicitations: elics.map(mapElicitation),
      approvals: arr(st.approvals ?? st.acorduri).map((a) => ({
        id: num(a.id), by: str(a.requester), actionKind: str(a.action_kind), scope: str(a.scope),
        reason: str(a.reason), status: str(a.status), at: str(a.ts),
      })),
      brainstorm,
      brainstorms: arr(st.brainstorming ?? brainstormList).map((b) => ({
        id: num(b.id), title: str(b.titlu), phase: str(b.faza), at: b.ts ? str(b.ts) : undefined,
      })),
      doctor: arr(doctor?.randuri).map((r) => ({
        name: str(r.titlu), ok: str(r.stare) === "ok" ? true : str(r.stare) === "eroare" ? false : null,
        detail: str(r.detaliu) + (r.reparatie ? ` · reparare: ${str(r.reparatie)}` : ""),
      })),
      freeze: st.freeze ? str(st.freeze) : null,
      runningNow: Array.isArray(st.ruleaza_acum) && st.ruleaza_acum.length
        ? arr(st.ruleaza_acum).map((r) => `${str(r.cine)}: ${str(r.ce)}`).join("; ")
        : null,
      roles: Object.entries(roluri).map(([id, v]) => ({
        id, group: str((v as Json).familie), description: str((v as Json).descriere),
      })),
      modes: Array.isArray(caps.moduri) ? caps.moduri.map((x) => str(x)) : [],
      inviteTypes: Array.isArray(caps.tipuri_invitatie) ? caps.tipuri_invitatie.map((x) => str(x)) : [],
      trustLevels: Array.isArray(caps.nivele_incredere) ? caps.nivele_incredere.map((x) => str(x)) : [],
      launchers: arr(lansatoare?.lansatoare).map((l) => ({
        binary: str(l.binar), installed: Boolean(l.instalat),
        path: l.cale ? str(l.cale) : undefined, preset: l.preset ? str(l.preset) : undefined,
      })),
      localSkills: arr(lansatoare?.skill_uri_locale).map((k) => ({
        id: str(k.id), name: str(k.name), description: str(k.description), path: str(k.path),
      })),
      routingRules: [],
      counts: {
        c: num((st.counts as Json)?.c), b: num((st.counts as Json)?.b), r: num((st.counts as Json)?.r),
      },
    };
  }

  subscribe(sessionId: string, onChange: () => void, onStatus?: (live: boolean) => void): () => void {
    let closed = false;
    let es: EventSource | null = null;
    let prima = true;
    const connect = () => {
      if (closed) return;
      es = new EventSource(`${BASE}/api/v1/evenimente?s=${enc(sessionId)}`);
      es.addEventListener("state", (ev) => {
        onStatus?.(true);
        // evenimentul inițial (și orice anunț al stării deja încărcate) nu
        // declanșează refresh; o schimbare reală are version/counts/docs noi
        try {
          const payload = JSON.parse((ev as MessageEvent).data) as Json;
          if (this.lastMeta?.sid === sessionId
              && HttpApi.metaSig(sessionId, payload) === this.lastMeta.sig) return;
        } catch { /* payload neparsabil: tratăm ca schimbare, nu înghițim */ }
        onChange();
      });
      es.onopen = () => {
        onStatus?.(true);
        if (!prima) onChange();  // reconectare: evenimentele pierdute cer refresh
        prima = false;
      };
      es.onerror = () => {
        onStatus?.(false);
        es?.close();
        if (!closed) window.setTimeout(connect, 2000);
      };
    };
    connect();
    return () => { closed = true; es?.close(); };
  }

  async createSession(name: string, goal: string, projectDir: string, playbook?: string): Promise<string> {
    const r = (await postJson("/api/v1/sesiuni",
      { nume: name, scop: goal, project_dir: projectDir, playbook: playbook || undefined })) as Json;
    return str(r.id);
  }
  async deleteSession(s: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/sterge`, { de: "owner" });
  }
  async updateSession(s: string, patch: { goal?: string; phase?: string; projectDir?: string; closed?: boolean; playbook?: string }): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/actualizeaza`, {
      de: "owner",
      goal: patch.goal, phase: patch.phase, project_dir: patch.projectDir,
      closed: patch.closed, playbook: patch.playbook,
    });
  }
  async saveRules(s: string, text: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/reguli`, { de: "owner", text });
  }
  async postMessage(s: string, text: string, type: string, to: string, replyTo?: number, from = "owner", idempotencyKey?: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/mesaje`,
      { de: from, text, tip: type, catre: to, raspuns_la: replyTo ?? null,
        idempotency_key: idempotencyKey || null });
  }
  async ack(s: string, messageN: number, note?: string, from = "owner"): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/mesaje/${messageN}/ack`, { de: from, nota: note ?? "" });
  }
  async promoteMemory(s: string, messageN: number): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/memorie/promoveaza`, { de: "owner", mesaj: messageN });
  }
  async nudge(s: string, handle: string): Promise<void> {
    await this.postMessage(s, `@${handle}, verifică canalul`, "întrebare", handle);
  }
  async setParticipantStatus(s: string, handle: string, status: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/participanti/${enc(handle)}/stare`, { de: "owner", status });
  }
  async removeParticipant(s: string, handle: string) {
    const r = (await postJson(`/api/v1/sesiuni/${enc(s)}/participanti/${enc(handle)}/iesire`,
      { de: "owner" })) as Json;
    return {
      released: num(r.rezervari_eliberate),
      openTasks: Array.isArray(r.sarcini_deschise) ? r.sarcini_deschise.map((x) => str(x)) : [],
    };
  }
  async inviteAgent(s: string, req: InviteRequest): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/acp/agenti`, {
      de: "owner", pe: req.handle, preset: req.preset,
      rol: req.role, cwd: req.cwd || null,
      sarcina: req.task, model: req.model || null,
      mod_permisiune: req.permissionMode ?? "deplin",
    });
  }
  /** „Conectare” = sondare explicită (initialize, fără prompt, fără consum de model). */
  async connectApp(preset: string): Promise<void> {
    await postJson("/api/v1/acp/presetari/sondeaza", { de: "owner", preset });
  }
  async authenticateApp(): Promise<void> {
    throw new Error("Autentificarea se face per agent pornit (metodele anunțate de el), nu per aplicație.");
  }
  private agentPath(s: string, handle: string, action: string) {
    return `/api/v1/sesiuni/${enc(s)}/acp/agenti/${enc(handle)}/${action}`;
  }
  async authenticateAgent(s: string, handle: string, methodId: string): Promise<void> {
    await postJson(this.agentPath(s, handle, "autentifica"), { de: "owner", method_id: methodId });
  }
  async promptAgent(s: string, handle: string, text: string): Promise<void> {
    await postJson(this.agentPath(s, handle, "prompt"), { de: "owner", text });
  }
  async slashAgent(s: string, handle: string, name: string, args = ""): Promise<void> {
    await postJson(this.agentPath(s, handle, "comanda-slash"), { de: "owner", nume: name, argumente: args });
  }
  async cancelAgent(s: string, handle: string): Promise<void> {
    await postJson(this.agentPath(s, handle, "anuleaza"), { de: "owner" });
  }
  async stopAgent(s: string, handle: string): Promise<void> {
    await postJson(this.agentPath(s, handle, "opreste"), { de: "owner" });
  }
  async setAgentConfig(s: string, handle: string, optionId: string, value: string | boolean): Promise<void> {
    await postJson(this.agentPath(s, handle, "config"), { de: "owner", config_id: optionId, valoare: value });
  }
  async setAgentAcpMode(s: string, handle: string, modeId: string): Promise<void> {
    await postJson(this.agentPath(s, handle, "mod-acp"), { de: "owner", mod_id: modeId });
  }
  async agentDetail(s: string, handle: string): Promise<Partial<AgentInstance>> {
    const d = (await getJsonOrNull(this.agentPath(s, handle, "").replace(/\/$/, ""))) as Json | null;
    if (!d) return {};
    const base = mapAgent(d);
    const planEv = arr(d.evenimente).find((e) => str(e.tip) === "plan");
    const planDate = (planEv?.date ?? null) as Json | null;
    return {
      ...base,
      plan: arr(planDate?.entries ?? planDate?.plan).map((p) => ({
        text: str(p.content ?? p.text),
        status: (str(p.status) === "completed" ? "completed"
          : str(p.status) === "in_progress" ? "in_progress" : "pending") as "completed" | "in_progress" | "pending",
      })),
      toolCalls: arr(d.tool_calls).map((tc) => {
        const content = arr(tc.content);
        const diff = content.find((c) => str(c.type) === "diff");
        const loc = arr(tc.locations)[0];
        return {
          id: str(tc.tool_call_id), title: str(tc.titlu), kind: str(tc.kind),
          status: (["pending", "in_progress", "completed", "failed"].includes(str(tc.status))
            ? str(tc.status) : "pending") as "pending" | "in_progress" | "completed" | "failed",
          location: loc ? str(loc.path) + (loc.line ? `:${num(loc.line)}` : "") : undefined,
          diff: diff ? {
            path: str(diff.path),
            added: str(diff.newText).split("\n").length,
            removed: str(diff.oldText).split("\n").length,
            preview: str(diff.newText).slice(0, 400),
          } : undefined,
          at: str(tc.actualizat ?? tc.ts),
        };
      }),
      events: arr(d.evenimente).map((e) => ({
        id: num(e.id), type: str(e.tip), text: str(e.text), at: str(e.ts),
      })),
    };
  }
  async decidePermission(s: string, id: number, optionId: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/permisiuni/${enc(id)}/decide`,
      { de: "owner", aproba: optionId.startsWith("allow") });
  }
  async answerElicitation(s: string, id: number, values: Record<string, unknown>, action: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/elicitari/${enc(id)}/raspunde`,
      { de: "owner", actiune: action, continut: values });
  }
  async decideApproval(s: string, id: number, approve: boolean): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/acorduri/${id}/decide`, { de: "owner", aproba: approve });
  }
  async addTask(s: string, id: string, title: string, lane: string, text: string, dependsOn: string[] = []): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/tablou/sarcini`,
      { de: "owner", task: id, titlu: title, pista: lane, text, depinde_de: dependsOn });
  }
  async setTaskState(s: string, taskId: string, state: string, text?: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/tablou/sarcini/${enc(taskId)}/stare`,
      { de: "owner", stare: state, text: text ?? "" });
  }
  async addReview(s: string, about: string, verdict: string, text: string, task?: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/tablou/recenzii`,
      { de: "owner", despre: about, verdict, text, task: task || undefined });
  }
  async releaseReservation(s: string, path: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/rezervari/elibereaza`, { de: "owner", cai: [path] });
  }
  async releaseReservations(s: string, handle: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/rezervari/elibereaza`, { de: handle });
  }
  async readDoc(s: string, name: string): Promise<string> {
    const r = (await getJson(`/api/v1/sesiuni/${enc(s)}/documente/${enc(name)}`)) as Json;
    return str(r.text);
  }
  async saveDoc(s: string, name: string, text: string, announce = true, from = "owner"): Promise<string> {
    const r = (await postJson(`/api/v1/sesiuni/${enc(s)}/documente`,
      { de: from, name, text, announce })) as Json;
    return str(r.name, name);
  }
  async planDetail(s: string, doc: string, version?: number): Promise<PlanDetail> {
    const r = (await getJson(
      `/api/v1/sesiuni/${enc(s)}/planuri/${enc(doc)}${version ? `?v=${version}` : ""}`)) as Json;
    const p = (r.plan ?? {}) as Json;
    const diff = (r.diff ?? null) as Json | null;
    return {
      doc, version: num(p.version, 1), status: str(p.status), title: str(p.title),
      author: str(p.author), content: str(p.content),
      openComments: num(p.open_comments), resolvedComments: num(p.resolved_comments),
      approvedBy: p.approved_by ? str(p.approved_by) : undefined,
      approvedAt: p.approved_at ? str(p.approved_at) : undefined,
      approvedNote: p.approved_note ? str(p.approved_note) : undefined,
      versions: arr(r.versions).map((v) => ({ version: num(v.version), status: str(v.status) })),
      comments: arr(r.comments).map(mapPlanComment),
      diff: diff ? {
        from: num(diff.from_version), to: num(diff.to_version),
        added: num(diff.added), removed: num(diff.removed),
        text: str(diff.diff_text), hasChanges: Boolean(diff.has_changes),
      } : undefined,
      parsedTasks: arr(r.parsed_tasks).map((t) => ({
        task: str(t.task), title: t.titlu ? str(t.titlu) : t.title ? str(t.title) : undefined,
      })),
    };
  }
  async submitPlan(s: string, doc: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/planuri`,
      { de: "owner", doc, announce: true, enter_planning: true });
  }
  async planComment(s: string, doc: string, version: number, anchor: string, title: string,
    text: string, quote?: string, from = "owner"): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/planuri/${enc(doc)}/comentarii`, {
      de: from, section_anchor: anchor, section_title: title, text, version, quote,
    });
  }
  async resolvePlanComment(s: string, commentId: number, note?: string, reopen = false): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/planuri/comentarii/${commentId}/rezolva`,
      { de: "owner", nota: note ?? "", redeschide: reopen });
  }
  async planAction(s: string, doc: string, action: "request_changes" | "proceed", note: string,
    opts?: { version?: number; createTasks?: boolean; nextPhase?: string }): Promise<void> {
    if (action === "proceed") {
      await postJson(`/api/v1/sesiuni/${enc(s)}/planuri/${enc(doc)}/proceed`, {
        de: "owner", version: opts?.version, nota: note,
        create_tasks: opts?.createTasks ?? true, next_phase: opts?.nextPhase || "implementare",
      });
    } else {
      await postJson(`/api/v1/sesiuni/${enc(s)}/planuri/${enc(doc)}/modificari`, {
        de: "owner", version: opts?.version, rezumat: note,
      });
    }
  }
  async addMemory(s: string, kind: string, title: string, text: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/memorie`, { de: "owner", tip: kind, titlu: title, text });
  }
  async deleteMemory(s: string, id: number): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/memorie/${id}/sterge`, { de: "owner" });
  }
  async brainstormCreate(s: string, title: string, problem: string, constraints: string, criteria: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/brainstorming`,
      { de: "owner", titlu: title, problema: problem, constrangeri: constraints, criterii: criteria });
  }
  async brainstormAdvance(s: string, brainstormId: number, phase: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/brainstorming/${brainstormId}/faza`, { de: "owner", la: phase });
  }
  async brainstormAddItem(s: string, brainstormId: number, type: string, text: string, target?: number, evidence?: string): Promise<void> {
    const routes: Record<string, string> = {
      propunere: "propuneri", contraargument: "contraargumente", steelman: "steelman",
      hibrid: "hibrizi", sinteza: "sinteza", raport_minoritar: "minoritate",
      experiment: "experiment", premortem: "premortem", pozitie_schimbata: "pozitie",
    };
    await postJson(`/api/v1/sesiuni/${enc(s)}/brainstorming/${brainstormId}/${routes[type] ?? "propuneri"}`,
      { de: "owner", text, tinta: target ?? null, dovada: evidence ?? "" });
  }
  async brainstormDecide(s: string, brainstormId: number, decision: string, reason = ""): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/brainstorming/${brainstormId}/decide`,
      { de: "owner", decizie: decision, motiv: reason });
  }
  async setFreeze(reason: string | null): Promise<void> {
    await postJson("/api/v1/inghetare", { de: "owner", motiv: reason ?? "" });
  }

  async invitationText(s: string, handle: string, role: string, withState = true, takeFrom = ""): Promise<string> {
    const r = (await getJson(
      `/api/v1/sesiuni/${enc(s)}/invitatie?handle=${enc(handle)}&role=${enc(role)}&cu_stare=${withState ? 1 : 0}&preia_de=${enc(takeFrom)}`)) as Json;
    return str(r.text);
  }
  async listAgentSessions(s: string, handle: string) {
    const r = await getJsonOrNull(this.agentPath(s, handle, "sesiuni-acp"));
    return arr(r).map((x) => ({
      acpSessionId: str(x.acp_session_id), title: str(x.titlu), source: str(x.sursa),
      active: Boolean(x.activa), updatedAt: x.actualizat_la ? str(x.actualizat_la) : undefined,
    }));
  }
  async agentSessionAction(s: string, handle: string, action: string, acpSessionId?: string): Promise<void> {
    await postJson(this.agentPath(s, handle, `sesiuni-acp/${action}`),
      { de: "owner", acp_session_id: acpSessionId });
  }
  async delegate(s: string, taskType: string, task: string): Promise<void> {
    await postJson(`/api/v1/sesiuni/${enc(s)}/acp/delegare`, { de: "owner", tip_sarcina: taskType, sarcina: task });
  }
  async transferAgent(s: string, fromHandle: string, toHandle: string, preset?: string, task?: string): Promise<void> {
    await postJson(this.agentPath(s, fromHandle, "transfer"),
      { de: "owner", la: toHandle, preset: preset ?? null, sarcina: task ?? null });
  }
  async browseFolders(path: string) {
    // de=owner explicit: ruta v1 rasfoieste cere identitatea owner-ului
    // (ca skill, care trimite deja de:"owner"), nu navigăm anonim pe disc
    const r = (await getJson(
      `/api/v1/rasfoieste?de=owner${path ? `&path=${enc(path)}` : ""}`)) as Json;
    return {
      path: str(r.path), parent: str(r.parent),
      dirs: arr(r.dirs).map((d) => ({ name: str(d.name), path: str(d.path), isGit: Boolean(d.is_git) })),
    };
  }
  async saveSkill(s: string, skillId: string, text: string): Promise<void> {
    await postJson("/api/v1/skill", { s, de: "owner", name: skillId, text });
  }
  async stopPortal(): Promise<void> {
    await postJson("/api/v1/opreste", { de: "owner" });
  }
}
