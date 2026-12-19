"""Nucleul portalului de comunicare între agenți (Python 3 stdlib, fără dependențe).

Totul trăiește într-o bază SQLite locală (WAL): sesiuni persistente, participanți, mesaje, tablou
(sarcini + recenzii) și rezervări de fișiere. CLI-ul (`canal`) și serverul HTTP folosesc EXACT aceste funcții.
Mesajele și evenimentele sunt append-only (nu se editează; se răspunde cu un mesaj nou).
"""
import contextlib
import datetime
import fnmatch
import shlex
import tempfile
import json
import os
import re
import shutil
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# O singură bază de date pentru tot: aplicația nativă, CLI-ul, MCP-ul, hook-urile și serverul.
# Implicit e folderul de date al aplicației Tauri (identifier local.canal.agenti), ca toate
# componentele să împartă aceeași bază indiferent de proiectul în care rulează agentul.
# CANAL_DATA suprascrie explicit (teste, instanțe izolate).
APP_ID = "local.canal.agenti"
APP_DATA = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                        APP_ID, "data")
DATA = os.environ.get("CANAL_DATA") or APP_DATA

TIPURI = ("propunere", "întrebare", "decizie", "info", "blocaj")
# aliasuri ASCII, fără diacritice (D2): tipul și destinatarul se normalizează la forma canonică
TIP_ALIASES = {"intrebare": "întrebare", "propunere": "propunere", "decizie": "decizie", "info": "info", "blocaj": "blocaj"}
CATRE_TOȚI = "toți"
CATRE_ALIASES = {"toti": CATRE_TOȚI, "toți": CATRE_TOȚI}
STARI = ("preluata", "in_lucru", "asteapta_descoperire", "facut", "blocaj", "reluat", "abandonat")
VERDICTE = {"ok": "ok", "obiectii": "obiecții", "obiecții": "obiecții", "de_corectat": "de_corectat"}
HANDLE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,40}$")
TASK_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,48}$")
SLUG_RE = re.compile(r"[^a-z0-9]+")
CULORI = ["#7aa2f7", "#9ece6a", "#bb9af7", "#73daca", "#e0af68", "#f7768e", "#7dcfff", "#c0caf5"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', rules TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, closed_at TEXT);
CREATE TABLE IF NOT EXISTS participants(
  session TEXT NOT NULL, handle TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'agent', role TEXT NOT NULL DEFAULT '',
  color TEXT NOT NULL DEFAULT '', joined_at TEXT NOT NULL, last_seen TEXT,
  PRIMARY KEY(session, handle));
CREATE TABLE IF NOT EXISTS messages(
  pk INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, n INTEGER NOT NULL, ts TEXT NOT NULL,
  de TEXT NOT NULL, catre TEXT NOT NULL, tip TEXT NOT NULL, raspuns_la INTEGER, text TEXT NOT NULL,
  UNIQUE(session, n));
CREATE TABLE IF NOT EXISTS board(
  pk INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, n INTEGER NOT NULL, ts TEXT NOT NULL,
  tip TEXT NOT NULL, data TEXT NOT NULL, UNIQUE(session, n));
CREATE TABLE IF NOT EXISTS reservations(
  session TEXT NOT NULL, path TEXT NOT NULL, handle TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL,
  PRIMARY KEY(session, path));
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS message_deliveries(
  session TEXT NOT NULL, message_n INTEGER NOT NULL, handle TEXT NOT NULL,
  status TEXT NOT NULL, detalii TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL,
  actualizat TEXT NOT NULL, PRIMARY KEY(session, message_n, handle));
CREATE TABLE IF NOT EXISTS runs(
  pk INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, de TEXT NOT NULL, nume TEXT NOT NULL,
  cmd TEXT NOT NULL, ts_start TEXT NOT NULL, ts_end TEXT, exit INTEGER, durata REAL);
"""

# migrare ad-hoc: coloane adăugate după prima versiune (nu ștergem bazele existente)
MIGRATIONS = [
    ("participants", "last_read_n", "INTEGER NOT NULL DEFAULT 0"),
    ("participants", "last_board_n", "INTEGER NOT NULL DEFAULT 0"),
    ("participants", "status", "TEXT NOT NULL DEFAULT 'activ'"),
    ("sessions", "phase", "TEXT NOT NULL DEFAULT 'implementare'"),
    ("sessions", "project_dir", "TEXT NOT NULL DEFAULT ''"),
    ("runs", "pid", "INTEGER"),
    ("runs", "ppid", "INTEGER"),  # pid-ul învelișului (canal serial): rularea nu e «întreruptă» cât încă trăiește el
    # rafinări 19 dec 2026: idempotență la postare + mesaje de sistem (nu trezesc agenții ACP)
    ("messages", "idempotency_key", "TEXT"),
    ("messages", "sistem", "INTEGER NOT NULL DEFAULT 0"),
]

# cod de ieșire al unei rulări ale cărei proces a dispărut fără să raporteze unul (poarta s-a prăbușit);
# subprocess nu-l folosește niciodată: el dă 0..255, sau -semnal când procesul e ucis de un semnal
EXIT_INTRERUPT = -1


class CanalError(ValueError):
    """Eroare de validare/utilizare — mesajul e pentru om."""


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def connect(path=None):
    os.makedirs(DATA, exist_ok=True)
    # CANAL_DB: baza explicită (supervizorul ACP și serverul MCP injectat trebuie să deschidă
    # exact baza procesului care i-a pornit, nu implicitul din DATA)
    c = sqlite3.connect(path or os.environ.get("CANAL_DB") or os.path.join(DATA, "canal.db"),
                        timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript(SCHEMA)
    for table, col, decl in MIGRATIONS:
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            try:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            except sqlite3.OperationalError as e:
                # cursă între procese (server, hook-uri, agenți activi): alt proces a adăugat coloana între
                # verificarea PRAGMA și ALTER-ul nostru — e exact ce voiam, continuăm
                if "duplicate column name" not in str(e):
                    raise
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_idempotency "
              "ON messages(session, de, idempotency_key) "
              "WHERE idempotency_key IS NOT NULL AND idempotency_key<>''")
    return c


_tx_counter = [0]


@contextlib.contextmanager
def _tx(c):
    """Tranzacție BEGIN IMMEDIATE; imbricată, SAVEPOINT: o excepție prinsă de
    apelator nu lasă scrierile parțiale ale blocului interior în tranzacția
    externă (înainte era no-op la imbricare)."""
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")
        try:
            yield
            if c.in_transaction:
                c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
    else:
        _tx_counter[0] += 1
        sp = f"canal_sp_{_tx_counter[0]}"
        c.execute(f"SAVEPOINT {sp}")
        try:
            yield
            c.execute(f"RELEASE {sp}")
        except BaseException:
            if c.in_transaction:
                c.execute(f"ROLLBACK TO {sp}")
                c.execute(f"RELEASE {sp}")
            raise


# ───────────────────────── contor de versiune (D9) ─────────────────────────
# O singură valoare monotonică pe bază, mărită în aceeași tranzacție cu orice scriere.
# /api/state și wait_new o compară: orice schimbare (mesaje, tablou, rezervări, participanți,
# reguli, sesiuni) se vede din prima, inclusiv cele pe care counts() nu le-ar vedea.
def version(c):
    r = c.execute("SELECT value FROM meta WHERE key='version'").fetchone()
    return int(r["value"]) if r else 0


def ensure_schema_sigur(c, schema, tabele):
    """executescript face COMMIT implicit în sqlite3: apelat în mijlocul unei
    tranzacții explicite ar comite scrieri pe jumătate (A5). În tranzacție
    verificăm doar că tabelele există deja; altfel eroare clară, nu commit tăcut."""
    if c.in_transaction:
        lipsa = [t for t in tabele if not c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()]
        if lipsa:
            raise CanalError(
                "schema nu e inițializată (" + ", ".join(lipsa) + ") și suntem într-o "
                "tranzacție — inițializează schema înainte de BEGIN (ensure_schema ar "
                "face COMMIT implicit peste scrierile în curs)")
        return
    c.executescript(schema)


def bump(c):
    c.execute("INSERT INTO meta(key,value) VALUES('version','1') ON CONFLICT(key) DO UPDATE SET value=CAST(value+1 AS TEXT)")


def norm_tip(tip):
    t = (tip or "").strip()
    t = TIP_ALIASES.get(t.lower(), t)
    if t not in TIPURI:
        raise CanalError(f"tip invalid: {tip!r} ({' | '.join(TIPURI)})")
    return t


def norm_catre(catre, c, sid):
    t = (catre or CATRE_TOȚI).strip()
    t = CATRE_ALIASES.get(t.lower(), t)
    if t != CATRE_TOȚI:
        # fără destinatari-fantome: cineva trebuie să fie participant (E7) — și activ: un mesaj către un
        # eliminat ar pleca „cu succes” spre un handle care nu mai poate fi trezit niciodată
        r = c.execute("SELECT status FROM participants WHERE session=? AND handle=?", (sid, t)).fetchone()
        if not r:
            raise CanalError(f"destinatarul «{t}» nu e participant în această sesiune (vezi: canal participanti)")
        if r["status"] == "eliminat":
            raise CanalError(f"destinatarul «{t}» e eliminat din sesiune — alege alt destinatar sau «toți»")
    return t


def default_rules():
    p = os.path.join(ROOT, "REGULI.md")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ───────────────────────── sesiuni ─────────────────────────
def slug(name):
    s = SLUG_RE.sub("-", name.lower().strip()).strip("-")
    return s[:40] or "sesiune"


def _norm_project_dir(project_dir):
    p = (project_dir or "").strip()
    if not p:
        return ""
    ap = os.path.abspath(os.path.expanduser(p))
    if not os.path.isdir(ap):
        raise CanalError(f"folderul de proiect nu există: {p!r}")
    return ap


def new_session(c, name, goal="", rules=None, sid=None, project_dir=""):
    name = (name or "").strip()
    if not name:
        raise CanalError("sesiunea are nevoie de un nume")
    if sid is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", sid or ""):
        raise CanalError(f"id de sesiune invalid: {sid!r} (litere, cifre, . _ - ; fără căi)")
    pdir = _norm_project_dir(project_dir)
    sid = sid or slug(name)
    base, i = sid, 2
    while c.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
        sid, i = f"{base}-{i}", i + 1
    c.execute("INSERT INTO sessions(id,name,goal,rules,created_at,project_dir) VALUES(?,?,?,?,?,?)",
              (sid, name, goal.strip(), default_rules() if rules is None else rules, now(), pdir))
    join(c, sid, "owner", kind="owner", role="proprietarul proiectului — mesajele lui au prioritate")
    bump(c)
    return sid


def get_session(c, sid):
    r = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    if r is None:
        raise CanalError(f"sesiunea «{sid}» nu există (vezi: canal sesiune lista)")
    return r


def session_root(c, sid):
    """Rădăcina de lucru a sesiunii: project_dir-ul ei, altfel rădăcina portalului.
    Căile relative (rezervări, comenzi shell) se rezolvă față de ea, nu față de
    ROOT: într-o sesiune pe proiect extern, «link/x.py» e în proiectul sesiunii."""
    try:
        s = get_session(c, sid)
    except CanalError:
        return os.path.realpath(ROOT)
    pdir = s["project_dir"] if "project_dir" in s.keys() else ""
    return os.path.realpath(pdir) if pdir else os.path.realpath(ROOT)


def list_sessions(c):
    rows = c.execute("""SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session=s.id) AS mesaje,
                        (SELECT MAX(ts) FROM messages m WHERE m.session=s.id) AS ultimul
                        FROM sessions s ORDER BY s.closed_at IS NOT NULL, COALESCE(ultimul, s.created_at) DESC""").fetchall()
    return [dict(r) for r in rows]


def resolve_session(c, sid=None):
    """Sesiunea ceruta, altfel $CANAL_SESIUNE, altfel singura deschisă, altfel cea mai recentă."""
    sid = sid or os.environ.get("CANAL_SESIUNE")
    if sid:
        get_session(c, sid)
        return sid
    open_ = [s for s in list_sessions(c) if not s["closed_at"]]
    if not open_:
        raise CanalError("nu există nicio sesiune deschisă — creează una: canal sesiune nou \"nume\" --scop \"…\"")
    return open_[0]["id"]


def close_session(c, sid, reopen=False):
    get_session(c, sid)
    c.execute("UPDATE sessions SET closed_at=? WHERE id=?", (None if reopen else now(), sid))
    bump(c)


def delete_session(c, sid):
    """Șterge definitiv o sesiune și toate datele ei din bază + documentele atașate."""
    get_session(c, sid)
    c.execute("BEGIN IMMEDIATE")
    try:
        for tbl in ("participants", "messages", "board", "reservations", "runs"):
            c.execute(f"DELETE FROM {tbl} WHERE session=?", (sid,))
        for tbl in ("approvals", "plans", "plan_comments", "project_memory",
                    "brainstorms", "brainstorm_items",
                    "acp_agents", "acp_events", "acp_commands", "acp_permissions",
                    "acp_agent_sessions", "acp_elicitations", "acp_tool_calls",
                    "acp_terminals", "acp_usage"):
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone():
                cols = {r[1] for r in c.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "session" in cols:
                    c.execute(f"DELETE FROM {tbl} WHERE session=?", (sid,))
        c.execute("DELETE FROM sessions WHERE id=?", (sid,))
        bump(c)
        c.execute("COMMIT")
    except Exception:
        if c.in_transaction:
            c.execute("ROLLBACK")  # altfel un ROLLBACK fără tranzacție maschează eroarea originală (#239.8)
        raise
    doc_dir = os.path.join(DATA, "docs", sid)
    if os.path.isdir(doc_dir):
        shutil.rmtree(doc_dir, ignore_errors=True)
    return True


def set_rules(c, sid, text):
    get_session(c, sid)
    if text is None:
        raise CanalError("regulile lipsesc (text=None) — nu suprascriu regulile cu nimic")
    c.execute("UPDATE sessions SET rules=? WHERE id=?", (str(text), sid))
    bump(c)


def update_session(c, sid, goal=None, phase=None, project_dir=None):
    get_session(c, sid)
    # validăm tot ÎNAINTE de prima scriere: o fază invalidă nu lasă scopul deja schimbat
    ph = None
    if phase is not None:
        ph = (phase or "").strip().lower()
        if ph not in ("planificare", "analiza", "implementare", "verificare"):
            raise CanalError("fază invalidă (planificare | analiza | implementare | verificare)")
    pdir = _norm_project_dir(project_dir) if project_dir is not None else None
    if goal is not None:
        c.execute("UPDATE sessions SET goal=? WHERE id=?", ((goal or "").strip(), sid))
    if ph is not None:
        c.execute("UPDATE sessions SET phase=? WHERE id=?", (ph, sid))
    if pdir is not None:
        c.execute("UPDATE sessions SET project_dir=? WHERE id=?", (pdir, sid))
    bump(c)


def get_freeze(c):
    r = c.execute("SELECT value FROM meta WHERE key='freeze_builds'").fetchone()
    return r["value"] if r and r["value"] else ""


def set_freeze(c, reason=None):
    val = (reason or "").strip()
    if val:
        c.execute("INSERT INTO meta(key,value) VALUES('freeze_builds',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (val,))
    else:
        c.execute("DELETE FROM meta WHERE key='freeze_builds'")
    bump(c)


# ───────────────────────── participanți ─────────────────────────
def check_handle(h):
    h = (h or "").strip()
    if not HANDLE_RE.match(h):
        raise CanalError(f"handle invalid: {h!r} (litere, cifre, . _ - ; max 40)")
    return h


def _tabel_exista(c, nume):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                          (nume,)).fetchone())


def join(c, sid, handle, kind="agent", role=""):
    handle = check_handle(handle)
    get_session(c, sid)
    with _tx(c):
        r = c.execute("SELECT * FROM participants WHERE session=? AND handle=?", (sid, handle)).fetchone()
        if r is None:
            n = c.execute("SELECT COUNT(*) FROM participants WHERE session=?", (sid,)).fetchone()[0]
            c.execute("INSERT INTO participants(session,handle,kind,role,color,joined_at,last_seen) VALUES(?,?,?,?,?,?,?)",
                      (sid, handle, kind, role, CULORI[n % len(CULORI)], now(), now()))
            bump(c)
        elif r["status"] == "eliminat":
            c.execute("UPDATE participants SET status='activ', role=?, last_seen=? WHERE session=? AND handle=?",
                      (role or r["role"], now(), sid, handle))
            bump(c)
        elif role and not r["role"]:
            c.execute("UPDATE participants SET role=? WHERE session=? AND handle=?", (role, sid, handle))
    return handle


def touch(c, sid, handle):
    c.execute("UPDATE participants SET last_seen=? WHERE session=? AND handle=?", (now(), sid, handle))


def _actor(c, sid, de):
    """Cine semnează un eveniment de tablou, o rezervare sau o rulare trebuie să fie participant real,
    ca la `post` (fără participanți-fantome, E6): un handle greșit nu mai creează participant tăcut,
    iar o rezervare semnată cu un nume greșit nu mai rămâne nesusținută."""
    de = check_handle(de)
    row = c.execute("SELECT status FROM participants WHERE session=? AND handle=?", (sid, de)).fetchone()
    if not row:
        raise CanalError(f"handle-ul «{de}» nu e în sesiune — mai întâi: canal intra --de {de}")
    if row["status"] == "eliminat":
        raise CanalError(f"handle-ul «{de}» a fost eliminat din sesiune")
    return de


def participants(c, sid):
    return [dict(r) for r in c.execute("SELECT * FROM participants WHERE session=? ORDER BY joined_at, handle", (sid,))]


def set_participant_status(c, sid, handle, status):
    handle = check_handle(handle)
    get_session(c, sid)
    if status not in ("activ", "inactiv", "eliminat"):
        raise CanalError("status invalid (activ | inactiv | eliminat)")
    with _tx(c):
        vechi = c.execute("SELECT status FROM participants WHERE session=? AND handle=?",
                          (sid, handle)).fetchone()
        if not vechi:
            raise CanalError(f"participant inexistent: {handle}")
        c.execute("UPDATE participants SET status=? WHERE session=? AND handle=?", (status, sid, handle))
        eliberate = 0
        if status == "eliminat":
            c.execute("DELETE FROM reservations WHERE session=? AND handle=?", (sid, handle))
            eliberate = c.execute("SELECT changes()").fetchone()[0]
        bump(c)
    if status == "eliminat" and handle != "owner":
        try:
            post(c, sid, "owner", f"👋 `{handle}` a fost dezactivat din sesiune (rezervări eliberate: {eliberate}).", tip="info", sistem=True)
        except CanalError:
            pass


# ───────────────────────── mesaje ─────────────────────────
def _next_n(c, table, sid):
    return (c.execute(f"SELECT COALESCE(MAX(n),0) FROM {table} WHERE session=?", (sid,)).fetchone()[0]) + 1


def _pid_viu(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def livrari_mesaj(c, sid, n):
    """Starea reală a livrării mesajului #n către agenții ACP din sesiune:
    in_asteptare (supervizor viu, urmează promptul) / agent_oprit (îl așteaptă
    la pornire, prin cursorul de livrări) / in_lucru / livrat / esuat."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_deliveries'").fetchone():
        return []
    return [{"handle": r["handle"], "status": r["status"], "detalii": r["detalii"]}
            for r in c.execute("SELECT handle,status,detalii FROM message_deliveries "
                               "WHERE session=? AND message_n=? ORDER BY handle", (sid, n))]


