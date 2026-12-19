import React from "react";
import type { ViewProps } from "./context";
import type { PlanDetail, PermissionMode, Preset } from "../api/types";
import { PERMISSION_MODES } from "../api/types";
import { Md } from "./ui";

/* Dialogurile interfeței web, reproduse ca componente (aceleași câmpuri și texte),
   plus dialogurile ACP (invitare agent cu model/rol/mod, transfer, delegare).
   Înfățișarea e modelul ZCode din prototip: h3 + .ddesc + .dbody cu .frow2
   (label CAPS 11px + control 32px) + .dfoot cu Anulează (ghost) și OK (pri /
   danger-solid pentru distructive). Comportamentele și validările NU se schimbă. */

/* eticheta de checkbox NU trebuie să fie CAPS 11px — la fel ca în prototip */
const chkLbl: React.CSSProperties = {
  textTransform: "none", letterSpacing: 0, fontSize: 13, color: "var(--txt)",
  fontWeight: 400, display: "flex", gap: 7, alignItems: "center", cursor: "pointer",
};

export function NewSessionDialog({ ctx, onCreated, initial }: {
  ctx: ViewProps; onCreated: (id: string) => void;
  initial?: { name: string; pb: string; proj: string; goal: string };
}) {
  const pbs = ctx.snap.settings?.playbooks || {};
  const [name, setName] = React.useState(initial?.name || "");
  const [pb, setPb] = React.useState(initial?.pb || "implementare");
  const [proj, setProj] = React.useState(initial?.proj ?? ctx.snap.session.projectDir ?? "");
  const [goal, setGoal] = React.useState(initial?.goal || "");
  return (
    <div>
      <h3>Sesiune nouă</h3>
      <p className="ddesc">Creează canalul; inviți agenții imediat după.</p>
      <div className="dbody">
        <div className="frow2">
          <label>Nume</label>
          <input placeholder="Nume sesiune" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </div>
        <div className="frow2">
          <label>Playbook</label>
          <select value={pb} onChange={(e) => setPb(e.target.value)}>
            {Object.entries(pbs).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </select>
          <span style={{ fontSize: 12.5, color: "var(--dim2)" }}>{pbs[pb]?.desc || ""}</span>
        </div>
        <div className="frow2">
          <label>Folder proiect (opțional)</label>
          <div style={{ display: "flex", gap: 8 }}>
            <input value={proj} onChange={(e) => setProj(e.target.value)} placeholder="Folder proiect (opțional — implicit canal-agenti)" style={{ flex: 1, minWidth: 0 }} />
            <button className="btn" onClick={() => ctx.openDialog(
              <FolderPicker ctx={ctx} start={proj || ctx.snap.session.projectDir}
                onSelect={(p) => ctx.openDialog(
                  <NewSessionDialog ctx={ctx} onCreated={onCreated}
                    initial={{ name, pb, proj: p, goal }} />)} />)}>📁 Răsfoiește</button>
          </div>
        </div>
        <div className="frow2">
          <label>Scop</label>
          <textarea rows={3} placeholder="Ce trebuie rezolvat?" value={goal} onChange={(e) => setGoal(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={async () => {
          try { const id = await ctx.api.createSession(name, goal, proj, pb); ctx.closeDialog(); onCreated(id); }
          catch (e) { ctx.toast((e as Error).message); }
        }}>Creează sesiunea</button>
      </div>
    </div>
  );
}

export function DeleteSessionDialog({ ctx, sid, name, onDeleted }: {
  ctx: ViewProps; sid: string; name: string; onDeleted: () => void;
}) {
  return (
    <div>
      <h3>Șterge definitiv sesiunea</h3>
      <p className="ddesc">Sesiunea <b>{name || sid}</b> (<code className="cmd">{sid}</code>), împreună cu toate mesajele,
        tabloul, planurile, rezervările și documentele ei, va fi ștearsă definitiv.</p>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn danger-solid" onClick={() => ctx.act(async () => {
          await ctx.api.deleteSession(sid); ctx.closeDialog(); onDeleted();
        }, "Sesiunea a fost ștearsă.")}>🗑 Șterge definitiv</button>
      </div>
    </div>
  );
}

