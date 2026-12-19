import React from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { createApi, MockApi, type CanalApi, type Snapshot } from "./api";
import { CORE_PORT } from "./api/port";
import { NoSessionsError } from "./api/http";
import type { CtxMenuItem, TabId, ViewProps } from "./components/context";
import { Icon, pendingAttention } from "./components/ui";
import {
  DeleteSessionDialog, EditGoalDialog, FolderPicker, InviteAgentDialog, InviteTextDialog,
  NewSessionDialog, NewTaskDialog, StopPortalDialog,
} from "./components/Dialogs";
import { Chat, type ChatHandle } from "./views/Chat";
import { AcumView } from "./views/Acum";
import { AgentsView } from "./views/Agents";
import { DocsView } from "./views/Docs";
import { BoardView } from "./views/Board";
import { BrainstormView } from "./views/Brainstorm";
import { ActivitateView, ConsumView, SetariView } from "./views/Rest";
import { setMentionNames } from "./lib/md";
import { createRefreshScheduler, GenerationGuard } from "./lib/refresh";

/* Shell desktop «Canal agenți» — redesignul aprobat (prototipuri/HANDOFF-implementare.md):
   rail extensibil cu puncte de stare (zero cifre), antet slim 46px, dock dreapta cu
   tab-uri Documente/Inspector (resize 340–760, persistat), chat cu bule owner,
   strip de context, status bar 28px. Identitate Ubuntu păstrată: ◈, #e95420 raționat.
   Persistențe: canal.theme/s/layout/splitW/seenDocs/drafts + noi canal.rail/dock/dockwide/dockw. */

const PHASES = ["explorare", "planificare", "implementare", "verificare", "retrospectiva"] as const;

/** Rail: fără „Documente" — documentele se deschid din chat sau din butonul Panou. */
const RAIL: { id: TabId; label: string; icon: string; leg: string; cap?: string }[] = [
  { id: "acum", label: "Acum", icon: "bolt", leg: "⚡ Acum", cap: "Spațiu de lucru" },
  { id: "agenti", label: "Agenți ACP", icon: "bot", leg: "🤖 Agenți ACP" },
  { id: "tablou", label: "Tablou & Recenzii", icon: "kanban", leg: "🗂 Tablou & Recenzii" },
  { id: "brainstorm", label: "Brainstorming", icon: "bulb", leg: "🧠 Brainstorming" },
  { id: "activitate", label: "Activitate", icon: "pulse", leg: "📡 Activitate", cap: "Observare" },
  { id: "consum", label: "Context & bugete", icon: "pie", leg: "📊 Context & bugete" },
];
const RAIL_TABS: TabId[] = [...RAIL.map((r) => r.id), "control"];

const keyS = (sid: string, k: string) => `canal.cc.${k}.${sid}`;
const params = new URLSearchParams(location.search);

interface Layout { tab: TabId; chatHidden: boolean; workHidden: boolean; inspector: boolean }
const loadLayout = (): Layout => {
  try {
    const raw = JSON.parse(localStorage.getItem("canal.layout") || "{}");
    return {
      tab: params.get("tab") as TabId || raw.tab || "acum",
      chatHidden: Boolean(raw.chatHidden), workHidden: Boolean(raw.workHidden),
      inspector: Boolean(raw.inspector),
    };
  } catch { return { tab: "acum", chatHidden: false, workHidden: false, inspector: false }; }
};