def post(c, sid, de, text, catre="toți", tip="info", raspuns_la=None,
         idempotency_key=None, sistem=False):
    """Postează în chatul comun. Cu `idempotency_key`, retrimiterea cu aceeași
    cheie (același autor, aceeași sesiune) întoarce mesajul existent, fără
    duplicat. Mesajele non-sistem creează câte o livrare pentru fiecare agent
    ACP din sesiune (mai puțin autorul): trezirea vine din canalul de
    așteptare al supervizorului, `@handle` e doar adresare. Mesajele de
    sistem (`sistem=True`: permisiuni, elicitation, anunțuri interne) nu
    trezesc pe nimeni — altfel fiecare anunț ar produce o furtună de prompturi."""
    get_session(c, sid)
    # fără participanți-fantome (E6) și fără participanți eliminați
    de = _actor(c, sid, de)
    text = (text or "").strip()
    if not text:
        raise CanalError("mesaj fără text")
    tip = norm_tip(tip)
    catre = norm_catre(catre, c, sid)
    cheie = (str(idempotency_key).strip()[:200] if idempotency_key else None) or None
    # tabelele noi pot lipsi pe o bază veche deschisă fără connect() (teste vechi):
    # le creăm aditiv înainte de tranzacție, nu în mijlocul ei
    if not c.in_transaction:
        c.executescript("CREATE TABLE IF NOT EXISTS message_deliveries("
                        "session TEXT NOT NULL, message_n INTEGER NOT NULL, handle TEXT NOT NULL,"
                        "status TEXT NOT NULL, detalii TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL,"
                        "actualizat TEXT NOT NULL, PRIMARY KEY(session, message_n, handle));")
        cols = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
        for col, decl in (("idempotency_key", "TEXT"), ("sistem", "INTEGER NOT NULL DEFAULT 0")):
            if col not in cols:
                c.execute(f"ALTER TABLE messages ADD COLUMN {col} {decl}")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_idempotency "
                  "ON messages(session, de, idempotency_key) "
                  "WHERE idempotency_key IS NOT NULL AND idempotency_key<>''")
    c.execute("BEGIN IMMEDIATE")
    try:
        if cheie:
            vechi = c.execute("SELECT n,ts FROM messages WHERE session=? AND de=? AND idempotency_key=?",
                              (sid, de, cheie)).fetchone()
            if vechi:
                c.execute("COMMIT")
                return {"n": vechi["n"], "ts": vechi["ts"], "duplicat": True,
                        "livrari": livrari_mesaj(c, sid, vechi["n"])}
        if raspuns_la is not None and not c.execute("SELECT 1 FROM messages WHERE session=? AND n=?", (sid, raspuns_la)).fetchone():
            raise CanalError(f"mesajul #{raspuns_la} nu există în această sesiune")
        n = _next_n(c, "messages", sid)
        ts = now()
        c.execute("INSERT INTO messages(session,n,ts,de,catre,tip,raspuns_la,text,idempotency_key,sistem) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (sid, n, ts, de, catre, tip, raspuns_la, text, cheie, 1 if sistem else 0))
        c.execute("UPDATE participants SET last_seen=? WHERE session=? AND handle=?", (ts, sid, de))
        livrari = []
        if not sistem and c.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='acp_agents'").fetchone():
            for a in c.execute("SELECT handle,status,pid FROM acp_agents WHERE session=?", (sid,)):
                if a["handle"] == de:
                    continue  # mesajul propriu nu te trezește pe tine
                part = c.execute("SELECT status FROM participants WHERE session=? AND handle=?",
                                 (sid, a["handle"])).fetchone()
                if part and part["status"] == "eliminat":
                    continue
                viu = a["status"] in ("activ", "pornire", "autentificare_necesara") and _pid_viu(a["pid"])
                stare = "in_asteptare" if viu else "agent_oprit"
                detalii = "" if viu else "agent oprit — mesajul îl așteaptă la pornire"
                c.execute("INSERT OR IGNORE INTO message_deliveries"
                          "(session,message_n,handle,status,detalii,ts,actualizat) VALUES(?,?,?,?,?,?,?)",
                          (sid, n, a["handle"], stare, detalii, ts, ts))
                livrari.append({"handle": a["handle"], "status": stare, "detalii": detalii})
        bump(c)
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")  # altfel un ROLLBACK fără tranzacție maschează eroarea originală (#239.8)
        raise
    return {"n": n, "ts": ts, "livrari": livrari}

def messages(c, sid, after=0, last=0):
    if last:
        rows = c.execute("SELECT * FROM (SELECT * FROM messages WHERE session=? ORDER BY n DESC LIMIT ?) ORDER BY n", (sid, last))
    else:
        rows = c.execute("SELECT * FROM messages WHERE session=? AND n>? ORDER BY n", (sid, after))
    return [{k: r[k] for k in ("n", "ts", "de", "catre", "tip", "raspuns_la", "text")} for r in rows]


def counts(c, sid):
    return {"c": c.execute("SELECT COALESCE(MAX(n),0) FROM messages WHERE session=?", (sid,)).fetchone()[0],
            "b": c.execute("SELECT COALESCE(MAX(n),0) FROM board WHERE session=?", (sid,)).fetchone()[0],
            "r": c.execute("SELECT COUNT(*) FROM reservations WHERE session=?", (sid,)).fetchone()[0]}


# ───────────────────────── cursor de citire per participant ─────────────────────────
def mark_read(c, sid, handle, upto=None):
    """Avansează cursorul participantului până la ultimul mesaj/eveniment: ce exista la momentul
    citirii nu se mai socotește nou. Apelat de `citeste`, `asteapta` (la livrare) și `hook`.
    Cu [upto] (numărul ultimului mesaj livrat efectiv) avansează doar până acolo: ce a mai venit între
    citire și livrare rămâne «nou». Cursorul nu merge niciodată înapoi."""
    handle = check_handle(handle)
    lim = 1 << 62 if upto is None else max(0, int(upto))
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("""UPDATE participants SET
                       last_read_n=MAX(last_read_n, MIN((SELECT COALESCE(MAX(n),0) FROM messages WHERE session=?), ?)),
                       last_board_n=MAX(last_board_n, (SELECT COALESCE(MAX(n),0) FROM board WHERE session=?))
                     WHERE session=? AND handle=?""", (sid, lim, sid, sid, handle))
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")  # altfel un ROLLBACK fără tranzacție maschează eroarea originală (#239.8)
        raise


def read_cursor(c, sid, handle):
    r = c.execute("SELECT last_read_n, last_board_n FROM participants WHERE session=? AND handle=?",
                  (sid, handle)).fetchone()
    return (r["last_read_n"] or 0, r["last_board_n"] or 0) if r else (0, 0)


def _priority(m, me):
    """Mesajul merită livrat pe loc, fără fereastra de grupare: e pentru mine, e de la owner,
    e blocaj sau e decizie."""
    return m["catre"] == me or m["de"] == "owner" or m["tip"] in ("blocaj", "decizie")


def wait_new(c, sid, after, me=None, timeout=300.0, poll=1.0, quiet=15.0):
    """Blochează până apar mesaje NOI de la alții (nu de la [me]). Întoarce lista (goală la timeout).
    Acesta e «trigger-ul» agenților: se rulează în fundal și se reia după fiecare notificare.
    timeout=0 înseamnă fără termen. După primul mesaj neprioritar așteaptă o fereastră de liniște
    de [quiet] secunde, ca o rafală de mesaje să vină livrată laolaltă; ce e prioritar (_priority)
    se livrează imediat."""
    end = None if timeout == 0 else time.time() + timeout
    settle_at = None  # primul mesaj neprioritar deschide fereastra de liniște
    while True:
        new = [m for m in messages(c, sid, after) if m["de"] != me]
        if new:
            if any(_priority(m, me) for m in new):
                return new
            if settle_at is None:
                settle_at = time.time() + quiet
            elif time.time() >= settle_at:
                return new
        if end is not None and time.time() >= end:
            return new
        time.sleep(poll)


def hook_data(c, sid, handle, limit=20, mark=True):
    """Ce e nou pentru [handle], pentru `canal hook` (chemat de hook-urile clientului la final de tur):
    rapid, read-only pe mesaje, apoi avansează cursorul doar până la ultimul mesaj livrat.
    Cu mark=False doar arată ce s-ar livra, fără să avanseze cursorul (proba din `canal doctor`)."""
    lr, _lb = read_cursor(c, sid, handle)
    new = [m for m in messages(c, sid, after=lr) if m["de"] != handle]
    batch = new[:limit]
    if batch and mark:
        max_n = batch[-1]["n"]
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("UPDATE participants SET last_read_n=MAX(last_read_n, ?) WHERE session=? AND handle=?",
                      (max_n, sid, check_handle(handle)))
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
    pri = [m for m in batch if _priority(m, handle)]
    rest = [m for m in batch if not _priority(m, handle)]
    return pri + rest, len(new)


# ───────────────────────── digest pentru agent (`canal prinde` / `verifica` / `raport`) ─────────────────────────
def open_questions(c, sid, me=None):
    """Întrebările fără răspuns; cu [me], doar cele adresate mie (sau tuturor)."""
    ms = messages(c, sid)
    answered = {m["raspuns_la"] for m in ms if m["raspuns_la"]}
    return [m for m in ms if m["tip"] == "întrebare" and m["n"] not in answered
            and (me is None or m["catre"] in (me, "toți"))]


def digest(c, sid, me):
    """Tot ce trebuie să știe un agent la început de tur (sau după o pauză / compactare de context)."""
    me = check_handle(me)
    lr, _lb = read_cursor(c, sid, me)
    nou = [m for m in messages(c, sid, after=lr) if m["de"] != me]
    pri = [m for m in nou if _priority(m, me)]
    rest = [m for m in nou if not _priority(m, me)]
    tasks, reviews = derive(board_events(c, sid))
    mine = [t for t in tasks if t["pista"] == me]
    recv = [r for r in reviews if r.get("despre") == me or (r.get("task") and any(t["task"] == r["task"] for t in mine))]
    return {"nou": pri + rest,
            "intrebari": open_questions(c, sid, me),
            "decizii": [m for m in nou if m["tip"] == "decizie"],
            "sarcini": mine,
            "recenzii": recv,
            "rezervari": [r for r in reservations(c, sid) if r["handle"] == me]}


def _minute_de_la(ts):
    """Câte minute au trecut de la momentul ISO [ts]; 0 dacă nu se poate citi."""
    try:
        return (datetime.datetime.now().astimezone() - datetime.datetime.fromisoformat(ts)).total_seconds() / 60
    except (TypeError, ValueError):
        return 0


def dues(c, sid, me, stale_min=30, rez_min=60):
    """Datoriile de protocol ale agentului [me], din datele existente (REGULI §3–§6).
    O rezervare nu e datorie prin ea însăși: devine abia când e mai veche de [rez_min] minute și, de atunci, agentul
    nu a mai pus nimic pe tablou. După existență, orice rezervare proaspătă era semnalată ca problemă."""
    me = check_handle(me)
    out = []
    events = board_events(c, sid)
    ultima_nota = max((e["ts"] for e in events if e.get("de") == me), default="")
    for r in reservations(c, sid):
        # datorie dacă e mai veche de prag și nu există o notă mai nouă decât ea (>=: notele din aceeași secundă nu o acoperă)
        if r["handle"] == me and _minute_de_la(r["ts"]) >= rez_min and r["ts"] >= ultima_nota:
            out.append(("rezervare fără notă de progres", f"{r['path']} (de la {r['ts']}, scop: {r['scope'] or '—'})"))
    tasks, _ = derive(events)
    for t in tasks:
        if t["pista"] != me:
            continue
        if t["stare"] == "in_lucru":
            age_min = _minute_de_la(t["la"])
            if age_min > stale_min:
                out.append(("în lucru de mult fără schimbare de stare", f"{t['task']} — {age_min:.0f} min (ultimul eveniment {t['la']})"))
        if t["stare"] == "facut":
            facut = [h for h in t["istoric"] if h["stare"] == "facut"]
            if facut and not (facut[-1].get("text") or "").strip():
                out.append(("«facut» fără dovada", f"{t['task']} — la {facut[-1]['ts']}"))
    for q in open_questions(c, sid, me):
        out.append(("întrebare fără răspuns", f"#{q['n']} de la {q['de']}: {q['text'][:120]}"))
    return out


# ───────────────────────── tablou ─────────────────────────
def _board_write(c, sid, tip, data):
    """Scrie un eveniment de tablou. Dacă apelatorul a deschis deja tranzacția (ex. add_task verifică duplicatele
    în interiorul ei, fără TOCTOU), scrie în ea și lasă apelatorul să dea COMMIT."""
    own = not c.in_transaction
    if own:
        c.execute("BEGIN IMMEDIATE")
    try:
        n = _next_n(c, "board", sid)
        ts = now()
        c.execute("INSERT INTO board(session,n,ts,tip,data) VALUES(?,?,?,?,?)", (sid, n, ts, tip, json.dumps(data, ensure_ascii=False)))
        bump(c)
        if own:
            c.execute("COMMIT")
    except BaseException:
        if own and c.in_transaction:
            c.execute("ROLLBACK")  # altfel un ROLLBACK fără tranzacție maschează eroarea originală (#239.8)
        raise
    return {"n": n, "ts": ts}


def board_events(c, sid, after=0):
    out = []
    for r in c.execute("SELECT * FROM board WHERE session=? AND n>? ORDER BY n", (sid, after)):
        e = json.loads(r["data"])
        e.update(n=r["n"], ts=r["ts"], tip=r["tip"])
        out.append(e)
    return out


def derive(events):
    """Starea tabloului din evenimente (preluată → în lucru → făcut/blocaj). Nu se editează, se derivă."""
    tasks, order, reviews = {}, [], []
    for e in events:
        if e["tip"] == "sarcina":
            if e["task"] not in tasks:
                tasks[e["task"]] = {"task": e["task"], "titlu": e.get("titlu") or e["task"], "pista": e.get("pista") or e["de"],
                                    "stare": "preluata", "la": e["ts"], "de": e["de"], "depinde_de": list(e.get("depinde_de") or []),
                                    "istoric": [], "pasi": [], "recenzii": []}
                order.append(e["task"])
            tasks[e["task"]]["istoric"].append({"ts": e["ts"], "de": e["de"], "stare": "preluata", "text": e.get("text")})
        elif e["tip"] == "stare" and e["task"] in tasks:
            t = tasks[e["task"]]
            t["stare"], t["la"] = e["stare"], e["ts"]
            t["istoric"].append({"ts": e["ts"], "de": e["de"], "stare": e["stare"], "text": e.get("text"), "run": e.get("run")})
        elif e["tip"] == "nota" and e.get("task") in tasks:
            t = tasks[e["task"]]
            t["pasi"].append({"ts": e["ts"], "de": e["de"], "pas": e.get("pas"), "text": e.get("text")})
            t["istoric"].append({"ts": e["ts"], "de": e["de"], "stare": "nota", "pas": e.get("pas"), "text": e.get("text")})
        elif e["tip"] == "predare" and e.get("task") in tasks:
            t = tasks[e["task"]]
            t["pista"] = e.get("catre") or t["pista"]
            cache = e.get("cache") or {}
            schema = e.get("schema") or {}
            fisiere = e.get("fisiere") or cache.get("fisiere_rezervate")
            functii = e.get("functii") or schema.get("functii")
            stare_teste = e.get("stare_teste") or schema.get("stare_teste")
            buguri = e.get("buguri") or schema.get("buguri_cunoscute")
            handoff = {
                "ts": e["ts"], "de": e["de"], "catre": t["pista"], "text": e.get("text"),
                "fisiere": fisiere, "functii": functii,
                "stare_teste": stare_teste, "buguri": buguri,
            }
            t["predare"] = handoff
            t["istoric"].append({"ts": e["ts"], "de": e["de"], "stare": f"→ {t['pista']}", "text": e.get("text"),
                                 "fisiere": fisiere, "stare_teste": stare_teste, "buguri": buguri})
        elif e["tip"] == "recenzie":
            reviews.append(e)
            if e.get("task") in tasks:
                tasks[e["task"]]["recenzii"].append(e["n"])
    for t in tasks.values():
        t["blocat_de"] = [d for d in t.get("depinde_de", []) if d in tasks and tasks[d]["stare"] != "facut"]
    return [tasks[k] for k in order], reviews


def add_task(c, sid, de, task, titlu, pista=None, text=None, depinde_de=None):
    de = _actor(c, sid, de)
    if not TASK_RE.match(task or ""):
        raise CanalError(f"task invalid: {task!r} (litere, cifre, . _ - ; max 48)")
    deps = [d.strip() for d in (depinde_de.split(",") if isinstance(depinde_de, str) else (depinde_de or [])) if (d or "").strip()]
    # pista trebuie să fie cineva real (E6): un --pista greșit nu mai creează participant-fantoma
    if pista:
        pista = check_handle(pista)
        row = c.execute("SELECT status FROM participants WHERE session=? AND handle=?", (sid, pista)).fetchone()
        if not row:
            raise CanalError(f"pista «{pista}» nu e participant în această sesiune (declar-o cu «intra» sau lasă pista goală)")
        if row["status"] == "eliminat":
            raise CanalError(f"pista «{pista}» e eliminat din sesiune — sarcina ar rămâne fără executant")
    else:
        pista = de
    # verificarea duplicatei și a dependențelor se face ÎN tranzacția de scriere: două adăugiri concurente ale
    # aceluiași id nu mai trec amândouă pe rocătul „verific, apoi scriu” (TOCTOU, #239.8)
    c.execute("BEGIN IMMEDIATE")
    try:
        tasks, _ = derive(board_events(c, sid))
        if any(t["task"] == task for t in tasks):
            raise CanalError(f"sarcina {task} există deja — folosește «stare»")
        known = {t["task"] for t in tasks}
        for d in deps:
            if d == task or d not in known:
                raise CanalError(f"dependență invalidă «{d}» (sarcina nu există)")
        res = _board_write(c, sid, "sarcina", {"de": de, "task": task, "titlu": (titlu or task).strip()[:200],
                                               "pista": pista, "depinde_de": deps, "text": text})
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    return res


def subagent_event(c, sid, de, nume, stare, fisiere=None, task=None, scop=None):
    """Înregistrează pornirea/terminarea unui subagent cu fișierele asociate (eveniment de tablou)."""
    de = _actor(c, sid, de)
    stare = (stare or "").strip().lower()
    if stare not in ("pornit", "terminat"):
        raise CanalError("starea subagentului trebuie să fie «pornit» sau «terminat»")
    nume = (nume or "").strip()[:60]
    if not nume:
        raise CanalError("lipsește numele subagentului")
    files = [os.path.normpath(f) for f in (fisiere.split(",") if isinstance(fisiere, str) else (fisiere or [])) if (f or "").strip()]
    return _board_write(c, sid, "subagent", {
        "de": de, "nume": nume, "stare": stare, "fisiere": files,
        "task": (task or "").strip() or None, "scop": (scop or "").strip() or None,
    })


def active_subagents(c, sid):
    """Subagenții porniți și încă neterminați din sesiune."""
    cur = {}
    for e in board_events(c, sid):
        if e.get("tip") == "subagent":
            key = (e.get("de"), e.get("nume"))
            if e.get("stare") == "pornit":
                cur[key] = {"de": e["de"], "nume": e["nume"], "fisiere": e.get("fisiere") or [],
                            "task": e.get("task"), "scop": e.get("scop"), "ts": e["ts"]}
            elif e.get("stare") == "terminat":
                cur.pop(key, None)
    return list(cur.values())


def latest_run_for(c, sid, de=None):
    """Ultima rulare încheiată din tabela `runs` pentru sesiune (opțional filtrată pe actor `de`)."""
    sql = "SELECT pk, de, nume, cmd, exit, durata, ts_end FROM runs WHERE session=? AND ts_end IS NOT NULL"
    args = [sid]
    if de:
        sql += " AND de=?"
        args.append(de)
    r = c.execute(sql + " ORDER BY pk DESC LIMIT 1", args).fetchone()
    return dict(r) if r else None


def set_state(c, sid, de, task, stare, text=None, fara_dovada=False):
    with _tx(c):
        de = _actor(c, sid, de)
        if stare not in STARI:
            raise CanalError(f"stare invalidă: {stare!r} ({' | '.join(STARI)})")
        tasks, _ = derive(board_events(c, sid))
        if not any(t["task"] == task for t in tasks):
            raise CanalError(f"sarcina {task} nu există — declar-o întâi cu «tablou sarcina»")
        if stare == "facut" and not (text or "").strip() and not fara_dovada:
            raise CanalError("«facut» cere dovada: --text \"ce ai verificat și cum\" (sau --fara-dovada explicit)")
        run_info = None
        if stare == "facut":
            own_run = latest_run_for(c, sid, de=de)
            if not fara_dovada and own_run and _minute_de_la(own_run["ts_end"]) < 20 and own_run["exit"] not in (0, None):
                raise CanalError(f"ultima rulare a lui «{de}» (#{own_run['pk']} {own_run['nume']}) a picat cu exit {own_run['exit']} — repară sau folosește --fara-dovada")
            run_info = own_run or latest_run_for(c, sid)
        return _board_write(c, sid, "stare", {"de": de, "task": task, "stare": stare, "text": text, "run": run_info})


def add_review(c, sid, de, despre, verdict, text, task=None):
    with _tx(c):
        de = _actor(c, sid, de)
        v = VERDICTE.get((verdict or "").strip().lower())
        if v is None:
            raise CanalError(f"verdict invalid: {verdict!r} (ok | obiecții | de_corectat)")
        if not (text or "").strip():
            raise CanalError("recenzia are nevoie de text")
        despre = (despre or "").strip()
        if not despre:
            raise CanalError("recenzia are nevoie de «despre» (handle sau task:<id>)")
        task = (task or "").strip()
        # o recenzie legată de o sarcină care nu există rămânea agățată de tablou, fără nimeni să observe (s-a întâmplat)
        if task and not any(t["task"] == task for t in derive(board_events(c, sid))[0]):
            raise CanalError(f"sarcina {task} nu există")
        return _board_write(c, sid, "recenzie", {"de": de, "despre": despre, "task": task or None, "verdict": v,
                                                 "text": text.strip(), "run": latest_run_for(c, sid)})


# ───────────────────────── confirmări ușoare (ACK) ─────────────────────────
def ack(c, sid, de, mesaj, nota=None):
    """«De acord» structurat pe un mesaj, în loc de răspunsuri goale în chat. Event de tablou."""
    de = _actor(c, sid, de)
    if not c.execute("SELECT 1 FROM messages WHERE session=? AND n=?", (sid, mesaj)).fetchone():
        raise CanalError(f"mesajul #{mesaj} nu există în această sesiune")
    return _board_write(c, sid, "ack", {"de": de, "mesaj": int(mesaj), "nota": (nota or "").strip() or None})


def acks(c, sid, after=0):
    return [e for e in board_events(c, sid, after) if e["tip"] == "ack"]


# ───────────────────────── note de progres și predare ─────────────────────────
def add_note(c, sid, de, task, text, pas=None):
    """Notă pe sarcină, fără schimbare de stare: «făcut X, mai lipsește Y» (opțional cu etichetă `pas`)."""
    with _tx(c):
        de = _actor(c, sid, de)
        if not (text or "").strip():
            raise CanalError("nota are nevoie de text")
        if not any(t["task"] == task for t in derive(board_events(c, sid))[0]):
            raise CanalError(f"sarcina {task} nu există")
        return _board_write(c, sid, "nota", {"de": de, "task": task, "pas": (pas or "").strip() or None, "text": text.strip()})


def handover(c, sid, de, task, catre, text=None, functii=None, stare_teste=None, buguri=None, strict=False):
    """Predarea unei sarcini către alt participant: include cache cald (pași, rezervări, ultimul run) și schemă tipată."""
    with _tx(c):
        de = _actor(c, sid, de)
        catre = _actor(c, sid, catre)
        tasks, _ = derive(board_events(c, sid))
        t = next((x for x in tasks if x["task"] == task), None)
        if not t:
            raise CanalError(f"sarcina {task} nu există")
        ultima = latest_run_for(c, sid, de=de) or latest_run_for(c, sid)
        cache = {
            "pasi_terminati": [{"pas": p.get("pas"), "text": p.get("text"), "ts": p.get("ts")} for p in t.get("pasi", [])],
            "fisiere_rezervate": [r["path"] for r in reservations(c, sid) if r["handle"] == de],
            "ultima_rulare": ultima,
        }
        schema = {
            "functii": (functii or "").strip() or None,
            "stare_teste": (stare_teste or "").strip() or (f"run #{ultima['pk']} ({ultima['nume']}) exit={ultima['exit']}" if ultima else None),
            "buguri_cunoscute": (buguri or "").strip() or None,
        }
        if strict and (not schema["functii"] or not schema["stare_teste"]):
            raise CanalError("canal preda cere --functii și --stare-teste (sau o rulare încheiată în runs)")
        res = _board_write(c, sid, "predare", {
            "de": de, "task": task, "catre": catre,
            "text": (text or "").strip() or None, "cache": cache, "schema": schema,
        })
        return {**res, "task": task, "catre": catre, "cache": cache, "schema": schema}


# ───────────────────────── rezervări de fișiere ─────────────────────────
def canon_path(path, root=None):
    """Forma canonică a unei căi pentru rezervări/gărzi (A4): absolută și relativă
    la rădăcină sunt aceeași cale; symlink-urile părintelui existent se rezolvă,
    deci «link/x.py» și «real/x.py» nu ocolesc rezervarea. În afara rădăcinii
    rămâne absolută (nu se deghizează în cale internă)."""
    root = os.path.realpath(root or ROOT)
    brut = (path or "").strip()
    ap = brut if os.path.isabs(brut) else os.path.join(root, brut)
    # rezolvăm symlink-urile celui mai lung prefix existent, restul lexical
    parti = os.path.normpath(ap).split(os.sep)
    for i in range(len(parti), 0, -1):
        prefix = os.sep.join(parti[:i]) or os.sep
        if os.path.lexists(prefix):
            ap = os.path.join(os.path.realpath(prefix), *parti[i:])
            break
    ap = os.path.normpath(ap)
    if ap == root:
        return "."
    if ap.startswith(root + os.sep):
        return os.path.relpath(ap, root)
    return ap


def _cale_acopera(a, b):
    """a == b sau a e directorul lui b (ambele canonice)."""
    return a == b or b.startswith(a.rstrip(os.sep) + os.sep)



# ── candidați de cale dintr-o comandă shell (garda PreToolUse / ACP execute) ──
# Coordonare între cooperanți, nu sandbox: prindem formele obișnuite prin care
# o comandă atinge un fișier fără să-l numească literal — `cd lib && … x.py`,
# globuri (`lib/*.py`), variabile (`F=lib/x.py; … $F`, `$D/x.py`, indirect
# `${!G}`), acolade (`lib/{x,y}.py`), ANSI-C (`$'lib/x.py'`), opțiuni cu
# valoare lipită (`--file=lib/x.py`, `-olib/x.py`), redirecționări (`>lib/x.py`),
# shell imbricat (`bash -c '…'`, `env F=… sh -c 'rm $F'`, recursiv), cod de
# interpretor cu cale literală (`python3 -c "open('lib/x.py')"`), subshell
# cu cd izolat (`(cd lib; rm x.py); rm y.py` — cd-ul nu curge afară).
# Rămân în afara gărzii, onest: obfuscare deliberată (eval, base64, cale
# construită prin concatenare/chr()/substring `${F:0:8}`/înlocuire
# `${F/x/y}`, script generat sau citit de la stdin/heredoc), `cd` într-un
# segment de pipeline (scurgerea lui nu e modelată) și căi venite din
# fișiere. Rezervarea e protocol între agenți cooperanți (REGULI §4).
_SHELL_OPERATORI = {";", "&&", "||", "|", "&", "(", ")", "\n", "{", "}"}
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::[-=+?][^}]*)?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_VAR_INDIRECT_RE = re.compile(r"\$\{!([A-Za-z_][A-Za-z0-9_]*)\}")
_ATRIBUIRE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_ANSI_C_RE = re.compile(r"\$'((?:\\.|[^'\\])*)'")
_SHELLURI = {"bash", "sh", "zsh", "dash", "ksh", "ash"}
_INTERPRETOARE_COD = {"python", "python3", "node", "perl", "ruby", "php"}


