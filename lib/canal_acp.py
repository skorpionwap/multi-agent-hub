#!/usr/bin/env python3
"""canal_acp — client ACP (Agent Client Protocol) pentru multi-agent-hub.

ACP e planul de CONTROL: canalul pornește agentul ca subproces, îi deschide o sesiune,
îi trimite prompturi, îi vede activitatea (session/update) și îi arbitrează permisiunile
(session/request_permission) prin politicile canalului. MCP rămâne planul de COLABORARE:
agentul pornit prin ACP primește serverul MCP al canalului în session/new, ca să vorbească
cu ceilalți, să rezerve fișiere și să-și declare sarcina.

Protocol: ACP v1 (protocolVersion=1, JSON-RPC 2.0 peste stdio, NDJSON), specificația
agentclientprotocol.com (schema v1 verificată 18 decembrie 2026). Implementare stdlib
proprie a protocolului complet — proiectul e stdlib + SQLite, fără dependență nouă:
initialize + autentificare (authenticate/logout/auth/status), sesiuni
(new/list/load/resume/fork/close/delete/set_title/options), configurare per sesiune
(session/set_config_option, session/set_mode; modelele vin din opțiunea category=model),
prompt cu conținut bogat după promptCapabilities, comenzi slash
(available_commands_update), update-uri fine (gânduri, usage, compactare, notice,
session_info, plan), permisiuni prin politici, fs cu gărzi, terminal gestionat
(terminal/* prin poarta serială + jurnalul de rulări) și elicitation (formular/URL
către owner). Fiecare funcție se activează doar dacă agentul o anunță în
agentCapabilities; clientul declară doar ce implementează (fs, terminal, elicitation
form+url, plan, session.configOptions.boolean, session.compaction, session.notices;
NU subagents, NU auth terminal interactiv).

Un agent ACP trăiește într-un proces supervizor detașat (`canal_acp.py serve`), care deține
subprocesul agentului; CLI-ul/MCP-ul îi trimit comenzi prin SQLite (acp_commands) și citesc
starea/evenimentele din acp_agents/acp_events. Așa agentul supraviețuiește comenzii care
l-a pornit, fără daemon central.
"""
import argparse
import fcntl
import json
import os
import posixpath
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import canal_core as core  # noqa: E402
import canal_gandire as gandire  # noqa: E402
import canal_rulari as rulari  # noqa: E402

PROTOCOL_VERSION = 1  # ACP v1, versiunea stabilă a firului (decembrie 2026)

# Presetări verificate la 18 decembrie 2026. Fără chei în cod: autentificarea e a fiecărui
# agent (contul/abonamentul lui Mircea, prin login-ul propriu al uneltei).
PRESETS = {
    "claude": {"comanda": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
               "descriere": "Claude Code prin adaptorul oficial ACP"},
    "opencode": {"comanda": ["opencode", "acp"],
                 "descriere": "OpenCode, ACP nativ"},
    "codex": {"comanda": ["npx", "-y", "@agentclientprotocol/codex-acp"],
              "descriere": "Codex prin adaptorul ACP"},
    "antigravity": {"comanda": ["agy", "acp", "--process-per-session"],
                    "descriere": "Antigravity CLI (agy), ACP nativ oficial; login o dată cu `agy acp --login` sau sesiune interactivă"},
    "zcode": {"comanda": ["zcode-agent", "acp"],
              "descriere": "ZCode prin puntea terță zcode-agent (neoficială, nu de la Z.ai); alternativă: --comanda \"zcode-acp-server\""},
}
# Aliasuri acceptate la --preset / MCP; numele canonic se păstrează în bază.
PRESET_ALIASES = {"agy": "antigravity"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS acp_agents(
  session TEXT NOT NULL, handle TEXT NOT NULL, preset TEXT NOT NULL DEFAULT 'custom',
  comanda TEXT NOT NULL DEFAULT '[]', cwd TEXT NOT NULL DEFAULT '', pid INTEGER,
  acp_session_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pornire',
  tip TEXT NOT NULL DEFAULT 'executor', rol TEXT NOT NULL DEFAULT '', mod TEXT NOT NULL DEFAULT '',
  sarcina TEXT NOT NULL DEFAULT '', pornit_de TEXT NOT NULL DEFAULT '',
  timeout_permisiune INTEGER NOT NULL DEFAULT 120, detalii TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL, actualizat TEXT NOT NULL, PRIMARY KEY(session, handle));
CREATE TABLE IF NOT EXISTS acp_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, handle TEXT NOT NULL,
  tip TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS acp_commands(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, handle TEXT NOT NULL,
  actiune TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'asteapta',
  creat_de TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL, procesat_la TEXT);
CREATE TABLE IF NOT EXISTS acp_permissions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, handle TEXT NOT NULL,
  titlu TEXT NOT NULL DEFAULT '', detalii TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'asteapta', decis_de TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL, decis_la TEXT);
-- ACP complet (18 decembrie 2026): tabele noi, schema rămâne aditivă
CREATE TABLE IF NOT EXISTS acp_agent_sessions(
  session TEXT NOT NULL, handle TEXT NOT NULL, acp_session_id TEXT NOT NULL,
  cwd TEXT NOT NULL DEFAULT '', titlu TEXT NOT NULL DEFAULT '',
  sursa TEXT NOT NULL DEFAULT 'new', activa INTEGER NOT NULL DEFAULT 0,
  actualizat_la TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL,
  PRIMARY KEY(session, handle, acp_session_id));
CREATE TABLE IF NOT EXISTS acp_elicitations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, handle TEXT NOT NULL,
  mod TEXT NOT NULL DEFAULT 'form', mesaj TEXT NOT NULL DEFAULT '',
  schema_json TEXT NOT NULL DEFAULT '{}', url TEXT NOT NULL DEFAULT '',
  elicitation_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'asteapta', raspuns_json TEXT NOT NULL DEFAULT '',
  decis_de TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL, decis_la TEXT);
CREATE TABLE IF NOT EXISTS acp_tool_calls(
  session TEXT NOT NULL, handle TEXT NOT NULL, tool_call_id TEXT NOT NULL,
  titlu TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '', locations_json TEXT NOT NULL DEFAULT '[]',
  content_json TEXT NOT NULL DEFAULT '[]', raw_input TEXT NOT NULL DEFAULT '',
  raw_output TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL, actualizat TEXT NOT NULL,
  PRIMARY KEY(session, handle, tool_call_id));
CREATE TABLE IF NOT EXISTS acp_terminals(
  session TEXT NOT NULL, handle TEXT NOT NULL, terminal_id TEXT NOT NULL,
  comanda TEXT NOT NULL DEFAULT '', cwd TEXT NOT NULL DEFAULT '', pid INTEGER,
  status TEXT NOT NULL DEFAULT 'ruleaza', exit_code INTEGER, semnal TEXT,
  ts TEXT NOT NULL, actualizat TEXT NOT NULL,
  PRIMARY KEY(session, handle, terminal_id));
CREATE TABLE IF NOT EXISTS acp_usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, handle TEXT NOT NULL,
  used INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0,
  cost_amount REAL, cost_currency TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS acp_preset_probe(
  cheie TEXT PRIMARY KEY, preset TEXT NOT NULL DEFAULT '', comanda TEXT NOT NULL DEFAULT '[]',
  agent_info_json TEXT NOT NULL DEFAULT '{}', capabilitati_json TEXT NOT NULL DEFAULT '{}',
  metode_autentificare_json TEXT NOT NULL DEFAULT '[]',
  optiuni_config_json TEXT NOT NULL DEFAULT '[]', moduri_acp_json TEXT NOT NULL DEFAULT '{}',
  ts TEXT NOT NULL);