export default function App() {
  const [{ api, forcedMock: initialForcedMock }] = React.useState(createApi);
  const [forcedMock, setForcedMock] = React.useState(initialForcedMock);
  const [activeApi, setActiveApi] = React.useState<CanalApi>(api);
  // În Tauri, CANAL_MOCK=1 vine prin comanda startup_flags (fără eval din
  // Rust): primul refresh așteaptă răspunsul, ca să nu încărcăm o dată real
  // și o dată mock. În browser/mock forțat nu e nimic de așteptat.
  const [bootReady, setBootReady] = React.useState(
    () => initialForcedMock || !isTauri());
  React.useEffect(() => {
    if (bootReady) return;
    let alive = true;
    // timeout: un invoke blocat nu are voie să țină UI-ul pe „se conectează”
    Promise.race([
      invoke<{ mock: boolean }>("startup_flags"),
      new Promise<null>((resolve) => setTimeout(() => resolve(null), 2000)),
    ])
      .then((flags) => {
        if (alive && flags?.mock) {
          setActiveApi(new MockApi());
          setForcedMock(true);
        }
      })
      .catch(() => { /* fără flags: rămânem pe nucleul real */ })
      .finally(() => { if (alive) setBootReady(true); });
    return () => { alive = false; };
  }, [bootReady]);
  const [snap, setSnap] = React.useState<Snapshot | null>(null);
  const [sid, setSid] = React.useState<string>(
    () => params.get("sesiune") || localStorage.getItem("canal.s") || "");
  const [live, setLive] = React.useState(false);
  const [error, setError] = React.useState("");
  const [stopped, setStopped] = React.useState(false);
  const [noSessions, setNoSessions] = React.useState(false);
  const [theme, setTheme] = React.useState(
    () => params.get("theme") || localStorage.getItem("canal.theme") || "light");
  const [layout, setLayout] = React.useState<Layout>(loadLayout);
  const [split, setSplit] = React.useState(() => localStorage.getItem("canal.splitW") || "33%");
  const [wideRead, setWideRead] = React.useState(false);
  const [dialog, setDialog] = React.useState<{ node: React.ReactNode; wide?: boolean } | null>(null);
  const [toastState, setToastState] = React.useState<{ msg: string; label?: string; fn?: () => void } | null>(null);
  const [ctxMenuState, setCtxMenuState] = React.useState<{
    x: number; y: number; title: string; items: (CtxMenuItem | "---")[];
  } | null>(null);
  const [overflow, setOverflow] = React.useState(false);
  const [cmdk, setCmdk] = React.useState(false);
  const [inspector, setInspector] = React.useState<React.ReactNode | null>(null);
  const [docName, setDocNameState] = React.useState<string | null>(() => params.get("doc"));
  const [dismissed, setDismissedState] = React.useState<Set<string>>(new Set());
  const [unreadDocs, setUnreadDocs] = React.useState<Set<string>>(new Set());
  const [chatUnread, setChatUnread] = React.useState(0);
  const [visited, setVisited] = React.useState<Set<TabId>>(new Set([layout.tab]));
  const notificate = React.useRef<Set<string>>(new Set());
  const [seenBoardB, setSeenBoardB] = React.useState(-1);
  const chatRef = React.useRef<ChatHandle>(null);
  const toastTimer = React.useRef(0);
  const seenDocsRef = React.useRef<Record<string, number | string>>({});
  const prevDocsRef = React.useRef<Map<string, number | string>>(new Map());
  const initialLoad = React.useRef(true);

  // ── panouri noi: rail + dock (persistențe proprii, prefixul existent) ──
  const [railOpen, setRailOpen] = React.useState(
    () => localStorage.getItem("canal.rail") === "1");
  const [dockOpen, setDockOpen] = React.useState(
    () => localStorage.getItem("canal.dock") === "1");
  const [dockWide, setDockWide] = React.useState(
    () => localStorage.getItem("canal.dockwide") === "1");
  const [dockCat, setDockCat] = React.useState<"docs" | "insp">("docs");
  const [dockW, setDockW] = React.useState(() => {
    const w = parseInt(localStorage.getItem("canal.dockw") || "0", 10);
    return w >= 340 && w <= 760 ? w : 408;
  });
  const [sesMenu, setSesMenu] = React.useState(false);

  const tab = layout.tab;
  const setLayoutPersist = React.useCallback((next: Layout | ((prev: Layout) => Layout)) => {
    setLayout((prev) => {
      const resolved = typeof next === "function" ? next(prev) : next;
      localStorage.setItem("canal.layout", JSON.stringify(resolved));
      return resolved;
    });
  }, []);
  const openDock = React.useCallback((cat?: "docs" | "insp") => {
    if (cat) setDockCat(cat);
    setDockOpen(true);
    localStorage.setItem("canal.dock", "1");
  }, []);
  const toggleDock = React.useCallback(() => {
    setDockOpen((prev) => {
      const next = !prev;
      localStorage.setItem("canal.dock", next ? "1" : "0");
      return next;
    });
  }, []);
  const goTab = React.useCallback((t: TabId) => {
    if (t === "docs") { openDock("docs"); return; }
    setVisited((prev) => new Set(prev).add(t));
    setLayoutPersist((prev) => ({ ...prev, tab: t, workHidden: false }));
  }, [setLayoutPersist, openDock]);
  const goTabRef = React.useRef(goTab);
  goTabRef.current = goTab;
  // ref-uri oglindă pentru callback-uri cu identitate stabilă (pct. 18):
  const sidRef = React.useRef(sid);
  sidRef.current = sid;
  const activeApiRef = React.useRef(activeApi);
  activeApiRef.current = activeApi;
  const snapRef = React.useRef(snap);
  snapRef.current = snap;
  const forcedMockRef = React.useRef(forcedMock);
  forcedMockRef.current = forcedMock;

  React.useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("canal.theme", theme);
  }, [theme]);

  // clasele de panouri pe <body> (CSS-ul cheamă body.rail-open / dock-open etc.)
  React.useEffect(() => {
    document.body.classList.toggle("rail-open", railOpen);
  }, [railOpen]);
  React.useEffect(() => {
    document.body.classList.toggle("dock-open", dockOpen);
    document.body.classList.toggle("dock-wide", dockWide && dockOpen);
  }, [dockOpen, dockWide]);
  React.useEffect(() => {
    document.body.classList.toggle("dock-free", dockOpen && dockW !== 408);
    document.body.style.setProperty("--dock-user", dockW + "px");
  }, [dockOpen, dockW]);
  React.useEffect(() => {
    document.body.classList.toggle("chat-hidden", layout.chatHidden);
    document.body.classList.toggle("work-hidden", layout.workHidden);
  }, [layout.chatHidden, layout.workHidden]);

  // pauza animațiilor când fereastra e ascunsă (memory leak real la streaming)
  React.useEffect(() => {
    const onVis = () => {
      document.documentElement.toggleAttribute("data-document-hidden", document.hidden);
    };
    document.addEventListener("visibilitychange", onVis);
    onVis();
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  const toast = React.useCallback((msg: string, label?: string, fn?: () => void) => {
    setToastState({ msg, label, fn });
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToastState(null), label ? 6500 : 3000);
  }, []);

  const genRef = React.useRef(new GenerationGuard());
  const inFlightRef = React.useRef<{ api: CanalApi; sid: string; promise: Promise<void> } | null>(null);
  const loadedRef = React.useRef<{ api: CanalApi; sid: string } | null>(null);
  const refresh = React.useCallback((targetSid?: string, light = false): Promise<void> => {
    const apiNow = activeApiRef.current;
    const wantSid = targetSid || sidRef.current || "";
    const flying = inFlightRef.current;
    if (flying && flying.api === apiNow && flying.sid === wantSid) return flying.promise;
    const gen = genRef.current.next();
    let promise!: Promise<void>;
    promise = (async () => {
      try {
        const s = await apiNow.getSnapshot(wantSid || undefined, { light });
        if (!genRef.current.isCurrent(gen)) return;
        loadedRef.current = { api: apiNow, sid: s.session.id };
        setSnap(s);
        setNoSessions(false);
        setError("");
        if (s.session.id !== sidRef.current) setSid(s.session.id);
        setMentionNames(s.participants.map((p) => p.handle));
        // documente noi/actualizate → badge NOU + toast cu acțiune (ca web)
        const seenKey = keyS(s.session.id, "seenDocs");
        if (initialLoad.current) {
          try { seenDocsRef.current = JSON.parse(localStorage.getItem(seenKey) || "{}"); }
          catch { seenDocsRef.current = {}; }
          const unread = new Set<string>();
          for (const d of s.docs) {
            const v = d.mtimeNs ?? d.mtime;
            if (!(d.name in seenDocsRef.current)) seenDocsRef.current[d.name] = v;
            else if (seenDocsRef.current[d.name] !== v) unread.add(d.name);
          }
          localStorage.setItem(seenKey, JSON.stringify(seenDocsRef.current));
          setUnreadDocs(unread);
          initialLoad.current = false;
        } else {
          for (const d of s.docs) {
            const v = d.mtimeNs ?? d.mtime;
            if (prevDocsRef.current.get(d.name) !== v && seenDocsRef.current[d.name] !== v) {
              setUnreadDocs((prev) => new Set(prev).add(d.name));
              toast("📄 Document nou/actualizat: " + d.name, "Deschide", () => {
                setDocNameState(d.name); openDock("docs");
              });
            }
          }
        }
        prevDocsRef.current = new Map(s.docs.map((d) => [d.name, d.mtimeNs ?? d.mtime]));
      } catch (e) {
        if (!genRef.current.isCurrent(gen)) return;
        if (e instanceof NoSessionsError) {
          // baza goală (inclusiv după ștergerea ultimei sesiuni): FirstRun,
          // nu snapshotul sesiunii șterse
          setNoSessions(true);
          setSnap(null);
          loadedRef.current = null;
          setError("");
          return;
        }
        if (!forcedMockRef.current && apiNow === api) {
          setActiveApi(new MockApi());
          setError(`Nucleul local (127.0.0.1:${CORE_PORT}) nu răspunde — afișez date mock de demonstrație.`);
        } else {
          setError((e as Error).message);
        }
      } finally {
        if (inFlightRef.current?.promise === promise) inFlightRef.current = null;
      }
    })();
    inFlightRef.current = { api: apiNow, sid: wantSid, promise };
    return promise;
  }, [api, toast, openDock]);

  const schedulerRef = React.useRef<ReturnType<typeof createRefreshScheduler> | null>(null);
  React.useEffect(() => {
    const sch = createRefreshScheduler(() => refresh(undefined, true));
    schedulerRef.current = sch;
    return () => {
      sch.dispose();
      if (schedulerRef.current === sch) schedulerRef.current = null;
    };
  }, [refresh]);

  React.useEffect(() => {
    if (bootReady && !sid) void refresh();
  }, [bootReady, sid, activeApi, refresh]);

  const onMock = !forcedMock && activeApi !== api;
  React.useEffect(() => {
    if (!onMock) return;
    let alive = true;
    let inFlight = false;
    const t = window.setInterval(async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        await api.getSnapshot(sid || undefined, { light: true });
        if (alive) { setActiveApi(api); setError(""); }
      } catch (e) {
        if (e instanceof NoSessionsError) {
          // nucleul a pornit târziu, cu baza goală: nu rămânem pe mock,
          // trecem pe API-ul real și refresh-ul arată FirstRun
          if (alive) { setActiveApi(api); setError(""); setNoSessions(true); setSnap(null); }
        }
        /* altfel încă jos: rămânem pe mock cu banner */
      }
      finally { inFlight = false; }
    }, 15000);
    return () => { alive = false; window.clearInterval(t); };
  }, [onMock, sid, api]);

  React.useEffect(() => {
    const onHash = () => {
      const h = location.hash.replace(/^#\/?/, "") as TabId;
      if (RAIL_TABS.includes(h) || h === "docs") goTab(h);
    };
    window.addEventListener("hashchange", onHash);
    onHash();
    return () => window.removeEventListener("hashchange", onHash);
  }, [goTab]);

  React.useEffect(() => {
    if (!sid || !bootReady) return;
    localStorage.setItem("canal.s", sid);
    const alreadyLoaded = loadedRef.current?.api === activeApi
      && loadedRef.current?.sid === sid;
    if (!alreadyLoaded) initialLoad.current = true;
    notificate.current.clear();
    try { setDismissedState(new Set(JSON.parse(localStorage.getItem(keyS(sid, "dismissedAtt")) || "[]"))); }
    catch { setDismissedState(new Set()); }
    setSeenBoardB(+(localStorage.getItem(keyS(sid, "seenBoardB")) ?? -1));
    setDocNameState(params.get("doc") || localStorage.getItem(keyS(sid, "docName")));
    if (!alreadyLoaded) void refresh(sid);
    const unsub = activeApi.subscribe(sid, () => schedulerRef.current?.schedule(), setLive);
    return unsub;
  }, [sid, activeApi, bootReady, refresh]);

  React.useEffect(() => {
    if (!isTauri()) return;
    const subs: Promise<() => void>[] = [
      listen<string>("navigate", (e) => {
        const h = String(e.payload ?? "") as TabId;
        if (RAIL_TABS.includes(h) || h === "docs") goTab(h);
      }).catch(() => () => {}),
      listen("core-restarted", () => { toast("Nucleul a repornit."); void refresh(); })
        .catch(() => () => {}),
      listen<string>("core-restart-error", (e) =>
        toast("Repornirea nucleului a eșuat: " + String(e.payload ?? "")))
        .catch(() => () => {}),
    ];
    return () => { subs.forEach((sub) => sub.then((u) => u()).catch(() => {})); };
  }, [goTab, toast, refresh]);

  React.useEffect(() => {
    if (!isTauri()) return;
    for (const perm of snap?.permissions || []) {
      const cheie = `perm-${perm.id}`;
      if (notificate.current.has(cheie)) continue;
      notificate.current.add(cheie);
      invoke("notify", {
        title: "Permisiune ACP de aprobat",
        body: `${perm.handle}: ${perm.title}`,
      }).catch(() => {});
    }
    for (const el of snap?.elicitations || []) {
      const cheie = `elic-${el.id}`;
      if (notificate.current.has(cheie)) continue;
      notificate.current.add(cheie);
      invoke("notify", {
        title: "Agentul cere un răspuns",
        body: `${el.handle}: ${el.message}`,
      }).catch(() => {});
    }
  }, [snap?.permissions, snap?.elicitations]);

  const act = React.useCallback(async (fn: () => Promise<void>, success?: string) => {
    try {
      await fn();
      if (success) toast(success);
      await refresh();
    } catch (e) { toast((e as Error).message); }
  }, [refresh, toast]);

  const setDismissed = React.useCallback((next: Set<string>) => {
    setDismissedState(next);
    const sidNow = sidRef.current;
    if (sidNow) localStorage.setItem(keyS(sidNow, "dismissedAtt"), JSON.stringify([...next]));
  }, []);

  const setDocName = React.useCallback((name: string | null) => {
    setDocNameState(name);
    const sidNow = sidRef.current;
    if (sidNow && name) localStorage.setItem(keyS(sidNow, "docName"), name);
  }, []);

  const markDocSeen = React.useCallback((name: string) => {
    setUnreadDocs((prev) => { const n = new Set(prev); n.delete(name); return n; });
    const sidNow = sidRef.current;
    const d = snapRef.current?.docs.find((x) => x.name === name);
    if (d && sidNow) {
      seenDocsRef.current[name] = d.mtimeNs ?? d.mtime;
      localStorage.setItem(keyS(sidNow, "seenDocs"), JSON.stringify(seenDocsRef.current));
    }
  }, []);

  const openDoc = React.useCallback((name: string) => {
    setDocName(name);
    openDock("docs");
  }, [openDock, setDocName]);

  const jumpMsg = React.useCallback((n: number) => {
    setLayoutPersist((prev) => ({ ...prev, chatHidden: false }));
    requestAnimationFrame(() => chatRef.current?.jump(n));
  }, [setLayoutPersist]);

  const replyTo = React.useCallback((n: number) => {
    setLayoutPersist((prev) => ({ ...prev, chatHidden: false }));
    requestAnimationFrame(() => chatRef.current?.reply(n));
  }, [setLayoutPersist]);

  const openDialog = React.useCallback((node: React.ReactNode, wide?: boolean) => setDialog({ node, wide }), []);
  const closeDialog = React.useCallback(() => setDialog(null), []);
  const ctxMenu = React.useCallback((e: React.MouseEvent, title: string, items: (CtxMenuItem | "---")[]) => {
    e.preventDefault();
    setCtxMenuState({
      x: Math.min(e.clientX, window.innerWidth - 240),
      y: Math.min(e.clientY, window.innerHeight - 40 - items.length * 34),
      title, items,
    });
  }, []);
  const setInspectorCb = React.useCallback((node: React.ReactNode | null) => {
    setInspector(node);
    if (node) openDock("insp");
    setLayoutPersist((prev) => ({ ...prev, inspector: Boolean(node) }));
  }, [setLayoutPersist, openDock]);
  const refreshCb = React.useCallback(() => { void refresh(); }, [refresh]);

  const ctx: ViewProps | null = React.useMemo(() => snap ? {
    snap, api: activeApi, sid, act, toast, openDoc, goTab,
    jumpMsg, replyTo, openDialog, closeDialog, ctxMenu,
    dismissed, setDismissed, unreadDocs, markDocSeen,
    docName, setDocName, wideRead, setWideRead,
    inspector, setInspector: setInspectorCb,
    refresh: refreshCb,
  } : null, [
    snap, activeApi, sid, act, toast, openDoc, goTab,
    jumpMsg, replyTo, openDialog, closeDialog, ctxMenu,
    dismissed, setDismissed, unreadDocs, markDocSeen,
    docName, setDocName, wideRead, setWideRead, inspector, setInspectorCb, refreshCb,
  ]);

  const att = snap ? pendingAttention(snap, dismissed) : null;
  const attTotal = (att?.total || 0) + (snap?.permissions.length || 0) + (snap?.elicitations.length || 0);
  React.useEffect(() => {
    document.title = (attTotal ? `(${attTotal}) ` : "") + "Canal agenți — " + (snap?.session.name || "");
  }, [attTotal, snap?.session.name]);

  React.useEffect(() => {
    if (!snap) return;
    if (tab === "tablou" || seenBoardB < 0) {
      setSeenBoardB(snap.counts.b);
      if (sid) localStorage.setItem(keyS(sid, "seenBoardB"), String(snap.counts.b));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, snap?.counts.b, sid]);
  const budgetWarn = snap?.agents.some((a) => (a.budgetPercent || 0) >= 80);
  const agentsWaiting = (snap?.permissions.length || 0) + (snap?.elicitations.length || 0);
  // puncte de stare pe rail (zero cifre)
  const dots: Partial<Record<TabId, string>> = {};
  if (attTotal) dots.acum = "";
  if (agentsWaiting) dots.agenti = "bad";
  if (budgetWarn) dots.consum = "warn";

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); setCmdk(true); return; }
      if (e.key === "F5" || (mod && e.key.toLowerCase() === "r")) { e.preventDefault(); location.reload(); return; }
      if (e.key === "Escape") {
        setDialog(null); setCtxMenuState(null); setOverflow(false); setCmdk(false);
        setSesMenu(false); setDockOpen((prev) => prev); return;
      }
      const target = e.target as HTMLElement;
      const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable;
      if (mod && e.key === "1") { e.preventDefault(); setLayoutPersist((prev) => ({ ...prev, chatHidden: !prev.chatHidden })); }
      else if (mod && e.key === "2") { e.preventDefault(); setLayoutPersist((prev) => ({ ...prev, workHidden: !prev.workHidden })); }
      else if (mod && e.key.toLowerCase() === "i") {
        e.preventDefault(); openDock("insp");
      } else if (!typing && e.altKey && /^[1-7]$/.test(e.key)) {
        e.preventDefault();
        const order: TabId[] = ["acum", "agenti", "docs", "tablou", "brainstorm", "activitate", "consum"];
        goTab(order[+e.key - 1]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [goTab, setLayoutPersist, openDock]);

  const onSplitterDown = (e: React.MouseEvent) => {
    e.preventDefault();
    const move = (ev: MouseEvent) => {
      const pct = Math.min(60, Math.max(24, (ev.clientX / window.innerWidth) * 100)).toFixed(1) + "%";
      setSplit(pct);
      localStorage.setItem("canal.splitW", pct);
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      document.body.style.userSelect = "";
    };
    document.body.style.userSelect = "none";
    document.body.classList.add("dock-resizing");
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };

  const setDockWidthLive = (px: number) => {
    const w = Math.min(760, Math.max(340, px));
    setDockW(w);
    localStorage.setItem("canal.dockw", String(w));
  };
  const onDockResDown = (e: React.MouseEvent) => {
    e.preventDefault();
    document.body.classList.add("dock-resizing");
    document.body.style.userSelect = "none";
    const move = (ev: MouseEvent) => setDockWidthLive(window.innerWidth - ev.clientX);
    const up = () => {
      document.body.classList.remove("dock-resizing");
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };

  if (stopped) {
    return (
      <div className="stopped on">
        <div>
          <div className="mark" style={{ width: 40, height: 40, fontSize: 18, borderRadius: 12, margin: "0 auto 14px" }}>◈</div>
          <h2 style={{ margin: "0 0 6px", fontSize: 18, fontWeight: 600 }}>Portal oprit</h2>
          <p style={{ margin: "0 0 16px", color: "var(--dim)", fontSize: 14 }}>
            Nucleul local e oprit și agenții ACP deconectați. Sesiunile rămân pe disc.<br />
            Repornește cu <span className="cmd">./canal start</span>.
          </p>
          <button className="btn" onClick={() => location.reload()}>
            <Icon name="refresh" className="s14" />Reîncarcă interfața
          </button>
        </div>
      </div>
    );
  }
  if (noSessions) {
    return (
      <FirstRun
        onCreate={async (name, goal, proj) => {
          const id = await activeApiRef.current.createSession(name, goal, proj);
          setNoSessions(false);
          setSid(id);
          await refresh(id);
        }}
      />
    );
  }
  if (!snap || !ctx) {
    return (
      <div className="app" style={{ display: "grid", placeItems: "center" }}>
        <div style={{ textAlign: "center", color: "var(--dim)" }}>
          <div className="logo" style={{ margin: "0 auto 10px" }}>◈</div>
          Se conectează la nucleul local…{error && <div style={{ color: "var(--bad)", marginTop: 8 }}>{error}</div>}
        </div>
      </div>
    );
  }

  const sess = snap.session;
  const projName = sess.projectDir ? sess.projectDir.split("/").filter(Boolean).pop() : "proiect";
  const activeAgents = snap.agents.filter((a) =>
    ["liber", "lucreaza", "asteapta-permisiune", "asteapta-raspuns"].includes(a.status)).length;
  const phaseIdx = PHASES.indexOf((sess.phase || "implementare") as typeof PHASES[number]);

  const pane = (id: TabId, node: React.ReactNode) => visited.has(id) || tab === id ? (
    <div key={`${sid}:${id}`} style={{ display: tab === id ? "contents" : "none" }}>{node}</div>
  ) : null;
  const workBody = (
    <>
      {pane("acum", <AcumView ctx={ctx} />)}
      {pane("agenti", <AgentsView ctx={ctx} />)}
      {pane("tablou", <BoardView ctx={ctx} />)}
      {pane("brainstorm", <BrainstormView ctx={ctx} />)}
      {pane("activitate", <ActivitateView ctx={ctx} />)}
      {pane("consum", <ConsumView ctx={ctx} />)}
      {pane("control", <SetariView key={sid} ctx={ctx} onSessionDeleted={() => {
        localStorage.removeItem("canal.s");
        const next = snap.sessions.find((s) => s.id !== sid && !s.closed) || snap.sessions.find((s) => s.id !== sid);
        if (next) setSid(next.id);
        else { setSnap(null); setSid(""); setNoSessions(true); }
      }} />)}
    </>
  );
  const fresh = (node: React.ReactNode) => React.isValidElement(node)
    ? React.cloneElement(node as React.ReactElement<{ ctx?: ViewProps }>, { ctx })
    : node;

  const stepCls = (i: number) =>
    "step" + (i < phaseIdx ? " done" : i === phaseIdx ? " cur" : " next");

  return (
    <div className="app" onClick={() => { setCtxMenuState(null); setOverflow(false); setSesMenu(false); }}>
      {/* ── antet slim 46px ── */}
      <header className="bar">
        <div className="brand"><span className="mark">◈</span><b>Canal agenți<i>portal ACP</i></b></div>
        <span className="overflow-wrap">
          <button className="sessbtn" title="Sesiunea activă — clic pentru schimbare, clic-dreapta pentru acțiuni"
            onClick={(e) => { e.stopPropagation(); setSesMenu(!sesMenu); }}
            onContextMenu={(e) => ctx.ctxMenu(e, sess.name, [
              { label: "Editează scop / fază", fn: () => setDialog({ node: <EditGoalDialog ctx={ctx} /> }) },
              { label: "Generator invitație", fn: () => setDialog({ node: <InviteTextDialog ctx={ctx} /> }) },
              "---",
              { label: "Șterge sesiunea", danger: true, fn: () => setDialog({
                node: <DeleteSessionDialog ctx={ctx} sid={sid} name={sess.name} onDeleted={() => {
                  const next = snap.sessions.find((s) => s.id !== sid && !s.closed)
                    || snap.sessions.find((s) => s.id !== sid);
                  if (next) setSid(next.id);
                  else { setSnap(null); setSid(""); setNoSessions(true); }
                }} /> }),
              },
            ])}>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{sess.name}</span>
            <Icon name="chd" className="s14" />
          </button>
          {sesMenu && (
            <div className="sesmenu on" style={{ position: "absolute", left: 0, top: "calc(100% + 6px)" }}
              onClick={(e) => e.stopPropagation()}>
              <div className="shd">Sesiuni</div>
              {snap.sessions.map((s) => (
                <button key={s.id} className={"srow" + (s.id === sid ? " cur" : "")}
                  onClick={() => { setSid(s.id); setSesMenu(false); toast("Sesiune activă: " + s.name); }}>
                  <span style={{ color: s.closed ? "var(--dim2)" : undefined, overflow: "hidden", textOverflow: "ellipsis" }}>{s.name}</span>
                  <span className="ph">{s.closed ? "închisă" : (s as { phase?: string }).phase || ""}</span>
                  {s.id === sid && <Icon name="check" className="s14" />}
                </button>
              ))}
              <hr />
              <button className="srow new" onClick={() => {
                setSesMenu(false);
                setDialog({ node: <NewSessionDialog ctx={ctx} onCreated={(id) => setSid(id)} /> });
              }}>
                <Icon name="plus" className="s14" />Sesiune nouă…
              </button>
            </div>
          )}
        </span>
        <button className="tag" title="Faza sesiunii — clic pentru a o schimba"
          onClick={() => setDialog({ node: <EditGoalDialog ctx={ctx} /> })}>
          <Icon name="flag" className="s14" />{sess.phase}
        </button>
        <button className="tag" title={sess.projectDir ? `Proiect: ${sess.projectDir} (clic pentru a schimba)` : "Alege folderul de proiect"}
          onClick={() => setDialog({
            node: <FolderPicker ctx={ctx} start={sess.projectDir} onSelect={(p) =>
              act(() => activeApi.updateSession(sid, { projectDir: p }), "Folder proiect actualizat: " + p)} />,
          })}>
          <Icon name="folder" className="s14" />{projName}
        </button>
        <div className="bar-r">
          <button className="ibtn" title="Salt rapid (Ctrl+K)" aria-label="Căutare și navigare rapidă"
            onClick={() => setCmdk(true)}><Icon name="search" /></button>
          <button className="btn pri" title="Invită un agent ACP cu model, rol și acces"
            onClick={() => setDialog({ node: <InviteAgentDialog ctx={ctx} /> })}>
            <Icon name="plus" className="s14" />Invită agent
          </button>
          <button className="ibtn" title="Temă luminoasă / întunecată" aria-label="Schimbă tema"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
            <Icon name={theme === "dark" ? "sun" : "moon"} />
          </button>
          <span className="overflow-wrap">
            <button className="ibtn" title="Mai multe acțiuni" aria-label="Mai multe acțiuni"
              onClick={(e) => { e.stopPropagation(); setOverflow(!overflow); }}>
              <Icon name="dots" />
            </button>
            {overflow && (
              <div className="ctxmenu on overflow-menu" onClick={(e) => e.stopPropagation()}>
                <button onClick={() => { setOverflow(false); setDialog({ node: <InviteTextDialog ctx={ctx} /> }); }}>
                  <Icon name="chat" className="s15" />Invitație text (agent extern)</button>
                <button onClick={() => { setOverflow(false); setDialog({ node: <NewTaskDialog ctx={ctx} /> }); }}>
                  <Icon name="kanban" className="s15" />Sarcină nouă</button>
                <button onClick={() => { setOverflow(false); setDialog({ node: <DeleteSessionDialog ctx={ctx} sid={sid} name={sess.name} onDeleted={() => {
                  const next = snap.sessions.find((s) => s.id !== sid && !s.closed);
                  if (next) setSid(next.id);
                }} /> }); }}>
                  <Icon name="trash" className="s15" />Șterge sesiunea</button>
                <button onClick={() => { setOverflow(false); goTab("control"); }}>
                  <Icon name="sliders" className="s15" />Setări &amp; doctor</button>
                <hr />
                <button className="danger" onClick={() => {
                  setOverflow(false);
                  setDialog({ node: <StopPortalDialog ctx={ctx} onStopped={() => setStopped(true)} /> });
                }}><Icon name="power" className="s15" />Oprește portalul</button>
              </div>
            )}
          </span>
          <button className="ibtn" title="Oprește portalul" aria-label="Oprește portalul"
            onClick={() => setDialog({ node: <StopPortalDialog ctx={ctx} onStopped={() => setStopped(true)} /> })}>
            <Icon name="power" />
          </button>
          <span style={{ width: 1, height: 18, background: "var(--line)", margin: "0 2px" }} />
          <button className="ibtn" id="btnPanou" title="Panoul lateral: Documente · Inspector"
            aria-label="Comută panoul lateral" aria-pressed={dockOpen}
            onClick={() => toggleDock()}><Icon name="pr" /></button>
        </div>
      </header>

      {(forcedMock || snap.source === "mock") && (
        <div className="mock-banner">
          Date mock de demonstrație{error ? ` — ${error}` : " (?mock=1)"} — nu sunt date reale din nucleu.
          {!forcedMock && (
            <button className="btn sm" style={{ marginLeft: 10 }} onClick={async () => {
              try { await api.getSnapshot(sid || undefined, { light: true }); setActiveApi(api); setError(""); }
              catch (e) { setError("Nucleul tot nu răspunde: " + (e as Error).message); }
            }}>Reîncearcă nucleul real</button>
          )}
        </div>
      )}
      {snap.warnings && snap.warnings.length > 0 && snap.source === "real" && (
        <div className="err-banner">⚠ Părți ale instantaneului nu s-au încărcat: {snap.warnings.join(", ")} — valorile afișate pot fi incomplete.</div>
      )}
      {error && snap.source === "real" && <div className="err-banner">{error}</div>}

      <main className="main" style={{ "--chat-w": split } as React.CSSProperties}>
        {/* ── rail extensibil ── */}
        <nav className="rail" aria-label="Vederi">
          <button className="rail-exp" title="Extinde / restrânge railul"
            aria-label="Extinde sau restrânge railul de navigare" aria-pressed={railOpen}
            onClick={() => { setRailOpen(!railOpen); localStorage.setItem("canal.rail", railOpen ? "0" : "1"); }}>
            <Icon name={railOpen ? "chvs-l" : "chvs-r"} />
            <span className="rtxt">{railOpen ? "Restrânge" : "Extinde panourile"}</span>
          </button>
          {RAIL.map((r) => (
            <React.Fragment key={r.id}>
              {r.cap && <span className="rail-cap lbl">{r.cap}</span>}
              <button className="ritem" data-v={r.id} aria-current={tab === r.id}
                title={`${r.label} (Alt+${["acum", "agenti", "docs", "tablou", "brainstorm", "activitate", "consum"].indexOf(r.id) + 1})`}
                onClick={() => goTab(r.id)}>
                <Icon name={r.icon} />
                <span className="rtxt">{r.label}</span>
                <span className="sr-legacy">{r.leg}</span>
                {dots[r.id] !== undefined && (
                  <span className={"rdot" + (dots[r.id] ? " " + dots[r.id] : "")}
                    title={r.id === "acum" ? "Elemente care cer atenția ta"
                      : r.id === "agenti" ? "Permisiuni și elicitații în așteptare"
                      : "Un agent peste 80% din context"} />
                )}
              </button>
            </React.Fragment>
          ))}
          <div className="grow" />
          <div className="rail-sep" />
          <button className="ritem" aria-current={tab === "control"} onClick={() => goTab("control")}
            title="Setări (Alt+7)" aria-label="Setări">
            <Icon name="sliders" /><span className="rtxt">Setări</span>
            <span className="sr-legacy">⚙ Setări</span>
          </button>
          <button className="ritem" title="Note de design — ce s-a schimbat și de ce"
            aria-label="Note de design" onClick={() => setDialog({ node: <DesignNotes onClose={() => setDialog(null)} /> })}>
            <Icon name="info" /><span className="rtxt">Note de design</span>
          </button>
        </nav>

        {/* ── chat ── */}
        <Chat key={sid} ref={chatRef} ctx={ctx} onUnread={setChatUnread} />
        <div className="split-h" title="Trage pentru a redimensiona (24–60%)"
          onMouseDown={onSplitterDown}
          onDoubleClick={() => { setSplit("33%"); localStorage.setItem("canal.splitW", "33%"); }} />

        {/* ── masa de lucru: strip + vederi ── */}
        <section className="work">
          <div className="strip">
            <div className="goal">
              <span className="gl">Scop</span>
              <p title={sess.goal || ""}>{sess.goal || "(fără scop — clic ca să adaugi)"}</p>
              <button title="Editează scopul" aria-label="Editează scopul"
                onClick={() => setDialog({ node: <EditGoalDialog ctx={ctx} /> })}>
                <Icon name="edit" className="s14" />
              </button>
            </div>
            <div className="steps" aria-label="Fazele sesiunii">
              {PHASES.map((f, i) => (
                <React.Fragment key={f}>
                  {i > 0 && <span className="starr"><Icon name="chr" className="s14" /></span>}
                  <span className={stepCls(i)}>
                    {i < phaseIdx ? <Icon name="check" className="s14" />
                      : i === phaseIdx ? <Icon name="flag" className="s14" /> : null}
                    {f}
                  </span>
                </React.Fragment>
              ))}
            </div>
            <div className="strip-r">
              {snap.activeRuns.length > 0 && (
                <span className="runpill" title={snap.activeRuns.map((x) => `${x.source}: ${x.what} — ${x.cmd}`).join("\n")}>
                  <span className="dotp" />{snap.activeRuns.length} rulări în curs
                </span>
              )}
              {snap.freeze && (
                <span className="runpill" style={{ background: "var(--bad-soft)", color: "var(--bad)" }}
                  title={snap.freeze}>Build-uri înghețate</span>
              )}
            </div>
          </div>
          <div className="views" style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column", overflow: "hidden" }}>
            <div className="workbody" style={{ flex: 1, minHeight: 0, overflowY: "auto",
              display: tab === "docs" ? "flex" : undefined, flexDirection: "column" }}>
              {workBody}
            </div>
          </div>
        </section>

        {/* ── dock dreapta: Documente | Inspector ── */}
        <aside className="dock" aria-label="Panou documente">
          <div className="dock-in">
            <div className="dock-h">
              <div className="dtabs" role="tablist" aria-label="Categorii panou">
                <button className={"dtab" + (dockCat === "docs" ? " on" : "")} role="tab"
                  aria-selected={dockCat === "docs"} onClick={() => setDockCat("docs")}>Documente</button>
                <button className={"dtab" + (dockCat === "insp" ? " on" : "")} role="tab"
                  aria-selected={dockCat === "insp"} onClick={() => setDockCat("insp")}>Inspector</button>
              </div>
              <span style={{ flex: 1 }} />
              {dockCat === "docs" && (
                <button className="ibtn" title={dockWide ? "Restrânge panoul de lectură" : "Extinde panoul pentru lectură"}
                  aria-label="Extinde panoul de lectură" aria-pressed={dockWide}
                  onClick={() => { setDockWide(!dockWide); localStorage.setItem("canal.dockwide", dockWide ? "0" : "1"); }}>
                  <Icon name="pr" className="s15" />
                </button>
              )}
              <button className="ibtn" title="Închide panoul" aria-label="Închide panoul lateral"
                onClick={() => toggleDock()}><Icon name="x" className="s15" /></button>
            </div>
            <div className={"dpane" + (dockCat === "docs" ? " on" : "")} data-p="docs">
              {docName ? (
                <>
                  <div className="dock-docs" role="tablist" aria-label="Documente">
                    {snap.docs.map((d) => (
                      <button key={d.name} className={"dchip" + (d.name === docName ? " on" : "")}
                        onClick={() => setDocName(d.name)}>
                        {d.name}{unreadDocs.has(d.name) ? " ●" : ""}
                      </button>
                    ))}
                  </div>
                  <div className="dock-read">
                    <DocsView key={sid + ":" + docName} ctx={ctx} />
                  </div>
                </>
              ) : (
                <div style={{ padding: 18, color: "var(--dim2)", fontSize: 13.5 }}>
                  Niciun document deschis. Documentele se deschid din link-urile din chat
                  sau de aici, din lista sesiunii.
                  {snap.docs.length > 0 && (
                    <div style={{ display: "grid", gap: 6, marginTop: 10 }}>
                      {snap.docs.map((d) => (
                        <button key={d.name} className="dchip" style={{ justifyContent: "flex-start", width: "100%" }}
                          onClick={() => setDocName(d.name)}>
                          <Icon name="file" className="s14" />{d.name}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
            <div className={"dpane" + (dockCat === "insp" ? " on" : "")} data-p="insp">
              <div style={{ padding: "14px 16px", overflowY: "auto", flex: 1 }}>
                <span className="lbl">Inspector</span>
                <div style={{ marginBottom: 14 }}>
                  {inspector || <div className="insp-card" style={{ color: "var(--dim2)" }}>
                    Nimic selectat — dă click pe o sarcină în Tablou.
                  </div>}
                </div>
                <span className="lbl" style={{ marginTop: 14 }}>Rezervări active</span>
                {(snap.reservations || []).length === 0 && (
                  <div className="insp-card" style={{ color: "var(--dim2)" }}>Nicio rezervare activă.</div>
                )}
                {(snap.reservations || []).map((r, i) => (
                  <div key={i} className="insp-card">
                    <b style={{ color: colorOfHandle(snap, r.handle) }}>{r.handle}</b>
                    <span className="mono">{r.path}</span>
                  </div>
                ))}
                <span className="lbl" style={{ marginTop: 16 }}>Scurtături</span>
                <div className="insp-card" style={{ display: "grid", gap: 5 }}>
                  <span><span className="kbd">Ctrl K</span>&nbsp; paletă rapidă</span>
                  <span><span className="kbd">Alt 1–7</span>&nbsp; vederi</span>
                  <span><span className="kbd">Ctrl 1</span>&nbsp; chat</span>
                  <span><span className="kbd">Ctrl 2</span>&nbsp; lucru</span>
                  <span><span className="kbd">Ctrl I</span>&nbsp; panou → Inspector</span>
                </div>
              </div>
            </div>
          </div>
        </aside>
        <div className="dock-res" title="Trage pentru a redimensiona panoul (340–760 px) · dublu-click resetează"
          onMouseDown={onDockResDown}
          onDoubleClick={() => { setDockW(408); localStorage.removeItem("canal.dockw"); }}
          aria-hidden="true" />
      </main>

      {/* ── status bar 28px ── */}
      <footer className="sbar">
        <span className="si" title="Faza sesiunii">fază: <b style={{ fontWeight: 600 }}>{sess.phase}</b></span>
        <span className="si"><Icon name="bot" className="s14" />{activeAgents} agenți activi</span>
        <button onClick={() => goTab("acum")} title="Lucruri care cer atenția ta">
          <Icon name="bolt" className="s14" /><b style={{ fontWeight: 600 }}>{attTotal}</b>&nbsp;în așteptare
        </button>
        {chatUnread > 0 && <span className="si">{chatUnread} mesaje noi</span>}
        <span className="sp" />
        <span className="live">{live ? "live · SSE" : "reconectez…"}</span>
        <span style={{ color: "var(--dim2)" }}>
          <span className="kbd">Ctrl K</span> caută · <span className="kbd">Alt 1–7</span> vederi ·{" "}
          <span className="kbd">Ctrl 1</span> chat · <span className="kbd">Ctrl 2</span> lucru ·{" "}
          <span className="kbd">Ctrl I</span> inspector
        </span>
      </footer>

      {dialog && (
        <div className="dlgscrim on" onMouseDown={(e) => { if (e.target === e.currentTarget) setDialog(null); }}>
          <div className={`dlg${dialog.wide ? " wide" : ""}`} role="dialog">{fresh(dialog.node)}</div>
        </div>
      )}

      {cmdk && <CmdK ctx={ctx} onClose={() => setCmdk(false)} />}

      {ctxMenuState && (
        <div className="ctxmenu on" style={{ left: ctxMenuState.x, top: ctxMenuState.y }}
          onClick={(e) => e.stopPropagation()}>
          <div className="ctxhd">{ctxMenuState.title}</div>
          {ctxMenuState.items.map((item, i) => item === "---"
            ? <hr key={i} />
            : (
              <button key={i} className={item.danger ? "danger" : ""}
                onClick={() => { setCtxMenuState(null); item.fn?.(); }}>
                {item.icon && <span>{item.icon}</span>}<span style={{ flex: 1 }}>{item.label}</span>
                {item.hint && <span className="kbd">{item.hint}</span>}
              </button>
            ))}
        </div>
      )}

      <div className={"toast" + (toastState ? " on" : "")} role="status">
        {toastState && <>
          <span>{toastState.msg}</span>
          {toastState.label && (
            <button className="btn pri" onClick={() => { setToastState(null); toastState.fn?.(); }}>
              {toastState.label}</button>
          )}
        </>}
      </div>
    </div>
  );
}

function colorOfHandle(snap: Snapshot, handle: string): string {
  return snap.participants.find((p) => p.handle === handle)?.color || "var(--txt)";
}

/** Note de design — sertar cu ce s-a schimbat și de ce (din prototipul aprobat). */
function DesignNotes({ onClose }: { onClose: () => void }) {
  const moves: [string, string, string][] = [
    ["1", "Emoji înlocuite cu iconițe SVG", "Monoline 1,7 px, currentColor — rail, butoane, status bar. Iconița desenată citește ca instrument, emoji citește ca chat."],
    ["2", "Antet de la 12 controale la 6", "Scopul, fazele și rulările au ieșit din header și au devenit „strip de context” — conținut, nu crom."],
    ["3", "Suprafețe în trei tonuri", "chrome (rail / antet / status) < corp < panou. Adâncimea vine din ton; umbrele există doar pe straturile plutitoare."],
    ["4", "Panouri care se extind", "Rail 72 ⇄ 232 px; chatul se ascunde (Ctrl+1); masa de lucru se ascunde (Ctrl+2); documentele trăiesc în dock-ul din dreapta."],
    ["5", "Chat fără chenare", "Mesajele nu mai sunt carduri: avatar + nume colorat + text pe fundal comun; acțiunile apar la hover. Chenarul rămâne doar în composerul ridicat."],
    ["6", "Accent portocaliu raționat", "Două utilizări per ecran: navigarea activă + acțiunea primară. Semantica (ok / warn / bad / violet pentru elicitation) preia restul."],
    ["7", "Identitate Ubuntu păstrată", "Mark ◈ pe portocaliu, font Ubuntu 400/500/600, tot UI-ul în română, teme deschisă implicită + întunecată."],
    ["8", "Dock de documente în dreapta", "Se deschide din link-urile din chat sau din butonul Panou; resize 340–760 px persistat; tab-uri Documente / Inspector."],
    ["9", "Bule owner + ritm de ture", "Mesajele tale aliniate la dreapta, cu bule pliabile — mesajele agenților rămân plate, la stânga."],
  ];
  return (
    <div className="dlgscrim on" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="dlg" role="dialog" aria-label="Note de design">
        <h3>Note de design — ce s-a schimbat și de ce</h3>
        <div className="dbody" style={{ gap: 0 }}>
          {moves.map(([n, t, d]) => (
            <div key={n} className="move">
              <span className="n">{n}</span>
              <div><b>{t}</b><p>{d}</p></div>
            </div>
          ))}
        </div>
        <div className="dfoot">
          <button className="btn ghost" onClick={onClose}>Închide</button>
        </div>
      </div>
    </div>
  );
}

/** Paletă Ctrl+K: documente, sarcini, mesaje, vederi, agenți, acțiuni.
 *  Navigare săgeți + Enter; stilul nou (panel, radius 16, cotă pe grupuri în Faza C). */
function CmdK({ ctx, onClose }: { ctx: ViewProps; onClose: () => void }) {
  const [q, setQ] = React.useState("");
  const [sel, setSel] = React.useState(0);
  const inputRef = React.useRef<HTMLInputElement>(null);
  React.useEffect(() => { inputRef.current?.focus(); }, []);

  const k = q.trim().toLowerCase();
  type Entry = { lbl: string; sub: string; icon: string; fn: () => void };
  const list: Entry[] = [];
  for (const r of RAIL) {
    if (!k || r.label.toLowerCase().includes(k)) {
      list.push({ lbl: r.label, sub: "vedere", icon: r.icon, fn: () => ctx.goTab(r.id) });
    }
  }
  for (const doc of ctx.snap.docs) {
    if (!k || doc.name.toLowerCase().includes(k)) {
      list.push({ lbl: doc.name, sub: doc.isPlan ? "plan" : "document", icon: "file", fn: () => ctx.openDoc(doc.name) });
    }
  }
  for (const t of ctx.snap.tasks) {
    if (!k || (t.id + " " + t.title).toLowerCase().includes(k)) {
      list.push({ lbl: `${t.id} — ${t.title}`, sub: `${t.lane} · ${t.state}`, icon: "kanban", fn: () => ctx.goTab("tablou") });
    }
  }
  for (const a of ctx.snap.agents) {
    if (!k || a.handle.toLowerCase().includes(k)) {
      list.push({ lbl: a.handle, sub: `${a.appName} · ${a.status}`, icon: "bot", fn: () => ctx.goTab("agenti") });
    }
  }
  for (const m of [...ctx.snap.messages].reverse()) {
    if (list.length > 24) break;
    if (!k || (m.text + " " + m.from + " #" + m.n).toLowerCase().includes(k)) {
      list.push({ lbl: `#${m.n} ${m.from}`, sub: m.text.slice(0, 70), icon: "chat", fn: () => ctx.jumpMsg(m.n) });
    }
  }
  const shown = list.slice(0, 15);

  return (
    <>
      <div className="overlay on" onMouseDown={onClose} />
      <div className="palette on" role="dialog" aria-modal="true" aria-label="Salt rapid">
        <input ref={inputRef} value={q} placeholder="Caută vederi, documente, agenți, mesaje…"
          onChange={(e) => { setQ(e.target.value); setSel(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(shown.length - 1, s + 1)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
            else if (e.key === "Enter" && shown[sel]) { onClose(); shown[sel].fn(); }
            else if (e.key === "Escape") onClose();
          }} />
        <div className="plist" role="listbox">
          {shown.map((x, i) => (
            <button key={i} className={"pitem" + (i === sel ? " sel" : "")} role="option"
              onMouseEnter={() => setSel(i)}
              onClick={() => { onClose(); x.fn(); }}>
              <Icon name={x.icon} className="s15" />
              <b>{x.lbl}</b>
              <span>{x.sub}</span>
            </button>
          ))}
          {!shown.length && <div style={{ padding: 18, textAlign: "center", color: "var(--dim2)", fontSize: 13 }}>Nimic găsit.</div>}
        </div>
        <div className="pfoot">
          <span className="kbd">↑ ↓</span> navighează · <span className="kbd">Enter</span> deschide · <span className="kbd">Esc</span> închide
        </div>
      </div>
    </>
  );
}

/** Prima pornire: nucleul e viu, dar baza de date nu are nicio sesiune. */
function FirstRun({ onCreate }: { onCreate: (name: string, goal: string, proj: string) => Promise<void> }) {
  const [name, setName] = React.useState("");
  const [goal, setGoal] = React.useState("");
  const [proj, setProj] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState("");
  const go = async () => {
    if (!name.trim()) { setErr("Dă un nume sesiunii."); return; }
    setBusy(true); setErr("");
    try { await onCreate(name.trim(), goal.trim(), proj.trim()); }
    catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  return (
    <div className="app" style={{ display: "grid", placeItems: "center" }}>
      <div style={{ width: 460, maxWidth: "92vw" }}>
        <div className="logo" style={{ margin: "0 auto 10px", textAlign: "center" }}>◈</div>
        <h2 style={{ textAlign: "center" }}>Bun venit în Canal Agenți</h2>
        <p style={{ color: "var(--dim)", textAlign: "center", fontSize: 14 }}>
          Nu există încă nicio sesiune. Creează-o pe prima ca să poți invita agenți.
        </p>
        <div className="row"><input className="inp" placeholder="Nume sesiune" style={{ flex: 1 }} value={name}
          onChange={(e) => setName(e.target.value)} autoFocus
          onKeyDown={(e) => { if (e.key === "Enter") void go(); }} /></div>
        <div className="row"><input className="inp" placeholder="Folder proiect (opțional)" style={{ flex: 1 }} value={proj}
          onChange={(e) => setProj(e.target.value)} /></div>
        <div className="row"><textarea className="inp" rows={3} placeholder="Scop (opțional)" style={{ width: "100%" }} value={goal}
          onChange={(e) => setGoal(e.target.value)} /></div>
        {err && <div style={{ color: "var(--bad)", margin: "6px 0" }}>{err}</div>}
        <div className="row"><button className="btn pri" disabled={busy} onClick={() => void go()}>Creează sesiunea</button></div>
      </div>
    </div>
  );
}