export function EditGoalDialog({ ctx }: { ctx: ViewProps }) {
  const [phase, setPhase] = React.useState(ctx.snap.session.phase);
  const [goal, setGoal] = React.useState(ctx.snap.session.goal || "");
  return (
    <div>
      <h3>Scop &amp; Fază sesiune</h3>
      <div className="dbody">
        <div className="frow2">
          <label>Fază</label>
          <select value={phase} onChange={(e) => setPhase(e.target.value)}>
            {["planificare", "analiza", "implementare", "verificare"].map((ph) => <option key={ph} value={ph}>{ph}</option>)}
          </select>
        </div>
        <div className="frow2">
          <label>Scopul sesiunii</label>
          <textarea rows={4} value={goal} onChange={(e) => setGoal(e.target.value)} autoFocus />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => ctx.act(async () => {
          await ctx.api.updateSession(ctx.sid, { goal, phase }); ctx.closeDialog();
        }, "Actualizat.")}>Salvează scopul</button>
      </div>
    </div>
  );
}

export function FreezeDialog({ ctx }: { ctx: ViewProps }) {
  const [reason, setReason] = React.useState("Verificare owner în curs");
  if (ctx.snap.freeze) {
    return (
      <div>
        <h3>▶ Deblochează build-urile</h3>
        <p className="ddesc">Înghețare activă: „{ctx.snap.freeze}”.</p>
        <div className="dfoot">
          <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
          <button className="btn ok" onClick={() => ctx.act(async () => { await ctx.api.setFreeze(null); ctx.closeDialog(); }, "Build-urile au fost deblocate.")}>Deblochează</button>
        </div>
      </div>
    );
  }
  return (
    <div>
      <h3>⏸ Îngheață build-urile</h3>
      <div className="dbody">
        <div className="frow2">
          <label>Motiv</label>
          <input value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn bad" onClick={() => ctx.act(async () => {
          await ctx.api.setFreeze(reason || "Înghețat de owner"); ctx.closeDialog();
        }, "Build-urile au fost înghețate.")}>Îngheață</button>
      </div>
    </div>
  );
}