"""

# coloane adăugate aditiv peste bazele existente (nu ștergem nimic)
_MIGRARI = [
    ("acp_agents", "titlu", "TEXT NOT NULL DEFAULT ''"),
    ("acp_agents", "agent_info_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("acp_agents", "capabilitati_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("acp_agents", "metode_autentificare_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("acp_agents", "stare_autentificare_json", "TEXT NOT NULL DEFAULT ''"),
    ("acp_agents", "optiuni_config_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("acp_agents", "moduri_acp_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("acp_agents", "comenzi_slash_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("acp_agents", "consum_json", "TEXT NOT NULL DEFAULT ''"),
    ("acp_agents", "config_dorita_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("acp_agents", "buget_prag_atins", "INTEGER NOT NULL DEFAULT 0"),
    ("acp_agents", "buget_avertisment", "TEXT NOT NULL DEFAULT ''"),
    ("acp_agents", "mod_permisiune", "TEXT NOT NULL DEFAULT 'auto'"),
    ("acp_events", "date_json", "TEXT NOT NULL DEFAULT ''"),
    ("acp_commands", "rezultat_json", "TEXT NOT NULL DEFAULT ''"),
    ("acp_commands", "eroare", "TEXT NOT NULL DEFAULT ''"),
]


def ensure_schema(c):
    gandire.ensure_schema(c)
    core.ensure_schema_sigur(c, SCHEMA, ("acp_agents", "acp_events", "acp_commands",
                                         "acp_permissions", "acp_agent_sessions",
                                         "acp_elicitations", "acp_tool_calls", "acp_terminals",
                                         "acp_usage", "acp_preset_probe"))
    for tabel, coloana, decl in _MIGRARI:
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({tabel})")}
        if coloana not in cols:
            if c.in_transaction:
                raise core.CanalError(
                    f"migrarea coloanei {tabel}.{coloana} cere o conexiune fără tranzacție deschisă")
            try:
                c.execute(f"ALTER TABLE {tabel} ADD COLUMN {coloana} {decl}")
            except Exception as e:  # cursă între procese: altul a adăugat-o între timp
                if "duplicate column name" not in str(e):
                    raise


def _loads(text, implicit):
    try:
        v = json.loads(text) if text else implicit
    except (ValueError, TypeError):
        return implicit
    return v if isinstance(v, type(implicit)) else implicit


def preset_command(preset, comanda_custom=None):
    """Comanda de pornire pentru o presetare sau una custom (listă sau șir shell)."""
    if comanda_custom:
        cmd = shlex.split(comanda_custom) if isinstance(comanda_custom, str) else list(comanda_custom)
        if not cmd:
            raise core.CanalError("comandă ACP custom goală")
        return cmd
    p = canonical_preset(preset)
    if p not in PRESETS:
        raise core.CanalError(f"presetare ACP invalidă: {preset!r} ({' | '.join(sorted(PRESETS))} | agy=antigravity | custom cu --comanda)")
    return list(PRESETS[p]["comanda"])


def canonical_preset(preset):
    """Numele canonic al unei presetări (aliasul agy -> antigravity)."""
    p = (preset or "").strip().lower()
    return PRESET_ALIASES.get(p, p)


# ───────────────────────── capabilități, modele, conținut ─────────────────────────
def cap_supports(caps, cale):
    """Capabilitatea anunțată de agent la o cale punctată (ex. sessionCapabilities.list,
    auth.logout, promptCapabilities.image). Marker {} = suportat; boolean true = suportat;
    lipsă/null/false = nesuportat. Cinstit: fără anunț, funcția nu se cheamă."""
    nod = caps or {}
    for parte in cale.split("."):
        if not isinstance(nod, dict) or parte not in nod:
            return False
        nod = nod[parte]
    return nod is not None and nod is not False


def _opt_id(opt):
    return (opt or {}).get("id") or (opt or {}).get("configId") or ""


def flatten_select_options(opt):
    """Valorile unei opțiuni select, plate sau grupate (v1: options[] sau grupuri
    {group, name, options[]}; tolerăm și groupId din drafturi)."""
    out = []
    for o in (opt or {}).get("options") or []:
        if not isinstance(o, dict):
            continue
        if isinstance(o.get("options"), list):  # grup
            for sub in o["options"]:
                if isinstance(sub, dict) and sub.get("value") is not None:
                    out.append({"value": sub["value"], "name": sub.get("name") or str(sub["value"]),
                                "description": sub.get("description") or "",
                                "grup": o.get("name") or ""})
        elif o.get("value") is not None:
            out.append({"value": o["value"], "name": o.get("name") or str(o["value"]),
                        "description": o.get("description") or "", "grup": ""})
    return out


def model_option(optiuni_config):
    """Opțiunea de configurare a modelului: category=model, altfel id/nume cu «model»."""
    for opt in optiuni_config or []:
        if isinstance(opt, dict) and opt.get("category") == "model":
            return opt
    for opt in optiuni_config or []:
        if isinstance(opt, dict) and "model" in (_opt_id(opt) + " " + (opt.get("name") or "")).lower():
            return opt
    return None


def models_from_config(optiuni_config):
    """Modelele disponibile anunțate de agent: [{id, nume, descriere, curent}].
    Gol dacă agentul nu anunță opțiuni — nu inventăm liste de modele."""
    opt = model_option(optiuni_config)
    if not opt:
        return []
    curent = opt.get("currentValue")
    return [{"id": o["value"], "nume": o["name"], "descriere": o["description"],
             "grup": o["grup"], "curent": o["value"] == curent}
            for o in flatten_select_options(opt)]


_BUGET_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(k|m|mii|milioane)?\s*"
                       r"(tokeni|tokens|usd|eur|\$|€|credite|credits)?", re.I)


# blocuri de conținut ACP și capabilitatea care le permite în prompt
_BLOC_CAP = {"image": "promptCapabilities.image", "audio": "promptCapabilities.audio",
             "resource": "promptCapabilities.embeddedContext"}


def validate_content_blocks(blocuri, caps=None):
    """Validează blocurile de prompt contra schemei ACP v1 și a promptCapabilities
    anunțate (dacă sunt cunoscute). text/resource_link sunt mereu permise."""
    if not isinstance(blocuri, list) or not blocuri:
        raise AcpError("promptul are nevoie de cel puțin un bloc de conținut")
    for b in blocuri:
        if not isinstance(b, dict) or not b.get("type"):
            raise AcpError(f"bloc de conținut invalid: {b!r}")
        tip = b["type"]
        if tip == "text" and not isinstance(b.get("text"), str):
            raise AcpError("blocul text are nevoie de câmpul «text»")
        elif tip in ("image", "audio") and not (b.get("data") and b.get("mimeType")):
            raise AcpError(f"blocul {tip} are nevoie de «data» (base64) și «mimeType»")
        elif tip == "resource_link" and not (b.get("uri") and b.get("name")):
            raise AcpError("blocul resource_link are nevoie de «uri» și «name»")
        elif tip == "resource":
            res = b.get("resource") or {}
            if not res.get("uri") or not ("text" in res or "blob" in res):
                raise AcpError("blocul resource are nevoie de resource.uri și resource.text/blob")
        elif tip not in ("text", "image", "audio", "resource", "resource_link"):
            raise AcpError(f"tip de bloc necunoscut în ACP v1: {tip!r} "
                           "(text | image | audio | resource | resource_link)")
        if caps is not None and tip in _BLOC_CAP and not cap_supports(caps, _BLOC_CAP[tip]):
            raise AcpError(f"agentul nu anunță {_BLOC_CAP[tip]} — blocul «{tip}» nu se trimite")
    return blocuri


# ───────────────────────── politici de permisiune (aplicate, nu declarative) ─────────────────────────
# Categorii de unealtă ACP (toolCall.kind): read/search/fetch = citire; edit/delete/move =
# scriere; execute = rulare. Ireversibilul se recunoaște și din textul comenzii/titlului.
_KIND_CATEGORIE = {"read": "citire", "search": "citire", "fetch": "citire", "think": "citire",
                   "edit": "scriere", "delete": "scriere", "move": "scriere",
                   "execute": "rulare", "switch_mode": "altul", "other": "altul"}
_IREVERSIBIL_RE = re.compile(
    r"(\bgit\s+(push|reset\s+--hard|clean\b[^\n]*-[a-z]*f|branch\s+-D|tag\s+-d|stash\s+(drop|clear))"
    r"|\b(rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|rmdir\s+/s|shred|mkfs(\.\w+)?|dd\s+(if|of)=|"
    r"sudo|doas|drop\s+(table|database|schema)|truncate(\s+table)?|delete\s+from\s+\w+\s*(;|$)|"
    r"force[- ]push|push\s+.*--force|deploy|publish|npm\s+publish|cargo\s+publish|twine\s+upload|"
    r"curl[^|]*\|\s*(ba|z)?sh|wget[^|]*\|\s*(ba|z)?sh|chmod\s+(-R\s+)?(777|a\+w)|chmod\s+-R|"
    r"chown\s+-R|systemctl\s+(stop|disable|mask|poweroff|reboot)|kill\s+-9|pkill\s+-9|"
    r"shutdown|reboot|poweroff|docker\s+(rm|rmi|system\s+prune|volume\s+rm)|"
    r"kubectl\s+delete|terraform\s+(destroy|apply)|helm\s+(uninstall|delete)|"
    r"gh\s+(release|repo\s+delete)|aws\s+\w+\s+(delete|terminate)|gcloud\s+.*\bdelete\b)\b)", re.I)
# căi sensibile (secrete/hook-uri/config de agent): atingerea lor nu trece automat.
# B-M4: și .git/config (remote-uri cu credențiale, core.hooksPath), hook-urile
# ca fișier (.agents/hooks.json, nu doar directorul), configul Codex
# (.codex/config.toml), aws-credentials, .docker/config.json (auth de
# registry) și nume cu secret/token ca COMPONENTĂ (auth_token.py, mysecret.txt,
# tokens.json) — nu ca subșir: tokenizer.py / tokenize.py / secretary.md sunt
# cod/documente obișnuite, nu secrete (fals-pozitiv închis fără gaură pe
# formele reale; «tokenfile.txt» rămâne în afara, nume ambiguu).
_SENSIBIL_RE = re.compile(
    r"(^|/)(\.env(\..*)?|\.netrc|\.npmrc|credentials(\.json)?|\.git-credentials|"
    r"aws[-_]credentials(\..*)?|\.docker/config(\.json)?\b|"
    r"id_(rsa|ed25519|ecdsa|dsa)|\.ssh/|\.aws/|\.gnupg/|\.kube/|\.azure/|"
    r"\.agents/hooks(\.json|/)|\.claude/settings|\.zcode/config|\.codex/config|"
    r"\.mcp\.json|\.git/(hooks/|config\b)|check_rezerva\.sh|"
    r"[^/]*[._-](?:secret|token)s?(?:[._-][^/]*|(?=/|$))|"
    r"(?:secret|token)s?(?:[._-][^/]*|(?=/|$))|"
    r"[^/]*(?:secret|token)s?\.[^/]+|"
    r"[^/]*\.(pem|key|p12|pfx|keystore))", re.I)
_NUME_SECRET_RE = re.compile(
    r"(?:^|[._-])(?:secret|token)s?(?:[._-]|$)|(?:secret|token)s?\.[^.]+$",
    re.I)
# nivelul de încredere minim per categorie (contractul de intrare leagă cu adevărat)
_CATEGORIE_NIVEL = {"citire": "citire", "scriere": "scriere-rezervata",
                    "rulare": "rulari", "altul": "comentariu"}


# Redactarea secretelor din intrarea uneltelor (B-M8): owner-ul vede intrarea
# reală, dar nu secretul. Vechea expresie redacta doar cuvântul «Bearer» și
# lăsa tokenul de după el. Acoperim: Authorization (cu sau fără schemă
# Bearer/Basic/Token), Bearer/Basic de sine stătător (inclusiv «Bearer: X»),
# Cookie/Set-Cookie, flag-uri CLI cu spațiu sau «=» (--api-key X, --token X),
# perechi cheie=valoare / "cheie": "valoare" pentru token/secret/password/
# api-key/«api key»/etc., parametri de query (?key=, ?auth=, &token=…) și
# userinfo în URL (val 2c: formele cu spațiu/două puncte/query scăpau).
# Valoarea redactată e tot ce urmează până la spațiu/ghilimea/virgulă
# (la Cookie: până la capătul liniei/ghilimelei — toată valoarea e secretă).
_CHEI_SECRETE = (r"(?:x-)?(?:api[ _-]?key|access[ _-]?key|secret[ _-]?key|"
                 r"client[_-]?secret|private[ _-]?key|auth[_-]?token|access[_-]?token|"
                 r"refresh[_-]?token|token|secret|password|passwd)")
_REDACT_RE = [
    (re.compile(r"(?i)(authorization[\"'\s:=]+)(?:bearer|basic|token)?\s*[^\"'\s,}]+"),
     r"\1***"),
    # Cookie/Set-Cookie: toată valoarea (perechi nume=valoare cu «;») e secretă
    (re.compile(r"(?i)((?:set-)?cookie[\"']?\s*[:=]\s*[\"']?)[^\"'\r\n]+"),
     r"\1***"),
    # flag CLI: --api-key X / --token=X / --password: X (valoare citată sau nu)
    (re.compile(r"(?i)(--(?:api[-_]?key|access[-_]?token|auth[-_]?token|"
                r"refresh[-_]?token|client[-_]?secret|token|secret|password|"
                r"passwd|auth|key)(?:\s*[:=]\s*|\s+))"
                r"(?:\"[^\"]*\"|'[^']*'|[^\s\"',}\]]+)"),
     r"\1***"),
    # parametri de query cu secret: ?key=… &auth=… ?api_key=… &token=…
    (re.compile(r"(?i)([?&](?:key|auth|api[_-]?key|access[_-]?token|"
                r"auth[_-]?token|refresh[_-]?token|token|secret|password|"
                r"passwd|signature|sig)=)[^&\s\"'#,}]+"),
     r"\1***"),
    # valoare între ghilimele (poate conține spații): se maschează întreagă
    (re.compile(r"(?i)([\"']?" + _CHEI_SECRETE + r"[\"']?\s*[:=]\s*\")[^\"]*(\")"),
     r"\1***\2"),
    (re.compile(r"(?i)([\"']?" + _CHEI_SECRETE + r"[\"']?\s*[:=]\s*')[^']*(')"),
     r"\1***\2"),
    (re.compile(r"(?i)\b(bearer|basic)(?:\s*[:=]\s*|\s+)[^\"'\s,}]+"), r"\1 ***"),
    (re.compile(r"(?i)([\"']?" + _CHEI_SECRETE + r"[\"']?\s*[:=]\s*[\"']?)"
                r"[^\"'\s,}]+"),
     r"\1***"),
    (re.compile(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@"), r"\1***@"),
]


def redacteaza(text):
    """Textul cu secretele mascate (***), pentru afișare/stocare sigură."""
    out = text or ""
    for rx, repl in _REDACT_RE:
        out = rx.sub(repl, out)
    return out


def _redacteaza_obiect(obj):
    """Obiect JSON-abil cu secretele mascate în toate șirurile lui (content/
    date de eveniment/locations): serializăm, redactăm, parsăm înapoi —
    tiparele păstrează ghilimelele/structură; la eșec de parsare întoarcem
    forma redactată ca text, niciodată originalul."""
    if obj is None:
        return None
    brut = json.dumps(obj, ensure_ascii=False)
    redactat = redacteaza(brut)
    if redactat == brut:
        return obj
    try:
        return json.loads(redactat)
    except ValueError:
        return redactat


def _cale_normalizata(cale):
    """Normalizare POSIX înainte de regex-ul de căi sensibile (val 2c):
    «repo//.git//config», «x/.git/./config», «./.env», «a/../.env» sunt
    aceeași cale ca forma canonică — fără normalizare, «//» și «/./»
    ocoleau _SENSIBIL_RE (care cere «.git/config» cu un singur «/»)."""
    p = str(cale or "").strip().replace(os.sep, "/")
    p = re.sub(r"/+", "/", p)  # normpath POSIX păstrează «//» inițial
    return posixpath.normpath(p) if p else p


def _cale_sensibila(cale):
    return bool(_SENSIBIL_RE.search(_cale_normalizata(cale)))


_FS_SENSIBIL_BAZA = {".env", ".netrc", ".npmrc", "credentials", "credentials.json",
                     ".git-credentials", "aws-credentials", "aws_credentials",
                     "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}
_FS_SENSIBIL_EXT = (".pem", ".key", ".p12", ".pfx", ".keystore")
_FS_SENSIBIL_DIR = {".ssh", ".aws", ".gnupg", ".azure", ".kube"}


def este_cale_sensibila(ap):
    baza = os.path.basename(ap).lower()
    parti = {p.lower() for p in ap.split(os.sep)}
    return (baza in _FS_SENSIBIL_BAZA or baza.startswith(".env.")
            or baza.endswith(_FS_SENSIBIL_EXT)
            or bool(_NUME_SECRET_RE.search(baza))
            or bool(parti & _FS_SENSIBIL_DIR)
            or _cale_sensibila(ap))


def _portal_ports():
    """Porturile API-ului canalului: implicitul, CANAL_PORT și portul serverului
    viu din data/server.port (scris de canal_server la pornire) — supervizorul
    pornit din CLI fără CANAL_PORT în mediu știe astfel portul real, nu doar
    8766. Fișierul poartă și pid-ul; un pid mort = port uitat, ignorat."""
    ports = {8766}
    raw = (os.environ.get("CANAL_PORT") or "").strip()
    if raw:
        try:
            p = int(raw)
            if 0 < p < 65536:
                ports.add(p)
        except ValueError:
            pass
    try:
        with open(os.path.join(core.DATA, "server.port"), encoding="utf-8") as f:
            parti = f.read().split()
        port, pid = int(parti[0]), int(parti[1])
        os.kill(pid, 0)
        if 0 < port < 65536:
            ports.add(port)
    except (OSError, ValueError, IndexError):
        pass
    return ports


# nume sensibile fără punct/slash, recunoscute și ca token singur în comandă
_NUME_SENSIBILE_EXACTE = {".env", ".netrc", ".npmrc", "credentials",
                          ".git-credentials", "aws-credentials",
                          "aws_credentials", "id_rsa", "id_ed25519",
                          "id_ecdsa", "id_dsa"}


def _cai_sensibile_din_text(text):
    """Căile sensibile dintr-un text liber (titlul uneltei / comanda execute):
    «cat .env», «citește repo//.git//config», «--file=.ssh/id_rsa» nu mai
    trec doar pentru că unealta n-a declarat locations/path (val 2c).
    Tokenul trebuie să arate a cale (slash, punct sau nume sensibil exact),
    ca menționarea cuvântului «token» într-un titlu să nu blocheze degeaba."""
    gasite = []
    for brut in re.split(r"[\s\"'`<>()\[\]{}|;&]+", text or ""):
        token = brut.lstrip(",:").rstrip(",.:").split("=", 1)[-1].strip(",")
        # «path:.env» / «--file:.ssh/id_rsa»: candidatul e și sufixul după «:»
        for candidat in {token, token.rsplit(":", 1)[-1]}:
            if not candidat:
                continue
            baza = candidat.rstrip("/").rsplit("/", 1)[-1].lower()
            if "/" not in candidat and "." not in candidat \
                    and baza not in _NUME_SENSIBILE_EXACTE:
                continue
            if _cale_sensibila(candidat) and candidat not in gasite:
                gasite.append(candidat)
    return gasite


# cheile sub care agenții declară căi în rawInput (val 2c: filename/file/
# paths/input.path/target scăpau — doar path/file_path/cwd erau citite)
_CHEI_CALE = ("path", "file_path", "filePath", "filename", "file_name", "file",
              "target", "cwd", "directory", "dir")
_CHEI_URL = ("url", "href", "uri")


def _colecteaza_din_raw(raw, cai, urluri, comenzi):
    """Parcurge recursiv rawInput (input/args imbricate): căi din cheile de
    cale + lista «paths», URL-uri din url/href/uri, texte de comandă din
    command/cmd/args/argv/script (pentru scanarea execute)."""
    if isinstance(raw, dict):
        for cheie, valoare in raw.items():
            k = str(cheie).lower()
            if k in _CHEI_CALE and isinstance(valoare, str) and valoare:
                if valoare not in cai:
                    cai.append(valoare)
            elif k == "paths" and isinstance(valoare, (list, tuple)):
                for item in valoare:
                    if isinstance(item, str) and item and item not in cai:
                        cai.append(item)
                    else:
                        _colecteaza_din_raw(item, cai, urluri, comenzi)
            elif k in _CHEI_URL and isinstance(valoare, str) and valoare:
                if valoare not in urluri:
                    urluri.append(valoare)
            elif k in ("command", "cmd", "script") and isinstance(valoare, str):
                comenzi.append(valoare)
            elif k in ("command", "cmd", "args", "argv") \
                    and isinstance(valoare, (list, tuple)):
                comenzi.append(" ".join(str(a) for a in valoare))
            if isinstance(valoare, (dict, list, tuple)):
                _colecteaza_din_raw(valoare, cai, urluri, comenzi)
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            _colecteaza_din_raw(item, cai, urluri, comenzi)


def classify_tool(tool_call):
    tc = tool_call or {}
    kind = (tc.get("kind") or "other").strip().lower()
    categorie = _KIND_CATEGORIE.get(kind, "altul")
    raw = tc.get("rawInput") or {}
    text = " ".join(str(x) for x in (tc.get("title"), json.dumps(raw, ensure_ascii=False)))
    ireversibil = bool(_IREVERSIBIL_RE.search(text)) or kind == "delete"
    cai = [loc.get("path") for loc in (tc.get("locations") or []) if isinstance(loc, dict) and loc.get("path")]
    urluri, comenzi = [], []
    _colecteaza_din_raw(raw, cai, urluri, comenzi)
    for url_titlu in re.findall(r"(?:https?|file|ftp)://[^\s\"'<>]+",
                                tc.get("title") or "", flags=re.I):
        if url_titlu not in urluri:
            urluri.append(url_titlu)
    if isinstance(raw, str) and kind == "execute":
        comenzi.append(raw)
    # titlul ajunge în evenimente/postări/cererea owner: redactat de la sursă
    titlu = redacteaza((tc.get("title") or kind or "unealtă").strip())
    # căi sensibile din titlu (orice unealtă de lucru) și din comanda execute,
    # nu doar din căile declarate structurat (val 2c)
    sensibile_text = []
    if kind != "think":
        sensibile_text = _cai_sensibile_din_text(tc.get("title") or "")
    if kind == "execute":
        for cmd in comenzi:
            for cale in _cai_sensibile_din_text(cmd):
                if cale not in sensibile_text:
                    sensibile_text.append(cale)
    return {"kind": kind, "categorie": categorie, "ireversibil": ireversibil, "cai": cai,
            "comenzi": comenzi,
            "url": urluri[0] if urluri else "", "urluri": urluri, "raw": raw,
            "cai_sensibile_text": sensibile_text,
            "titlu": titlu}


# Legea permisiunilor (decizie owner, 18 dec 2026; implicitul rafinat 19 dec 2026)
# — doar două stări:
#   deplin   = acces absolut: lege. Nicio poartă, nicio excepție, nicio
#              re-întrebare — nici pentru uneltele canalului. E implicitul la
#              invitare de către owner: încrederea e în invitație.
#   intreaba = owner-ul decide fiecare operație, în chat. Opțiune explicită
#              la invitare (agent de test/necunoscut) sau implicitul când un
#              non-owner pornește un agent — deplin îl acordă doar owner-ul.
# Valorile vechi din bază («auto», «plan») se tratează «intreaba».
MODURI_PERMISIUNE = ("intreaba", "deplin")

# Răspunsul exact prin care un agent trezit de un mesaj neadresat alege
# tăcerea: supervizorul îl suprimă, nu ajunge mesaj în chat.
TACERE = "[[tac]]"


def _norm_mod_permisiune(mod):
    return "deplin" if (mod or "").strip().lower() == "deplin" else "intreaba"


def rezolva_mod_permisiune(c, sid, de, handle, mod=None):
    """Modul efectiv la (re)pornire: explicitul câștigă; fără explicit, un
    agent existent își păstrează modul (repornirea nu-l coboară tăcut), iar
    unul nou invitat de owner primește `deplin` (încrederea e în invitație),
    pornit de non-owner primește `intreaba`."""
    if mod is not None and str(mod).strip():
        return _norm_mod_permisiune(mod)
    ensure_schema(c)
    row = c.execute("SELECT mod_permisiune FROM acp_agents WHERE session=? AND handle=?",
                    (sid, handle)).fetchone()
    if row:
        return _norm_mod_permisiune(row["mod_permisiune"])
    return "deplin" if de == "owner" else "intreaba"


def mod_permisiune_agent(c, sid, handle):
    ensure_schema(c)
    row = c.execute("SELECT mod_permisiune FROM acp_agents WHERE session=? AND handle=?",
                    (sid, handle)).fetchone()
    mod = (row["mod_permisiune"] if row else "intreaba") or "intreaba"
    return "deplin" if mod == "deplin" else "intreaba"


def seteaza_mod_permisiune(c, sid, de, handle, mod):
    """Legea permisiunilor (owner, 18 dec 2026): accesul deplin îl acordă și
    ți-l retrage DOAR owner-ul, inclusiv pe un agent deja pornit (supervizorul
    citește modul din bază la fiecare decizie, deci schimbarea e imediată)."""
    mod = "deplin" if (mod or "").strip().lower() == "deplin" else "intreaba"
    if de != "owner":
        raise core.CanalError("accesul deplin îl acordă doar owner-ul")
    if not get_agent(c, sid, handle):
        raise core.CanalError(f"nu există agent ACP «{handle}» în sesiune")
    c.execute("UPDATE acp_agents SET mod_permisiune=?, actualizat=? WHERE session=? AND handle=?",
              (mod, core.now(), sid, handle))
    core.bump(c)
    if mod == "deplin":
        text = (f"🔓 owner-ul i-a acordat acces deplin lui `{handle}` — lege: "
                "nicio aprobare nu mai e cerută, fără excepții.")
    else:
        text = (f"🔒 owner-ul i-a retras accesul deplin lui `{handle}` — fiecare "
                "unealtă îi cere de acum acordul owner-ului în chat.")
    core.post(c, sid, "owner", text, tip="decizie", sistem=True)
    return {"handle": handle, "mod_permisiune": mod}


def evaluate_permission(c, sid, handle, params):
    """Decizia canalului pentru un session/request_permission: ('allow'|'reject'|'ask', motiv).

    Legea permisiunilor (decizie owner, 18 dec 2026) — doar două stări:
      * «deplin» (acordat de owner prin CLI/UI/API) = lege: allow la orice,
        fără nicio poartă și fără nicio excepție — nici tip necunoscut, nici
        rețea, nici ireversibil, nici uneltele canalului însuși;
      * altfel = owner-ul decide fiecare operație (ask), în chat."""
    ensure_schema(c)
    tc = classify_tool((params or {}).get("toolCall"))
    if mod_permisiune_agent(c, sid, handle) == "deplin":
        return "allow", f"acces deplin (lege): {tc['titlu']}"
    return "ask", f"{tc['titlu']} — agentul nu are acces deplin; owner-ul decide"


def choose_option(options, allow):
    """Opțiunea ACP corespunzătoare deciziei. Aprobarea e DOAR `allow_once`:
    niciodată `allow_always` (nici ca fallback) — acordul e per operație, nu un
    cec în alb pentru restul sesiunii. Dacă agentul oferă doar `allow_always`,
    întoarcem `cancelled` (nu aprobăm), iar supervizorul spune clar de ce.
    Refuzul poate folosi `reject_always` ca fallback: refuzul pentru restul
    sesiunii e direcția sigură."""
    opts = [o for o in (options or []) if isinstance(o, dict) and o.get("optionId")]
    if allow:
        for o in opts:
            if o.get("kind") == "allow_once":
                return {"outcome": "selected", "optionId": o["optionId"]}
        return {"outcome": "cancelled"}
    for kind in ("reject_once", "reject_always"):
        for o in opts:
            if o.get("kind") == kind:
                return {"outcome": "selected", "optionId": o["optionId"]}
    return {"outcome": "cancelled"}


def _doar_allow_always(options):
    """Agentul oferă aprobare, dar numai `allow_always` (fără `allow_once`)?"""
    kinds = {o.get("kind") for o in (options or []) if isinstance(o, dict)}
    return "allow_always" in kinds and "allow_once" not in kinds


_PERMISIV_RE = re.compile(
    r"(bypass|yolo|full[-_ ]?access|dangerously|auto[-_ ]?approve|approval[-_ ]?never|"
    r"sandbox[-_ ]?(off|none|disabled)|permission[-_ ]?(bypass|none|off)|unrestricted|"
    r"accept[-_ ]?all|always[-_ ]?allow)", re.I)


def _valoare_permisiva(nume, valoare):
    """Opțiune/mod ACP care slăbește permisiunile agentului (B-M9)."""
    text = f"{nume}={valoare}".lower()
    if _PERMISIV_RE.search(text):
        return True
    return bool(re.search(r"(permission|approval|sandbox)", str(nume), re.I)
                and str(valoare).strip().lower() in ("off", "none", "never", "false", "0", "disabled"))


def verifica_config_permisiva(de, config=None, mod_acp=None):
    if de == "owner":
        return
    for nume, valoare in (config or {}).items():
        if _valoare_permisiva(nume, valoare):
            raise core.CanalError(
                f"opțiunea ACP «{nume}={valoare}» slăbește permisiunile agentului — "
                "o setează doar owner-ul")
    if mod_acp and _valoare_permisiva("mod", mod_acp):
        raise core.CanalError(
            f"modul ACP «{mod_acp}» e permisiv (bypass/yolo/full-access) — îl setează doar owner-ul")


def verifica_pornire(c, sid, de, mod_permisiune=None, comanda=None, cwd=None,
                     config=None, mod_acp=None, comanda_owner=False, mod_pastrat=False):
    """Garda anti-escaladare la pornirea unui agent (MCP/API/CLI/transfer):
    accesul deplin îl acordă doar owner-ul, prin CLI/UI/API. Valorile vechi de
    mod se normalizează la «intreaba»."""
    # fără mod explicit: owner-ul invită cu deplin, non-owner cu intreaba
    mod_permisiune = (_norm_mod_permisiune(mod_permisiune)
                      if mod_permisiune is not None and str(mod_permisiune).strip()
                      else ("deplin" if de == "owner" else "intreaba"))
    if de == "owner":
        return mod_permisiune
    if cwd:
        sesiune = core.get_session(c, sid)
        radacini = [os.path.realpath(core.ROOT)]
        pdir = sesiune["project_dir"] if "project_dir" in sesiune.keys() else ""
        if pdir:
            radacini.append(os.path.realpath(pdir))
        tinta = os.path.realpath(cwd if os.path.isabs(cwd) else os.path.join(core.ROOT, cwd))
        if not any(tinta == r or tinta.startswith(r + os.sep) for r in radacini):
            raise core.CanalError(
                f"cwd «{cwd}» e în afara workspace-ului sesiunii — un cwd arbitrar îl setează doar owner-ul")
    verifica_config_permisiva(de, config, mod_acp)
    if mod_permisiune == "deplin" and not mod_pastrat:
        # mod_pastrat: repornirea propriului agent păstrează deplin-ul acordat
        # deja de owner — nu e o acordare nouă, deci nu e escaladare
        raise core.CanalError(
            "nu poți porni un agent cu acces deplin — accesul absolut e lege și "
            "îl acordă doar owner-ul (CLI/UI/API), nu prin MCP/transfer")
    # B-C1: comandă custom = execuție arbitrară ca utilizatorul local; cwd arbitrar
    # la fel. Doar owner-ul. Excepția: regula de rutare cu comandă setată DE owner
    # (comanda_owner) e autorizarea lui, nu a apelantului.
    if comanda and not comanda_owner:
        raise core.CanalError(
            "comandă ACP custom poate da doar owner-ul — o comandă arbitrară e execuție "
            "locală, nu un privilegiu de agent; folosește o presetare cunoscută")
    return mod_permisiune


def verifica_control(c, sid, de, handle):
    """Proprietatea la controlul unui agent ACP: owner-ul (CLI/UI/API) sau cel
    care l-a pornit (`pornit_de`). Alt participant nu-i dă prompt/config/mod/
    sesiune/oprire agentului altuia."""
    if de == "owner":
        return get_agent(c, sid, handle)
    agent = get_agent(c, sid, handle)
    if not agent:
        raise core.CanalError(f"nu există agent ACP «{handle}» în sesiune")
    if agent.get("pornit_de") != de:
        raise core.CanalError(
            f"agentul ACP «{handle}» a fost pornit de «{agent.get('pornit_de') or '?'}» — "
            "îl controlează doar cel care l-a pornit; owner-ul controlează prin CLI/UI/API")
    return agent


# Mediu curățat pentru agenți/terminale (B-M5): politicile sunt cooperative
# (agentul rulează ca utilizatorul local, nu e sandbox), dar secretele din
# mediul părintelui nu se moștenesc degeaba. Cheile proprii ale uneltelor AI
# rămân — fără ele agentul nu pornește; restul (GitHub/AWS/tokeni) pleacă.
_ENV_PASTRATE = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
                 "GOOGLE_APPLICATION_CREDENTIALS", "CLAUDE_CODE_OAUTH_TOKEN"}
_ENV_SECRET_RE = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|ACCESS_KEY|PRIVATE|"
                            r"CREDENTIAL|AUTH_TOKEN|AUTH_KEY|AUTHORIZATION|SESSION|COOKIE|AWS_|GITHUB_|GH_|GITLAB_|"
                            r"NPM_|DOCKER_|KUBE|VAULT|SSH_AUTH)", re.I)


def mediu_curat(extra=None):
    env = {k: v for k, v in os.environ.items()
           if k in _ENV_PASTRATE or not _ENV_SECRET_RE.search(k)}
    env.pop("SSH_AUTH_SOCK", None)
    # legătura de identitate MCP e doar în configul injectat agentului (D1),
    # nu moștenită prin mediul supervizorului/agentului spre alte procese
    env.pop("CANAL_MCP_HANDLE", None)
    env.pop("CANAL_MCP_SESIUNE", None)
    if extra:
        env.update(extra)
    return env


# ───────────────────────── client ACP (stdio, NDJSON) ─────────────────────────
class AcpError(core.CanalError):
    pass


class AcpClient:
    """Client ACP v1 complet și onest: declară doar ce implementează (fs read/write,
    terminal, elicitation form+url, plan, config boolean, compactare, notice — fiecare
    doar dacă handlerul e dat). Notificările session/update merg la on_update; cererile
    agentului (request_permission, fs/*, terminal/*, elicitation/create) la handlerele
    date, pe fire separate ca să nu blocheze fluxul. Metodele opționale se cheamă doar
    dacă agentul le anunță (vezi supports())."""

    def __init__(self, comanda, cwd, env=None, on_update=None, on_permission=None,
                 on_fs_read=None, on_fs_write=None, on_elicitation=None, on_terminal=None,
                 on_notification=None, on_thread_exit=None, timeout=30):
        self.comanda = list(comanda)
        self.cwd = cwd
        self.env = env
        self.on_update = on_update or (lambda params: None)
        self.on_permission = on_permission  # (params) -> outcome dict; implicit: refuz
        self.on_fs_read = on_fs_read
        self.on_fs_write = on_fs_write
        self.on_elicitation = on_elicitation  # (params, request_id) -> {action, content?}
        self.on_terminal = on_terminal  # (method, params) -> result dict
        self.on_notification = on_notification  # (method, params) pentru restul notificărilor
        self.on_thread_exit = on_thread_exit
        self.timeout = timeout
        self.proc = None
        self.session_id = ""
        self.agent_info = {}
        self.agent_capabilities = {}
        self.auth_methods = []
        self.config_options = []
        self.modes = {}
        self.available_commands = []
        self.usage = None
        self.title = ""
        self._next_id = 0
        self._pending = {}
        self._prompt_lock = threading.Lock()  # un singur prompt activ: fără suprapuneri
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._reader = None
        self._stderr_thread = None
        self._handler_threads = set()
        self._stderr_linii = []
        self._inchis = threading.Event()

    def supports(self, cale):
        return cap_supports(self.agent_capabilities, cale)

    def require(self, cale, metoda):
        if not self.supports(cale):
            raise AcpError(f"agentul nu anunță capabilitatea «{cale}» — {metoda} nu se cheamă")

    # — transport —
    def start(self):
        exe = self.comanda[0]
        if os.sep not in exe and shutil.which(exe) is None:
            raise AcpError(f"binarul ACP «{exe}» nu e în PATH — instalează unealta sau dă --comanda custom")
        try:
            self.proc = subprocess.Popen(
                self.comanda, cwd=self.cwd,
                env=rulari.marcheaza_origin(dict(self.env)) if self.env is not None
                else rulari.marcheaza_origin(mediu_curat()),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", bufsize=1, start_new_session=True)
        except FileNotFoundError:
            raise AcpError(f"binarul ACP «{exe}» nu s-a găsit — instalează unealta sau dă --comanda custom")
        except OSError as e:
            raise AcpError(f"binarul ACP «{exe}» nu a putut fi pornit: {e}")
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._stderr_thread = threading.Thread(target=self._stderr_loop, daemon=True)
        self._stderr_thread.start()
        return self

    def _stderr_loop(self):
        try:
            for linie in self.proc.stderr:
                self._stderr_linii.append(linie.rstrip())
                del self._stderr_linii[:-50]
        except (ValueError, OSError):
            pass

    def _send(self, obj):
        linie = json.dumps(obj, ensure_ascii=False)
        with self._write_lock:
            if self.proc is None or self.proc.poll() is not None:
                raise AcpError("procesul agentului ACP nu mai trăiește"
                               + (f" (stderr: {self._stderr_linii[-1]})" if self._stderr_linii else ""))
            self.proc.stdin.write(linie + "\n")
            self.proc.stdin.flush()

    def request(self, method, params=None, timeout=None):
        with self._lock:
            self._next_id += 1
            rid = self._next_id
        ev = threading.Event()
        slot = {}
        with self._lock:
            self._pending[rid] = (ev, slot)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        except Exception:
            with self._lock:
                self._pending.pop(rid, None)
            raise
        if not ev.wait(timeout or self.timeout):
            with self._lock:
                self._pending.pop(rid, None)
            raise AcpError(f"timeout la {method} ({timeout or self.timeout}s) — agentul nu răspunde")
        if "error" in slot:
            err = slot["error"] or {}
            raise AcpError(f"{method}: eroare ACP {err.get('code')}: {err.get('message')}")
        return slot.get("result") or {}

    def notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def _read_loop(self):
        try:
            for linie in self.proc.stdout:
                linie = linie.strip()
                if not linie:
                    continue
                try:
                    msg = json.loads(linie)
                except ValueError:
                    continue  # zgomot non-JSON pe stdout: îl ignorăm, protocolul e NDJSON
                if not isinstance(msg, dict):
                    continue
                if "method" in msg and "id" in msg:
                    # cerere de la agent (request_permission, fs/*): fir separat, poate aștepta owner-ul
                    fir = threading.Thread(target=self._handle_agent_request, args=(msg,), daemon=True)
                    with self._lock:
                        self._handler_threads = {t for t in self._handler_threads if t.is_alive()}
                        self._handler_threads.add(fir)
                    fir.start()
                elif "method" in msg:
                    try:
                        if msg["method"] == "session/update":
                            self._track_update(msg.get("params") or {})
                            self.on_update(msg.get("params") or {})
                        elif self.on_notification:
                            self.on_notification(msg["method"], msg.get("params") or {})
                    except Exception as e:  # noqa: BLE001 — jurnalizarea nu are voie să rupă fluxul
                        print(f"[canal_acp] avertisment update/notificare: {e}", file=sys.stderr)
                elif "id" in msg:
                    with self._lock:
                        slot_ev = self._pending.pop(msg["id"], None)
                    if slot_ev:
                        ev, slot = slot_ev
                        if "error" in msg:
                            slot["error"] = msg["error"]
                        else:
                            slot["result"] = msg.get("result")
                        ev.set()
        except (ValueError, OSError):
            pass
        finally:
            self._inchis.set()
            with self._lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for ev, slot in pending:
                slot["error"] = {"code": -32000, "message": "procesul agentului s-a închis"}
                ev.set()
            if self.on_thread_exit:
                try:
                    self.on_thread_exit()
                except Exception:
                    pass

    def _handle_agent_request(self, msg):
        method, params = msg.get("method"), msg.get("params") or {}
        try:
            if method == "session/request_permission":
                outcome = self.on_permission(params) if self.on_permission else {"outcome": "cancelled"}
                result = {"outcome": outcome}
            elif method == "fs/read_text_file":
                if not self.on_fs_read:
                    raise AcpError("fs/read_text_file nedeclarat")
                result = {"content": self.on_fs_read(params)}
            elif method == "fs/write_text_file":
                if not self.on_fs_write:
                    raise AcpError("fs/write_text_file nedeclarat")
                self.on_fs_write(params)
                result = {}
            elif method == "elicitation/create":
                if not self.on_elicitation:
                    # fără capabilitate anunțată: -32601, ca orice metodă negated
                    self._send({"jsonrpc": "2.0", "id": msg["id"],
                                "error": {"code": -32601,
                                          "message": "elicitation nedeclarat de client"}})
                    return
                result = self.on_elicitation(params, msg["id"])
            elif method.startswith("terminal/"):
                if not self.on_terminal:
                    self._send({"jsonrpc": "2.0", "id": msg["id"],
                                "error": {"code": -32601,
                                          "message": "terminal nedeclarat de client"}})
                    return
                result = self.on_terminal(method, params)
            else:
                self._send({"jsonrpc": "2.0", "id": msg["id"],
                            "error": {"code": -32601, "message": f"metodă neimplementată de client: {method}"}})
                return
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        except Exception as e:  # noqa: BLE001 — eroarea ajunge la agent ca răspuns JSON-RPC
            try:
                self._send({"jsonrpc": "2.0", "id": msg["id"],
                            "error": {"code": -32000, "message": str(e)}})
            except Exception:
                pass
        finally:
            if self.on_thread_exit:
                try:
                    self.on_thread_exit()
                except Exception:
                    pass

    # — starea urmărită din update-uri (config/moduri/comenzi/consum/titlu) —
    def _track_update(self, params):
        upd = params.get("update") or {}
        fel = upd.get("sessionUpdate") or ""
        if fel == "config_option_update":
            self.config_options = upd.get("configOptions") or []
        elif fel == "current_mode_update":
            self.modes = {**self.modes, "currentModeId": upd.get("currentModeId") or ""}
        elif fel == "available_commands_update":
            self.available_commands = upd.get("availableCommands") or []
        elif fel == "usage_update":
            self.usage = {"used": upd.get("used"), "size": upd.get("size"),
                          "cost": upd.get("cost")}
        elif fel == "session_info_update" and "title" in upd:
            self.title = upd.get("title") or ""

    def _adopt_session_state(self, result):
        """Config/modurile din răspunsul de setup înlocuiesc lista clientului (spec)."""
        if isinstance(result.get("configOptions"), list):
            self.config_options = result["configOptions"]
        if isinstance(result.get("modes"), dict):
            self.modes = result["modes"]

    # — ciclul de viață ACP —
    def initialize(self):
        caps = {
            "fs": {"readTextFile": bool(self.on_fs_read), "writeTextFile": bool(self.on_fs_write)},
            "terminal": bool(self.on_terminal),
            "auth": {"terminal": False},  # login interactiv nu conducem: îl face owner-ul în unealtă
            "plan": {},
            "session": {"configOptions": {"boolean": {}}, "compaction": {}, "notices": {}},
        }
        if self.on_elicitation:
            caps["elicitation"] = {"form": {}, "url": {}}
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": caps,
            "clientInfo": {"name": "multi-agent-hub", "title": "Canal agenți (multi-agent-hub)",
                           "version": "1.0"},
        })
        if result.get("protocolVersion") != PROTOCOL_VERSION:
            raise AcpError(f"agentul a negociat protocolVersion={result.get('protocolVersion')!r}, "
                           f"clientul vorbește v{PROTOCOL_VERSION}")
        self.agent_capabilities = result.get("agentCapabilities") or {}
        self.agent_info = result.get("agentInfo") or {}
        self.auth_methods = result.get("authMethods") or []
        return result

    # — autentificare (fără secrete: doar methodId anunțate de agent) —
    def authenticate(self, method_id, timeout=None):
        metoda = next((m for m in self.auth_methods if m.get("id") == method_id), None)
        if metoda is None:
            raise AcpError(f"metoda de autentificare «{method_id}» nu e anunțată de agent "
                           f"(anunțate: {', '.join(str(m.get('id')) for m in self.auth_methods) or 'niciuna'})")
        if (metoda.get("type") or "agent") == "terminal":
            args = " ".join(metoda.get("args") or [])
            raise AcpError("metoda e de tip terminal: login-ul se face interactiv, o dată, "
                           f"în unealta agentului ({' '.join(self.comanda)} {args}) — "
                           "canalul nu conduce login-uri și nu vede secrete")
        return self.request("authenticate", {"methodId": method_id}, timeout=timeout or 300)

    def logout(self, timeout=None):
        self.require("auth.logout", "logout")
        return self.request("logout", {}, timeout=timeout)

    def auth_status(self, timeout=None):
        self.require("auth.status", "auth/status")
        return self.request("auth/status", {}, timeout=timeout)

    # — sesiuni ACP —
    def new_session(self, mcp_servers=None, cwd=None):
        result = self.request("session/new", {"cwd": cwd or self.cwd,
                                              "mcpServers": mcp_servers or []})
        self.session_id = result.get("sessionId") or ""
        if not self.session_id:
            raise AcpError("session/new n-a întors sessionId")
        self._adopt_session_state(result)
        return self.session_id

    def list_sessions(self, cwd=None, cursor=None, timeout=None):
        self.require("sessionCapabilities.list", "session/list")
        params = {}
        if cwd:
            params["cwd"] = cwd
        if cursor:
            params["cursor"] = cursor
        return self.request("session/list", params, timeout=timeout)

    def load_session(self, session_id, mcp_servers=None, cwd=None, timeout=None):
        """session/load: agentul reia istoricul prin session/update înainte de răspuns."""
        if not self.supports("loadSession"):
            raise AcpError("agentul nu anunță capabilitatea «loadSession» — session/load nu se cheamă")
        result = self.request("session/load", {
            "sessionId": session_id, "cwd": cwd or self.cwd,
            "mcpServers": mcp_servers or []}, timeout=timeout or 300)
        self.session_id = session_id
        self._adopt_session_state(result)
        return result

    def resume_session(self, session_id, mcp_servers=None, cwd=None, timeout=None):
        self.require("sessionCapabilities.resume", "session/resume")
        result = self.request("session/resume", {
            "sessionId": session_id, "cwd": cwd or self.cwd,
            "mcpServers": mcp_servers or []}, timeout=timeout or 300)
        self.session_id = session_id
        self._adopt_session_state(result)
        return result

    def fork_session(self, session_id=None, mcp_servers=None, cwd=None, timeout=None):
        """session/fork (instabil în specificație, gated pe sessionCapabilities.fork):
        sesiune nouă din istoricul sursei; sursa rămâne neschimbată."""
        self.require("sessionCapabilities.fork", "session/fork")
        result = self.request("session/fork", {
            "sessionId": session_id or self.session_id, "cwd": cwd or self.cwd,
            "mcpServers": mcp_servers or []}, timeout=timeout or 300)
        nou = result.get("sessionId") or ""
        if not nou:
            raise AcpError("session/fork n-a întors sessionId")
        self.session_id = nou
        self._adopt_session_state(result)
        return result

    def close_session(self, session_id=None, timeout=None):
        self.require("sessionCapabilities.close", "session/close")
        tinta = session_id or self.session_id
        result = self.request("session/close", {"sessionId": tinta}, timeout=timeout)
        if tinta == self.session_id:
            self.session_id = ""
        return result

    def delete_session(self, session_id, timeout=None):
        self.require("sessionCapabilities.delete", "session/delete")
        result = self.request("session/delete", {"sessionId": session_id}, timeout=timeout)
        if session_id == self.session_id:
            self.session_id = ""
        return result

    def set_title(self, session_id, title, timeout=None):
        self.require("sessionCapabilities.title", "session/set_title")
        result = self.request("session/set_title",
                              {"sessionId": session_id, "title": title}, timeout=timeout)
        if session_id == self.session_id:
            self.title = result.get("title") or title
        return result

    def session_options(self, cwd=None, session_id=None, timeout=None):
        """session/options: opțiunile cu care ar porni o sesiune, fără a crea una."""
        self.require("sessionCapabilities.options", "session/options")
        params = {"cwd": cwd or self.cwd}
        if session_id:
            params["sessionId"] = session_id
        return self.request("session/options", params, timeout=timeout)

    # — configurare per sesiune —
    def set_config_option(self, config_id, value, timeout=None):
        """session/set_config_option: doar id-uri anunțate, valori permise (spec: altfel
        agentul respinge cu -32602; noi verificăm înainte, ca eroarea să fie clară)."""
        if not self.session_id:
            raise AcpError("nicio sesiune ACP activă pentru configurare")
        opt = next((o for o in self.config_options if _opt_id(o) == config_id), None)
        if self.config_options and opt is None:
            raise AcpError(f"opțiunea «{config_id}» nu e anunțată de agent "
                           f"(anunțate: {', '.join(_opt_id(o) for o in self.config_options)})")
        params = {"sessionId": self.session_id, "configId": config_id, "value": value}
        if isinstance(value, bool):
            params["type"] = "boolean"
        elif opt is not None and opt.get("type") == "select":
            permise = [o["value"] for o in flatten_select_options(opt)]
            if permise and value not in permise:
                raise AcpError(f"valoarea «{value}» nu e permisă pentru «{config_id}» "
                               f"(permise: {', '.join(map(str, permise))})")
        result = self.request("session/set_config_option", params, timeout=timeout)
        if isinstance(result.get("configOptions"), list):
            self.config_options = result["configOptions"]
        return result

    def set_mode(self, mode_id, timeout=None):
        if not self.session_id:
            raise AcpError("nicio sesiune ACP activă pentru schimbarea modului")
        disponibile = [m.get("id") for m in (self.modes.get("availableModes") or [])]
        if disponibile and mode_id not in disponibile:
            raise AcpError(f"modul ACP «{mode_id}» nu e anunțat (disponibile: "
                           f"{', '.join(map(str, disponibile))})")
        if not disponibile and not self.config_options:
            raise AcpError("agentul nu anunță moduri de sesiune (modes) — session/set_mode nu se cheamă")
        result = self.request("session/set_mode",
                              {"sessionId": self.session_id, "modeId": mode_id}, timeout=timeout)
        self.modes = {**self.modes, "currentModeId": mode_id}
        return result

    # — prompt —
    def prompt_blocks(self, blocuri, timeout=None):
        if not self.session_id:
            raise AcpError("nicio sesiune ACP activă — deschide una (noua/incarca/reia) înainte de prompt")
        validate_content_blocks(blocuri, self.agent_capabilities)
        if not self._prompt_lock.acquire(blocking=False):
            raise AcpError("un prompt e deja activ pe această sesiune ACP — "
                           "așteaptă-l sau anulează-l înainte de altul (fără suprapunere)")
        try:
            result = self.request("session/prompt", {
                "sessionId": self.session_id, "prompt": blocuri}, timeout=timeout)
        except AcpError as e:
            if "timeout la session/prompt" in str(e):
                # anulare reală, nu doar abandonarea așteptării: agentul primește
                # session/cancel, ca să nu continue turul în fundal
                try:
                    self.cancel()
                except Exception:  # noqa: BLE001
                    pass
                raise AcpError(f"{e}; am trimis session/cancel agentului") from e
            raise
        finally:
            self._prompt_lock.release()
        return result.get("stopReason") or "end_turn"

    def prompt(self, text, timeout=None):
        return self.prompt_blocks([{"type": "text", "text": text}], timeout=timeout)

    def cancel(self):
        if self.session_id and self.proc and self.proc.poll() is None:
            self.notify("session/cancel", {"sessionId": self.session_id})

    def alive(self):
        return bool(self.proc and self.proc.poll() is None)

    def close(self, grace=5):
        if not self.proc:
            return
        try:
            try:
                self.cancel()
            except Exception:
                pass
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            # așteptare scurtă să iasă singur la închiderea stdin, apoi SIGTERM -> SIGKILL
            try:
                self.proc.wait(timeout=min(0.2, grace))
                return
            except subprocess.TimeoutExpired:
                pass
            # grupul întreg, nu doar procesul direct (B-M6): npx/adaptoarele au copii
            for semnal in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, semnal)
                except (ProcessLookupError, PermissionError, OSError):
                    try:
                        self.proc.send_signal(semnal)
                    except OSError:
                        return
                try:
                    self.proc.wait(timeout=grace)
                    return
                except subprocess.TimeoutExpired:
                    pass
        finally:
            # join mărginit pe reader/stderr/handlere: închiderea e deterministă,
            # un handler blocat pe owner nu ține procesul (daemon + timeout)
            termen = time.time() + 2.0
            fire = [self._reader, self._stderr_thread] + list(self._handler_threads)
            for fir in fire:
                if fir and fir.is_alive() and fir is not threading.current_thread():
                    fir.join(timeout=max(0.0, termen - time.time()))
            for pipe in (self.proc.stdout, self.proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass


def _db_path(c):
    for r in c.execute("PRAGMA database_list"):
        if r[1] == "main" and r[2]:
            return r[2]
    return os.path.join(core.DATA, "canal.db")


def canal_mcp_server(sid, handle, db_path=None):
    """Serverul MCP al canalului, injectat în session/new: colaborarea agentului pornit.
    Identitatea e LEGATĂ la pornire prin CANAL_MCP_HANDLE (D1): configul ăsta e
    per-agent, spre deosebire de fișierul MCP partajat al proiectului, deci
    agentul nu poate declara alt handle (nici «owner») prin uneltele MCP și nu
    are nevoie să dea handle explicit. Legătura fixează și SESIUNEA
    (CANAL_MCP_SESIUNE, val 2c): același handle poate avea putere în altă
    sesiune, iar agentul legat nu acționează acolo declarând alt «sesiune»."""
    env = [{"name": "CANAL_DATA", "value": core.DATA},
           {"name": "CANAL_SESIUNE", "value": sid},
           {"name": "CANAL_MCP_SESIUNE", "value": sid},
           {"name": "CANAL_MCP_HANDLE", "value": handle}]
    if db_path:
        env.append({"name": "CANAL_DB", "value": db_path})
    if os.environ.get("CANAL_ORIGIN_PID"):
        env.append({"name": "CANAL_ORIGIN_PID", "value": os.environ["CANAL_ORIGIN_PID"]})
    return {"name": "canal", "command": sys.executable,
            "args": [os.path.join(HERE, "canal_mcp.py")], "env": env}


# ───────────────────────── registru de agenți ACP + comenzi ─────────────────────────
def _row(r):
    return {k: r[k] for k in r.keys()} if r is not None else None


def _pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def agent_view(c, d):
    """Rândul agentului + câmpurile parsate pentru API/CLI/MCP: capabilități anunțate,
    opțiuni de configurare, modele disponibile, moduri ACP, comenzi slash, consum,
    contract și rol activ. Coloanele *_json rămân pentru supervizor."""
    if d is None:
        return None
    d = dict(d)
    if d["status"] in ("activ", "pornire", "autentificare_necesara") and not _pid_alive(d["pid"]):
        d["status"] = "mort"
    d["supervizor_viu"] = _pid_alive(d["pid"])
    d["mod_permisiune"] = _norm_mod_permisiune(d.get("mod_permisiune"))
    d["agent_info"] = _loads(d.get("agent_info_json"), {})
    d["capabilitati"] = _loads(d.get("capabilitati_json"), {})
    d["metode_autentificare"] = _loads(d.get("metode_autentificare_json"), [])
    stare_auth = _loads(d.get("stare_autentificare_json"), {})
    d["stare_autentificare"] = stare_auth or None
    d["optiuni_config"] = _loads(d.get("optiuni_config_json"), [])
    d["modele"] = models_from_config(d["optiuni_config"])
    d["moduri_acp"] = _loads(d.get("moduri_acp_json"), {})
    d["comenzi_slash"] = _loads(d.get("comenzi_slash_json"), [])
    consum = _loads(d.get("consum_json"), {})
    d["consum"] = consum or None
    d["titlu"] = redacteaza(d.get("titlu") or "")
    d["detalii"] = redacteaza(d.get("detalii") or "")
    return d


def get_agent(c, sid, handle):
    ensure_schema(c)
    return agent_view(c, _row(c.execute(
        "SELECT * FROM acp_agents WHERE session=? AND handle=?", (sid, handle)).fetchone()))


def list_agents(c, sid):
    ensure_schema(c)
    return [agent_view(c, _row(r)) for r in c.execute(
        "SELECT * FROM acp_agents WHERE session=? ORDER BY handle", (sid,))]


def _set_status(c, sid, handle, status, detalii=None, **campuri):
    sets = ["status=?", "actualizat=?"]
    vals = [status, core.now()]
    if detalii is not None:
        sets.append("detalii=?")
        vals.append(redacteaza(detalii)[:500])
    for k, v in campuri.items():
        sets.append(f"{k}=?")
        vals.append(v)
    vals += [sid, handle]
    c.execute(f"UPDATE acp_agents SET {', '.join(sets)} WHERE session=? AND handle=?", vals)
    core.bump(c)


def _event(c, sid, handle, tip, text="", date=None):
    # evenimentele sunt suprafață de afișare (API/MCP/UI): textul ȘI datele
    # structurate se stochează redactate (val 2c — titlul uneltei cu
    # --api-key X ajungea nefiltrat în eveniment)
    c.execute("INSERT INTO acp_events(session,handle,tip,text,ts,date_json) VALUES(?,?,?,?,?,?)",
              (sid, handle, tip, redacteaza(text or "")[:2000], core.now(),
               redacteaza(json.dumps(date, ensure_ascii=False))[:8000]
               if date is not None else ""))
    core.bump(c)


def list_events(c, sid, handle, limit=30, dupa=0):
    ensure_schema(c)
    out = []
    for r in c.execute(
            "SELECT * FROM acp_events WHERE session=? AND handle=? AND id>? ORDER BY id DESC LIMIT ?",
            (sid, handle, int(dupa or 0), int(limit))):
        d = _row(r)
        d["text"] = redacteaza(d.get("text") or "")
        d["date"] = _redacteaza_obiect(_loads(d.pop("date_json", ""), {}) or None)
        out.append(d)
    return out


def list_tool_calls(c, sid, handle, limit=50):
    ensure_schema(c)
    out = []
    for r in c.execute(
            "SELECT * FROM acp_tool_calls WHERE session=? AND handle=? ORDER BY actualizat DESC LIMIT ?",
            (sid, handle, int(limit))):
        d = _row(r)
        d["titlu"] = redacteaza(d.get("titlu") or "")
        d["locations"] = _redacteaza_obiect(_loads(d.pop("locations_json"), []))
        d["content"] = _redacteaza_obiect(_loads(d.pop("content_json"), []))
        d["raw_input"] = _redacteaza_obiect(
            _loads(d["raw_input"], {}) if d["raw_input"] else None)
        d["raw_output"] = _redacteaza_obiect(
            _loads(d["raw_output"], {}) if d["raw_output"] else None)
        out.append(d)
    return out


def list_terminals(c, sid, handle):
    ensure_schema(c)
    out = []
    for r in c.execute(
            "SELECT * FROM acp_terminals WHERE session=? AND handle=? ORDER BY ts DESC",
            (sid, handle)):
        d = _row(r)
        d["comanda"] = redacteaza(d.get("comanda") or "")
        out.append(d)
    return out


def list_acp_sessions(c, sid, handle):
    """Maparea sesiunilor ACP pe sesiunea de canal (istoric persistent)."""
    ensure_schema(c)
    out = []
    for r in c.execute(
            "SELECT * FROM acp_agent_sessions WHERE session=? AND handle=? "
            "ORDER BY activa DESC, actualizat_la DESC, ts DESC", (sid, handle)):
        d = _row(r)
        d["titlu"] = redacteaza(d.get("titlu") or "")
        out.append(d)
    return out


def _map_acp_session(c, sid, handle, acp_session_id, cwd="", titlu="", sursa="new",
                     activa=True, actualizat_la=""):
    if not acp_session_id:
        return
    if activa:
        c.execute("UPDATE acp_agent_sessions SET activa=0 WHERE session=? AND handle=?",
                  (sid, handle))
    c.execute("""INSERT INTO acp_agent_sessions(session,handle,acp_session_id,cwd,titlu,sursa,
                 activa,actualizat_la,ts) VALUES(?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(session,handle,acp_session_id) DO UPDATE SET
                 cwd=CASE WHEN excluded.cwd<>'' THEN excluded.cwd ELSE acp_agent_sessions.cwd END,
                 titlu=CASE WHEN excluded.titlu<>'' THEN excluded.titlu ELSE acp_agent_sessions.titlu END,
                 sursa=excluded.sursa, activa=excluded.activa,
                 actualizat_la=CASE WHEN excluded.actualizat_la<>''
                   THEN excluded.actualizat_la ELSE acp_agent_sessions.actualizat_la END""",
              (sid, handle, acp_session_id, cwd or "", redacteaza(titlu or ""), sursa,
               1 if activa else 0, actualizat_la or core.now(), core.now()))
    core.bump(c)


# ───────────────────────── elicitation (formular/URL către owner) ─────────────────────────
def list_elicitations(c, sid, doar_asteapta=True):
    ensure_schema(c)
    q = "SELECT * FROM acp_elicitations WHERE session=?" \
        + (" AND status='asteapta'" if doar_asteapta else "") + " ORDER BY id DESC LIMIT 30"
    out = []
    for r in c.execute(q, (sid,)):
        d = _row(r)
        d["mesaj"] = redacteaza(d.get("mesaj") or "")
        # url-ul elicitation rămâne întreg DOAR aici (interfața owner-ului îl
        # deschide); în canal/evenimente ajunge redactat prin _post/_event
        d["schema"] = _redacteaza_obiect(_loads(d.pop("schema_json"), {}))
        raspuns = _loads(d.pop("raspuns_json"), {})
        d["raspuns"] = raspuns or None
        out.append(d)
    return out


def answer_elicitation(c, sid, de, elicitation_pk, actiune, continut=None):
    """Răspunsul owner-ului la elicitation: accept (cu conținut de formular) |
    decline | cancel. Doar owner-ul răspunde; supervizorul îl întoarce agentului.
    Tranzacțional ca decide_permission: răspunsurile concurente nu se suprascriu."""
    ensure_schema(c)
    if de != "owner":
        raise core.CanalError("la elicitation răspunde doar owner-ul")
    if actiune not in ("accept", "decline", "cancel"):
        raise core.CanalError("acțiune invalidă (accept | decline | cancel)")
    status = {"accept": "acceptata", "decline": "refuzata", "cancel": "anulata"}[actiune]
    with core._tx(c):
        r = c.execute("SELECT * FROM acp_elicitations WHERE id=? AND session=?",
                      (elicitation_pk, sid)).fetchone()
        if r is None:
            raise core.CanalError(f"elicitation #{elicitation_pk} nu există în sesiune")
        if actiune == "accept" and r["mod"] == "form" and continut is not None \
                and not isinstance(continut, dict):
            raise core.CanalError("conținutul formularului e un obiect JSON")
        cur = c.execute("UPDATE acp_elicitations SET status=?, raspuns_json=?, decis_de=?, decis_la=? "
                        "WHERE id=? AND session=? AND status='asteapta'",
                        (status, json.dumps(continut or {}, ensure_ascii=False), de,
                         core.now(), elicitation_pk, sid))
        if cur.rowcount != 1:
            raise core.CanalError(f"elicitation #{elicitation_pk} e deja închisă ({r['status']})")
        handle = r["handle"]
        core.bump(c)
    try:
        core.post(c, sid, "owner", f"📋 Elicitation #{elicitation_pk} {status} pentru `{handle}`.",
                  tip="info", sistem=True)
    except core.CanalError:
        pass  # răspunsul e comis (A2), ca la decide_permission
    return {"id": elicitation_pk, "status": status, "handle": handle}


# ───────────────────────── consum și bugete ─────────────────────────
def consum_sesiune(c, sid):
    """Consumul per agent (din usage_update)."""
    ensure_schema(c)
    agenti, total = [], {}
    for a in list_agents(c, sid):
        agenti.append({"handle": a["handle"], "preset": a["preset"], "status": a["status"],
                       "consum": a["consum"]})
        cost = (a["consum"] or {}).get("cost") or {}
        if cost.get("amount") is not None and cost.get("currency"):
            total[cost["currency"]] = round(total.get(cost["currency"], 0) + float(cost["amount"]), 6)
    return {"agenti": agenti,
            "total_cost": [{"currency": k, "amount": v} for k, v in sorted(total.items())]}


# ───────────────────────── presetări: detectare + sondare modele ─────────────────────────
def _probe_view(r):
    if r is None:
        return None
    d = _row(r)
    optiuni = _loads(d["optiuni_config_json"], [])
    return {"ts": d["ts"], "agent_info": _loads(d["agent_info_json"], {}),
            "capabilitati": _loads(d["capabilitati_json"], {}),
            "metode_autentificare": _loads(d["metode_autentificare_json"], []),
            "optiuni_config": optiuni, "modele": models_from_config(optiuni),
            "moduri_acp": _loads(d["moduri_acp_json"], {})}


def list_presets(c=None):
    """Presetările cu detectare (binar în PATH) și ultima sondă cache-uită (modele)."""
    out = []
    for nume, p in sorted(PRESETS.items()):
        binar = p["comanda"][0]
        sonda = None
        if c is not None:
            ensure_schema(c)
            sonda = _probe_view(c.execute(
                "SELECT * FROM acp_preset_probe WHERE cheie=?", (nume,)).fetchone())
        out.append({"nume": nume, "descriere": p["descriere"], "comanda": list(p["comanda"]),
                    "aliasuri": [a for a, tinta in PRESET_ALIASES.items() if tinta == nume],
                    "binar": binar, "instalat": shutil.which(binar) is not None,
                    "sonda": sonda})
    return out


def probe_preset(c, preset="claude", comanda=None, cwd=None, timeout=30, de="owner"):
    """Sondare explicită (doar la cererea owner-ului): pornește procesul agentului pentru
    initialize + descoperirea opțiunilor/modelelor, fără prompt (nu se consumă modelul),
    apoi îl oprește și cache-uiește rezultatul. session/options dacă e anunțat, altfel
    session/new fără prompt + session/close dacă e anunțat."""
    ensure_schema(c)
    if de != "owner" and (comanda or cwd):
        raise core.CanalError(
            "sondarea cu comandă/cwd custom o face doar owner-ul (pornește un proces local)")
    cmd = preset_command(preset, comanda)
    cheie = "custom:" + json.dumps(cmd) if comanda else canonical_preset(preset)
    cwd = os.path.abspath(cwd or core.ROOT)
    client = AcpClient(cmd, cwd, timeout=timeout)
    try:
        client.start()
        client.initialize()
        if client.supports("sessionCapabilities.options"):
            rezultat = client.session_options(cwd=cwd)
            optiuni = rezultat.get("configOptions") or []
            moduri = rezultat.get("modes") or {}
        else:
            client.new_session([], cwd=cwd)
            optiuni, moduri = client.config_options, client.modes
            if client.supports("sessionCapabilities.close"):
                try:
                    client.close_session()
                except AcpError:
                    pass
    finally:
        client.close(grace=2)
    c.execute("""INSERT INTO acp_preset_probe(cheie,preset,comanda,agent_info_json,
                 capabilitati_json,metode_autentificare_json,optiuni_config_json,
                 moduri_acp_json,ts) VALUES(?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(cheie) DO UPDATE SET comanda=excluded.comanda,
                 agent_info_json=excluded.agent_info_json,
                 capabilitati_json=excluded.capabilitati_json,
                 metode_autentificare_json=excluded.metode_autentificare_json,
                 optiuni_config_json=excluded.optiuni_config_json,
                 moduri_acp_json=excluded.moduri_acp_json, ts=excluded.ts""",
              (cheie, canonical_preset(preset) if not comanda else "custom", json.dumps(cmd),
               json.dumps(client.agent_info, ensure_ascii=False),
               json.dumps(client.agent_capabilities, ensure_ascii=False),
               json.dumps(client.auth_methods, ensure_ascii=False),
               json.dumps(optiuni, ensure_ascii=False),
               json.dumps(moduri, ensure_ascii=False), core.now()))
    core.bump(c)
    return _probe_view(c.execute("SELECT * FROM acp_preset_probe WHERE cheie=?",
                                 (cheie,)).fetchone())


# statusuri în care supervizorul e viu (sau pe cale să fie): repornirea ar dubla supervizorul
STATUSURI_VII = ("activ", "pornire", "autentificare_necesara")


def _agent_ruleaza(agent):
    return bool(agent and agent["status"] in STATUSURI_VII and _pid_alive(agent["pid"]))


def _snapshot_rand(c, tabel, unde, params):
    r = c.execute(f"SELECT * FROM {tabel} WHERE {unde}", params).fetchone()
    return {k: r[k] for k in r.keys()} if r is not None else None


def _restaureaza_rand(c, tabel, chei, snapshot):
    """Compensare: aduce rândul la starea dinainte de pornirea eșuată (sau îl șterge)."""
    unde = " AND ".join(f"{k}=?" for k in chei)
    c.execute(f"DELETE FROM {tabel} WHERE {unde}", tuple(chei.values()))
    if snapshot:
        coloane = list(snapshot)
        c.execute(f"INSERT INTO {tabel}({','.join(coloane)}) VALUES({','.join('?' * len(coloane))})",
                  tuple(snapshot[k] for k in coloane))


def _compenseaza_pornire(c, sid, de, handle, snap, max_mesaj):
    """Aduce starea la snapshot-ul dinaintea pornirii eșuate: agent/participant/
    mesajele pornirii. O singură cale de compensare, pentru eșec la scrieri SAU
    la spawn."""
    with core._tx(c):
        _restaureaza_rand(c, "acp_agents", {"session": sid, "handle": handle}, snap["agent"])
        _restaureaza_rand(c, "participants", {"session": sid, "handle": handle}, snap["participant"])
        # doar mesajele create de pornirea asta, nu ale altora postate concurent
        c.execute("DELETE FROM messages WHERE session=? AND pk>? AND de IN (?,?)",
                  (sid, max_mesaj, de, handle))
        core.bump(c)


def start_agent(c, sid, de, handle, preset="claude", comanda=None, rol=None,
                sarcina="", cwd=None, timeout_permisiune=120,
                spawn=True, model=None, config=None, mod_acp=None, mod_permisiune=None):
    """Adaugă un agent prin ACP: supervizor detașat + invitație (handle, rol,
    sarcină) + serverul MCP al canalului. Accesul e legea permisiunilor:
    «deplin» îl acordă doar owner-ul. model/config/mod_acp se aplică după
    deschiderea sesiunii ACP, doar dacă agentul anunță opțiunea/modul.

    Atomicitate: validările (mod de permisiune/binar/cwd/config/timeout,
    «rulează deja» inclusiv `autentificare_necesara`) se fac ÎNAINTE de orice
    scriere; pornirea e serializată cu flock per (sesiune, handle); dacă
    spawn-ul supervizorului eșuează, compensăm: agent/participant/mesajele
    pornirii revin la starea de dinainte — fără rând «pornire» orfan."""
    ensure_schema(c)
    handle = core.check_handle(handle)
    # lock per agent: două porniri concurente ale aceluiași handle se serializează,
    # a doua vede supervizorul viu și e refuzată (nu pornește al doilea supervizor)
    os.makedirs(os.path.join(core.DATA, "locks"), exist_ok=True)
    lock_f = open(os.path.join(core.DATA, "locks", f"acp-start-{sid}-{handle}.lock"), "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        return _start_agent_locked(c, sid, de, handle, preset, comanda, rol,
                                   sarcina, cwd, timeout_permisiune, spawn,
                                   model, config, mod_acp, mod_permisiune)
    finally:
        lock_f.close()


def _start_agent_locked(c, sid, de, handle, preset, comanda, rol,
                        sarcina, cwd, timeout_permisiune, spawn, model, config,
                        mod_acp, mod_permisiune):
    # ── validări complete, înainte de orice scriere ──
    de = gandire._actor(c, sid, de)
    mod_explicit = mod_permisiune is not None and str(mod_permisiune).strip()
    mod_permisiune = rezolva_mod_permisiune(c, sid, de, handle, mod_permisiune)
    if handle == "owner":
        raise core.CanalError("«owner» nu se pornește prin ACP — owner-ul e omul")
    existent_acp = get_agent(c, sid, handle)
    mod_pastrat = (not mod_explicit and existent_acp
                   and existent_acp.get("pornit_de") == de
                   and _norm_mod_permisiune(existent_acp.get("mod_permisiune")) == mod_permisiune)
    verifica_pornire(c, sid, de, mod_permisiune, comanda=comanda,
                     cwd=cwd, config=config, mod_acp=mod_acp,
                     mod_pastrat=bool(mod_pastrat))  # anti-escaladare + B-C1/B-M9
    if config is not None and not isinstance(config, dict):
        raise core.CanalError("config trebuie să fie un obiect JSON {config_id: valoare}")
    try:
        timeout_permisiune = int(timeout_permisiune)
    except (TypeError, ValueError):
        raise core.CanalError("timeout_permisiune trebuie să fie un număr de secunde")
    if timeout_permisiune <= 0:
        raise core.CanalError("timeout_permisiune trebuie să fie pozitiv")
    existent = c.execute("SELECT status FROM participants WHERE session=? AND handle=?",
                         (sid, handle)).fetchone()
    if existent and existent["status"] == "eliminat":
        raise core.CanalError(f"handle-ul «{handle}» a fost eliminat din sesiune — reactivarea o face owner-ul")
    curent = get_agent(c, sid, handle)
    if de != "owner":
        # un non-owner nu pornește agent sub handle-ul unui participant DEJA
        # existent — pornirea rescrie `pornit_de`, adică deturnează identitatea
        # altuia. Singura excepție: repornirea propriului agent ACP.
        if existent and not (curent and curent.get("pornit_de") == de):
            raise core.CanalError(
                f"«{handle}» e deja participant în sesiune — un agent ACP sub "
                "handle-ul unui participant existent îl pornește doar owner-ul "
                "(altfel i-ar rescrie `pornit_de`); pornește un handle nou sau cere owner-ului")
        if curent and curent.get("pornit_de") not in ("", de):
            raise core.CanalError(
                f"handle-ul ACP «{handle}» a fost pornit de «{curent['pornit_de']}» — "
                "repornirea/preluarea lui o face proprietarul sau owner-ul")
    if _agent_ruleaza(curent):
        raise core.CanalError(f"agentul ACP «{handle}» rulează deja (pid {curent['pid']}, "
                              f"status {curent['status']}) — oprește-l întâi")
    preset = canonical_preset(preset)
    cmd = preset_command(preset, comanda)
    # binarul se verifică înainte de a scrie: eroare clară, fără stare pe jumătate
    if os.sep not in cmd[0] and shutil.which(cmd[0]) is None:
        raise AcpError(f"binarul ACP «{cmd[0]}» nu e în PATH — instalează unealta sau dă --comanda custom")
    sesiune = core.get_session(c, sid)
    cwd = os.path.abspath(cwd or (sesiune["project_dir"] if "project_dir" in sesiune.keys() and sesiune["project_dir"] else core.ROOT))
    if not os.path.isdir(cwd):
        raise core.CanalError(f"cwd inexistent pentru agentul ACP: {cwd}")
    log_path = os.path.join(core.DATA, f"acp-{sid}-{handle}.log")
    if spawn:
        # jurnalul și scriptul supervizorului se verifică tot înainte de scrieri
        if not os.path.isfile(os.path.join(HERE, "canal_acp.py")):
            raise AcpError("supervizorul ACP (lib/canal_acp.py) lipsește — nucleu incomplet")
        os.makedirs(core.DATA, exist_ok=True)
        with open(log_path, "ab"):
            pass
    # ── snapshot pentru compensare dacă scrierile/spawn-ul eșuează ──
    snap = {"agent": _snapshot_rand(c, "acp_agents", "session=? AND handle=?", (sid, handle)),
            "participant": _snapshot_rand(c, "participants", "session=? AND handle=?", (sid, handle))}
    max_mesaj = c.execute("SELECT COALESCE(MAX(pk),0) FROM messages WHERE session=?",
                          (sid,)).fetchone()[0]
    try:
        # ── scrierile ──
        core.join(c, sid, handle, role=rol or "agent ACP")
        dorita = {"config": dict(config or {}), "mod_acp": mod_acp or ""}
        if model:
            dorita["model"] = model
        with core._tx(c):
            c.execute("""INSERT INTO acp_agents(session,handle,preset,comanda,cwd,status,tip,rol,mod,sarcina,
                         pornit_de,timeout_permisiune,ts,actualizat,config_dorita_json,buget_prag_atins,
                         buget_avertisment,mod_permisiune) VALUES(?,?,?,?,?,'pornire','executor','',?,?,?,
                         ?,?,?,?,0,'',?)
                         ON CONFLICT(session,handle) DO UPDATE SET preset=excluded.preset, comanda=excluded.comanda,
                         cwd=excluded.cwd, status='pornire', rol=excluded.rol,
                         sarcina=excluded.sarcina, pornit_de=excluded.pornit_de,
                         timeout_permisiune=excluded.timeout_permisiune, detalii='', pid=NULL,
                         config_dorita_json=excluded.config_dorita_json, buget_prag_atins=0,
                         buget_avertisment='', mod_permisiune=excluded.mod_permisiune,
                         actualizat=excluded.actualizat""",
                      (sid, handle, preset if not comanda else "custom", json.dumps(cmd), cwd,
                       rol or "", sarcina or "", de,
                       timeout_permisiune, core.now(), core.now(), json.dumps(dorita, ensure_ascii=False),
                       mod_permisiune))
            # B-M7: comenzile rămase «asteapta» din generația anterioară expiră — noul
            # supervizor nu execută prompturi vechi, adresate altei generații
            c.execute("UPDATE acp_commands SET status='expirata', procesat_la=?, "
                      "eroare='expirată la repornirea agentului (generație nouă)' "
                      "WHERE session=? AND handle=? AND status='asteapta'",
                      (core.now(), sid, handle))
            core.bump(c)
    except BaseException:
        _compenseaza_pornire(c, sid, de, handle, snap, max_mesaj)
        raise
    if spawn:
        env = rulari.marcheaza_origin(
            mediu_curat({"CANAL_DATA": core.DATA, "CANAL_DB": _db_path(c),
                         **({"CANAL_PORT": os.environ["CANAL_PORT"]}
                            if os.environ.get("CANAL_PORT") else {})}))
        try:
            with open(log_path, "ab") as log:
                proc = subprocess.Popen(
                    [sys.executable, os.path.join(HERE, "canal_acp.py"), "serve",
                     "--sesiune", sid, "--handle", handle],
                    env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    start_new_session=True)
        except OSError as e:
            _compenseaza_pornire(c, sid, de, handle, snap, max_mesaj)
            raise AcpError(f"supervizorul ACP pentru «{handle}» nu a pornit ({e}) — "
                           "pornirea a fost anulată complet, fără stare pe jumătate") from e
        try:
            _set_status(c, sid, handle, "pornire", pid=proc.pid)
        except BaseException:
            # supervizor viu dar neînregistrat = orfan invizibil: îl oprim și compensăm
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
            _compenseaza_pornire(c, sid, de, handle, snap, max_mesaj)
            raise
    return get_agent(c, sid, handle)


def _command(c, sid, de, handle, actiune, payload=None):
    """Comandă în coada supervizorului. Payload-ul e JSON în coloana text (promptul
    vechi, text simplu, rămâne citibil de supervizor pentru compatibilitate)."""
    ensure_schema(c)
    de = gandire._actor(c, sid, de)
    agent = get_agent(c, sid, handle)
    if not agent:
        raise core.CanalError(f"nu există agent ACP «{handle}» în sesiune")
    text = payload if isinstance(payload, str) else json.dumps(payload or {}, ensure_ascii=False)
    cur = c.execute("INSERT INTO acp_commands(session,handle,actiune,text,creat_de,ts) VALUES(?,?,?,?,?,?)",
                    (sid, handle, actiune, text, de, core.now()))
    core.bump(c)
    return {"id": int(cur.lastrowid), "comanda_id": int(cur.lastrowid), "actiune": actiune,
            "handle": handle, "status": "in_coada",
            "supervizor_viu": _pid_alive(agent["pid"])}


def get_command(c, sid, command_id):
    ensure_schema(c)
    r = c.execute("SELECT * FROM acp_commands WHERE id=? AND session=?",
                  (command_id, sid)).fetchone()
    if r is None:
        raise core.CanalError(f"comanda ACP #{command_id} nu există în sesiune")
    d = _row(r)
    rezultat = _loads(d.pop("rezultat_json", ""), {})
    d["rezultat"] = rezultat or None
    d.pop("text", None)
    return d


def wait_command(c, sid, command_id, timeout):
    """Așteaptă rezultatul supervizorului până la timeout secunde (poll pe bază)."""
    termen = time.time() + max(0.0, min(float(timeout or 0), 120.0))
    while True:
        d = get_command(c, sid, command_id)
        if d["status"] in ("procesata", "eroare"):
            return {**d, "comanda_id": d["id"]}
        if time.time() >= termen:
            return {"id": command_id, "comanda_id": command_id, "actiune": d["actiune"],
                    "handle": d["handle"], "status": "in_coada", "supervizor_viu": True}
        time.sleep(0.2)


def _maybe_wait(c, sid, r, asteapta):
    return wait_command(c, sid, r["id"], asteapta) if asteapta else r


_MENTIUNE_RE = re.compile(r"(?<![\w@.\-])@([A-Za-z0-9_.\-]{1,40})")


def mentiuni(text, handle_uri=None):
    """Adresările `@handle` din text, oriunde ar fi și cu punctuație naturală
    (`@handle,` / `@handle:`). Cu `handle_uri`, doar mențiunile care sunt
    participanți reali contează — `@media`, `@decorator` și alte tokenuri
    tehnice rămân text, nu adresare, și nu se șterg niciodată din mesaj."""
    gasite = []
    for m in _MENTIUNE_RE.finditer(text or ""):
        h = m.group(1).rstrip(".-")
        if h and h not in gasite:
            gasite.append(h)
    if handle_uri is not None:
        cunoscute = set(handle_uri)
        gasite = [h for h in gasite if h in cunoscute]
    return gasite


def adresare_mesaj(c, sid, mesaj, handle):
    """Cum e adresat un mesaj față de un agent: 'tie' (menționat sau
    destinatar explicit), 'echipa' (către toți, fără mențiuni) sau
    'altcuiva' (menționați/destinatar alții). Adresarea e informație pentru
    agent, nu trigger: trezirea vine din canalul de așteptare, la orice mesaj."""
    participanti = [r["handle"] for r in c.execute(
        "SELECT handle FROM participants WHERE session=? AND status!='eliminat'", (sid,))]
    mentionati = mentiuni(mesaj.get("text") or "", participanti)
    catre = mesaj.get("catre") or core.CATRE_TOȚI
    if handle in mentionati or catre == handle:
        return "tie"
    if catre == core.CATRE_TOȚI and not mentionati:
        return "echipa"
    return "altcuiva"


def post_in_canal(c, sid, de, text, catre="toți", tip="info", raspuns_la=None,
                  idempotency_key=None):
    """Drumul unic de postare în chatul comun — UI (API v1), MCP, legacy
    `/api/post` (extensia) și CLI trec toți pe aici: aceleași gărzi
    (decizie doar owner, garda de fază, acordul scump), aceeași idempotență,
    aceleași livrări către agenții ACP. Nu există eroare după mesaj comis:
    livrarea e stare în răspuns (`livrari`), nu excepție."""
    ensure_schema(c)
    de = gandire._actor(c, sid, de)
    tip = core.norm_tip(tip or "info")
    gandire.guard_post(c, sid, de, tip=tip)
    avertisment = gandire.phase_guard(c, sid, de, text or "", tip=tip)
    if gandire.active_brainstorm(c, sid):
        gandire.agreement_guard(text or "")
    r = core.post(c, sid, de, text, catre or core.CATRE_TOȚI, tip, raspuns_la,
                  idempotency_key=idempotency_key)
    if avertisment:
        r["avertisment"] = avertisment
    # compatibilitate pentru clienții vechi care citeau rulat_catre: acum e
    # lista agenților cu livrare în așteptare (supervizor viu), nu doar cel menționat
    r["rulat_catre"] = [l["handle"] for l in r.get("livrari", [])
                        if l["status"] == "in_asteptare"]
    return r


def rutare_mentiuni(c, sid, de, text):
    """Compatibilitate: vechea rutare prin mențiune nu mai există ca trigger.
    `@handle` e adresare; trezirea o face supervizorul din livrările create la
    postare. Funcția rămâne pentru apelanții vechi și întoarce agenții ACP
    menționați (adresați), fără să trimită prompturi pe altă cale."""
    participanti = [r["handle"] for r in c.execute(
        "SELECT handle FROM participants WHERE session=? AND status!='eliminat'", (sid,))]
    return [h for h in mentiuni(text, participanti) if get_agent(c, sid, h)]

def prompt_agent(c, sid, de, handle, text=None, continut=None, asteapta=0):
    """Prompt text simplu sau blocuri de conținut ACP (validate contra capabilităților
    anunțate, dacă sunt deja cunoscute; altfel validează supervizorul)."""
    if continut:
        agent = get_agent(c, sid, handle)
        caps = agent["capabilitati"] if agent and agent["capabilitati"] else None
        validate_content_blocks(continut, caps)
        payload = {"continut": continut}
    else:
        if not (text or "").strip():
            raise core.CanalError("prompt fără text")
        payload = {"text": text.strip()}
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "prompt", payload), asteapta)


def slash_agent(c, sid, de, handle, nume, argumente="", asteapta=0):
    nume = (nume or "").strip().lstrip("/")
    if not nume:
        raise core.CanalError("comanda slash are nevoie de nume")
    agent = get_agent(c, sid, handle)
    if agent and agent["comenzi_slash"]:
        disponibile = [x.get("name") for x in agent["comenzi_slash"]]
        if nume not in disponibile:
            raise core.CanalError(f"comanda /{nume} nu e anunțată de agent "
                                  f"(disponibile: {', '.join('/' + str(x) for x in disponibile)})")
    text = "/" + nume + ((" " + argumente.strip()) if (argumente or "").strip() else "")
    return prompt_agent(c, sid, de, handle, text=text, asteapta=asteapta)


def cancel_agent(c, sid, de, handle):
    return _command(c, sid, de, handle, "cancel")


def stop_agent(c, sid, de, handle):
    r = _command(c, sid, de, handle, "stop")
    if not r["supervizor_viu"]:
        _set_status(c, sid, handle, "oprit", detalii="supervizorul nu mai trăia")
    return r


def config_agent(c, sid, de, handle, config_id, valoare, asteapta=0):
    verifica_config_permisiva(de, {config_id: valoare})
    agent = get_agent(c, sid, handle)
    if agent and agent["optiuni_config"]:
        opt = next((o for o in agent["optiuni_config"] if _opt_id(o) == config_id), None)
        if opt is None:
            raise core.CanalError(f"opțiunea «{config_id}» nu e anunțată de agent "
                                  f"(anunțate: {', '.join(_opt_id(o) for o in agent['optiuni_config'])})")
        if opt.get("type") == "boolean" and not isinstance(valoare, bool):
            raise core.CanalError(f"opțiunea «{config_id}» e boolean — valoarea trebuie true/false")
        if opt.get("type") == "select":
            permise = [o["value"] for o in flatten_select_options(opt)]
            if permise and valoare not in permise:
                raise core.CanalError(f"valoarea «{valoare}» nu e permisă pentru «{config_id}» "
                                      f"(permise: {', '.join(map(str, permise))})")
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "config",
                                        {"config_id": config_id, "valoare": valoare}), asteapta)


def mode_agent(c, sid, de, handle, mod_id, asteapta=0):
    verifica_config_permisiva(de, mod_acp=mod_id)
    agent = get_agent(c, sid, handle)
    disponibile = [m.get("id") for m in ((agent or {}).get("moduri_acp") or {}).get("availableModes") or []]
    if disponibile and mod_id not in disponibile:
        raise core.CanalError(f"modul ACP «{mod_id}» nu e anunțat (disponibile: "
                              f"{', '.join(map(str, disponibile))})")
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "mod_acp", {"mod_id": mod_id}), asteapta)


def session_op_agent(c, sid, de, handle, operatie, acp_session_id=None, titlu=None,
                     cwd=None, cursor=None, asteapta=0):
    """Operațiile pe sesiunile ACP ale agentului: lista|noua|incarca|reia|bifurca|
    inchide|sterge|titlu|optiuni. Gated pe capabilitățile anunțate (supervizorul verifică
    din nou, pe conexiunea vie)."""
    if operatie not in ("lista", "noua", "incarca", "reia", "bifurca", "inchide",
                        "sterge", "titlu", "optiuni"):
        raise core.CanalError(f"operație de sesiune ACP invalidă: {operatie!r}")
    if operatie in ("incarca", "reia", "sterge") and not acp_session_id:
        raise core.CanalError(f"operația «{operatie}» are nevoie de acp_session_id")
    if operatie == "titlu" and not (titlu or "").strip():
        raise core.CanalError("titlul nu poate fi gol")
    if cwd and de != "owner":
        agent = get_agent(c, sid, handle) or {}
        radacina = os.path.realpath(agent.get("cwd") or core.ROOT)
        tinta = os.path.realpath(cwd if os.path.isabs(cwd) else os.path.join(radacina, cwd))
        if tinta != radacina and not tinta.startswith(radacina + os.sep):
            raise core.CanalError("cwd de sesiune ACP în afara workspace-ului îl setează doar owner-ul")
    payload = {"operatie": operatie, "acp_session_id": acp_session_id or "",
               "titlu": titlu or "", "cwd": cwd or "", "cursor": cursor or ""}
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "sesiune_acp", payload), asteapta)


def auth_agent(c, sid, de, handle, method_id, asteapta=0):
    if de != "owner":
        raise core.CanalError("autentificarea ACP o conduce doar owner-ul")
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "autentifica",
                                        {"method_id": method_id}), asteapta)


def logout_agent(c, sid, de, handle, asteapta=0):
    if de != "owner":
        raise core.CanalError("deconectarea ACP o conduce doar owner-ul")
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "deconecteaza", {}), asteapta)


def auth_status_agent(c, sid, de, handle, asteapta=0):
    return _maybe_wait(c, sid, _command(c, sid, de, handle, "auth_stare", {}), asteapta)


def decide_permission(c, sid, de, perm_id, allow):
    """Decizia owner-ului pentru o permisiune ACP în așteptare. Doar owner-ul decide.
    BEGIN IMMEDIATE + UPDATE condiționat pe starea «asteapta»: două decizii
    concurente nu se mai suprascriu — a doua vede starea decisă și e refuzată."""
    ensure_schema(c)
    if de != "owner":
        raise core.CanalError("permisiunile ACP ireversibile le decide doar owner-ul")
    status = "aprobata" if allow else "refuzata"
    with core._tx(c):
        r = c.execute("SELECT * FROM acp_permissions WHERE id=? AND session=?", (perm_id, sid)).fetchone()
        if r is None:
            raise core.CanalError(f"permisiunea ACP #{perm_id} nu există în sesiune")
        cur = c.execute("UPDATE acp_permissions SET status=?, decis_de=?, decis_la=? "
                        "WHERE id=? AND session=? AND status='asteapta'",
                        (status, de, core.now(), perm_id, sid))
        if cur.rowcount != 1:
            raise core.CanalError(f"permisiunea ACP #{perm_id} e deja decisă ({r['status']})")
        handle, titlu = r["handle"], r["titlu"]
        core.bump(c)
    try:
        core.post(c, sid, "owner", f"{'✅' if allow else '⛔'} Permisiune ACP #{perm_id} {status} "
                                   f"pentru `{handle}`: {redacteaza(titlu or '')}", tip="info",
                  sistem=True)
    except core.CanalError:
        pass  # decizia e comisă (A2)
    return {"id": perm_id, "status": status, "handle": handle}


def list_permissions(c, sid, doar_asteapta=True):
    ensure_schema(c)
    q = "SELECT * FROM acp_permissions WHERE session=?" + (" AND status='asteapta'" if doar_asteapta else "") \
        + " ORDER BY id DESC LIMIT 30"
    out = []
    for r in c.execute(q, (sid,)):
        d = _row(r)
        d["titlu"] = redacteaza(d.get("titlu") or "")
        d["detalii"] = redacteaza(d.get("detalii") or "")
        out.append(d)
    return out


# ───────────────────────── terminal gestionat (terminal/*) ─────────────────────────
# Variabile de mediu pe care agentul nu le poate injecta în terminalul canalului:
# ar schimba încărcarea de biblioteci/cod înainte de orice politică.
_ENV_INTERZISE = ("PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES",
                  "DYLD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "NODE_OPTIONS",
                  "BASH_ENV", "ENV", "ZDOTDIR", "RUBYOPT", "PERL5OPT")


class TerminalManager:
    """Terminalele create de agent prin canal: fiecare rulare trece prin legea
    permisiunilor (deplin = lege; altfel owner-ul decide în chat), prin poarta
    serială (flock, un singur terminal odată) și prin jurnalul de rulări
    (vizibil în `rulari`). Validerile env/freeze rulează înaintea porții."""

    def __init__(self, supervisor):
        self.sup = supervisor
        self.terminale = {}
        self._lock = threading.Lock()

    def handle(self, method, params):
        if method == "terminal/create":
            return self.create(params)
        tid = params.get("terminalId") or ""
        with self._lock:
            t = self.terminale.get(tid)
        if t is None:
            raise AcpError(f"terminal necunoscut: {tid!r} (eliberat sau necreat)")
        if method == "terminal/output":
            return {"output": t["output_text"](), "truncated": t["truncated"],
                    "exitStatus": t["exit_status"]()}
        if method == "terminal/wait_for_exit":
            t["proc"].wait()
            st = t["exit_status"]() or {}
            return {"exitCode": st.get("exitCode"), "signal": st.get("signal")}
        if method == "terminal/kill":
            self._kill(t)
            return {}
        if method == "terminal/release":
            self._kill(t)
            with self._lock:
                self.terminale.pop(tid, None)
            self._set_status(t, "eliberat")
            return {}
        raise AcpError(f"metodă terminal necunoscută: {method}")

    def _set_status(self, t, status):
        try:
            c = self.sup.db()
            c.execute("UPDATE acp_terminals SET status=?, exit_code=?, semnal=?, actualizat=? "
                      "WHERE session=? AND handle=? AND terminal_id=? "
                      "AND (?='eliberat' OR status!='eliberat')",
                      (status, t.get("exit_code"), t.get("semnal"), core.now(),
                       self.sup.sid, self.sup.handle, t["id"], status))
            core.bump(c)
        except Exception:  # noqa: BLE001
            pass

    def _kill(self, t):
        proc = t["proc"]
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass  # procesul e în D-state/zombie: nu blocăm supervizorul pe el

    def create(self, params):
        sup = self.sup
        comanda = params.get("command") or ""
        args = [str(a) for a in (params.get("args") or [])]
        if not comanda:
            raise AcpError("terminal/create fără command")
        cwd = sup._cale_in_workspace(params.get("cwd") or sup.cwd)
        linie = " ".join([comanda] + args)
        # validarea env/freeze/limită ÎNAINTE de politici și de aprobarea owner-ului:
        # owner-ul nu aprobă o cerere care oricum ar fi respinsă după
        inghetat = core.get_freeze(sup.db())
        if inghetat:
            raise AcpError(f"build-urile sunt înghețate: {inghetat}")
        env = mediu_curat()
        for pereche in params.get("env") or []:
            nume = (pereche or {}).get("name") or ""
            if nume in _ENV_INTERZISE or nume.startswith(("LD_", "DYLD_")):
                raise AcpError(f"variabila de mediu «{nume}» nu se injectează în terminalul canalului")
            if nume:
                env[nume] = str(pereche.get("value") or "")
        try:
            limita = int(params.get("outputByteLimit") or 1_000_000)
        except (TypeError, ValueError):
            raise AcpError("outputByteLimit trebuie să fie un număr de octeți")
        limita = max(1024, min(limita, 4_000_000))
        # legea permisiunilor: aceeași evaluare ca la o unealtă execute
        decizie, motiv = evaluate_permission(sup.db(), sup.sid, sup.handle, {"toolCall": {
            "kind": "execute", "title": linie, "locations": [{"path": cwd}],
            "rawInput": {"command": comanda, "args": args}}})
        if decizie == "ask" and not sup._asteapta_owner(
                f"terminal: {linie}", motiv, raw={"command": comanda, "args": args, "cwd": cwd}):
            raise AcpError("terminal refuzat de owner (sau expirat fără decizie)")
        # poarta serială: un singur terminal gestionat odată, ca `canal serial`,
        # dar cu timeout — nu blocăm supervizorul la nesfârșit pe alt terminal
        os.makedirs(os.path.join(core.DATA, "locks"), exist_ok=True)
        lock_f = open(os.path.join(core.DATA, "locks", "acp-terminal.lock"), "w")
        monitor_started = False
        proc = None
        tid = ""
        pk = None
        t0 = time.time()
        try:
            try:
                timeout_lock = float(os.environ.get("CANAL_TERMINAL_LOCK_TIMEOUT", "30"))
            except ValueError:
                timeout_lock = 30.0
            termen = time.time() + max(0.0, timeout_lock)
            while True:
                try:
                    fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.time() >= termen:
                        raise AcpError(f"poarta serială a terminalului e ocupată de alt terminal "
                                       f"(timeout {timeout_lock:g}s) — reîncearcă după ce se termină")
                    time.sleep(0.1)
            tid = "term-" + uuid.uuid4().hex[:12]
            t0 = time.time()
            try:
                proc = subprocess.Popen([comanda] + args, cwd=cwd, env=env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as e:
                raise AcpError(f"terminalul nu a pornit: {e}")
            try:
                pk = core.run_start(sup.db(), sup.sid, sup.handle, "acp-terminal", redacteaza(linie)[:300],
                                    pid=proc.pid, ppid=os.getpid())
            except Exception:  # noqa: BLE001 — jurnalul nu blochează rularea deja pornită
                pk = None
            t = {"id": tid, "proc": proc, "lock_f": lock_f, "pk": pk, "t0": t0,
                 "buffer": bytearray(), "buffer_lock": threading.Lock(),
                 "truncated": False, "limita": limita,
                 "exit_code": None, "semnal": None}

            def output_text():
                with t["buffer_lock"]:
                    return bytes(t["buffer"]).decode("utf-8", errors="replace")

            def exit_status():
                if proc.poll() is None:
                    return None
                return {"exitCode": t["exit_code"], "signal": t["semnal"]}

            t["output_text"], t["exit_status"] = output_text, exit_status
            with self._lock:
                self.terminale[tid] = t
            sup.db().execute(
                "INSERT INTO acp_terminals(session,handle,terminal_id,comanda,cwd,pid,status,ts,actualizat) "
                "VALUES(?,?,?,?,?,?,'ruleaza',?,?)",
                (sup.sid, sup.handle, tid, redacteaza(linie)[:500], cwd, proc.pid, core.now(), core.now()))
            core.bump(sup.db())
            _event(sup.db(), sup.sid, sup.handle, "terminal", f"pornit {tid}: {linie[:200]}")
            for tinta in (self._citeste, self._monitor):
                fir = threading.Thread(target=tinta, args=(t,), daemon=True)
                fir.start()
                if hasattr(sup, "_inregistreaza_fir"):
                    sup._inregistreaza_fir(fir)
            monitor_started = True
            return {"terminalId": tid}
        finally:
            if not monitor_started:
                # eșec parțial după înregistrare: nimic nu rămâne «ruleaza» —
                # nici intrarea din dict, nici rândul DB, nici run-ul din jurnal
                if tid:
                    with self._lock:
                        self.terminale.pop(tid, None)
                    try:
                        sup.db().execute(
                            "UPDATE acp_terminals SET status='eroare', actualizat=? "
                            "WHERE session=? AND handle=? AND terminal_id=? AND status='ruleaza'",
                            (core.now(), sup.sid, sup.handle, tid))
                        core.bump(sup.db())
                    except Exception:  # noqa: BLE001
                        pass
                if pk is not None:
                    try:
                        core.run_end(sup.db(), pk, core.EXIT_INTRERUPT, time.time() - t0)
                    except Exception:  # noqa: BLE001
                        pass
                if proc is not None and proc.poll() is None:
                    # grupul întreg, ca _kill: proc.kill() omora doar liderul,
                    # copilul (sleep/lansator) supraviețuia eșecului parțial
                    try:
                        self._kill({"proc": proc})
                    except Exception:
                        pass
                try:
                    lock_f.close()
                except Exception:
                    pass

    def _citeste(self, t):
        try:
            while True:
                bucata = t["proc"].stdout.read(65536)
                if not bucata:
                    break
                with t["buffer_lock"]:  # citit/scris din fire diferite (output vs reader)
                    t["buffer"].extend(bucata)
                    if len(t["buffer"]) > t["limita"]:
                        # trunchiere de la început, la graniță de caracter (spec)
                        exces = len(t["buffer"]) - t["limita"]
                        del t["buffer"][:exces]
                        while t["buffer"] and (t["buffer"][0] & 0xC0) == 0x80:
                            del t["buffer"][0]
                        t["truncated"] = True
        except (ValueError, OSError):
            pass

    def _monitor(self, t):
        try:
            cod = t["proc"].wait()
            if cod is not None and cod < 0:
                t["semnal"] = signal.Signals(-cod).name
                t["exit_code"] = None
            else:
                t["exit_code"] = cod
            if t["pk"] is not None:
                try:
                    core.run_end(self.sup.db(), t["pk"],
                                 cod if cod is not None else core.EXIT_INTRERUPT,
                                 time.time() - t["t0"])
                except Exception:  # noqa: BLE001
                    pass
            self._set_status(t, "ucis" if t["semnal"] else "incheiat")
            _event(self.sup.db(), self.sup.sid, self.sup.handle, "terminal",
                   f"{t['id']} încheiat: exit={t['exit_code']} semnal={t['semnal']}")
        finally:
            try:
                t["lock_f"].close()  # eliberează poarta serială
            except Exception:  # noqa: BLE001
                pass
            if hasattr(self.sup, "_close_thread_db"):
                self.sup._close_thread_db()

    def close_all(self):
        with self._lock:
            terminale = list(self.terminale.values())
            self.terminale.clear()
        for t in terminale:
            self._kill(t)
            self._set_status(t, "eliberat")


# ───────────────────────── supervizorul (proces detașat per agent) ─────────────────────────
# ───────────────── tipare din aplicațiile ACP existente (18 decembrie 2026) ─────────────────
# Idei evaluate din Poracode/kana/acpc/acp-hub/OneAgent (doar inspirație de
# design, niciun cod copiat; licențe și respingeri în docs/acp.md). Ce se
# potrivește canalului: quota relay cu transfer de context (decis de owner,
# nu automat — abonamentele sunt ale lui), fork de conversație pe alt agent,
# rutare/delegare per tip de sarcină, detectare de lansatoare și skill-uri.

_SEMNALE_COTA = ("rate limit", "rate_limit", "ratelimit", "429", "quota",
                 "usage limit", "too many requests", "limită de utilizare",
                 "limita de utilizare", "overloaded", "capacity")


def is_quota_error(text):
    """Eroarea pare limită de cotă/rate-limit a furnizorului? (quota relay)"""
    t = (text or "").lower()
    return any(s in t for s in _SEMNALE_COTA)


def build_transfer_context(c, sid, de_la, limita_mesaje=20):
    """Contextul de predare între agenți (fork pe alt agent / quota relay):
    starea canalului, nu transcriptul brut al furnizorului — canalul e sursa
    de adevăr comună, deci noul agent pornește de la ce văd toți."""
    ensure_schema(c)
    sesiune = core.get_session(c, sid)
    sursa = get_agent(c, sid, de_la) or {}
    linii = [f"## Predare de context de la `{de_la}`",
             f"Sesiunea canalului: «{sesiune['name']}» — scop: {sesiune['goal'] or '—'}"]
    if sursa:
        model_curent = next((m["id"] for m in sursa.get("modele", []) if m.get("curent")), "")
        linii.append(f"Agentul sursă: presetare {sursa.get('preset')}"
                     + (f", model {model_curent}" if model_curent else "")
                     + (f", titlu sesiune ACP «{sursa['titlu']}»" if sursa.get("titlu") else "")
                     + f", status {sursa.get('status')}")
        if sursa.get("consum"):
            linii.append(f"Consum raportat: {json.dumps(sursa['consum'], ensure_ascii=False)}")
    tasks, reviews = core.derive(core.board_events(c, sid))
    if tasks:
        linii.append("\n### Tablou (sarcini)")
        for t in tasks:
            linii.append(f"- {t.get('task')}: {t.get('titlu') or ''} "
                         f"[{t.get('stare') or t.get('status') or ''}] pista {t.get('pista') or '—'}")
    rezervari = core.reservations(c, sid)
    if rezervari:
        linii.append("\n### Rezervări active")
        for r in rezervari:
            linii.append(f"- {r['path']} — {r['handle']}")
    mesaje = core.messages(c, sid, last=max(1, min(int(limita_mesaje), 60)))
    if mesaje:
        linii.append(f"\n### Ultimele {len(mesaje)} mesaje din canal")
        for m in mesaje:
            linii.append(f"- [{m['n']}] {m['de']} ({m['tip']}): "
                         f"{redacteaza(m['text'])[:400]}")
    tool_calls = list_tool_calls(c, sid, de_la, limit=10) if sursa else []
    if tool_calls:
        linii.append("\n### Ultimele tool calls ale agentului sursă")
        for tc in tool_calls:
            linii.append(f"- {tc['titlu']} [{tc['status']}]")
    linii.append("\nContinuă lucrul de unde a rămas. Citește canalul prin uneltele MCP "
                 "(canal_citeste/canal_tablou) pentru starea completă și postează "
                 "progresul în canal, nu doar în răspunsul ACP.")
    return "\n".join(linii)


def transfer_agent(c, sid, de, de_la, la, preset=None, comanda=None, model=None,
                   rol=None, mod_permisiune=None, sarcina_extra=""):
    """Fork de conversație pe alt agent / quota relay manual: contextul
    canalului merge la agentul țintă — prompt dacă rulează, invitație nouă
    (handle, rol, sarcină) dacă nu. Nu pornește nimic fără cererea explicită.
    Accesul agentului nou e legea permisiunilor: «deplin» doar de la owner."""
    ensure_schema(c)
    de = gandire._actor(c, sid, de)
    la = core.check_handle(la)
    if la == "owner":
        raise core.CanalError("«owner» nu primește transfer ACP — owner-ul e omul")
    if la == de_la:
        raise core.CanalError("transferul cere un agent țintă diferit de sursă")
    context = build_transfer_context(c, sid, de_la)
    if sarcina_extra:
        context += f"\n\n### Sarcina suplimentară\n{sarcina_extra}"
    tinta = get_agent(c, sid, la)
    if _agent_ruleaza(tinta):
        # prompt pe agentul altuia = control: doar proprietarul/perechea/owner-ul
        verifica_control(c, sid, de, la)
        rezultat = prompt_agent(c, sid, de, la, text=context)
        mod_transfer = "prompt"
    else:
        rezultat = start_agent(c, sid, de, la, preset=preset or "claude", comanda=comanda,
                               rol=rol, sarcina=context,
                               model=model, mod_permisiune=mod_permisiune)
        mod_transfer = "invitare"
    _event(c, sid, de_la, "transfer",
           f"context predat către `{la}` ({mod_transfer}) de {de}")
    try:
        core.post(c, sid, de,
              f"🔀 Transfer de context: `{de_la}` → `{la}` ({mod_transfer}). "
              "Noul agent pornește de la starea canalului (tablou, rezervări, mesaje recente).",
              tip="info", sistem=True)
    except core.CanalError:
        pass  # transferul e făcut (A2)
    return {"de_la": de_la, "la": la, "mod_transfer": mod_transfer, "rezultat": rezultat}


# — detectare lansatoare + skill-uri locale (tipar acp-hub/OneAgent) —
LANSATOARE_CUNOSCUTE = (
    ("claude", "claude"), ("codex", "codex"),
    ("opencode", "opencode"), ("agy", "antigravity"), ("zcode-agent", "zcode"),
    ("zcode-acp-server", "zcode"), ("npx", None),
)


def detect_launchers():
    """Ce lansatoare ACP cunoscute sunt în PATH. Doar detectare — nu pornește nimic."""
    out = []
    for binar, preset in LANSATOARE_CUNOSCUTE:
        cale = shutil.which(binar)
        out.append({"binar": binar, "instalat": bool(cale), "cale": cale or "",
                    "preset": preset or ""})
    return out


def local_skills(project_dir=None):
    """Skill-urile locale ale proiectului (.agents/skills), fără conținut —
    doar inventar pentru UI/owner (conținutul rămâne pe disc)."""
    import canal_next as next_mod
    try:
        skills = next_mod.list_skills(project_dir or core.ROOT)
    except Exception:
        return []
    return [{"id": s["id"], "name": s["name"], "description": s["description"],
             "path": s["path"]} for s in skills]


class Supervisor:
    """Deține subprocesul agentului ACP și traduce între protocol și canal:
    update-uri -> evenimente structurate + mesaje scurte; permisiuni/terminal ->
    politici + owner; elicitation -> formular la owner; comenzi din SQLite ->
    prompt/cancel/stop/config/mod/sesiuni ACP/autentificare, cu rezultat persistat."""

    def __init__(self, sid, handle):
        self.sid, self.handle = sid, handle
        self._local = threading.local()
        self._db_lock = threading.Lock()
        self._db_conns = {}  # id(conn) -> (conn, firul proprietar)
        self._fire = set()
        ensure_schema(self.db())
        self.agent = get_agent(self.db(), sid, handle)
        if not self.agent:
            raise AcpError(f"agent ACP necunoscut: {sid}/{handle}")
        self.cwd = self.agent["cwd"] or core.ROOT
        self.client = None
        self.terminale = TerminalManager(self)
        self._text_curent = []
        self._ganduri = []
        self._replay = False
        self._replay_text = []
        self._tool_vazute = set()
        self._elicitari_deschise = {}  # request_id JSON-RPC -> id elicitation în bază
        self._prompt_activ = threading.Event()
        self._prompt_lock = threading.Lock()
        self._stop = threading.Event()
        # generația: comenzile dinaintea (re)pornirii rândului nu se execută;
        # cele puse imediat după start_agent (înainte de init) rămân valide
        self._pornit_la = self.agent.get("actualizat") or ""

    def db(self):
        # o conexiune per fir: reader-ul, permisiunile și poller-ul lucrează concurent,
        # iar o conexiune sqlite nu se împarte între fire
        if not hasattr(self, "_local"):
            return self.c
        c = getattr(self._local, "c", None)
        if c is None:
            c = core.connect()
            self._local.c = c
            if hasattr(self, "_db_lock"):
                with self._db_lock:
                    self._db_conns[id(c)] = (c, threading.current_thread())
        return c

    def _inregistreaza_fir(self, fir):
        # getattr: supervizoare construite parțial (teste cu __new__) nu au
        # încă atributele din __init__
        lock = getattr(self, "_db_lock", None)
        if lock is None:
            lock = self._db_lock = threading.Lock()
            self._db_conns = {}
            self._fire = set()
        with lock:
            self._fire = {t for t in self._fire if t.is_alive()}
            self._fire.add(fir)

    def _close_thread_db(self):
        if not hasattr(self, "_local"):
            return
        c = getattr(self._local, "c", None)
        if c is not None:
            self._local.c = None
            if hasattr(self, "_db_lock"):
                with self._db_lock:
                    self._db_conns.pop(id(c), None)
            try:
                c.close()
            except Exception:
                pass

    # — ieșiri spre canal —
    def _post(self, text, tip="info", sistem=True):
        # postările supervizorului în canal (titluri de unelte, cereri către
        # owner, notice) se redactează central (val 2c) și sunt mesaje de
        # sistem: nu trezesc ceilalți agenți ACP. Doar răspunsul final al
        # agentului e mesaj de chat (sistem=False) și trezește echipa.
        try:
            core.post(self.db(), self.sid, self.handle, redacteaza(text), tip=tip,
                      sistem=sistem)
        except Exception:  # noqa: BLE001 — canalul nu are voie să omoare supervizorul
            pass

    def _salveaza_starea_clientului(self):
        """Capabilitățile/opțiunile/modurile/comenzile anunțate, persistate pentru API."""
        cl = self.client
        self.db().execute(
            "UPDATE acp_agents SET agent_info_json=?, capabilitati_json=?, "
            "metode_autentificare_json=?, optiuni_config_json=?, moduri_acp_json=?, "
            "comenzi_slash_json=?, titlu=?, actualizat=? WHERE session=? AND handle=?",
            (json.dumps(cl.agent_info, ensure_ascii=False),
             json.dumps(cl.agent_capabilities, ensure_ascii=False),
             json.dumps(cl.auth_methods, ensure_ascii=False),
             json.dumps(cl.config_options, ensure_ascii=False),
             json.dumps(cl.modes, ensure_ascii=False),
             json.dumps(cl.available_commands, ensure_ascii=False),
             redacteaza(cl.title or ""), core.now(), self.sid, self.handle))
        core.bump(self.db())

    # — update-uri ACP -> evenimente + stare —
    def _on_update(self, params):
        upd = params.get("update") or {}
        fel = upd.get("sessionUpdate") or ""
        c = self.db()
        if fel == "agent_message_chunk":
            continut = upd.get("content") or {}
            if continut.get("type") == "text":
                (self._replay_text if self._replay else self._text_curent).append(
                    continut.get("text") or "")
        elif fel == "user_message_chunk":
            if self._replay:
                continut = upd.get("content") or {}
                if continut.get("type") == "text":
                    self._replay_text.append("[utilizator] " + (continut.get("text") or ""))
        elif fel == "agent_thought_chunk":
            continut = upd.get("content") or {}
            if continut.get("type") == "text" and not self._replay:
                self._ganduri.append(continut.get("text") or "")
        elif fel in ("tool_call", "tool_call_update"):
            self._tool_call(upd, fel)
        elif fel == "plan":
            intrari = upd.get("entries") or []
            rezumat = "; ".join(f"{e.get('status', '')}: {e.get('content', '')}" for e in intrari[:8])
            _event(c, self.sid, self.handle, "plan", rezumat, date={"entries": intrari})
        elif fel in ("plan_update", "plan_removed"):
            _event(c, self.sid, self.handle, "plan", fel, date=upd)
        elif fel == "available_commands_update":
            comenzi = upd.get("availableCommands") or []
            _event(c, self.sid, self.handle, "comenzi_slash",
                   ", ".join("/" + str(x.get("name")) for x in comenzi), date={"comenzi": comenzi})
            self._salveaza_starea_clientului()
        elif fel == "config_option_update":
            _event(c, self.sid, self.handle, "config", "opțiuni de configurare actualizate",
                   date={"optiuni_config": upd.get("configOptions") or []})
            self._salveaza_starea_clientului()
        elif fel == "current_mode_update":
            _event(c, self.sid, self.handle, "mod_acp",
                   f"mod ACP curent: {upd.get('currentModeId')}", date=upd)
            self._salveaza_starea_clientului()
        elif fel == "session_info_update":
            _event(c, self.sid, self.handle, "sesiune_info",
                   f"titlu: {upd.get('title') or '—'}", date=upd)
            if self.client.session_id and upd.get("title"):
                _map_acp_session(c, self.sid, self.handle, self.client.session_id,
                                 cwd=self.cwd, titlu=upd["title"], sursa="info",
                                 actualizat_la=upd.get("updatedAt") or "")
            self._salveaza_starea_clientului()
        elif fel == "usage_update":
            self._usage(upd)
        elif fel in ("compaction_update", "compaction_summary_chunk"):
            _event(c, self.sid, self.handle, "compactare",
                   f"{upd.get('compactionId', '')} {upd.get('status', '')}".strip(), date=upd)
        elif fel == "notice":
            _event(c, self.sid, self.handle, "notificare",
                   f"[{upd.get('severity', '')}] {upd.get('title', '')}", date=upd)
        elif fel:
            _event(c, self.sid, self.handle, fel, json.dumps(upd, ensure_ascii=False)[:500],
                   date=upd)

    def _tool_call(self, upd, fel):
        c = self.db()
        tc_id = upd.get("toolCallId") or ""
        stare = upd.get("status") or ""
        titlu = redacteaza((upd.get("title") or upd.get("kind") or "unealtă").strip())
        # structurat în bază: diff-uri/locații/conținut, pentru interfață (merge pe update)
        existent = c.execute(
            "SELECT * FROM acp_tool_calls WHERE session=? AND handle=? AND tool_call_id=?",
            (self.sid, self.handle, tc_id)).fetchone()
        vechi = _row(existent) if existent else {}
        c.execute("""INSERT INTO acp_tool_calls(session,handle,tool_call_id,titlu,kind,status,
                     locations_json,content_json,raw_input,raw_output,ts,actualizat)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(session,handle,tool_call_id) DO UPDATE SET
                     titlu=excluded.titlu, kind=excluded.kind, status=excluded.status,
                     locations_json=excluded.locations_json, content_json=excluded.content_json,
                     raw_input=excluded.raw_input, raw_output=excluded.raw_output,
                     actualizat=excluded.actualizat""",
                  (self.sid, self.handle, tc_id,
                   titlu if upd.get("title") else redacteaza(vechi.get("titlu", titlu)),
                   upd.get("kind") or vechi.get("kind", ""),
                   stare or vechi.get("status", ""),
                   redacteaza(json.dumps(upd["locations"], ensure_ascii=False))
                   if upd.get("locations") is not None
                   else redacteaza(vechi.get("locations_json", "[]")),
                   redacteaza(json.dumps(upd["content"], ensure_ascii=False))[:20000]
                   if upd.get("content") is not None
                   else redacteaza(vechi.get("content_json", "[]")),
                   # B-M8: rawInput/rawOutput se stochează redactate — secretul
                   # nu ajunge în bază, de unde l-ar citi API-ul/MCP-ul/UI-ul
                   redacteaza(json.dumps(upd["rawInput"], ensure_ascii=False))[:4000]
                   if upd.get("rawInput") is not None else vechi.get("raw_input", ""),
                   redacteaza(json.dumps(upd["rawOutput"], ensure_ascii=False))[:4000]
                   if upd.get("rawOutput") is not None else vechi.get("raw_output", ""),
                   vechi.get("ts") or core.now(), core.now()))
        core.bump(c)
        cheie = (tc_id, stare)
        if cheie in self._tool_vazute:
            return
        self._tool_vazute.add(cheie)
        _event(c, self.sid, self.handle, "tool", f"{titlu} [{stare or 'pornit'}]",
               date={"toolCallId": tc_id, "kind": upd.get("kind"), "status": stare,
                     "locations": upd.get("locations") or []})

    def _usage(self, upd):
        c = self.db()
        consum = {"used": upd.get("used"), "size": upd.get("size"),
                  "cost": upd.get("cost"), "ts": core.now()}
        cost = upd.get("cost") or {}
        c.execute("INSERT INTO acp_usage(session,handle,used,size,cost_amount,cost_currency,ts) "
                  "VALUES(?,?,?,?,?,?,?)",
                  (self.sid, self.handle, int(upd.get("used") or 0), int(upd.get("size") or 0),
                   cost.get("amount"), cost.get("currency") or "", core.now()))
        c.execute("UPDATE acp_agents SET consum_json=?, actualizat=? WHERE session=? AND handle=?",
                  (json.dumps(consum, ensure_ascii=False), core.now(), self.sid, self.handle))
        core.bump(c)
        _event(c, self.sid, self.handle, "consum",
               f"{consum['used']}/{consum['size']} tokeni"
               + (f", cost {cost.get('amount')} {cost.get('currency')}" if cost else ""),
               date=consum)


    # — permisiuni: politicile canalului, owner pentru ireversibil —
    def _asteapta_owner(self, titlu, motiv, raw=None):
        # B-M8: owner-ul vede intrarea reală (redactată/trunchiată), nu doar titlul
        if raw:
            try:
                brut = json.dumps(raw, ensure_ascii=False)
            except (TypeError, ValueError):
                brut = str(raw)
            brut = redacteaza(brut)
            motiv = motiv + f"\nIntrare: {brut[:800]}"
        titlu, motiv = redacteaza(titlu), redacteaza(motiv)
        cur = self.db().execute(
            "INSERT INTO acp_permissions(session,handle,titlu,detalii,ts) VALUES(?,?,?,?,?)",
            (self.sid, self.handle, titlu, motiv, core.now()))
        perm_id = int(cur.lastrowid)
        core.bump(self.db())
        timeout = int(self.agent["timeout_permisiune"] or 120)
        self._post(f"🛑 ACP `{self.handle}` cere permisiune #{perm_id}: **{titlu}** ({motiv}).\n"
                   f"Owner: `canal acp aproba --id {perm_id}` sau `canal acp refuza --id {perm_id}` "
                   f"(refuz implicit după {timeout}s).", tip="întrebare")
        termen = time.time() + timeout
        while time.time() < termen and not self._stop.is_set():
            r = self.db().execute("SELECT status FROM acp_permissions WHERE id=?", (perm_id,)).fetchone()
            if r and r["status"] != "asteapta":
                return r["status"] == "aprobata"
            time.sleep(0.5)
        self.db().execute("UPDATE acp_permissions SET status='expirata', decis_la=? WHERE id=? AND status='asteapta'",
                          (core.now(), perm_id))
        core.bump(self.db())
        self._post(f"⏱️ Permisiunea ACP #{perm_id} a expirat fără decizie — refuz implicit.")
        return False

    def _on_permission(self, params):
        decizie, motiv = evaluate_permission(self.db(), self.sid, self.handle, params)
        tc = classify_tool(params.get("toolCall"))
        _event(self.db(), self.sid, self.handle, "permisiune", f"{tc['titlu']}: {decizie} ({motiv})",
               date={"kind": tc["kind"], "categorie": tc["categorie"],
                     "ireversibil": tc["ireversibil"], "cai": tc["cai"]})
        if decizie == "allow":
            return self._alege_allow(params, tc)
        aprobat = self._asteapta_owner(tc["titlu"], motiv, raw=tc.get("raw"))
        if aprobat:
            return self._alege_allow(params, tc)
        return choose_option(params.get("options"), False)

    def _alege_allow(self, params, tc):
        """Aprobare = doar allow_once. Dacă agentul oferă doar allow_always, NU
        aprobăm (o aprobare per operație nu devine acord pentru toată sesiunea)
        și spunem clar în canal de ce."""
        outcome = choose_option(params.get("options"), True)
        if outcome.get("outcome") == "cancelled" and _doar_allow_always(params.get("options")):
            self._post(f"⛔ ACP `{self.handle}`: «{tc['titlu']}» nu a fost aprobat — agentul "
                       "oferă doar `allow_always`, iar canalul aprobă doar `allow_once` "
                       "(per operație, niciodată pentru restul sesiunii).")
            _event(self.db(), self.sid, self.handle, "permisiune",
                   f"{tc['titlu']}: neaprobat — doar allow_always oferit")
        return outcome

    # — elicitation: formular/URL către owner, răspuns întors agentului —
    def _on_elicitation(self, params, request_id):
        mod = params.get("mode") or "form"
        if mod not in ("form", "url"):
            raise AcpError(f"mod de elicitation neacceptat de client: {mod!r}")
        cur = self.db().execute(
            "INSERT INTO acp_elicitations(session,handle,mod,mesaj,schema_json,url,elicitation_id,ts) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (self.sid, self.handle, mod, params.get("message") or "",
             json.dumps(params.get("requestedSchema") or {}, ensure_ascii=False),
             params.get("url") or "", params.get("elicitationId") or "", core.now()))
        eid = int(cur.lastrowid)
        core.bump(self.db())
        self._elicitari_deschise[request_id] = eid
        _event(self.db(), self.sid, self.handle, "elicitare",
               f"#{eid} ({mod}): {params.get('message') or ''}"[:300],
               date={"id": eid, "mod": mod, "url": params.get("url") or ""})
        timeout = int(self.agent["timeout_permisiune"] or 120)
        if mod == "url":
            detaliu = f"deschide URL-ul: {params.get('url') or ''}"
        else:
            campuri = list(((params.get("requestedSchema") or {}).get("properties") or {}).keys())
            detaliu = "formular cu câmpurile: " + (", ".join(campuri) or "—")
        self._post(f"📋 ACP `{self.handle}` cere informații (elicitation #{eid}): "
                   f"{params.get('message') or ''}\n{detaliu}\n"
                   f"Owner: răspunde din aplicație sau `canal acp elicitare --id {eid} "
                   f"--actiune accept|decline|cancel` (anulare implicită după {timeout}s).",
                   tip="întrebare")
        termen = time.time() + timeout
        try:
            while time.time() < termen and not self._stop.is_set():
                r = self.db().execute(
                    "SELECT status, raspuns_json FROM acp_elicitations WHERE id=?", (eid,)).fetchone()
                if r and r["status"] != "asteapta":
                    if r["status"] == "acceptata":
                        continut = _loads(r["raspuns_json"], {})
                        return {"action": "accept", "content": continut} if continut \
                            else {"action": "accept"}
                    if r["status"] == "refuzata":
                        return {"action": "decline"}
                    return {"action": "cancel"}
                time.sleep(0.5)
            self.db().execute(
                "UPDATE acp_elicitations SET status='expirata', decis_la=? WHERE id=? AND status='asteapta'",
                (core.now(), eid))
            core.bump(self.db())
            self._post(f"⏱️ Elicitation #{eid} a expirat fără răspuns — anulare implicită.")
            return {"action": "cancel"}
        finally:
            self._elicitari_deschise.pop(request_id, None)

    def _on_notification(self, method, params):
        if method == "elicitation/complete":
            eid_acp = params.get("elicitationId") or ""
            self.db().execute(
                "UPDATE acp_elicitations SET status='completata', decis_la=? "
                "WHERE session=? AND handle=? AND elicitation_id=? AND status='acceptata'",
                (core.now(), self.sid, self.handle, eid_acp))
            core.bump(self.db())
            _event(self.db(), self.sid, self.handle, "elicitare",
                   f"completată de agent: {eid_acp}", date=params)
        elif method == "auth/status_update":
            self.db().execute(
                "UPDATE acp_agents SET stare_autentificare_json=?, actualizat=? "
                "WHERE session=? AND handle=?",
                (json.dumps(params, ensure_ascii=False), core.now(), self.sid, self.handle))
            core.bump(self.db())
            _event(self.db(), self.sid, self.handle, "auth",
                   f"stare autentificare: {params.get('state') or params}", date=params)
        elif method == "$/cancel_request":
            eid = self._elicitari_deschise.get(params.get("requestId"))
            if eid:
                self.db().execute(
                    "UPDATE acp_elicitations SET status='anulata', decis_la=? "
                    "WHERE id=? AND status='asteapta'", (core.now(), eid))
                core.bump(self.db())

    # — fs/* cu aceleași gărzi —
    # fișiere sensibile: citirea lor cere mod `deplin` acordat de owner; un agent
    # plan/auto/intreaba (chiar cu încredere mare) nu citește secrete din workspace
    # o singură listă de căi sensibile: este_cale_sensibila (nivel de modul)
    FS_READ_MAX = 1_000_000  # octeți întorși per citire; cere line/limit pentru fișiere mari

    def _cale_in_workspace(self, path):
        # realpath pe ambele părți: un symlink din workspace spre exterior NU trece
        # garda (nici la citire/scriere, nici ca cwd de terminal)
        brut = path if os.path.isabs(path or "") else os.path.join(self.cwd, path or "")
        ap = os.path.realpath(brut)
        radacina = os.path.realpath(self.cwd)
        if ap != radacina and not ap.startswith(radacina + os.sep):
            raise AcpError(f"cale în afara workspace-ului agentului: {path}")
        return ap

    def _gate_fs(self, ap, rel, scrie):
        """Legea permisiunilor pe fs/*: deplin = trece; altfel owner-ul decide în chat."""
        titlu = f"{'scrie' if scrie else 'citește'} {rel}"
        decizie, motiv = evaluate_permission(self.db(), self.sid, self.handle,
                                             {"toolCall": {"kind": "edit" if scrie else "read",
                                                           "title": titlu,
                                                           "locations": [{"path": ap}]}})
        if decizie == "allow":
            return
        if decizie == "ask" and self._asteapta_owner(titlu, motiv):
            return
        raise AcpError(f"{'scrierea' if scrie else 'citirea'} «{rel}» a fost refuzată "
                       "de owner (sau a expirat fără decizie)")

    def _fs_read(self, params):
        ap = self._cale_in_workspace(params.get("path") or "")
        rel = os.path.relpath(ap, os.path.realpath(self.cwd))
        self._gate_fs(ap, rel, scrie=False)
        try:
            start = int(params.get("line") or 1)
            limit = int(params["limit"]) if params.get("limit") is not None else None
        except (TypeError, ValueError):
            raise AcpError("line/limit trebuie să fie numere întregi")
        if start < 1 or (limit is not None and limit < 0):
            raise AcpError("line e 1-based și limit nu poate fi negativ")
        bucati, total = [], 0
        with open(ap, encoding="utf-8") as f:
            for i, linie in enumerate(f, start=1):
                if i < start:
                    continue
                if limit is not None and len(bucati) >= limit:
                    break
                total += len(linie.encode("utf-8"))
                if total > self.FS_READ_MAX:
                    raise AcpError(f"fișierul «{rel}» depășește limita de citire "
                                   f"({self.FS_READ_MAX} octeți per citire) — cere o felie "
                                   "cu line/limit")
                bucati.append(linie)
        return "".join(bucati)

    def _fs_write(self, params):
        ap = self._cale_in_workspace(params.get("path") or "")
        rel = os.path.relpath(ap, os.path.realpath(self.cwd))
        self._gate_fs(ap, rel, scrie=True)
        continut = params.get("content") or ""
        if len(continut.encode("utf-8")) > self.FS_READ_MAX:
            raise AcpError(f"scrierea depășește limita ({self.FS_READ_MAX} octeți per scriere fs)")
        os.makedirs(os.path.dirname(ap) or ".", exist_ok=True)
        with open(ap, "w", encoding="utf-8") as f:
            f.write(continut)
        _event(self.db(), self.sid, self.handle, "fs_write", rel)

    # — prompturi —
    def _ruleaza_prompt(self, blocuri, eticheta="prompt"):
        # fără suprapunere: al doilea prompt nu resetează textul celui activ
        lock = getattr(self, "_prompt_lock", None)
        if lock is None:
            lock = self._prompt_lock = threading.Lock()
        if not lock.acquire(blocking=False):
            raise AcpError("un prompt e deja activ pentru acest agent — "
                           "așteaptă încheierea lui sau anulează-l (fără suprapunere)")
        try:
            return self._ruleaza_prompt_locked(blocuri, eticheta)
        finally:
            lock.release()

    def _ruleaza_prompt_locked(self, blocuri, eticheta="prompt"):
        self._text_curent = []
        self._ganduri = []
        self._prompt_activ.set()
        try:
            timeout = int(os.environ.get("CANAL_ACP_PROMPT_TIMEOUT", "1800"))
            stop = self.client.prompt_blocks(blocuri, timeout=timeout)
        except AcpError as e:
            if is_quota_error(str(e)):
                _event(self.db(), self.sid, self.handle, "limita_cota", str(e)[:500])
                self._post(
                    f"⛔ ACP `{self.handle}` a lovit limita furnizorului (cotă/rate limit): "
                    f"{str(e)[:200]}\nQuota relay: owner-ul poate preda contextul altui agent cu "
                    f"`canal acp transfera --pe {self.handle} --la <handle-nou> --preset <presetare>` "
                    "sau din aplicație. Nimic nu pornește automat — abonamentele sunt ale owner-ului.",
                    tip="blocaj")
            raise
        finally:
            self._prompt_activ.clear()
        raspuns = "".join(self._text_curent).strip()
        ganduri = "".join(self._ganduri).strip()
        if ganduri:
            _event(self.db(), self.sid, self.handle, "gandire", ganduri[:2000],
                   date={"lungime": len(ganduri)})
        _event(self.db(), self.sid, self.handle, "prompt_gata", f"{eticheta}: stopReason={stop}")
        if raspuns == TACERE:
            # tăcere reală: agentul neadresat fără nimic material nu postează
            # «tac» în chat — rămâne doar evenimentul intern
            _event(self.db(), self.sid, self.handle, "tacere",
                   f"{eticheta}: agentul a ales tăcerea (neadresat / nimic material)")
        elif raspuns:
            self._post(raspuns[:3500] + ("…" if len(raspuns) > 3500 else ""),
                       sistem=False)
        return stop

    # — comenzi din coadă —
    def _revendica(self, row):
        if (row["ts"] or "") < self._pornit_la:
            # comandă dintr-o generație anterioară (B-M7): expiră, nu se execută
            self.db().execute(
                "UPDATE acp_commands SET status='expirata', procesat_la=?, "
                "eroare='comandă dintr-o generație anterioară a supervizorului' "
                "WHERE id=? AND status='asteapta'", (core.now(), row["id"]))
            core.bump(self.db())
            return False
        cur = self.db().execute(
            "UPDATE acp_commands SET status='in_lucru' WHERE id=? AND status='asteapta'",
            (row["id"],))
        return cur.rowcount == 1

    def _inca_valid(self):
        """Supervizorul nu trăiește peste sesiune/agent/participant (F-J1):
        rândul dispărut sau participantul eliminat = oprire curată, nu orfan."""
        c = self.db()
        if not c.execute("SELECT 1 FROM acp_agents WHERE session=? AND handle=?",
                         (self.sid, self.handle)).fetchone():
            return False
        part = c.execute("SELECT status FROM participants WHERE session=? AND handle=?",
                         (self.sid, self.handle)).fetchone()
        return bool(part and part["status"] != "eliminat")

    def _incheie_comanda(self, row, rezultat=None, eroare=""):
        self.db().execute(
            "UPDATE acp_commands SET status=?, rezultat_json=?, eroare=?, procesat_la=? WHERE id=?",
            ("eroare" if eroare else "procesata",
             json.dumps(rezultat or {}, ensure_ascii=False)[:20000], eroare[:1000],
             core.now(), row["id"]))
        core.bump(self.db())

    # — canalul de așteptare: livrările de mesaje noi —
    def _livrari_in_asteptare(self, limita=50):
        return self.db().execute(
            "SELECT d.message_n, m.de, m.catre, m.tip, m.raspuns_la, m.text "
            "FROM message_deliveries d JOIN messages m "
            "ON m.session=d.session AND m.n=d.message_n "
            "WHERE d.session=? AND d.handle=? AND d.status IN ('in_asteptare','agent_oprit') "
            "ORDER BY d.message_n LIMIT ?", (self.sid, self.handle, limita)).fetchall()

    def _prompt_livrari(self, randuri):
        """Promptul de trezire: mesajele noi, cu adresarea spusă explicit.
        `@handle` e adresare, nu trigger — agentul primește tot ce s-a scris,
        dar regula de tăcere îl ține din a răspunde la tot."""
        c = self.db()
        linii = ["Mesaje noi în chatul comun al canalului (canalul de așteptare te-a trezit; "
                 "nu e un prompt separat, e conversația echipei):"]
        adresat_mie = False
        for r in randuri:
            mesaj = {"de": r["de"], "catre": r["catre"], "tip": r["tip"], "text": r["text"]}
            adr = adresare_mesaj(c, self.sid, mesaj, self.handle)
            adresat_mie = adresat_mie or adr in ("tie", "echipa")
            eticheta = {"tie": "adresat ție", "echipa": "adresat echipei",
                        "altcuiva": "adresat altcuiva"}[adr]
            rl = f" ↪#{r['raspuns_la']}" if r["raspuns_la"] else ""
            linii.append(f"\n#{r['message_n']} {r['de']} → {r['catre']} ({r['tip']}){rl} "
                         f"[{eticheta}]:\n{redacteaza(r['text'])}")
        linii.append(
            "\nRegula de tăcere: dacă niciun mesaj nu ți-e adresat ție sau echipei și nu ai "
            "nimic material de adăugat, răspunde exact cu " + TACERE + " și nimic altceva — "
            "tăcerea nu se postează în chat. Dacă răspunzi, răspunsul tău final se postează "
            "automat în canal; nu-l duplica prin canal_post. Confirmările simple merg prin ack, "
            "nu ca mesaj.")
        return "\n".join(linii), adresat_mie

    def _livreaza_mesaje(self):
        """Un lot de mesaje noi → un prompt. Rafalele se grupează scurt
        (CANAL_ACP_GRUPARE_SEC, implicit 1.5s), ca în canalul de așteptare
        al agenților CLI. Întoarce câte mesaje a livrat."""
        randuri = self._livrari_in_asteptare()
        if not randuri:
            return 0
        grupare = getattr(self, "_grupare_sec", None)
        if grupare is None:
            try:
                grupare = float(os.environ.get("CANAL_ACP_GRUPARE_SEC", "1.5"))
            except ValueError:
                grupare = 1.5
            self._grupare_sec = grupare
        if grupare > 0:
            time.sleep(grupare)
            randuri = self._livrari_in_asteptare()
        numere = [r["message_n"] for r in randuri]
        semne = ",".join("?" * len(numere))
        cur = self.db().execute(
            f"UPDATE message_deliveries SET status='in_lucru', actualizat=? "
            f"WHERE session=? AND handle=? AND message_n IN ({semne}) "
            "AND status IN ('in_asteptare','agent_oprit')",
            (core.now(), self.sid, self.handle, *numere))
        if cur.rowcount == 0:
            return 0
        core.bump(self.db())
        prompt, _adresat = self._prompt_livrari(randuri)
        try:
            self._ruleaza_prompt([{"type": "text", "text": prompt}], eticheta="mesaje noi")
        except Exception as e:  # noqa: BLE001 — livrarea eșuată se vede ca stare, nu dispare
            self.db().execute(
                f"UPDATE message_deliveries SET status='esuat', detalii=?, actualizat=? "
                f"WHERE session=? AND handle=? AND message_n IN ({semne}) AND status='in_lucru'",
                (str(e)[:500], core.now(), self.sid, self.handle, *numere))
            core.bump(self.db())
            _event(self.db(), self.sid, self.handle, "livrare_esuata",
                   f"{len(numere)} mesaje: {e}")
            return len(numere)
        self.db().execute(
            f"UPDATE message_deliveries SET status='livrat', detalii='', actualizat=? "
            f"WHERE session=? AND handle=? AND message_n IN ({semne}) AND status='in_lucru'",
            (core.now(), self.sid, self.handle, *numere))
        core.bump(self.db())
        return len(numere)

    def _executa_comanda(self, row):
        """Execută o comandă revendicată; întoarce rezultatul (dict) sau ridică."""
        actiune = row["actiune"]
        payload = _loads(row["text"], {})
        if not payload and row["text"] and actiune == "prompt":
            payload = {"text": row["text"]}  # compatibilitate: prompt text simplu vechi
        cl = self.client
        if actiune == "prompt":
            blocuri = payload.get("continut") or [{"type": "text", "text": payload.get("text") or ""}]
            stop = self._ruleaza_prompt(blocuri)
            return {"stopReason": stop}
        if actiune == "cancel":
            cl.cancel()
            _event(self.db(), self.sid, self.handle, "cancel", f"de {row['creat_de']}")
            return {"anulat": True}
        if actiune == "stop":
            self._stop.set()
            cl.cancel()
            return {"oprire": True}
        if actiune == "config":
            rezultat = cl.set_config_option(payload.get("config_id"), payload.get("valoare"))
            self._salveaza_starea_clientului()
            _event(self.db(), self.sid, self.handle, "config",
                   f"{payload.get('config_id')} = {payload.get('valoare')!r}")
            return {"optiuni_config": cl.config_options, "modele": models_from_config(cl.config_options)}
        if actiune == "mod_acp":
            cl.set_mode(payload.get("mod_id"))
            self._salveaza_starea_clientului()
            _event(self.db(), self.sid, self.handle, "mod_acp",
                   f"mod ACP setat: {payload.get('mod_id')}")
            return {"moduri_acp": cl.modes}
        if actiune == "autentifica":
            cl.authenticate(payload.get("method_id") or "")
            _event(self.db(), self.sid, self.handle, "auth",
                   f"autentificat prin metoda {payload.get('method_id')}")
            return {"autentificat": True, "method_id": payload.get("method_id")}
        if actiune == "deconecteaza":
            cl.logout()
            _event(self.db(), self.sid, self.handle, "auth", "deconectat (logout)")
            return {"deconectat": True}
        if actiune == "auth_stare":
            stare = cl.auth_status()
            self.db().execute(
                "UPDATE acp_agents SET stare_autentificare_json=?, actualizat=? "
                "WHERE session=? AND handle=?",
                (json.dumps(stare, ensure_ascii=False), core.now(), self.sid, self.handle))
            core.bump(self.db())
            return {"stare_autentificare": stare}
        if actiune == "sesiune_acp":
            return self._sesiune_acp(payload)
        raise AcpError(f"acțiune de comandă necunoscută: {actiune!r}")

    def _sesiune_acp(self, payload):
        cl = self.client
        operatie = payload.get("operatie")
        tinta = payload.get("acp_session_id") or ""
        mcp = [canal_mcp_server(self.sid, self.handle, db_path=_db_path(self.db()))]
        if operatie == "lista":
            rezultat = cl.list_sessions(cwd=payload.get("cwd") or None,
                                        cursor=payload.get("cursor") or None)
            sesiuni = rezultat.get("sessions") or []
            for s in sesiuni:
                _map_acp_session(self.db(), self.sid, self.handle, s.get("sessionId"),
                                 cwd=s.get("cwd") or "", titlu=s.get("title") or "",
                                 sursa="lista", activa=s.get("sessionId") == cl.session_id,
                                 actualizat_la=s.get("updatedAt") or "")
            return {"sesiuni": sesiuni, "next_cursor": rezultat.get("nextCursor")}
        if operatie == "optiuni":
            rezultat = cl.session_options(cwd=payload.get("cwd") or None,
                                          session_id=tinta or None)
            optiuni = rezultat.get("configOptions") or []
            return {"optiuni_config": optiuni, "modele": models_from_config(optiuni),
                    "moduri_acp": rezultat.get("modes") or {}}
        if operatie == "noua":
            nou = cl.new_session(mcp)
            _map_acp_session(self.db(), self.sid, self.handle, nou, cwd=self.cwd, sursa="new")
            self._dupa_schimbare_sesiune(nou)
            return {"acp_session_id": nou, "optiuni_config": cl.config_options,
                    "modele": models_from_config(cl.config_options), "moduri_acp": cl.modes}
        if operatie == "incarca":
            self._replay, self._replay_text = True, []
            try:
                cl.load_session(tinta, mcp)
            finally:
                self._replay = False
            istoric = "".join(self._replay_text).strip()
            if istoric:
                _event(self.db(), self.sid, self.handle, "istoric", istoric[:2000],
                       date={"lungime": len(istoric), "acp_session_id": tinta})
            _map_acp_session(self.db(), self.sid, self.handle, tinta, cwd=self.cwd, sursa="load")
            self._dupa_schimbare_sesiune(tinta)
            return {"acp_session_id": tinta, "istoric_lungime": len(istoric),
                    "optiuni_config": cl.config_options, "moduri_acp": cl.modes}
        if operatie == "reia":
            cl.resume_session(tinta, mcp)
            _map_acp_session(self.db(), self.sid, self.handle, tinta, cwd=self.cwd, sursa="resume")
            self._dupa_schimbare_sesiune(tinta)
            return {"acp_session_id": tinta, "optiuni_config": cl.config_options,
                    "moduri_acp": cl.modes}
        if operatie == "bifurca":
            sursa = tinta or cl.session_id
            rezultat = cl.fork_session(sursa, mcp)
            nou = rezultat.get("sessionId") or cl.session_id
            _map_acp_session(self.db(), self.sid, self.handle, nou, cwd=self.cwd, sursa="fork")
            self._dupa_schimbare_sesiune(nou)
            return {"acp_session_id": nou, "sursa": sursa,
                    "optiuni_config": cl.config_options, "moduri_acp": cl.modes}
        if operatie == "inchide":
            tinta = tinta or cl.session_id
            cl.close_session(tinta)
            self.db().execute(
                "UPDATE acp_agent_sessions SET activa=0 WHERE session=? AND handle=? "
                "AND acp_session_id=?", (self.sid, self.handle, tinta))
            _set_status(self.db(), self.sid, self.handle, "activ",
                        detalii="sesiune ACP închisă; agentul așteaptă una nouă",
                        acp_session_id="")
            _event(self.db(), self.sid, self.handle, "sesiune_acp", f"închisă {tinta}")
            return {"inchisa": tinta}
        if operatie == "sterge":
            cl.delete_session(tinta)
            self.db().execute(
                "DELETE FROM acp_agent_sessions WHERE session=? AND handle=? AND acp_session_id=?",
                (self.sid, self.handle, tinta))
            core.bump(self.db())
            _event(self.db(), self.sid, self.handle, "sesiune_acp", f"ștearsă {tinta}")
            return {"stearsa": tinta}
        if operatie == "titlu":
            tinta = tinta or cl.session_id
            rezultat = cl.set_title(tinta, payload.get("titlu") or "")
            titlu = rezultat.get("title") or payload.get("titlu") or ""
            _map_acp_session(self.db(), self.sid, self.handle, tinta, titlu=titlu,
                             sursa="titlu", activa=tinta == cl.session_id)
            self._salveaza_starea_clientului()
            return {"acp_session_id": tinta, "titlu": titlu}
        raise AcpError(f"operație de sesiune ACP necunoscută: {operatie!r}")

    def _dupa_schimbare_sesiune(self, acp_session_id):
        _set_status(self.db(), self.sid, self.handle, "activ", pid=os.getpid(),
                    acp_session_id=acp_session_id,
                    detalii=f"ACP v{PROTOCOL_VERSION}, agent {self.client.agent_info.get('name', '?')}")
        self._salveaza_starea_clientului()

    def _poller_comenzi(self):
        """Cancel/stop/config/mod/auth-stare trebuie să funcționeze și în timpul unui
        prompt blocant (JSON-RPC multiplexat); restul le ia bucla principală."""
        try:
            while not self._stop.is_set():
                try:
                    rows = self.db().execute(
                        "SELECT * FROM acp_commands WHERE session=? AND handle=? AND status='asteapta' "
                        "AND actiune IN ('cancel','stop','config','mod_acp','auth_stare') ORDER BY id",
                        (self.sid, self.handle)).fetchall()
                    for r in rows:
                        if not self._revendica(r):
                            continue
                        try:
                            self._incheie_comanda(r, rezultat=self._executa_comanda(r))
                        except Exception as e:  # noqa: BLE001
                            self._incheie_comanda(r, eroare=str(e))
                except Exception as e:  # noqa: BLE001
                    print(f"[canal_acp] avertisment poller comenzi: {e}", file=sys.stderr)
                time.sleep(0.5)
        finally:
            self._close_thread_db()

    def _aplica_config_dorita(self):
        """Modelul/configul/modul alese la invitare, aplicate cinstit după session/new."""
        dorita = _loads(self.agent.get("config_dorita_json"), {})
        cl = self.client
        config = dict(dorita.get("config") or {})
        if dorita.get("model"):
            opt = model_option(cl.config_options)
            if opt:
                config[_opt_id(opt)] = dorita["model"]
            else:
                self._post(f"⚠️ ACP `{self.handle}`: modelul ales (`{dorita['model']}`) nu se poate "
                           "seta — agentul nu anunță opțiune de model; rămâne modelul implicit.")
                _event(self.db(), self.sid, self.handle, "config",
                       f"model dorit nesetat (neanunțat): {dorita['model']}")
        for config_id, valoare in config.items():
            try:
                cl.set_config_option(config_id, valoare)
                _event(self.db(), self.sid, self.handle, "config",
                       f"la invitare: {config_id} = {valoare!r}")
            except AcpError as e:
                self._post(f"⚠️ ACP `{self.handle}`: configurarea aleasă la invitare nu s-a "
                           f"aplicat ({config_id}={valoare!r}): {e}")
                _event(self.db(), self.sid, self.handle, "config", f"nesetat {config_id}: {e}")
        if dorita.get("mod_acp"):
            try:
                cl.set_mode(dorita["mod_acp"])
                _event(self.db(), self.sid, self.handle, "mod_acp",
                       f"la invitare: {dorita['mod_acp']}")
            except AcpError as e:
                self._post(f"⚠️ ACP `{self.handle}`: modul ACP ales la invitare nu s-a aplicat: {e}")
        self._salveaza_starea_clientului()

    def _deschide_sesiune(self):
        """session/new cu MCP injectat; la auth_required așteaptă autentificarea owner-ului
        (comenzi autentifica/deconecteaza/auth_stare/stop), apoi reîncearcă."""
        mcp = [canal_mcp_server(self.sid, self.handle, db_path=_db_path(self.db()))]
        while not self._stop.is_set():
            try:
                acp_sid = self.client.new_session(mcp)
                _map_acp_session(self.db(), self.sid, self.handle, acp_sid,
                                 cwd=self.cwd, sursa="new")
                return acp_sid
            except AcpError as e:
                if "-32000" not in str(e) and "auth" not in str(e).lower():
                    raise
                metode = ", ".join(f"{m.get('id')} ({m.get('name')})"
                                   for m in self.client.auth_methods) or "nicio metodă anunțată"
                _set_status(self.db(), self.sid, self.handle, "autentificare_necesara",
                            pid=os.getpid(), detalii=f"auth_required; metode: {metode}")
                _event(self.db(), self.sid, self.handle, "auth",
                       f"autentificare necesară; metode anunțate: {metode}")
                self._post(f"🔑 ACP `{self.handle}` cere autentificare înainte de sesiune. "
                           f"Metode anunțate: {metode}. Owner: `canal acp autentifica "
                           f"--pe {self.handle} --metoda ID` (metodele terminal se fac manual "
                           "în unealtă).", tip="întrebare")
                while not self._stop.is_set():
                    rows = self.db().execute(
                        "SELECT * FROM acp_commands WHERE session=? AND handle=? "
                        "AND status='asteapta' AND actiune IN "
                        "('autentifica','deconecteaza','auth_stare','stop') ORDER BY id",
                        (self.sid, self.handle)).fetchall()
                    gata = False
                    for r in rows:
                        if not self._revendica(r):
                            continue
                        try:
                            self._incheie_comanda(r, rezultat=self._executa_comanda(r))
                            if r["actiune"] == "autentifica":
                                gata = True
                        except Exception as ex:  # noqa: BLE001
                            self._incheie_comanda(r, eroare=str(ex))
                    if gata:
                        break
                    if not self.client.alive():
                        raise AcpError("procesul agentului ACP s-a închis în așteptarea autentificării")
                    time.sleep(0.5)
        return ""

    def run(self):
        cmd = json.loads(self.agent["comanda"] or "[]")
        self.client = AcpClient(cmd, self.cwd, on_update=self._on_update,
                                on_permission=self._on_permission,
                                on_fs_read=self._fs_read, on_fs_write=self._fs_write,
                                on_elicitation=self._on_elicitation,
                                on_terminal=self.terminale.handle,
                                on_notification=self._on_notification,
                                on_thread_exit=self._close_thread_db)
        try:
            self.client.start()
            self.client.initialize()
            self._salveaza_starea_clientului()
            if self.client.auth_methods:
                _event(self.db(), self.sid, self.handle, "auth",
                       "agentul anunță metode de autentificare: "
                       + ", ".join(str(m.get("id") or m.get("name"))
                                   for m in self.client.auth_methods))
            poller = threading.Thread(target=self._poller_comenzi, daemon=True)
            poller.start()
            self._inregistreaza_fir(poller)
            acp_sid = self._deschide_sesiune()
            if self._stop.is_set() or not acp_sid:
                _set_status(self.db(), self.sid, self.handle, "oprit",
                            detalii="oprit înainte de deschiderea sesiunii")
                return 0
            self._dupa_schimbare_sesiune(acp_sid)
            self._aplica_config_dorita()
            # livrări rămase «în lucru» dintr-o generație moartă a supervizorului:
            # revin în așteptare, mesajele nu se pierd
            self.db().execute(
                "UPDATE message_deliveries SET status='in_asteptare', actualizat=? "
                "WHERE session=? AND handle=? AND status='in_lucru'",
                (core.now(), self.sid, self.handle))
            # primul prompt: invitația (handle, rol, sarcină, reguli)
            import canal_invitatie as inv
            invitatie = inv.build_typed(self.db(), self.sid, self.handle,
                                        rol=self.agent["rol"] or None,
                                        sarcina=self.agent["sarcina"] or "")
            if mod_permisiune_agent(self.db(), self.sid, self.handle) == "deplin":
                lege = ("Owner-ul ți-a acordat acces deplin: lucrezi fără să mai ceri "
                        "aprobare pentru unelte — ai lege, fără excepții.")
            else:
                lege = ("Nu ai acces deplin: la fiecare unealtă sau comandă, owner-ul "
                        "îți dă acordul în chat — așteaptă decizia lui.")
            invitatie += (f"\nEști pornit prin ACP de canal. Handle-ul tău e `{self.handle}` — la uneltele "
                          "MCP ale canalului dă-l explicit ca `handle`. Vorbești în chatul canalului; "
                          + lege + " Chatul e comun: canalul de așteptare te trezește la orice "
                          "mesaj nou, `@handle` e doar adresare. Regula de tăcere: dacă mesajul "
                          "nu ți-e adresat ție sau echipei și nu ai nimic material de adăugat, "
                          f"răspunde exact cu {TACERE} — tăcerea nu se postează. "
                          "Confirmă scurt că ești în canal și ce ai înțeles din sarcină, apoi lucrează.")
            self._ruleaza_prompt([{"type": "text", "text": invitatie}], eticheta="invitație")
            while not self._stop.is_set():
                if not self._inca_valid():
                    self._stop.set()
                    break
                if not self.client.alive():
                    raise AcpError("procesul agentului ACP s-a închis neașteptat")
                rows = self.db().execute(
                    "SELECT * FROM acp_commands WHERE session=? AND handle=? AND status='asteapta' "
                    "ORDER BY id", (self.sid, self.handle)).fetchall()
                for r in rows:
                    if self._stop.is_set():
                        break
                    if not self._revendica(r):
                        continue
                    try:
                        self._incheie_comanda(r, rezultat=self._executa_comanda(r))
                    except Exception as e:  # noqa: BLE001 — eroarea comenzii nu omoară agentul
                        self._incheie_comanda(r, eroare=str(e))
                        _event(self.db(), self.sid, self.handle, "eroare",
                               f"comanda {r['actiune']}: {e}")
                if not self._stop.is_set():
                    try:
                        self._livreaza_mesaje()
                    except Exception as e:  # noqa: BLE001 — livrarea nu omoară supervizorul
                        _event(self.db(), self.sid, self.handle, "eroare",
                               f"livrare mesaje: {e}")
                time.sleep(0.5)
            # oprire curată: session/close dacă e anunțat, apoi procesul
            if self.client.session_id and self.client.supports("sessionCapabilities.close"):
                try:
                    self.client.close_session()
                except AcpError:
                    pass
            if self._inca_valid():
                _set_status(self.db(), self.sid, self.handle, "oprit", detalii="oprit la cerere")
            return 0
        except Exception as e:  # noqa: BLE001 — starea și canalul trebuie să afle, nu doar logul
            _set_status(self.db(), self.sid, self.handle, "eroare", detalii=str(e))
            _event(self.db(), self.sid, self.handle, "eroare", str(e))
            self._post(f"🛑 Agent ACP `{self.handle}` a picat: {e}", tip="blocaj")
            return 1
        finally:
            self._inchide_resurse()

    def _inchide_resurse(self):
        """Oprire deterministă: terminale, client (join reader/handlere), join
        pe firele proprii (poller, terminale), abia apoi conexiunile DB ale
        firelor moarte. Nu închidem conexiunea unui fir viu de sub el; ce nu
        se termină în termen rămâne daemon și moare cu procesul."""
        if getattr(self, "_stop", None) is not None:
            self._stop.set()
        if getattr(self, "terminale", None) is not None:
            self.terminale.close_all()
        if getattr(self, "client", None):
            self.client.close()
        termen = time.time() + 3.0
        fire = list(getattr(self, "_fire", ()))
        for fir in fire:
            if fir.is_alive() and fir is not threading.current_thread():
                fir.join(timeout=max(0.0, termen - time.time()))
        self._close_thread_db()
        if hasattr(self, "_db_lock"):
            with self._db_lock:
                rest = [(conn, fir) for conn, fir in self._db_conns.values()
                        if not fir.is_alive()]
                for conn, _fir in rest:
                    self._db_conns.pop(id(conn), None)
            for conn, _fir in rest:
                try:
                    conn.close()
                except Exception:
                    pass


def main(argv=None):
    p = argparse.ArgumentParser(prog="canal_acp", description="Supervizor ACP (intern; folosește `canal acp …`)")
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("serve")
    q.add_argument("--sesiune", required=True)
    q.add_argument("--handle", required=True)
    a = p.parse_args(argv)
    if a.cmd == "serve":
        return Supervisor(a.sesiune, a.handle).run()
    return 2


if __name__ == "__main__":
    sys.exit(main())