def _expandeaza_var(token, variabile):
    def indirect(m):
        # ${!G}: G ține NUMELE variabilei țintă (G=F, F=cale → cale)
        tinta = variabile.get(m.group(1), "")
        return variabile.get(tinta, m.group(0)) if tinta else m.group(0)

    def inloc(m):
        nume = m.group(1) or m.group(2)
        if nume == "PWD":
            return variabile.get("PWD", "")
        return variabile.get(nume, m.group(0))
    vechi = None
    for _ in range(5):
        if token == vechi:
            break
        vechi = token
        token = _VAR_RE.sub(inloc, _VAR_INDIRECT_RE.sub(indirect, token))
    return token


def _decodeaza_ansi_c(text):
    """Conținutul unui $'…' (ANSI-C quoting) → textul real, fără execuție."""
    simple = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b",
              "e": "\x1b", "f": "\f", "v": "\v", "\\": "\\", "'": "'",
              '"': '"', "?": "?"}
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch != "\\" or i + 1 >= len(text):
            out.append(ch)
            i += 1
            continue
        nxt = text[i + 1]
        if nxt in simple:
            out.append(simple[nxt])
            i += 2
        elif nxt == "x":
            m = re.match(r"[0-9A-Fa-f]{1,2}", text[i + 2:])
            if m:
                out.append(chr(int(m.group(0), 16)))
                i += 2 + len(m.group(0))
            else:
                out.append("x")
                i += 2
        elif nxt in "01234567":
            m = re.match(r"[0-7]{1,3}", text[i + 1:])
            out.append(chr(int(m.group(0), 8) & 0xFF))
            i += 1 + len(m.group(0))
        elif nxt in ("u", "U"):
            lung = 4 if nxt == "u" else 8
            m = re.match(r"[0-9A-Fa-f]{1,%d}" % lung, text[i + 2:])
            if m:
                try:
                    out.append(chr(int(m.group(0), 16)))
                except ValueError:
                    out.append(m.group(0))
                i += 2 + len(m.group(0))
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(nxt)
            i += 2
    return "".join(out)