export function InviteTextDialog({ ctx }: { ctx: ViewProps }) {
  const presets = ctx.snap.settings?.rolePresets || {};
  const others = ctx.snap.participants.filter((p) => p.kind !== "owner");
  const [handle, setHandle] = React.useState("");
  const [role, setRole] = React.useState("");
  const [takeFrom, setTakeFrom] = React.useState("");
  const [withState, setWithState] = React.useState(true);
  const [text, setText] = React.useState("");
  const [copied, setCopied] = React.useState(false);
  React.useEffect(() => {
    let live = true;
    ctx.api.invitationText(ctx.sid, handle, role, withState, takeFrom)
      .then((t) => { if (live) setText(t); }).catch(() => {});
    return () => { live = false; };
  }, [ctx.api, ctx.sid, handle, role, withState, takeFrom]);
  return (
    <div>
      <h3>Invitație pentru un agent extern</h3>
      <p className="ddesc">Copierea nu creează participanți fantomă — agentul intră singur cu <code className="cmd">canal intra</code> și primește automat starea curentă.</p>
      <div className="dbody">
        <div className="frow2">
          <label>Handle nou</label>
          <input placeholder="handle nou (ex. claude-free)" value={handle} onChange={(e) => setHandle(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Rol</label>
          <select value="" onChange={(e) => { if (e.target.value) setRole(e.target.value); }}>
            <option value="">Rol personalizat…</option>
            {Object.entries(presets).map(([k, v]) => <option key={k} value={v}>{k}</option>)}
          </select>
          <input placeholder="rol (opțional)" value={role} onChange={(e) => setRole(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Preia de la alt agent</label>
          <select value={takeFrom} onChange={(e) => setTakeFrom(e.target.value)}
            title="Include sarcinile și cache-ul cald de la un agent care a rămas fără cotă">
            <option value="">Nu preia de la alt agent</option>
            {others.map((p) => <option key={p.handle} value={p.handle}>Preia de la: {p.handle}</option>)}
          </select>
          <label style={chkLbl}>
            <input type="checkbox" checked={withState} onChange={(e) => setWithState(e.target.checked)} />
            Include statusul actual &amp; contextul</label>
        </div>
        <div className="frow2">
          <label>Textul de invitație</label>
          <textarea rows={16} readOnly style={{ fontFamily: "var(--mono)", fontSize: 12.5, lineHeight: 1.45 }} value={text} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Închide</button>
        <button className="btn pri" onClick={async () => {
          try { await navigator.clipboard.writeText(text); setCopied(true); } catch { ctx.toast("Nu pot copia automat."); }
        }}>{copied ? "Copiat ✓" : "Copiază"}</button>
      </div>
    </div>
  );
}

export function FolderPicker({ ctx, start, onSelect }: {
  ctx: ViewProps; start: string; onSelect: (p: string) => void;
}) {
  const [listing, setListing] = React.useState<{ path: string; parent: string; dirs: { name: string; path: string; isGit: boolean }[] } | null>(null);
  const mountedRef = React.useRef(true);
  // gardă de generație: la navigare rapidă, un răspuns întârziat pentru un
  // folder vechi nu are voie să suprascrie folderul nou (review 181f5092)
  const loadGen = React.useRef(0);
  React.useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; loadGen.current++; };
  }, []);
  const load = React.useCallback(async (p: string) => {
    const mine = ++loadGen.current;
    try {
      const res = await ctx.api.browseFolders(p);
      if (mountedRef.current && mine === loadGen.current) setListing(res);
    } catch (e) {
      if (mountedRef.current && mine === loadGen.current) ctx.toast((e as Error).message);
    }
  }, [ctx.api, ctx.toast]);
  React.useEffect(() => { load(start || ""); }, [load, start]);
  return (
    <div>
      <h3>📁 Alege folderul de proiect</h3>
      <div className="dbody">
        <div className="frow2">
          <label>Calea curentă</label>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button className="btn" onClick={() => listing && load(listing.parent)}>⬆ Sus</button>
            <code className="cmd" style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>{listing?.path || "…"}</code>
          </div>
        </div>
        <div style={{ maxHeight: 280, overflowY: "auto", border: "1px solid var(--line)", borderRadius: 8, padding: 6, display: "grid", gap: 4 }}>
          {listing?.dirs.map((d) => (
            <button key={d.path} className="cmdk-item"
              style={{ display: "flex", gap: 8, alignItems: "center", padding: "7px 10px", borderRadius: 8, textAlign: "left", fontSize: 13.5 }}
              onClick={() => load(d.path)}>
              <span>📁 {d.name}</span>{d.isGit && <span className="vb ok" style={{ marginLeft: "auto" }}>git</span>}
            </button>
          )) || <div className="empty" style={{ padding: 12 }}>Se încarcă…</div>}
          {listing && !listing.dirs.length && <div className="empty" style={{ padding: 12 }}>Niciun subdirector.</div>}
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => { if (listing) { ctx.closeDialog(); onSelect(listing.path); } }}>✓ Selectează acest folder</button>
      </div>
    </div>
  );
}

