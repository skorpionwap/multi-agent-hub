import React from "react";
import type { ViewProps } from "../components/context";
import { Avatar, Icon, SPRITE, TIPS, colorOf, isOwner, isOperationalNoise, mdClick } from "../components/ui";
import { NewDocDialog } from "../components/Dialogs";
import { esc, highlightHtml, kb, md, rel } from "../lib/md";

/* Coloana de chat — anatomia din prototipul aprobat: antet .chat-h cu „Canal #n”,
   filtre tip/autor păstrate, mesaje fără chenare (.msg grid avatar+conținut, pill
   de tip colorat, acțiuni la hover .m-a), bule owner pliabile (.msg.own .m-b),
   doclink-uri pe documentele din snapshot, composer pe trei rânduri (.crow2/.cbox/.crow3)
   cu send circular disabled până scrii, turnrail cu tick-uri la stânga logului. */

export interface ChatHandle { jump: (n: number) => void; reply: (n: number) => void }

const keyS = (sid: string, k: string) => `canal.cc.${k}.${sid}`;

/** Numele documentelor din snapshot devin doclink-uri clickabile în textul randat. */
const FILE_SVG = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">' + (SPRITE.file || "") + "</svg>";
function injectDoclinks(html: string, docNames: string[]): string {
  let out = html;
  for (const name of docNames) {
    const safe = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    out = out.replace(
      new RegExp("(?<![\\w./-])(" + safe + ")(?![\\w.-])", "g"),
      `<button class="doclink" data-doc="${esc(name)}">${FILE_SVG}${esc(name)}</button>`);
  }
  return out;
}