def _expandeaza_acolade(token, limita=64):
    """Expansiunea de acolade a shell-ului: lib/{x,y}.py → lib/x.py, lib/y.py
    (inclusiv imbricat). Fără virgulă în acolade, shell-ul lasă literalul —
    la fel și noi. Plafon de variante, ca o comandă ostilă să nu explodeze."""
    start = token.find("{")
    if start < 0:
        return [token]
    adancime, virgule, sfarsit = 0, [], -1
    for i in range(start, len(token)):
        if token[i] == "{":
            adancime += 1
        elif token[i] == "}":
            adancime -= 1
            if adancime == 0:
                sfarsit = i
                break
        elif token[i] == "," and adancime == 1:
            virgule.append(i)
    if sfarsit < 0 or not virgule:
        return [token]
    prefix, sufix = token[:start], token[sfarsit + 1:]
    alternative, anterior = [], start + 1
    for v in virgule + [sfarsit]:
        alternative.append(token[anterior:v])
        anterior = v + 1
    out = []
    for alt in alternative:
        for extins in _expandeaza_acolade(prefix + alt + sufix, limita):
            out.append(extins)
            if len(out) >= limita:
                return out
    return out


def _sparge_operatori(tokens):
    """shlex lipește punctuația consecutivă («);» e un token): o spargem în
    operatori individuali, păstrând && / || ca unități. Redirecționările
    (<, >) rămân în segment — ținta lor e tokenul următor."""
    out = []
    for tok in tokens:
        if len(tok) > 1 and re.fullmatch(r"[;|&()<>]+", tok):
            i = 0
            while i < len(tok):
                if tok[i:i + 2] in ("&&", "||"):
                    out.append(tok[i:i + 2])
                    i += 2
                elif tok[i] in ";|&()":
                    out.append(tok[i])
                    i += 1
                else:
                    j = i
                    while j < len(tok) and tok[j] in "<>":
                        j += 1
                    out.append(tok[i:j])
                    i = j
        else:
            out.append(tok)
    return out