export function AddMemoryDialog({ ctx }: { ctx: ViewProps }) {
  const [kind, setKind] = React.useState("decizie");
  const [title, setTitle] = React.useState("");
  const [text, setText] = React.useState("");
  return (
    <div>
      <h3>📌 Adaugă în Memoria de proiect</h3>
      <div className="dbody">
        <div className="frow2">
          <label>Tip</label>
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="decizie">📌 Decizie</option><option value="capcana">⚠ Capcană</option>
            <option value="minoritate">🗣 Raport minoritar</option><option value="preferinta">★ Preferință</option>
          </select>
        </div>
        <div className="frow2">
          <label>Titlu scurt</label>
          <input placeholder="Titlu scurt" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
        </div>
        <div className="frow2">
          <label>Descriere</label>
          <textarea rows={4} placeholder="Descriere concisă (vizibilă în toate sesiunile viitoare)…"
            value={text} onChange={(e) => setText(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => ctx.act(async () => {
          await ctx.api.addMemory(ctx.sid, kind, title, text); ctx.closeDialog();
        }, "Salvat în Memoria de proiect.")}>Salvează</button>
      </div>
    </div>
  );
}

export function NewTaskDialog({ ctx }: { ctx: ViewProps }) {
  const [id, setId] = React.useState("");
  const [title, setTitle] = React.useState("");
  const [lane, setLane] = React.useState(ctx.snap.participants[0]?.handle || "owner");
  const [text, setText] = React.useState("");
  const [deps, setDeps] = React.useState("");
  return (
    <div>
      <h3>Sarcină nouă</h3>
      <div className="dbody">
        <div className="frow2">
          <label>ID</label>
          <input placeholder="ID (ex. F3-export)" value={id} onChange={(e) => setId(e.target.value)} autoFocus />
        </div>
        <div className="frow2">
          <label>Titlu</label>
          <input placeholder="Titlu scurt" value={title} onChange={(e) => setTitle(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Responsabil</label>
          <select value={lane} onChange={(e) => setLane(e.target.value)}>
            {ctx.snap.participants.map((p) => <option key={p.handle} value={p.handle}>{p.handle}</option>)}
          </select>
        </div>
        <div className="frow2">
          <label>Depinde de</label>
          <input placeholder="Depinde de (ID-uri separate prin virgulă)" value={deps} onChange={(e) => setDeps(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Detalii (opțional)</label>
          <textarea rows={2} placeholder="Detalii (opțional)" value={text} onChange={(e) => setText(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => ctx.act(async () => {
          await ctx.api.addTask(ctx.sid, id.trim(), title.trim(), lane, text.trim(),
            deps.split(",").map((s) => s.trim()).filter(Boolean));
          ctx.closeDialog();
        }, "Sarcină adăugată.")}>Adaugă sarcina</button>
      </div>
    </div>
  );
}

export function NewDocDialog({ ctx, presetName = "", presetText = "", from = "owner" }: {
  ctx: ViewProps; presetName?: string; presetText?: string; from?: string;
}) {
  const [name, setName] = React.useState(presetName);
  const [text, setText] = React.useState(presetText);
  const [announce, setAnnounce] = React.useState(true);
  return (
    <div>
      <h3>Încarcă / Scrie document</h3>
      <div className="dbody">
        <div className="frow2">
          <label>Nume fișier</label>
          <div style={{ display: "flex", gap: 8 }}>
            <input placeholder="nume-fisier.md" style={{ flex: 1, minWidth: 0 }} value={name} onChange={(e) => setName(e.target.value)} />
            <input type="file" accept=".md,.txt,.json,.csv,.log,.diff,.patch" onChange={async (e) => {
              const f = e.target.files?.[0]; if (!f) return;
              if (!name) setName(f.name);
              setText(await f.text());
            }} />
          </div>
        </div>
        <div className="frow2">
          <label>Conținut</label>
          <textarea rows={10} placeholder="Conținut Markdown / text…"
            style={{ fontFamily: "var(--mono)", fontSize: 13.5, lineHeight: 1.5 }}
            value={text} onChange={(e) => setText(e.target.value)} />
        </div>
        <div className="frow2">
          <label style={chkLbl}>
            <input type="checkbox" checked={announce} onChange={(e) => setAnnounce(e.target.checked)} /> Anunță și în chat</label>
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => ctx.act(async () => {
          const saved = await ctx.api.saveDoc(ctx.sid, name.trim(), text, announce, from);
          ctx.closeDialog(); ctx.openDoc(saved);
        }, "Document salvat: " + name.trim())}>Salvează document</button>
      </div>
    </div>
  );
}

export function SkillDialog({ ctx, skillId, edit, previewText }: {
  ctx: ViewProps; skillId: string; edit?: boolean; previewText?: string;
}) {
  const sk = ctx.snap.settings?.skills.find((x) => x.id === skillId);
  const [text, setText] = React.useState(previewText ?? sk?.content ?? "");
  if (!sk) return <div><h3>Skill negăsit.</h3><div className="dfoot"><button className="btn ghost" onClick={ctx.closeDialog}>Închide</button></div></div>;
  if (edit) {
    return (
      <div>
        <h3>✏ Editare skill: <code className="cmd">{sk.path}</code></h3>
        <div className="dbody">
          <div className="frow2">
            <label>Conținut</label>
            <textarea rows={16} style={{ fontFamily: "var(--mono)", fontSize: 13, lineHeight: 1.5 }}
              value={text} onChange={(e) => setText(e.target.value)} />
          </div>
        </div>
        <div className="dfoot">
          <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
          <button className="btn" onClick={() => ctx.openDialog(
            <SkillDialog ctx={ctx} skillId={skillId} previewText={text} />, true)}>📖 Previzualizează</button>
          <button className="btn pri" onClick={() => ctx.act(async () => {
            await ctx.api.saveSkill(ctx.sid, sk.id, text); ctx.closeDialog(); ctx.refresh();
          }, "Skill salvat: " + sk.id)}>💾 Salvează skill</button>
        </div>
      </div>
    );
  }
  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
        <h3 style={{ margin: 0 }}>🧩 {sk.name} <code className="cmd">{sk.path}</code></h3>
        <div style={{ display: "flex", gap: 6 }}>
          <button className="btn" onClick={() => ctx.openDialog(<SkillDialog ctx={ctx} skillId={skillId} edit />, true)}>✏ Editează</button>
          <button className="btn ghost" onClick={ctx.closeDialog}>✕</button>
        </div>
      </div>
      <div style={{ maxHeight: "68vh", overflowY: "auto", paddingRight: 4 }}>
        {previewText != null && previewText !== sk.content && (
          <div style={{ fontSize: 12.5, color: "var(--warn)", marginBottom: 6 }}>
            ⚠ Previzualizare a textului editat, nesalvat încă.</div>
        )}
        <Md text={previewText ?? sk.content} />
      </div>
    </div>
  );
}

export function SelectionCommentDialog({ ctx, docName, plan, anchor, sectionTitle, quote, from, onDone }: {
  ctx: ViewProps; docName: string; plan: PlanDetail | null; anchor: string;
  sectionTitle: string; quote: string; from: string; onDone: () => void;
}) {
  const [text, setText] = React.useState("");
  const isPlan = Boolean(plan);
  const save = () => {
    if (!text.trim()) return ctx.toast("Scrie un comentariu mai întâi.");
    ctx.act(async () => {
      if (isPlan && plan) {
        await ctx.api.planComment(ctx.sid, docName, plan.version, anchor, sectionTitle, text.trim(), quote, from);
        ctx.closeDialog(); onDone();
        ctx.toast("Comentariu salvat pe plan. Când termini, apasă „🔄 Trimite review”.");
      } else {
        await ctx.api.postMessage(ctx.sid,
          `📄 Observație pe \`${docName}\` (**${sectionTitle}**):\n> „${quote}”\n\n${text.trim()}`,
          "întrebare", "toți", undefined, from);
        ctx.closeDialog();
        ctx.toast("Observația a fost postată în canal (fără a schimba faza sesiunii).");
      }
    });
  };
  return (
    <div>
      <h3>{isPlan ? "💬 Comentează selecția din plan" : "💬 Observație pe document"}</h3>
      <p className="ddesc">
        {isPlan ? "Plan" : "Document"}: <code className="cmd">{docName}</code> · Secțiune: <b>{sectionTitle}</b></p>
      <div className="plan-quote" style={{ fontSize: 13.5, marginBottom: 10 }}>„{quote}”</div>
      <div className="dbody">
        <div className="frow2">
          <label>Observația ta</label>
          <textarea rows={3} placeholder="Scrie observația ta pentru acest pasaj… (Ctrl+Enter trimite)"
            value={text} autoFocus
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); save(); } }} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={save}>{isPlan ? "💾 Salvează comentariul" : "💬 Trimite observația în canal"}</button>
      </div>
    </div>
  );
}