export const Chat = React.forwardRef<ChatHandle, {
  ctx: ViewProps;
  onUnread: (n: number) => void;
}>(function Chat({ ctx, onUnread }, ref) {
  const { snap, sid } = ctx;
  const [tipf, setTipf] = React.useState<Set<string>>(new Set());
  const [who, setWho] = React.useState<Set<string>>(new Set());
  const [qRaw, setQRaw] = React.useState("");
  const q = qRaw.trim().toLowerCase();
  const [hideOps, setHideOps] = React.useState(() => localStorage.getItem("canal.hideOps") === "1");
  const [onlyNew, setOnlyNew] = React.useState(false);
  const [lastSeen, setLastSeen] = React.useState(() => {
    const v = +(localStorage.getItem(keyS(sid, "lastSeen")) ?? -1);
    return v;
  });
  const [away, setAway] = React.useState(false);
  const [unseen, setUnseen] = React.useState(0);
  const [openLong, setOpenLong] = React.useState<Set<number>>(new Set());
  const [ownClamped, setOwnClamped] = React.useState<Set<number>>(new Set());
  const [hl, setHl] = React.useState<number | null>(null);
  const logRef = React.useRef<HTMLDivElement>(null);
  const prevMax = React.useRef<number>(-1);
  const seenTimer = React.useRef<number>(0);

  // composer
  const [from, setFrom] = React.useState("owner");
  const [to, setTo] = React.useState("toți");
  const [type, setType] = React.useState("info");
  const [replyToN, setReplyToN] = React.useState<number | null>(null);
  const [text, setText] = React.useState(() => localStorage.getItem(keyS(sid, "draft")) || "");
  // „Întreabă agenții” din dock-ul de documente: citează în composer (chat unic)
  React.useEffect(() => {
    const onCompose = (e: Event) => {
      const detail = (e as CustomEvent<{ text?: string }>).detail;
      const txt = (detail?.text || "").trim();
      if (!txt) return;
      setText(txt);
      localStorage.setItem(keyS(sid, "draft"), txt);
      taRef.current?.focus();
    };
    window.addEventListener("canal-compose", onCompose);
    return () => window.removeEventListener("canal-compose", onCompose);
  }, [sid]);
  const [drag, setDrag] = React.useState(false);
  const [sending, setSending] = React.useState(false);
  const taRef = React.useRef<HTMLTextAreaElement>(null);
  const fileRef = React.useRef<HTMLInputElement>(null);

  const maxN = snap.messages.length ? Math.max(...snap.messages.map((m) => m.n)) : 0;
  const docNames = snap.docs.map((d) => d.name);

  // lastSeen inițial = tot citit (ca web la prima deschidere a sesiunii)
  React.useEffect(() => {
    if (lastSeen < 0 && snap.counts.c >= 0) {
      setLastSeen(snap.counts.c);
      localStorage.setItem(keyS(sid, "lastSeen"), String(snap.counts.c));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sid]);

  const markSeen = React.useCallback(() => {
    setLastSeen((prev) => {
      const next = Math.max(prev, maxN);
      localStorage.setItem(keyS(sid, "lastSeen"), String(next));
      return next;
    });
    setUnseen(0); onUnread(0);
  }, [maxN, sid, onUnread]);

  const scheduleSeen = React.useCallback(() => {
    window.clearTimeout(seenTimer.current);
    seenTimer.current = window.setTimeout(() => { if (!document.hidden) markSeen(); }, 3500);
  }, [markSeen]);

  // mesaje noi sosite prin SSE: contor + autoscroll dacă nu e „plecat” în istoric
  React.useEffect(() => {
    if (prevMax.current < 0) { prevMax.current = maxN; return; }
    if (maxN > prevMax.current) {
      const added = snap.messages.filter((m) => m.n > prevMax.current).length;
      prevMax.current = maxN;
      if (away) { setUnseen((u) => { onUnread(u + added); return u + added; }); }
      else scheduleSeen();
    }
  }, [maxN, snap.messages, away, scheduleSeen, onUnread]);

  React.useEffect(() => {
    const onVis = () => { if (!document.hidden && !away) scheduleSeen(); };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, [away, scheduleSeen]);

  const shown = snap.messages.filter((m) =>
    (!who.size || (who.has("__to_owner") ? (m.to === "owner" || /@owner\b/i.test(m.text || "")) : who.has(m.from))) &&
    (!tipf.size || tipf.has(m.type)) &&
    (!hideOps || !isOperationalNoise(m)) &&
    (!q || [m.text, m.from, m.to, m.n].some((f) => String(f || "").toLowerCase().includes(q))) &&
    (!onlyNew || m.n > lastSeen));

  // autoscroll la fund când nu e plecat în istoric (stick, ca web)
  const shownLen = shown.length;
  React.useEffect(() => {
    const log = logRef.current;
    if (log && !away) log.scrollTop = log.scrollHeight;
  }, [shownLen, away, sid]);

  const jump = React.useCallback((n: number) => {
    if (!snap.messages.some((m) => m.n === n)) { ctx.toast("Mesajul #" + n + " nu e încărcat."); return; }
    setWho(new Set()); setTipf(new Set()); setQRaw(""); setOnlyNew(false);
    setHl(n);
    requestAnimationFrame(() => {
      document.getElementById("m" + n)?.scrollIntoView({ block: "center", behavior: "smooth" });
      window.setTimeout(() => setHl(null), 2100);
    });
  }, [snap.messages, ctx.toast]);

  // turn navigator: tick → scrollIntoView + flash .hl 1100ms
  const tickTo = React.useCallback((n: number) => {
    document.getElementById("m" + n)?.scrollIntoView({ block: "center", behavior: "smooth" });
    setHl(n);
    window.setTimeout(() => setHl((cur) => (cur === n ? null : cur)), 1100);
  }, []);

  const reply = React.useCallback((n: number) => {
    setReplyToN(n);
    taRef.current?.focus();
  }, []);

  React.useImperativeHandle(ref, () => ({ jump, reply }), [jump, reply]);

  const detectedDocs = (text: string) => snap.docs.filter((d) => text && text.includes(d.name)).slice(0, 2);

  // cheia de idempotență a încercării curente: retry-ul după o eroare de
  // rețea retrimite cu aceeași cheie și nu dublează mesajul
  const sendKeyRef = React.useRef<string>("");
  const send = async () => {
    let t = text.trim();
    if (!t || sending) return;
    // destinatarul ales e adresare vizibilă pentru oricine, nu doar consilier:
    // `@handle` e adresare, trezirea vine din canalul de așteptare
    if (to !== "toți" && !new RegExp(`@${to.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w-])`, "i").test(t)) {
      t = `@${to} ` + t;
    }
    if (!sendKeyRef.current) {
      sendKeyRef.current = (globalThis.crypto?.randomUUID?.() || `ui-${Date.now()}-${Math.random()}`);
    }
    setSending(true);
    try {
      await ctx.api.postMessage(sid, t, type, to, replyToN ?? undefined, from, sendKeyRef.current);
      sendKeyRef.current = "";
      setText(""); localStorage.removeItem(keyS(sid, "draft"));
      setReplyToN(null); setAway(false);
      if (taRef.current) taRef.current.style.height = "auto";
      ctx.refresh();
    } catch (e) { ctx.toast("Eroare: " + (e as Error).message); }
    setSending(false);
  };

  const replyMsg = replyToN != null ? snap.messages.find((m) => m.n === replyToN) : undefined;

  return (
    <section className="chat" aria-label="Canalul sesiunii">
      <div className="chat-h">
        <span className="ct"><Icon name="chat" />Canal<em>#{maxN}</em></span>
        <div className="chips" role="group" aria-label="Filtre pe tipul mesajului">
          <button className={`chip${tipf.size ? "" : " on"}`}
            onClick={() => setTipf(new Set())}>Toți</button>
          {TIPS.map((t) => (
            <button key={t} className={`chip${tipf.has(t) ? " on" : ""}`}
              onClick={() => setTipf((prev) => { const n = new Set(prev); n.has(t) ? n.delete(t) : n.add(t); return n; })}>{t}</button>
          ))}
        </div>
        <button className="ibtn" title="Ascunde coloana de chat (Ctrl+1)" aria-label="Ascunde coloana de chat">
          <Icon name="chvs-l" />
        </button>
      </div>
      <div className="chat-h" style={{ paddingTop: 0 }}>
        <div className="chips" role="group" aria-label="Filtre pe autor">
          <button className={`chip${who.size ? "" : " on"}`} onClick={() => setWho(new Set())}>toți</button>
          <button className={`chip${who.has("__to_owner") ? " on" : ""}`}
            style={{ "--c": "var(--warn)" } as React.CSSProperties}
            onClick={() => setWho(new Set(["__to_owner"]))}>către mine</button>
          {snap.participants.filter((p) => p.status !== "eliminat").map((p) => (
            <button key={p.handle} className={`chip${who.has(p.handle) ? " on" : ""}`}
              style={{ "--c": p.color } as React.CSSProperties}
              onClick={() => setWho(new Set([p.handle]))}>{p.handle}</button>
          ))}
        </div>
        <div className="searchrow" style={{ display: "flex", gap: 6, alignItems: "center", flex: 1, minWidth: 180 }}>
          <input placeholder="Caută în chat… (Enter = sare)" value={qRaw}
            style={{ height: 26, background: "var(--panel)", border: "1px solid var(--line)", borderRadius: 8, padding: "0 9px", outline: "none", fontSize: 12.5, minWidth: 0, flex: 1 }}
            onChange={(e) => setQRaw(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && q) {
                const h = [...snap.messages].reverse().find((m) => m.text.toLowerCase().includes(q));
                if (h) jump(h.n);
              }
            }} />
          <label style={{ display: "flex", gap: 4, alignItems: "center", fontSize: 12.5, color: "var(--dim2)", whiteSpace: "nowrap" }}
            title="Ascunde mesajele scurte de prezență/intrare/eliminare">
            <input type="checkbox" checked={hideOps} onChange={(e) => {
              setHideOps(e.target.checked);
              localStorage.setItem("canal.hideOps", e.target.checked ? "1" : "0");
            }} /> fără zgomot</label>
          <label style={{ display: "flex", gap: 4, alignItems: "center", fontSize: 12.5, color: "var(--dim2)", whiteSpace: "nowrap" }}>
            <input type="checkbox" checked={onlyNew} onChange={(e) => setOnlyNew(e.target.checked)} /> noi</label>
        </div>
      </div>

      <div className="log" ref={logRef}
        onClick={(e) => {
          const dl = (e.target as HTMLElement).closest<HTMLElement>("[data-doc]");
          if (dl && dl.dataset.doc) { ctx.openDoc(dl.dataset.doc); return; }
          mdClick(jump, ctx.toast)(e);
        }}
        onScroll={(e) => {
          const el = e.currentTarget;
          const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 50;
          if (atBottom && !document.hidden) { setAway(false); scheduleSeen(); }
          else setAway(true);
        }}>
        <div className="turnrail" aria-label="Navigare între mesaje">
          {shown.map((m) => (
            <button key={m.n} type="button" tabIndex={-1}
              title={`${m.from} · ${(m.text || "").replace(/\s+/g, " ").slice(0, 64)}`}
              aria-label={`Sari la mesajul #${m.n} de la ${m.from}`}
              onClick={() => tickTo(m.n)}><i /></button>
          ))}
        </div>
        {shown.map((m) => {
          const isNew = m.n > lastSeen;
          const long = (m.text || "").length > 1100;
          const open = openLong.has(m.n);
          const clamped = ownClamped.has(m.n);
          const own = isOwner(snap, m.from);
          const myAck = m.acks.some((a) => a.by === from);
          const dcards = detectedDocs(m.text);
          const color = colorOf(snap, m.from);
          const html = injectDoclinks(highlightHtml(md(m.text, false, true), q), docNames);
          return (
            <article key={m.n} id={"m" + m.n}
              className={`msg${own ? " own" : ""}${hl === m.n ? " hl" : ""}`}
              style={{ "--c": color } as React.CSSProperties}
              onContextMenu={(e) => ctx.ctxMenu(e, `Mesaj #${m.n} · ${m.from}`, [
                { label: "Răspunde", icon: "↪", fn: () => reply(m.n) },
                { label: "Copiază textul", icon: "📋", fn: () => navigator.clipboard.writeText(m.text).then(() => ctx.toast("Copiat.")) },
                ...(m.type === "decizie" ? [{ label: "📌 Păstrează în Memorie", fn: () =>
                  ctx.act(() => ctx.api.promoteMemory(sid, m.n), "Decizia a fost salvată în Memoria de proiect 📌") }] : []),
                ...(["propunere", "decizie"].includes(m.type) && !myAck ? [{ label: "✓ De acord", fn: () =>
                  ctx.act(() => ctx.api.ack(sid, m.n, undefined, from), "Confirmat ✓") }] : []),
                "---",
                { label: "Filtrează după autor", icon: "👤", fn: () => setWho(new Set([m.from])) },
              ])}>
              <Avatar handle={m.from} color={color} />
              <div style={{ minWidth: 0 }}>
                <div className="m-h">
                  <b style={{ "--c": color } as React.CSSProperties}>{m.from}</b>
                  <span className={`tp ${m.type}`}>{m.type}</span>
                  {isNew && <span className="newdot" title="mesaj nou" />}
                  <span style={{ fontSize: 12, color: "var(--dim2)", whiteSpace: "nowrap" }}>→ {m.to} · #{m.n}</span>
                  <time title={m.at}>{rel(m.at)}</time>
                </div>
                <div className={`m-b${own ? (clamped ? " clamp1" : "") : (long && !open ? " mdtext clamp" : " mdtext")}`}
                  style={own && open ? { maxHeight: "none" } : undefined}
                  title={own ? "Clic pentru a plia / extinde" : undefined}
                  onClick={own ? (e) => {
                    if ((e.target as HTMLElement).closest("button,a")) return;
                    setOwnClamped((prev) => { const n = new Set(prev); n.has(m.n) ? n.delete(m.n) : n.add(m.n); return n; });
                  } : undefined}
                  dangerouslySetInnerHTML={{ __html: html }} />
                {(m.replyTo != null || dcards.length > 0 || ["propunere", "decizie"].includes(m.type) || long) && (
                  <div className="m-a">
                    {m.replyTo != null && (
                      <button onClick={() => jump(m.replyTo!)}>↪ #{m.replyTo}</button>
                    )}
                    <button onClick={() => reply(m.n)}><Icon name="chr" className="s14" />Răspunde</button>
                    {["propunere", "decizie"].includes(m.type) && !myAck && (
                      <button className="ackbtn" onClick={() => ctx.act(() => ctx.api.ack(sid, m.n, undefined, from), "Confirmat ✓")}>✓ de acord</button>
                    )}
                    {m.type === "decizie" && (
                      <button className="ackbtn" title="Păstrează în Memoria de proiect pentru toate sesiunile"
                        onClick={() => ctx.act(() => ctx.api.promoteMemory(sid, m.n), "Decizia a fost salvată în Memoria de proiect 📌")}>📌 Memorie</button>
                    )}
                    {long && !open && (
                      <button onClick={() => setOpenLong((prev) => new Set(prev).add(m.n))}>⋯ arată tot</button>
                    )}
                    {dcards.map((d) => (
                      <React.Fragment key={d.name}>
                        <button className="doclink" data-doc={d.name}><Icon name="file" />{d.name}</button>
                        <span style={{ fontSize: 12, color: "var(--dim2)" }}>{kb(d.size)}</span>
                        <button onClick={() => ctx.openDoc(d.name)}>📖 Deschide</button>
                      </React.Fragment>
                    ))}
                  </div>
                )}
                {m.acks.length > 0 && (
                  <div className="acksrow">✓ {m.acks.map((a) => a.by + (a.note ? ` (${a.note})` : "")).join(" · ")}</div>
                )}
              </div>
            </article>
          );
        })}
        {!shown.length && (
          <div className="empty">{snap.messages.length ? "Niciun mesaj pe filtrele curente." : "Niciun mesaj încă."}</div>
        )}
      </div>

      {unseen > 0 && away && (
        <button className="newpill" onClick={() => {
          setAway(false);
          if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
          markSeen();
        }}>↓ {unseen} mesaje noi</button>
      )}

      <footer className={`composer${drag ? " drop" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={async (e) => {
          e.preventDefault(); setDrag(false);
          const f = e.dataTransfer.files[0];
          if (f) ctx.openDialog(<NewDocDialog ctx={ctx} presetName={f.name} presetText={await f.text()} from={from} />, true);
        }}>
        <div className="crow2">
          <select aria-label="Tipul mesajului" title="Tip mesaj" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="info">info</option><option value="decizie">decizie</option>
            <option value="întrebare">întrebare</option><option value="propunere">propunere</option>
            <option value="blocaj">blocaj</option>
          </select>
          <select aria-label="Destinatar" title="Destinatar" value={to} onChange={(e) => setTo(e.target.value)}>
            <option value="toți">către: toți</option>
            {snap.participants.map((p) => <option key={p.handle} value={p.handle}>{p.handle}</option>)}
          </select>
          <select aria-label="Cine scrie" title="Cine scrie" value={from} onChange={(e) => setFrom(e.target.value)}>
            {snap.participants.map((p) => <option key={p.handle} value={p.handle}>{p.handle}</option>)}
          </select>
          <span className="hint"><span className="kbd">↑↓</span> istoric · <span className="kbd">@</span> mențiuni</span>
        </div>
        <div className="cbox">
          {replyToN != null && (
            <div style={{ display: "flex", padding: "9px 12px 0", alignItems: "center" }}>
              <span className="rchip">răspunzi lui #{replyToN}{replyMsg ? ` · ${replyMsg.from}` : ""}
                <button title="Anulează răspunsul" aria-label="Anulează răspunsul"
                  onClick={() => setReplyToN(null)}><Icon name="x" className="s14" /></button>
              </span>
            </div>
          )}
          <textarea id="ptext" ref={taRef} rows={2} value={text}
            placeholder="Scrie ca owner… (Enter = trimite · Shift+Enter = rând nou · trage un .md aici)"
            onChange={(e) => {
              setText(e.target.value);
              e.target.style.height = "auto";
              e.target.style.height = Math.min(130, e.target.scrollHeight) + "px";
              localStorage.setItem(keyS(sid, "draft"), e.target.value);
            }}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
          <div className="crow3">
            <button className="ibtn" title="Menționează un agent" aria-label="Menționează un agent"
              onClick={() => {
                const tinta = to !== "toți" ? to
                  : snap.participants.find((p) => p.handle !== from && p.status !== "eliminat")?.handle;
                if (!tinta) { ctx.toast("Niciun participant de menționat."); return; }
                const mention = `@${tinta} `;
                const ta = taRef.current;
                const start = ta?.selectionStart ?? text.length;
                const next = text.slice(0, start) + mention + text.slice(ta?.selectionEnd ?? start);
                setText(next);
                localStorage.setItem(keyS(sid, "draft"), next);
                requestAnimationFrame(() => {
                  ta?.focus();
                  const pos = start + mention.length;
                  ta?.setSelectionRange(pos, pos);
                });
              }}><Icon name="at" /></button>
            <button className="ibtn" title="Încarcă document .md / .txt" aria-label="Atașează un document"
              onClick={() => fileRef.current?.click()}>
              <Icon name="plus" /><span className="sr-legacy">📎 Doc</span>
            </button>
            <input ref={fileRef} type="file" className="hidden" accept=".md,.txt,.json,.csv,.log,.diff,.patch"
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (f) ctx.openDialog(<NewDocDialog ctx={ctx} presetName={f.name} presetText={await f.text()} from={from} />, true);
                e.target.value = "";
              }} />
            <button className="sendbtn" disabled={!text.trim() || sending} title="Trimite mesajul"
              aria-label="Trimite mesajul" onClick={send}>
              <Icon name="up" className="s15" /><span className="sr-legacy">Trimite</span>
            </button>
          </div>
        </div>
      </footer>
    </section>
  );
});