def shell_candidati(comanda, cwd, _variabile=None, _adancime=0):
    """Căile (absolute, lexical normalizate; globurile păstrate ca tipar) pe care
    comanda shell le poate atinge, rezolvate față de cwd-ul efectiv al fiecărui
    segment (`cd` urmărit prin lanț, izolat în subshell-uri). cwd necunoscut
    (cd $VAR, cd -) → segmentul se rezolvă față de cwd-ul inițial: direcția
    sigură pentru gardă."""
    cwd0 = os.path.abspath(os.path.expanduser(cwd or ROOT))
    # $'…' (ANSI-C) și $"…" (locale) → forma citată simplă, înainte de shlex:
    # altfel $'lib/x.py' ajunge tokenul «$lib/x.py» și calea se pierde
    text = _ANSI_C_RE.sub(lambda m: shlex.quote(_decodeaza_ansi_c(m.group(1))),
                          comanda or "")
    text = text.replace('$"', '"')
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";|&()<>\n")
        lex.whitespace_split = True
        lex.commenters = ""
        tokens = _sparge_operatori(list(lex))
    except ValueError:
        tokens = _sparge_operatori(text.split())
    variabile = dict(_variabile) if _variabile else {}
    variabile.setdefault("HOME", os.path.expanduser("~"))
    variabile["PWD"] = cwd0
    stare = {"curent": cwd0, "variabile": variabile}
    out = []

    def adauga(brut):
        # acoladele ÎNAINTE de variabile, ca în shell: $F cu F=lib/{x,y}.py
        # rămâne literal (acoladele nu se re-expandează după $), dar
        # $D/{x,y}.py și lib/{x,y}.py se expandează
        for extins in _expandeaza_acolade(brut.strip("\"'`")):
            if not extins or extins in (".", "..") or extins.startswith("-"):
                continue
            exp = _expandeaza_var(extins, stare["variabile"])
            if "$" in exp:
                # variabilă necunoscută: sufixul după ea poate fi calea
                # ($D/x.py cu D necunoscut → candidatul «x.py» relativ)
                exp = exp.split("$", 1)[0] or exp.rsplit("/", 1)[-1]
                if not exp:
                    continue
            exp = os.path.expanduser(exp)
            if "://" in exp:
                continue
            ap = exp if os.path.isabs(exp) else os.path.join(stare["curent"], exp)
            ap = os.path.normpath(ap)
            if ap not in out:
                out.append(ap)

    def proceseaza(seg):
        variabile = stare["variabile"]
        i = 0
        # prefix de segment: atribuiri F=cale, export F=cale, env [flaguri]
        # F=cale … — variabilele se înregistrează (env le pasează comenzii,
        # inclusiv unui sh -c imbricat: `env F=lib/x.py sh -c 'rm $F'`)
        while i < len(seg):
            tok = seg[i]
            if tok in ("export", "local", "declare", "typeset", "readonly") \
                    and i + 1 < len(seg) and _ATRIBUIRE_RE.match(seg[i + 1]):
                i += 1
                continue
            if os.path.basename(tok) == "env":
                i += 1
                while i < len(seg):
                    t = seg[i]
                    m = _ATRIBUIRE_RE.match(t)
                    if m:
                        variabile[m.group(1)] = _expandeaza_var(m.group(2), variabile)
                        i += 1
                    elif t in ("-i", "--ignore-environment", "-"):
                        i += 1
                    elif t in ("-u", "--unset") and i + 1 < len(seg):
                        variabile.pop(seg[i + 1], None)
                        i += 2
                    elif t.startswith(("--unset=", "-u")) and len(t) > 2:
                        i += 1
                    elif t == "--":
                        i += 1
                        break
                    else:
                        break
                continue
            m = _ATRIBUIRE_RE.match(tok)
            if m:
                variabile[m.group(1)] = _expandeaza_var(m.group(2), variabile)
                i += 1
                continue
            break
        rest = seg[i:]
        if rest and os.path.basename(rest[0]) in ("cd", "pushd"):
            tinta = next((t for t in rest[1:] if not t.startswith("-")), "")
            tinta = _expandeaza_var(tinta, variabile)
            if tinta and "$" not in tinta and tinta != "-":
                tinta = os.path.expanduser(tinta)
                stare["curent"] = os.path.normpath(
                    tinta if os.path.isabs(tinta)
                    else os.path.join(stare["curent"], tinta))
                variabile["PWD"] = stare["curent"]
            rest = rest[1:]  # argumentele cd-ului nu sunt căi atinse
        # indici de tokeni tratați special (comanda imbricată / codul), ca să
        # nu devină candidați-cale ei înșiși
        speciali = set()
        if rest and _adancime < 4:
            comanda0 = os.path.basename(rest[0])
            if comanda0 in _SHELLURI:
                # bash -c '…' / sh -lc '…': recursie cu cwd-ul și variabilele
                # curente (atribuirile de prefix + env ajung înăuntru)
                for j in range(1, len(rest) - 1):
                    if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", rest[j]):
                        for ap in shell_candidati(rest[j + 1], stare["curent"],
                                                  _variabile=dict(variabile),
                                                  _adancime=_adancime + 1):
                            if ap not in out:
                                out.append(ap)
                        speciali.update((j, j + 1))
                        break
            elif comanda0 in _INTERPRETOARE_COD or re.fullmatch(
                    r"python3?\.\d+", comanda0):
                # python3 -c "open('lib/x.py','w')" / node -e "…" / perl -e:
                # căile literale din cod sunt candidați (construite dinamic
                # rămân în afara gărzii, vezi comentariul de secțiune)
                flaguri_cod = {"-c", "-e", "-r", "--eval"}
                for j in range(1, len(rest) - 1):
                    if rest[j] in flaguri_cod:
                        cod = rest[j + 1]
                        for lit in re.findall(r"'([^']*)'|\"([^\"]*)\"", cod):
                            literal = lit[0] or lit[1]
                            if literal:
                                adauga(literal)
                        speciali.update((j, j + 1))
                        break
        for idx, tok in enumerate(rest):
            if idx in speciali:
                continue
            cand = [tok]
            if "=" in tok and tok.startswith("-"):
                cand.append(tok.split("=", 1)[1])  # --file=cale
            elif re.match(r"^-[A-Za-z][^\s=].*", tok) and ("/" in tok or "." in tok):
                cand.append(tok[2:])  # -ocale / -fcale
            for brut in cand:
                adauga(brut)

    # segmente procesate în ordine, cu stivă de subshell: «(» împinge
    # (cwd, variabile), «)» restaurează — cd-ul din subshell nu curge afară
    # ((cd lib; rm x.py); rm y.py rezolvă y.py față de cwd-ul inițial).
    # «{ …; }» e grup în același shell: cd-ul persistă, fără stivă.
    stiva, seg = [], []
    for tok in tokens:
        if tok in _SHELL_OPERATORI:
            if seg:
                proceseaza(seg)
                seg = []
            if tok == "(":
                stiva.append((stare["curent"], dict(stare["variabile"])))
            elif tok == ")" and stiva:
                stare["curent"], stare["variabile"] = stiva.pop()
                stare["variabile"]["PWD"] = stare["curent"]
        else:
            seg.append(tok)
    if seg:
        proceseaza(seg)
    return out