export function ResolveCommentDialog({ ctx, commentId, onDone }: {
  ctx: ViewProps; commentId: number; onDone: () => void;
}) {
  const [note, setNote] = React.useState("");
  return (
    <div>
      <h3>Marchează comentariul #{commentId} rezolvat</h3>
      <div className="dbody">
        <div className="frow2">
          <label>Notă explicativă</label>
          <textarea rows={3} placeholder="Notă explicativă (opțional)"
            value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn ok" onClick={() => ctx.act(async () => {
          await ctx.api.resolvePlanComment(ctx.sid, commentId, note); ctx.closeDialog(); onDone();
        }, "Comentariu marcat rezolvat ✓")}>✓ Confirmă rezolvarea</button>
      </div>
    </div>
  );
}

export function RequestChangesDialog({ ctx, docName, plan, onDone }: {
  ctx: ViewProps; docName: string; plan: PlanDetail; onDone: () => void;
}) {
  const openCm = plan.comments.filter((c) => c.status === "deschis");
  const [summary, setSummary] = React.useState("");
  return (
    <div>
      <h3>🔄 Cere modificări pe {docName} (v{plan.version})</h3>
      <p className="ddesc">
        Se trimite un mesaj structurat către <b>{plan.author}</b> cu <b>{openCm.length}</b> comentarii deschise și planul trece în <i>modificări cerute</i>.</p>
      {openCm.length > 0 && (
        <div style={{ maxHeight: 170, overflowY: "auto", display: "grid", gap: 6, marginBottom: 8 }}>
          {openCm.map((c) => (
            <div key={c.id} style={{ padding: "6px 9px", background: "var(--panel2)", border: "1px solid var(--line)", borderRadius: 7, fontSize: 13 }}>
              <b>#{c.id} [{c.sectionTitle}]</b>{c.quote && <i> „{c.quote.slice(0, 80)}{c.quote.length > 80 ? "…" : ""}”</i>}: {c.text}
            </div>
          ))}
        </div>
      )}
      <div className="dbody">
        <div className="frow2">
          <label>Rezumat</label>
          <textarea rows={3} placeholder="Rezumat / indicație generală (opțional dacă ai deja comentarii)…"
            value={summary} onChange={(e) => setSummary(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn warn" onClick={() => ctx.act(async () => {
          await ctx.api.planAction(ctx.sid, docName, "request_changes", summary, { version: plan.version });
          ctx.closeDialog(); onDone();
        }, "Cerere de modificări trimisă în canal.")}>🔄 Trimite cererea ({openCm.length})</button>
      </div>
    </div>
  );
}

