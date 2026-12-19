#!/usr/bin/env python3
"""Module Next Level pentru canal-agenti (Python 3 stdlib, fara dependente):
- Memorie persistenta de proiect intre sesiuni (`Decizii & Capcane`)
- Acorduri explicite pentru operatii ireversibile (`REGULI §7`)
- Watchdog read-only `git status --porcelain` vs rezervări
- Semafor de calitate `Definition of Done` pentru închiderea lotului/sesiunii
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import canal_core as core  # noqa: E402

MEMORY_KINDS = ("decizie", "capcana", "minoritate", "preferinta")
ACTION_KINDS = ("commit", "push", "stergere", "migrare", "extern", "altele")

NEXT_SCHEMA = """
CREATE TABLE IF NOT EXISTS project_memory(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL DEFAULT 'decizie',
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  author TEXT NOT NULL,
  source_session TEXT,
  source_msg INTEGER,
  project_dir TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session TEXT NOT NULL,
  requester TEXT NOT NULL,
  action_kind TEXT NOT NULL,
  scope TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'in_asteptare',
  decided_by TEXT,
  decided_at TEXT,
  note TEXT,
  ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_approvals_session ON approvals(session, status);
"""


def ensure_schema(c):
    """Creeaza tabelele `project_memory` si `approvals` daca lipsesc si migreaza coloanele noi."""
    core.ensure_schema_sigur(c, NEXT_SCHEMA, ("project_memory", "approvals"))
    for tabel in ("project_memory", "sessions"):
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({tabel})")}
        if cols and "project_dir" not in cols:
            if c.in_transaction:
                raise core.CanalError("migrarea coloanei project_dir cere o conexiune fără tranzacție deschisă")
            c.execute(f"ALTER TABLE {tabel} ADD COLUMN project_dir TEXT NOT NULL DEFAULT ''")


def session_project_dir(c, sid=None):
    """Returneaza folderul de proiect asociat sesiunii (sau `core.ROOT` implicit)."""
    if sid:
        s = core.get_session(c, sid)
        if "project_dir" in s.keys() and s["project_dir"]:
            return os.path.abspath(s["project_dir"])
    return os.path.abspath(core.ROOT)


def _norm_mem_project(c, project_dir=None, sid=None):
    p = (project_dir or "").strip()
    if p == "*global*":
        return "*global*"
    if p:
        return os.path.abspath(os.path.expanduser(p))
    return session_project_dir(c, sid)


def list_known_projects(c):
    """Returneaza lista distincta de foldere de proiect cunoscute in baza."""
    ensure_schema(c)
    out = [os.path.abspath(core.ROOT)]
    seen = {out[0]}
    for sql in (
        "SELECT DISTINCT project_dir FROM sessions WHERE project_dir<>''",
        "SELECT DISTINCT project_dir FROM project_memory WHERE project_dir NOT IN ('','*global*')",
    ):
        for r in c.execute(sql):
            p = os.path.abspath(r[0])
            if p not in seen:
                seen.add(p)
                out.append(p)
    return out


def _row_dict(r):
    return {k: r[k] for k in r.keys()}


# ── A. Memorie persistenta de proiect (Decizii & Capcane) ──
def add_memory(c, kind, title, text, author="owner", source_session=None, source_msg=None, project_dir=None):
    ensure_schema(c)
    k = (kind or "decizie").strip().lower()
    if k not in MEMORY_KINDS:
        raise core.CanalError(f"tip memorie invalid: {kind!r} ({' | '.join(MEMORY_KINDS)})")
    title = (title or "").strip()[:160]
    text = (text or "").strip()
    if not title or not text:
        raise core.CanalError("memoria are nevoie de titlu și text")
    pdir = _norm_mem_project(c, project_dir=project_dir, sid=source_session)
    ts = core.now()
    cur = c.execute(
        "INSERT INTO project_memory(kind,title,text,author,source_session,source_msg,project_dir,ts) VALUES(?,?,?,?,?,?,?,?)",
        (k, title, text, (author or "owner").strip(), source_session, source_msg, pdir, ts)
    )
    core.bump(c)
    return _row_dict(c.execute("SELECT * FROM project_memory WHERE id=?", (int(cur.lastrowid),)).fetchone())


def list_memory(c, kind=None, project_dir=None, sid=None, all_projects=False):
    ensure_schema(c)
    clauses, params = [], []
    if kind:
        clauses.append("kind=?")
        params.append(kind)
    if not all_projects:
        proj = _norm_mem_project(c, project_dir=project_dir, sid=sid)
        if proj == os.path.abspath(core.ROOT):
            clauses.append("(project_dir=? OR project_dir='' OR project_dir='*global*')")
            params.append(proj)
        else:
            clauses.append("(project_dir=? OR project_dir='*global*')")
            params.append(proj)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = c.execute(f"SELECT * FROM project_memory {where} ORDER BY id DESC", params).fetchall()
    return [_row_dict(r) for r in rows]


def delete_memory(c, mem_id, author="owner"):
    ensure_schema(c)
    r = c.execute("SELECT * FROM project_memory WHERE id=?", (int(mem_id),)).fetchone()
    if not r:
        raise core.CanalError(f"intrarea de memorie #{mem_id} nu există")
    if author != "owner" and r["author"] != author:
        raise core.CanalError("doar owner-ul sau autorul poate șterge această intrare")
    c.execute("DELETE FROM project_memory WHERE id=?", (int(mem_id),))
    core.bump(c)
    return True


def promote_message_to_memory(c, sid, msg_n, kind="decizie", title=None, author="owner"):
    core.get_session(c, sid)
    m = c.execute("SELECT * FROM messages WHERE session=? AND n=?", (sid, int(msg_n))).fetchone()
    if not m:
        raise core.CanalError(f"mesajul #{msg_n} nu există în sesiunea {sid}")
    text = m["text"].strip()
    first_line = text.splitlines()[0].strip("#*`> ") if text else f"Decizie #{msg_n}"
    ttl = (title or "").strip() or first_line[:120]
    return add_memory(c, kind, ttl, text, author=author, source_session=sid, source_msg=int(msg_n),
                      project_dir=session_project_dir(c, sid))


def add_decision_memory(c, title, decizie, motiv="", raport_minoritar="", author="owner",
                        source_session=None, project_dir=None):
    """Decizia se memorează cu motivul și cu raportul minoritar, nu doar cu concluzia.
    Peste luni, motivul contează mai mult decât concluzia; dezacordul rămâne în arhivă."""
    text = (decizie or "").strip()
    if not text:
        raise core.CanalError("decizia are nevoie de text")
    if (motiv or "").strip():
        text += f"\nMotiv: {motiv.strip()}"
    if (raport_minoritar or "").strip():
        text += f"\nRaport minoritar: {raport_minoritar.strip()}"
    return add_memory(c, "decizie", title, text, author=author,
                      source_session=source_session, project_dir=project_dir)


# ── B. Acorduri explicite (REGULI §7) ──
def request_approval(c, sid, requester, action_kind, scope, reason="", options=None):
    core.get_session(c, sid)
    ensure_schema(c)
    requester = core._actor(c, sid, requester)
    ak = (action_kind or "altele").strip().lower()
    if ak not in ACTION_KINDS:
        raise core.CanalError(f"tip acord invalid: {action_kind!r} ({' | '.join(ACTION_KINDS)})")
    scope = (scope or "").strip()[:300]
    if not scope:
        raise core.CanalError("acordul are nevoie de scope exact (ex. fișiere / branch / comandă)")
    opts = [o.strip() for o in (options.split("|") if isinstance(options, str) else (options or [])) if (o or "").strip()]
    reason_txt = (reason or "").strip()[:500]
    if opts:
        opts_fmt = " | ".join(f"[{i+1}] {o}" for i, o in enumerate(opts[:4]))
        reason_txt = (reason_txt + "\nOpțiuni: " + opts_fmt).strip() if reason_txt else ("Opțiuni: " + opts_fmt)
    reason = reason_txt[:600]
    ts = core.now()
    cur = c.execute(
        "INSERT INTO approvals(session,requester,action_kind,scope,reason,status,ts) VALUES(?,?,?,?,?,?,?)",
        (sid, requester, ak, scope, reason, "in_asteptare", ts)
    )
    aid = int(cur.lastrowid)
    core.bump(c)
    opt_lines = ("\n" + "\n".join(f"- **{i+1}.** {o}" for i, o in enumerate(opts[:4]))) if opts else ""
    try:
        core.post(
        c, sid, requester,
        f"🔐 Cerere acord explicit **#{aid}** (`{ak}`) pe `{scope}`" + (f": {reason_txt.splitlines()[0]}" if (reason_txt and not reason_txt.startswith('Opțiuni:')) else "") + opt_lines,
        catre="owner", tip="întrebare", sistem=True
        )
    except core.CanalError:
        pass  # cererea e înregistrată; anunțul eșuat nu o raportează ca eșec (A2)
    return _row_dict(c.execute("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone())


def decide_approval(c, sid, approval_id, author="owner", approve=True, note=""):
    core.get_session(c, sid)
    ensure_schema(c)
    st = "aprobat" if approve else "refuzat"
    ts = core.now()
    note_clean = (note or "").strip() or None
    with core._tx(c):
        author = core._actor(c, sid, author)
        if author != "owner":
            raise core.CanalError("doar owner-ul poate aproba sau refuza un acord")
        row = c.execute("SELECT * FROM approvals WHERE session=? AND id=?", (sid, int(approval_id))).fetchone()
        if not row:
            raise core.CanalError(f"acordul #{approval_id} nu există în această sesiune")
        if row["status"] != "in_asteptare":
            raise core.CanalError(f"acordul #{approval_id} este deja {row['status']}")
        c.execute(
            "UPDATE approvals SET status=?, decided_by=?, decided_at=?, note=? WHERE id=?",
            (st, "owner", ts, note_clean, row["id"])
        )
        core.bump(c)
    try:
        core.post(
            c, sid, "owner",
            f"{'✅ Acord APROBAT' if approve else '⛔ Acord REFUZAT'} **#{row['id']}** (`{row['action_kind']}` pe `{row['scope']}`)"
            + (f" — {note_clean}" if note_clean else ""),
            catre=row["requester"], tip="decizie", sistem=True
        )
    except core.CanalError:
        pass  # decizia e comisă; solicitantul eliminat între timp nu o anulează (A2)
    return _row_dict(c.execute("SELECT * FROM approvals WHERE id=?", (row["id"],)).fetchone())


def list_approvals(c, sid, only_pending=False):
    core.get_session(c, sid)
    ensure_schema(c)
    if only_pending:
        rows = c.execute(
            "SELECT * FROM approvals WHERE session=? AND status='in_asteptare' ORDER BY id DESC", (sid,)
        ).fetchall()
    else:
        rows = c.execute("SELECT * FROM approvals WHERE session=? ORDER BY id DESC LIMIT 40", (sid,)).fetchall()
    return [_row_dict(r) for r in rows]


# ── C. Watchdog read-only git status vs rezervari ──
def watchdog_dirty_files(c, sid, root=None):
    """Compara fisierele modificate pe disc (`git status --porcelain`) cu rezervarile active."""
    core.get_session(c, sid)
    root = root or session_project_dir(c, sid)
    resv = core.reservations(c, sid)
    reserved_map = {os.path.normpath(r["path"]).replace("\\", "/"): r["handle"] for r in resv}
    if not os.path.isdir(os.path.join(root, ".git")):
        return {"git": False, "dirty_files": [], "unreserved_dirty": [], "reserved_map": reserved_map}
    try:
        proc = subprocess.run(
            ["git", "-C", root, "status", "--porcelain", "-uall"],
            capture_output=True, text=True, timeout=3, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return {"git": False, "dirty_files": [], "unreserved_dirty": [], "reserved_map": reserved_map}
    if proc.returncode != 0:
        return {"git": False, "dirty_files": [], "unreserved_dirty": [], "reserved_map": reserved_map}

    dirty = []
    unreserved = []
    for raw in proc.stdout.splitlines():
        if len(raw) < 4:
            continue
        code = raw[:2]
        path_part = raw[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        path_part = path_part.strip('"')
        norm = os.path.normpath(path_part).replace("\\", "/")
        if norm.startswith("data/") or "/__pycache__/" in norm or norm.startswith("__pycache__/"):
            continue
        owner_h = reserved_map.get(norm)
        entry = {"path": norm, "git_status": code.strip() or code, "reserved_by": owner_h}
        dirty.append(entry)
        if not owner_h:
            unreserved.append(entry)
    return {"git": True, "dirty_files": dirty, "unreserved_dirty": unreserved, "reserved_map": reserved_map}


# ── D. Semafor Definition of Done ──
def definition_of_done(c, sid, root=None):
    core.get_session(c, sid)
    ensure_schema(c)
    tasks, reviews = core.derive(core.board_events(c, sid))
    resv = core.reservations(c, sid)
    runs = core.list_runs(c, sid, limit=5)
    pending_ap = list_approvals(c, sid, only_pending=True)
    wd = watchdog_dirty_files(c, sid, root=root)

    blk = [t["task"] for t in tasks if t["stare"] == "blocaj"]
    hard_rev = []
    for r in reviews:
        if r["verdict"] != "de_corectat" or r["de"] == "owner":
            continue
        fixed = r.get("task") and any(
            o["task"] == r["task"] and o["n"] > r["n"] and o["verdict"] == "ok" for o in reviews
        )
        if not fixed:
            hard_rev.append(r.get("task") or r.get("despre"))

    last_run = runs[0] if runs else None
    last_run_ok = True if not last_run else (last_run.get("ts_end") is not None and last_run.get("exit") == 0)

    checks = [
        {"key": "blocked_tasks", "label": "0 sarcini blocate", "ok": len(blk) == 0, "count": len(blk)},
        {"key": "hard_reviews", "label": "0 recenzii de_corectat nerezolvate", "ok": len(hard_rev) == 0, "count": len(hard_rev)},
        {"key": "open_reservations", "label": "0 rezervări uitate deschise", "ok": len(resv) == 0, "count": len(resv)},
        {"key": "pending_approvals", "label": "0 acorduri în așteptare", "ok": len(pending_ap) == 0, "count": len(pending_ap)},
        {"key": "last_run", "label": "Ultima rulare teste OK", "ok": last_run_ok,
         "detail": (f"exit {last_run.get('exit')}" if last_run and last_run.get("ts_end") else ("rulează" if last_run else "fără rulări"))},
        {"key": "unreserved_dirty", "label": "0 fișiere modificate fără rezervare", "ok": len(wd["unreserved_dirty"]) == 0, "count": len(wd["unreserved_dirty"])},
    ]
    ready = all(ch["ok"] for ch in checks)
    return {
        "ready": ready,
        "checks": checks,
        "unreserved_dirty": wd["unreserved_dirty"],
        "dirty_count": len(wd["dirty_files"]),
    }


# ── E. Team Playbooks, Roluri structurate, Skills & Integrari (Setari) ──
TEAM_PLAYBOOKS = {
    "implementare": {
        "label": "Implementare paralelă",
        "phase": "implementare",
        "desc": "Rezervări stricte pe fișiere, poartă serială la teste și recenzii încrucișate.",
        "rule_hint": "",
    },
    "planificare": {
        "label": "Planificare & Arhitectură (Proceed Gate)",
        "phase": "planificare",
        "desc": "Codul este blocat până când owner-ul aprobă planul cu 🚀 Proceed.",
        "rule_hint": "## Mod sesiune: Planificare\n- Redactați și depuneți planul (`canal plan depune`); editarea codului e blocată până la `🚀 Proceed`.",
    },
    "brainstorming": {
        "label": "Brainstorming fără cod",
        "phase": "analiza",
        "desc": "Doar analiză, idei, provocări și propuneri. Fără modificări de fișiere de cod.",
        "rule_hint": "## Mod sesiune: Brainstorming fără cod\n- Nu se rezervă și nu se editează fișiere de cod.\n- Fiecare agent aduce propuneri concrete și provoacă ipotezele celorlalți.\n- Dacă `consilier-web` este activ în sesiune, folosește-l pentru a doua opinie / provocarea ideilor menționând `@consilier-web`, incluzând contextul în mesaj (nu vede fișierele locale).",
    },
    "triage": {
        "label": "Audit & Triage bug",
        "phase": "analiza",
        "desc": "Împărțire pe zone disjuncte (`canal-triage`), citire read-only și dovezi reproductibile.",
        "rule_hint": "## Mod sesiune: Audit & Triage\n- Împărțiți zonele în canal înainte de citire (skill `canal-triage`).\n- Raportați strict confirmat/infirmat cu `fișier:linie` și comandă reproductibilă.",
    },
}

ROLE_PRESETS = {
    "Arhitect": "Arhitect — propune interfețe, împărțirea pe fișiere/module și scrie planul; nu editează cod fără acord",
    "Implementator": "Implementator — scrie cod și teste pe fișierele rezervate; nu declară «facut» fără probă",
    "Critic": "Critic / Devil's Advocate — caută bug-uri, edge-case-uri și asumpții false; pune obiecții / de_corectat",
    "Verifier": "Verifier / QA — rulează testele nefiltrate prin poarta serială și probează end-to-end",
    "Integrator": "Integrator — verifică compatibilitatea backend ↔ frontend, contractele API/UI, predările și regresiile înainte de închiderea lotului; nu adaugă funcționalități noi",
}

_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,40}$")


def apply_playbook(c, sid, playbook_key):
    s = core.get_session(c, sid)
    key = (playbook_key or "").strip().lower()
    if key not in TEAM_PLAYBOOKS:
        raise core.CanalError(f"playbook invalid: {playbook_key!r} ({' | '.join(TEAM_PLAYBOOKS)})")
    pb = TEAM_PLAYBOOKS[key]
    c.execute("UPDATE sessions SET phase=? WHERE id=?", (pb["phase"], sid))
    hint = (pb.get("rule_hint") or "").strip()
    if hint:
        cur_rules = (s["rules"] or "").strip()
        if hint not in cur_rules:
            new_rules = (cur_rules + "\n\n" + hint).strip() if cur_rules else hint
            c.execute("UPDATE sessions SET rules=? WHERE id=?", (new_rules, sid))
    core.bump(c)
    return {"playbook": key, "phase": pb["phase"], "label": pb["label"]}


def _parse_skill_meta(raw):
    name, desc = "", ""
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            for ln in parts[1].splitlines():
                if ln.startswith("name:"):
                    name = ln.split(":", 1)[1].strip().strip("\"'")
                elif ln.startswith("description:"):
                    desc = ln.split(":", 1)[1].strip().strip("\"'")
    return name, desc


def list_skills(root=None):
    root = root or core.ROOT
    sdir = os.path.join(root, ".agents", "skills")
    if not os.path.isdir(sdir):
        return []
    out = []
    for entry in sorted(os.listdir(sdir)):
        fp = os.path.join(sdir, entry, "SKILL.md")
        if not os.path.isfile(fp):
            continue
        with open(fp, encoding="utf-8", errors="replace") as f:
            raw = f.read()
        nm, desc = _parse_skill_meta(raw)
        out.append({
            "id": entry,
            "name": nm or entry,
            "description": desc,
            "path": os.path.relpath(fp, root),
            "lines": raw.count("\n") + (1 if raw else 0),
            "size": len(raw.encode("utf-8")),
            "content": raw,
        })
    return out


def save_skill(name, content, root=None):
    root = root or core.ROOT
    name = (name or "").strip()
    if not _SKILL_NAME_RE.match(name):
        raise core.CanalError(f"nume skill invalid: {name!r}")
    sdir = os.path.join(root, ".agents", "skills", name)
    fp = os.path.join(sdir, "SKILL.md")
    os.makedirs(sdir, exist_ok=True)
    text = (content or "").rstrip() + "\n"
    core.scrie_atomic(fp, text, backup=True, pastreaza_mod=True)
    return {"id": name, "path": os.path.relpath(fp, root), "size": len(text.encode("utf-8"))}


def client_integrations_status(root=None):
    root = root or core.ROOT
    checks = [
        ("Antigravity Hooks", ".agents/hooks.json", "SessionStart, PreToolUse, Stop"),
        ("Hook Guard Script", ".agents/hooks/check_rezerva.sh", "PreToolUse edit/write shim"),
        ("ZCode Config", ".zcode/config.json", "Hooks + MCP canal-agenti"),
        ("Claude Code Hooks", ".claude/settings.json", "Hooks SessionStart/PreToolUse/Stop"),
        ("Claude Code MCP", ".mcp.json", "Server stdio lib/canal_mcp.py"),
    ]
    out = []
    for label, relp, desc in checks:
        fp = os.path.join(root, relp)
        out.append({"label": label, "path": relp, "desc": desc, "configured": os.path.isfile(fp)})
    return out