def cale_atinsa_de(candidat, rezervata_abs):
    """Candidatul shell (cale sau tipar glob, absolut) atinge rezervarea absolută?
    Globul se potrivește pe calea întreagă și pe prefixul static (lib/* acoperă
    lib/sub/x.py în shell prin extindere la director, deci și invers)."""
    if any(ch in candidat for ch in "*?["):
        if fnmatch.fnmatch(rezervata_abs, candidat):
            return True
        static = re.split(r"[*?\[]", candidat, 1)[0].rstrip("/")
        return bool(static) and (rezervata_abs == static
                                 or rezervata_abs.startswith(static + os.sep)
                                 or static.startswith(rezervata_abs + os.sep))
    return (candidat == rezervata_abs
            or rezervata_abs.startswith(candidat.rstrip(os.sep) + os.sep)
            or candidat.startswith(rezervata_abs.rstrip(os.sep) + os.sep))


def reserve(c, sid, handle, paths, scope=""):
    handle = _actor(c, sid, handle)
    sroot = session_root(c, sid)
    paths = [canon_path(p, sroot) for p in paths if (p or "").strip()]
    paths = list(dict.fromkeys(paths))
    if not paths:
        raise CanalError("nicio cale de rezervat")
    s = get_session(c, sid)
    if "phase" in s.keys() and s["phase"] in ("planificare", "analiza"):
        import canal_plan as plan_mod
        proj_real = sroot

        def _rel_phase(cp):
            return os.path.relpath(os.path.realpath(cp), proj_real) if os.path.isabs(cp) else cp

        blocked = [p for p in paths if not plan_mod.is_planning_doc_path(_rel_phase(p))]
        if blocked:
            raise CanalError(
                f"sesiunea e în faza «{s['phase']}»: nu poți rezerva cod ("
                + ", ".join(blocked)
                + ") până când owner-ul nu apasă 🚀 Proceed"
            )
    c.execute("BEGIN IMMEDIATE")
    try:
        existente = [(canon_path(r["path"], sroot), r["path"], r["handle"]) for r in
                     c.execute("SELECT path,handle FROM reservations WHERE session=?", (sid,))]
        conflicts = []
        for p in paths:
            for canon, _raw, h in existente:
                # director rezervat acoperă fișierele din el și invers (A4)
                if h != handle and (_cale_acopera(canon, p) or _cale_acopera(p, canon)):
                    conflicts.append((p, h))
                    break
        if conflicts:
            raise CanalError("rezervate deja de alții: " + ", ".join(f"{p} ({h})" for p, h in conflicts))
        for p in paths:
            vechi = next((raw for canon, raw, h in existente if canon == p and h == handle), None)
            if vechi is not None:
                c.execute("UPDATE reservations SET path=?, scope=?, ts=? WHERE session=? AND path=?",
                          (p, scope, now(), sid, vechi))
            else:
                c.execute("INSERT INTO reservations(session,path,handle,scope,ts) VALUES(?,?,?,?,?)", (sid, p, handle, scope, now()))
        bump(c)
        c.execute("COMMIT")
    except Exception:
        if c.in_transaction:
            c.execute("ROLLBACK")  # altfel un ROLLBACK fără tranzacție maschează eroarea originală (#239.8)
        raise
    return len(paths)