export function ProceedDialog({ ctx, docName, plan, onDone }: {
  ctx: ViewProps; docName: string; plan: PlanDetail; onDone?: () => void;
}) {
  const pts = plan.parsedTasks || [];
  const [createTasks, setCreateTasks] = React.useState(true);
  const [nextPhase, setNextPhase] = React.useState("implementare");
  const [note, setNote] = React.useState("");
  return (
    <div>
      <h3>🚀 Proceed — Aprobă planul și începe implementarea</h3>
      <p className="ddesc">
        Plan: <code className="cmd">{docName}</code> <b>v{plan.version}</b> ({plan.title}).
        Va posta decizia în canal și va trece faza sesiunii în <b>{nextPhase}</b>.</p>
      <div className="dbody">
        {pts.length > 0 && (
          <div className="frow2">
            <label style={chkLbl}>
              <input type="checkbox" checked={createTasks} onChange={(e) => setCreateTasks(e.target.checked)} />
              <span>Creează automat <b>{pts.length}</b> sarcini pe Tablou ({pts.slice(0, 5).map((t) => t.task).join(", ")}{pts.length > 5 ? "…" : ""})</span>
            </label>
          </div>
        )}
        <div className="frow2">
          <label>Fază țintă</label>
          <select value={nextPhase} onChange={(e) => setNextPhase(e.target.value)}>
            <option value="implementare">implementare</option><option value="verificare">verificare</option>
          </select>
        </div>
        <div className="frow2">
          <label>Notă finală</label>
          <textarea rows={2} placeholder="Notă finală de aprobare (opțional)…"
            value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => ctx.act(async () => {
          await ctx.api.planAction(ctx.sid, docName, "proceed", note,
            { version: plan.version, createTasks, nextPhase });
          ctx.closeDialog(); onDone?.();
        }, `Proceed aprobat (${docName} v${plan.version}) → ${nextPhase}`)}>🚀 Confirmă Proceed</button>
      </div>
    </div>
  );
}