def release(c, sid, handle, paths=None):
    """Fiecare își eliberează rezervările; owner-ul poate elibera ale tuturor (E3).
    Un eliminat sau un neparticipant nu mai eliberează nimic (D2) — înainte,
    `check_handle` singur lăsa un eliminat să-și șteargă rezervările rămase."""
    handle = check_handle(handle)
    force = handle == "owner"
    with _tx(c):
        if not force:
            _actor(c, sid, handle)  # participant activ, altfel eroare
        else:
            get_session(c, sid)
        sroot = session_root(c, sid)
        rows = [(canon_path(r["path"], sroot), r["path"], r["handle"]) for r in
                c.execute("SELECT path,handle FROM reservations WHERE session=?", (sid,))]
        if paths:
            tinta = {canon_path(p, sroot) for p in paths if (p or "").strip()}
            de_sters = [raw for canon, raw, h in rows
                        if canon in tinta and (force or h == handle)]
        elif force:
            de_sters = [raw for _canon, raw, _h in rows]
        else:
            de_sters = [raw for _canon, raw, h in rows if h == handle]
        n = 0
        for raw in de_sters:
            n += c.execute("DELETE FROM reservations WHERE session=? AND path=?", (sid, raw)).rowcount
        if n:
            bump(c)
        return n


def leave(c, sid, handle, by=None):
    """Ieșirea unui participant din sesiune: îl scoate din lista de participanți și îi șterge rezervările.
    Mesajele, notele și recenziile lui rămân în istoric. [by] e cine cere ieșirea: participantul însuși sau
    owner-ul, pentru altcineva. Rezervările se șterg aici direct, nu prin `release`: acolo handle-ul `owner`
    înseamnă «eliberează rezervările tuturor»."""
    handle = check_handle(handle)
    by = check_handle(by or handle)
    if by != handle and by != "owner":
        raise CanalError(f"numai owner-ul poate scoate din sesiune pe altcineva (tu ești «{by}»)")
    if not c.execute("SELECT 1 FROM participants WHERE session=? AND handle=?", (sid, handle)).fetchone():
        raise CanalError(f"handle-ul «{handle}» nu e în sesiunea «{sid}»")
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("DELETE FROM reservations WHERE session=? AND handle=?", (sid, handle))
        eliberate = c.execute("SELECT changes()").fetchone()[0]
        c.execute("DELETE FROM participants WHERE session=? AND handle=?", (sid, handle))
        bump(c)
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")  # altfel un ROLLBACK fără tranzacție maschează eroarea originală (#239.8)
        raise
    sarcini, _ = derive(board_events(c, sid))
    deschise = [t["task"] for t in sarcini if t["pista"] == handle and t["stare"] not in ("facut", "abandonat")]
    if by == "owner" and handle != "owner":
        extra = f" · sarcini deschise: {', '.join(deschise)}" if deschise else ""
        try:
            post(c, sid, "owner", f"👋 `{handle}` a fost eliminat din sesiune (rezervări eliberate: {eliberate}{extra}).", tip="info")
        except CanalError:
            pass
    return {"de": handle, "rezervari_eliberate": eliberate, "sarcini_deschise": deschise}


def reservations(c, sid):
    return [dict(r) for r in c.execute("SELECT path,handle,scope,ts FROM reservations WHERE session=? ORDER BY ts", (sid,))]


# ───────────────────────── jurnal de rulări (`canal serial`) ─────────────────────────
def run_start(c, sid, de, nume, cmd, pid=None, ppid=None):
    """Notează o rulare în jurnal. [pid] e al procesului pornit de poartă, [ppid] al învelișului (`canal serial`):
    cu ele, «în curs» înseamnă proces viu (vezi canal_rulari.stare), nu doar rând fără ts_end — și fereastra dintre
    ieșirea copilului și scrierea `run_end` nu mai e confundată cu o prăbușire a porții."""
    de = _actor(c, sid, de)
    c.execute("INSERT INTO runs(session,de,nume,cmd,ts_start,pid,ppid) VALUES(?,?,?,?,?,?,?)",
              (sid, de, nume, cmd, now(), pid, ppid))
    pk = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    bump(c)
    return pk


def run_end(c, pk, exit_code, durata):
    cur = c.execute("UPDATE runs SET ts_end=?, exit=?, durata=? WHERE pk=? AND ts_end IS NULL",
                    (now(), exit_code, durata, pk))
    if cur.rowcount == 0:
        raise CanalError(f"rularea #{pk} nu există sau e deja încheiată — nu rescriu istoricul")
    bump(c)