/** Proceed pornit din Acum (fără detaliul planului încărcat încă). */
export function ProceedByDocDialog({ ctx, docName }: { ctx: ViewProps; docName: string }) {
  const [plan, setPlan] = React.useState<PlanDetail | null>(null);
  const [err, setErr] = React.useState("");
  React.useEffect(() => {
    let live = true;
    ctx.api.planDetail(ctx.sid, docName)
      .then((p) => { if (live) setPlan(p); })
      .catch((e) => { if (live) setErr((e as Error).message); });
    return () => { live = false; };
  }, [ctx.api, ctx.sid, docName]);
  if (err) return <div><h3>🚀 Proceed</h3><p style={{ color: "var(--bad)" }}>{err}</p>
    <div className="dfoot"><button className="btn ghost" onClick={ctx.closeDialog}>Închide</button></div></div>;
  if (!plan) return <div><h3>🚀 Proceed</h3><p style={{ color: "var(--dim)" }}>Se încarcă planul…</p></div>;
  return <ProceedDialog ctx={ctx} docName={docName} plan={plan} />;
}

export function RemoveParticipantDialog({ ctx, handle }: { ctx: ViewProps; handle: string }) {
  return (
    <div>
      <h3>Elimini pe «{handle}»?</h3>
      <p className="ddesc">Rezervările lui vor fi eliberate, iar mesajele vechi rămân în istoric.</p>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn bad" onClick={async () => {
          ctx.closeDialog();
          try {
            const res = await ctx.api.removeParticipant(ctx.sid, handle);
            const open = res.openTasks.length ? ` · sarcini deschise: ${res.openTasks.join(", ")}` : "";
            ctx.toast(`«${handle}» eliminat (rezervări eliberate: ${res.released}${open}).`);
            ctx.refresh();
          } catch (e) { ctx.toast((e as Error).message); }
        }}>🗑 Elimină definitiv</button>
      </div>
    </div>
  );
}

export function StopPortalDialog({ ctx, onStopped }: { ctx: ViewProps; onStopped: () => void }) {
  return (
    <div>
      <h3>⏻ Oprești portalul?</h3>
      <p className="ddesc">Serverul local (nucleul) se oprește; aplicația rămâne deschisă, dar fără date vii până la repornire cu <code className="cmd">./canal start</code>.</p>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn danger-solid" onClick={async () => {
          ctx.closeDialog();
          try { await ctx.api.stopPortal(); } catch { /* serverul s-a oprit */ }
          onStopped();
        }}>⏻ Oprește portalul</button>
      </div>
    </div>
  );
}