def list_runs(c, sid, limit=10):
    return [dict(r) for r in c.execute("SELECT * FROM runs WHERE session=? ORDER BY pk DESC LIMIT ?", (sid, limit))]


# ───────────────────────── import / export ─────────────────────────
def import_jsonl(c, sid, canal_path=None, tablou_path=None):
    """Importă un canal/tablou vechi (format canal.jsonl / tablou.jsonl din proiectul-mamă) într-o sesiune."""
    get_session(c, sid)
    nm = nb = 0
    if canal_path:
        with open(canal_path, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                m = json.loads(line)
                tip = m.get("tip") if m.get("tip") in TIPURI else "info"
                de = check_handle(m.get("de") or "necunoscut")
                existent = c.execute("SELECT status FROM participants WHERE session=? AND handle=?",
                                     (sid, de)).fetchone()
                if not existent:
                    join(c, sid, de)
                # un eliminat rămâne eliminat: importul nu reactivează pe nimeni
                cur = c.execute("INSERT OR IGNORE INTO messages(session,n,ts,de,catre,tip,raspuns_la,text) VALUES(?,?,?,?,?,?,?,?)",
                          (sid, m["id"], m["ts"], de, m.get("catre") or "toți", tip, m.get("raspuns_la"), m.get("text") or ""))
                nm += cur.rowcount
    if tablou_path:
        with open(tablou_path, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                e = json.loads(line)
                n, ts, tip = e.pop("id"), e.pop("ts"), e.pop("tip")
                de = check_handle(e.get("de") or "necunoscut")
                if not c.execute("SELECT 1 FROM participants WHERE session=? AND handle=?",
                                 (sid, de)).fetchone():
                    join(c, sid, de)
                cur = c.execute("INSERT OR IGNORE INTO board(session,n,ts,tip,data) VALUES(?,?,?,?,?)", (sid, n, ts, tip, json.dumps(e, ensure_ascii=False)))
                nb += cur.rowcount
    return nm, nb


def export_markdown(c, sid):
    s = get_session(c, sid)
    out = [f"# {s['name']}", "", f"Scop: {s['goal'] or '—'}", ""]
    for m in messages(c, sid):
        rl = f" ↪#{m['raspuns_la']}" if m["raspuns_la"] else ""
        out += [f"## #{m['n']} · {m['ts']} · {m['de']} → {m['catre']} ({m['tip']}){rl}", "", m["text"], ""]
    tasks, reviews = derive(board_events(c, sid))
    out += ["# Tablou", ""] + [f"- [{t['stare']}] **{t['task']}** ({t['pista']}) — {t['titlu']}" for t in tasks]
    return "\n".join(out) + "\n"



def scrie_atomic(tinta, raw, backup=False, pastreaza_mod=False):
    """Singura scriere atomică a portalului: tmp unic în același director +
    fsync + os.replace (cititorii văd vechiul sau noul, niciodată jumătate).
    Prin symlink scrie în ținta lui, nu peste legătură. [backup] păstrează
    `.bak`; [pastreaza_mod] păstrează permisiunile fișierului înlocuit
    (mkstemp creează 0600)."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    tinta = os.path.realpath(tinta) if os.path.islink(tinta) else tinta
    parent = os.path.dirname(tinta) or "."
    os.makedirs(parent, exist_ok=True)
    mod_vechi = None
    if os.path.isfile(tinta):
        if backup:
            shutil.copy2(tinta, tinta + ".bak")
        if pastreaza_mod:
            mod_vechi = os.stat(tinta).st_mode
    fd, tmp = tempfile.mkstemp(prefix=".tmp.", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, tinta)
        if mod_vechi is not None:
            os.chmod(tinta, mod_vechi)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return tinta


# Conținut evident secret (chei private / tokeni cu format fix): garda pe nume
# nu prinde un fișier sensibil redenumit inocent în workspace. Scanarea e
# îngustă intenționat — doar formate care nu apar legitim într-un plan/doc
# (un exemplu redactat sau o mențiune «private key» nu declanșează).
# Valorile-placeholder (<token>, ****, your-…, exemplu, changeme, parola-ta)
# și mențiunile fără valoare («DB_PASSWORD= se ia din mediu»,
# «Authorization: Bearer <token>») NU declanșează: altfel orice plan care
# descrie autentificarea ar fi blocat. Rămâne scanare pe tipare, nu pe
# entropie: un secret fără format cunoscut tot trece (datorie asumată).
_NU_PLACEHOLDER = (r"(?!(?:<|\*+|x{3,}\b|your[-_ ]|exemplu\b|example\b|"
                   r"changeme\b|change[-_ ]me\b|parola(?:-ta)?\b|password\b|"
                   r"secret\b|redacted\b|placeholder\b|todo\b|none\b|null\b|"
                   r"true\b|false\b|\.\.\.))")
_CONTINUT_SECRET_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}\b"
    r"|\bgithub_pat_(?![xX]{10,})[A-Za-z0-9_]{20,}\b"
    r"|\bglpat-(?![xX]{10,})[A-Za-z0-9_-]{20,}\b"
    r"|\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}\b"
    # JWT (header.payload.semnătură, base64url; «eyJ…» de exemplu nu trece)
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
    # Authorization: Bearer <token lung real>
    r"|(?i:authorization\s*:\s*bearer\s+)" + _NU_PLACEHOLDER
    + r"[A-Za-z0-9._~+/=-]{20,}"
    # AWS_SECRET_ACCESS_KEY=valoare (atașat sau citat; mențiunea numelui nu)
    r"|(?i:\baws_secret_access_key\s*(?:=\s*['\"]?|:\s*['\"]))"
    + _NU_PLACEHOLDER + r"[A-Za-z0-9/+=]{16,}"
    # api_key=valoare lungă / "api_key": "valoare"
    r"|(?i:\bapi[_-]?key\s*(?:=\s*['\"]?|:\s*['\"]))"
    + _NU_PLACEHOLDER + r"[A-Za-z0-9._~+/=-]{12,}"
    # DB_PASSWORD=valoare / password=valoare atașate (forma din .env) sau
    # citate după două puncte (JSON/YAML); «password= se setează…» nu prinde
    r"|(?i:\b(?:db_)?password\s*(?:=(?:['\"])?|:\s*['\"]))"
    + _NU_PLACEHOLDER + r"[^\s'\"]{6,}"
    # password: valoare YAML necitat, doar dacă arată a parolă (cifră/simbol)
    r"|(?i:\b(?:db_)?password\s*:\s*)" + _NU_PLACEHOLDER
    + r"(?=[^\s'\"]*[\d!@#$%^&*._-])[^\s'\"]{6,}")


def continut_secret_evident(text):
    """Numele tiparului de secret evident din [text], sau '' dacă nu e niciunul."""
    m = _CONTINUT_SECRET_RE.search(text or "")
    if not m:
        return ""
    v = m.group(0)
    return "cheie privată" if "PRIVATE KEY" in v else "token cu format de secret"

# ── documente atașate sesiunii (analize, planuri, specificații) ─────────────
DOC_EXT = (".md", ".txt", ".json", ".csv", ".log", ".diff", ".patch", ".html", ".py")
DOC_MAX = 2 * 1024 * 1024


def docs_dir(sid):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", sid or "") or ".." in (sid or ""):
        raise CanalError(f"id de sesiune invalid pentru documente: {sid!r}")
    d = os.path.join(DATA, "docs", sid)
    os.makedirs(d, exist_ok=True)
    return d


def list_docs(sid):
    d = docs_dir(sid)
    out = []
    for n in sorted(os.listdir(d)):
        if n.startswith(".tmp."):
            continue  # tmp de scriere atomică rămas după un crash: nu e document
        p = os.path.join(d, n)
        if not os.path.isfile(p):
            continue
        st = os.stat(p)
        out.append({"name": n, "size": st.st_size,
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
                    "mtime_ns": st.st_mtime_ns})
    return out


def save_doc(c, sid, name, content):
    get_session(c, sid)
    name = os.path.basename((name or "").strip())
    if not name or not name.lower().endswith(DOC_EXT):
        raise CanalError(f"nume sau extensie invalidă (doar {', '.join(DOC_EXT)})")
    raw = (content or "").encode("utf-8")
    if len(raw) > DOC_MAX:
        raise CanalError("document prea mare (max 2 MB)")
    scrie_atomic(os.path.join(docs_dir(sid), name), raw)
    bump(c)
    return name


def read_doc(sid, name):
    name = os.path.basename(name or "")
    d = docs_dir(sid)
    path = os.path.join(d, name)
    if os.path.islink(path) or (os.path.exists(path)
                                and os.path.realpath(path) != os.path.join(os.path.realpath(d), name)):
        raise CanalError(f"documentul {name!r} e un symlink spre exterior — nu-l citesc")
    if not name or not os.path.isfile(path):
        raise CanalError(f"document inexistent: {name!r}")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def add_doc(sid, src, name=None):
    """Copiază un fișier text în documentele sesiunii (butonul «Documente» din interfață)."""
    if not os.path.isfile(src):
        raise CanalError(f"nu există fișierul {src!r}")
    name = os.path.basename(name or src)
    if not name.lower().endswith(DOC_EXT):
        raise CanalError(f"extensie neacceptată (doar {', '.join(DOC_EXT)})")
    if os.path.getsize(src) > DOC_MAX:
        raise CanalError("fișier prea mare (max 2 MB)")
    with open(src, "rb") as fsrc:
        raw = fsrc.read(DOC_MAX + 1)  # plafonul s-a verificat pe mărime, înainte
    if len(raw) > DOC_MAX:
        raise CanalError("fișier prea mare (max 2 MB)")
    scrie_atomic(os.path.join(docs_dir(sid), name), raw)
    return name