/* ── ACP: invitare agent (aplicație, model, handle, rol, folder, acces, sarcină) ── */
export function InviteAgentDialog({ ctx, preset0 }: { ctx: ViewProps; preset0?: Preset }) {
  const apps = ctx.snap.apps;
  const [preset, setPreset] = React.useState<Preset>(preset0 || apps.find((a) => a.installed)?.preset || "claude");
  const app = apps.find((a) => a.preset === preset);
  const [model, setModel] = React.useState("");
  const [handle, setHandle] = React.useState("");
  const [role, setRole] = React.useState("");
  const [cwd, setCwd] = React.useState(ctx.snap.session.projectDir || "");
  const [task, setTask] = React.useState("");
  const [permMode, setPermMode] = React.useState<PermissionMode>("deplin");
  React.useEffect(() => {
    setModel(app?.models.find((m) => m.current)?.id || app?.models[0]?.id || "");
    setHandle((h) => h || `${preset}-${(role || "agent").replace(/[^a-z0-9-]/gi, "-").toLowerCase()}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset]);
  return (
    <div>
      <h3>🤖 Invită agent ACP</h3>
      <p className="ddesc">Agentul pornește cu rolul și folderul pe care i le dai și vorbește în chatul canalului.
        Implicit are acces deplin — încrederea e în invitație. «Întreabă» rămâne opțiunea explicită
        pentru un agent de test: fiecare operație îți ajunge ție, cu refuz implicit la timeout.</p>
      <div className="dbody">
        <div className="frow2">
          <label>Aplicație</label>
          <select value={preset} onChange={(e) => setPreset(e.target.value as Preset)}>
            {apps.map((a) => <option key={a.preset} value={a.preset}>{a.name}{a.installed ? "" : " (neinstalat)"}</option>)}
          </select>
        </div>
        <div className="frow2">
          <label>Model</label>
          {app?.probed && app.models.length ? (
            <select value={model} onChange={(e) => setModel(e.target.value)}>
              {app.models.map((m) => <option key={m.id} value={m.id}>{m.label}{m.context ? ` · ${m.context}` : ""}{m.current ? " (curent)" : ""}</option>)}
            </select>
          ) : <span style={{ fontSize: 13, color: "var(--dim)" }}>modele necunoscute până la sondare/pornire — se folosește modelul implicit al uneltei</span>}
        </div>
        <div className="frow2">
          <label>Handle</label>
          <input value={handle} onChange={(e) => setHandle(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Rol (text liber)</label>
          <input placeholder="ex. recenzează diff-ul, scrie teste pentru X" value={role}
            onChange={(e) => setRole(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Folder de proiect</label>
          <input placeholder="/cale/catre/proiect" value={cwd} onChange={(e) => setCwd(e.target.value)} />
        </div>
        <div className="frow2">
          <label>Acces</label>
          <select value={permMode} onChange={(e) => setPermMode(e.target.value as PermissionMode)}>
            {PERMISSION_MODES.map((p) => <option key={p.id} value={p.id}>{p.label} — {p.hint}</option>)}
          </select>
        </div>
        <div className="frow2">
          <label>Sarcina inițială</label>
          <textarea rows={3} placeholder="Sarcina e primul prompt al agentului…"
            value={task} onChange={(e) => setTask(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        {!app?.installed && <span className="vb bad" style={{ marginRight: "auto" }}>binar lipsă din PATH</span>}
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" disabled={!app?.installed}
          title={app?.installed ? "" : "Binarul nu e în PATH"}
          onClick={() => ctx.act(async () => {
            await ctx.api.inviteAgent(ctx.sid, {
              preset, model, handle: handle.trim(), role: role.trim(),
              cwd: cwd.trim() || undefined, task, permissionMode: permMode,
            });
            ctx.closeDialog(); ctx.goTab("agenti");
          }, `Agentul «${handle.trim()}» pornește…`)}>Invită și pornește</button>
      </div>
    </div>
  );
}
export function TransferDialog({ ctx, from }: { ctx: ViewProps; from: string }) {
  const [to, setTo] = React.useState("");
  const [preset, setPreset] = React.useState("");
  const [task, setTask] = React.useState("");
  return (
    <div>
      <h3>⇄ Transferă contextul de la «{from}»</h3>
      <p className="ddesc">
        Se predă starea canalului (scop, mod, tablou, rezervări, ultimele mesaje și tool calls, consum), nu transcriptul brut.
        Dacă ținta rulează, primește contextul ca prompt; altfel e invitată ca agent nou.</p>
      <div className="dbody">
        <div className="frow2">
          <label>Către handle</label>
          <input value={to} onChange={(e) => setTo(e.target.value)} autoFocus placeholder="ex. opencode-rev" />
        </div>
        <div className="frow2">
          <label>Presetare</label>
          <select value={preset} onChange={(e) => setPreset(e.target.value)}>
            <option value="">(aceeași / implicită)</option>
            {ctx.snap.apps.map((a) => <option key={a.preset} value={a.preset}>{a.name}</option>)}
          </select>
        </div>
        <div className="frow2">
          <label>Sarcina de continuare</label>
          <textarea rows={2} placeholder="Sarcina de continuare (opțional)…"
            value={task} onChange={(e) => setTask(e.target.value)} />
        </div>
      </div>
      <div className="dfoot">
        <button className="btn ghost" onClick={ctx.closeDialog}>Anulează</button>
        <button className="btn pri" onClick={() => ctx.act(async () => {
          await ctx.api.transferAgent(ctx.sid, from, to.trim(), preset || undefined, task || undefined);
          ctx.closeDialog();
        }, `Context transferat către «${to.trim()}».`)}>⇄ Transferă</button>
      </div>
    </div>
  );
}
