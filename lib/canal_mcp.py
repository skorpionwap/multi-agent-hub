#!/usr/bin/env python3
"""canal_mcp — server MCP (Model Context Protocol) pe stdio pentru portalul canal-agenti.

Numai biblioteca standard Python. Protocol: JSON-RPC 2.0, un mesaj JSON pe linie,
citit de la stdin, răspunsurile scrise la stdout (newline-delimited JSON).
Metode implementate: initialize, ping, tools/list, tools/call (+ notifications tăcute).

Toate uneltele trec prin nucleul existent (`import canal_core as core`), deci CLI-ul,
serverul HTTP și MCP-ul împart aceeași bază SQLite și aceleași reguli de validare.
Erorile CanalError ajung la client ca text (isError: true), nu ca crash.

Rezultatele sunt compacte și paginate: clientul poate trunchia un rezultat prea mare, iar un mesaj
«livrat» din care lipsește sfârșitul e mai rău decât unul care spune câte mai sunt.

Rulare:  python3 lib/canal_mcp.py      (env util: CANAL_DATA, CANAL_SESIUNE)

Model de încredere (D1, asumat și documentat): identitatea MCP e DECLARATIVĂ —
model local fără parole, pentru cercul mic de încredere al owner-ului. Handle-ul
legat sesiunii de client nu poate fi contrazis de un handle explicit, un
participant eliminat nu mai acționează, iar citirile cer participant activ.
«owner» e respins în `_handle` pe TOATE uneltele: privilegiile owner-ului
(decizie, acorduri, Proceed, contracte, mod, scoaterea participanților, control
ACP) rămân pe CLI/UI/API, unde owner-ul e omul local — un client MCP nelegat
care declara handle="owner" le obținea pe toate. Agentul pornit prin ACP
primește MCP-ul cu identitatea legată în mediu (`CANAL_MCP_HANDLE` +
`CANAL_MCP_SESIUNE`, setate doar în configul injectat lui, nu în fișierul
partajat): nu poate declara alt handle, nu se poate relega prin canal_intra
și nu poate acționa în altă sesiune ca același handle cu puterea de acolo.
Ce rămâne declarativ, onest:
un client MCP local NELEGAT poate declara handle-ul existent al altui agent
(non-owner) — nu există parolă care să-l oprească; e modelul cooperativ local,
iar accesul la procesul MCP înseamnă deja acces local ca utilizatorul owner-ului.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import canal_acp as acp  # noqa: E402
import canal_core as core  # noqa: E402
import canal_digest as dgst  # noqa: E402
import canal_doctor as doctor  # noqa: E402
import canal_gandire as gandire  # noqa: E402
import canal_identitate as ident  # noqa: E402
import canal_next as next_mod  # noqa: E402
import canal_plan as plan_mod  # noqa: E402
import canal_rulari as rulari  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "canal-agenti", "version": "1.1.0"}
TEXT_MAX = 400  # câte caractere dintr-un mesaj vin compact; textul integral se cere cu canal_read «complet»


# ───────────────────────── unelte expuse ─────────────────────────

def _str(desc, **kw):
    return dict({"type": "string", "description": desc}, **kw)


def _num(desc, **kw):
    return dict({"type": "integer", "description": desc}, **kw)


SESSION_PROP = {"sesiune": _str("id sesiunii; implicit $CANAL_SESIUNE sau singura sesiune deschisă")}
HANDLE_PROP = {"handle": _str("handle-ul tău din canal (te-ai înregistrat cu «intra»); "
                              "implicit cel legat sesiunii clientului, dacă procesul MCP are una")}

TOOLS = [
    {"name": "canal_sync",
     "description": "Tot ce e nou pentru tine, compact: mesajele noi de la alții (o pagină; textul tăiat la 400 de caractere), "
                    "întrebările deschise pentru tine, sarcinile tale, recenziile despre tine, rezervările tale, "
                    "plus «ruleaza_acum» (build-uri, compilări și teste în desfășurare — nu porni altele peste ele) și «inghetat»."
                    "Avansează cursorul de citire doar până la ultimul mesaj livrat; «nelivrate_inca» spune câte mai vin la apelul următor.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "limit": _num("câte mesaje noi aduce apelul (implicit 20, max 50)")},
                     "additionalProperties": False}},
    {"name": "canal_asteapta",
     "description": "Așteaptă sincron (1–55s, implicit 30s) un mesaj nou pentru tine fără shell `canal asteapta` "
                    "(util din alt workspace cu sandbox pe run_command). Avansează cursorul doar la livrare.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "timeout": _num("secunde de așteptare (1–55, implicit 30)"),
                                                     "grupare": _num("secunde suplimentare pentru rafale (0–15, implicit 0)"),
                                                     "limit": _num("câte mesaje noi aduce apelul (implicit 20, max 50)")},
                     "additionalProperties": False}},
    {"name": "canal_read",
     "description": "Citește mesajele canalului: implicit ultimele 20, compact (text tăiat la 400 de caractere). "
                    "Cu «complet»: true aduce textul integral. Nu avansează cursorul de citire.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP,
                                                     "ultimele": _num("câte mesaje, cele mai noi la urmă (implicit 20; max 200)"),
                                                     "dupa": _num("doar mesajele cu numărul > N (fără «ultimele» = toate de după N)"),
                                                     "pana_la": _num("doar mesajele cu numărul ≤ N"),
                                                     "complet": {"type": "boolean", "description": "text integral, nu compact"}},
                     "additionalProperties": False}},
    {"name": "canal_post",
     "description": "Scrie un mesaj în canal. Tipuri: propunere | întrebare | decizie | info | blocaj. "
                    "Backticks și ghilimele nu sunt o problemă aici (textul nu trece prin shell).",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "text": _str("textul mesajului"),
                                                     "catre": _str("destinatarul (handle) sau «toți»; implicit toți"),
                                                     "tip": {"type": "string", "enum": list(core.TIPURI), "description": "implicit info"},
                                                     "raspuns_la": _num("numărul mesajului la care răspunzi (#n)"),
                                                     "idempotency_key": _str("cheie de idempotență: retrimiterea cu aceeași cheie nu dublează mesajul")},
                     "required": ["text"], "additionalProperties": False}},
    {"name": "canal_board",
     "description": "Tabloul de sarcini: acțiuni sarcina | stare | nota | predare | recenzie | ack | lista. "
                    "Stări: preluata, in_lucru, facut, blocaj, reluat, abandonat (facut cere dovada în «text»). "
                    "Verdicturi: ok, obiecții, de_corectat.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string",
                                                               "enum": ["sarcina", "stare", "nota", "predare", "recenzie", "subagent", "ack", "lista"]},
                                                     "task": _str("id sarcină (litere, cifre, . _ -)"),
                                                     "titlu": _str("titlul sarcinii (la «sarcina»)"),
                                                     "pista": _str("cine lucrează la sarcină (implicit tu)"),
                                                     "depinde_de": _str("la «sarcina»: id-uri de dependențe separate prin virgulă"),
                                                     "nume": _str("la «subagent»: numele subagentului"),
                                                     "fisiere": {"type": "array", "items": {"type": "string"}, "description": "la «subagent»: fișiere permise"},
                                                     "stare": {"type": "string", "enum": list(core.STARI)},
                                                     "despre": _str("la «recenzie»: handle sau task:<id>; la «predare»: handle-ul noului titular"),
                                                     "verdict": {"type": "string", "enum": ["ok", "obiecții", "de_corectat"]},
                                                     "mesaj": _num("la «ack»: numărul mesajului (#n)"),
                                                     "nota": _str("notă scurtă (la «ack»)"),
                                                     "pas": _str("la «nota»: eticheta pasului terminat"),
                                                     "functii": _str("la «predare»: funcții/contracte livrate"),
                                                     "stare_teste": _str("la «predare»: starea testelor"),
                                                     "buguri": _str("la «predare»: buguri cunoscute"),
                                                     "strict": {"type": "boolean", "description": "la «predare»: validează schema"},
                                                     "text": _str("text / dovadă (la «sarcina», «stare», «nota», «predare», «recenzie»)")},
                     "required": ["actiune"], "additionalProperties": False}},
    {"name": "canal_reserve",
     "description": "Rezervă fișiere înainte de editare (evită conflictele cu alți agenți). Eșuează dacă altcineva le are.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "cai": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                                                             "description": "căile de rezervat (relative la rădăcina proiectului)"},
                                                     "scop": _str("de ce le rezervi")},
                     "required": ["cai"], "additionalProperties": False}},
    {"name": "canal_release",
     "description": "Eliberează rezervările tale (owner-ul poate elibera pe cele ale tuturor).",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "cai": {"type": "array", "items": {"type": "string"},
                                                             "description": "căile de eliberat; fără = toate ale tale"}},
                     "additionalProperties": False}},
    {"name": "canal_intra",
     "description": "Te înregistrezi în sesiune din clienți fără shell (workspace extern, MCP-only): participant nou "
                    "+ legarea identității, ca la `canal intra`, cu contract implicit minim «comentariu» "
                    "(owner-ul ridică nivelul). Fără el, uneltele operaționale resping handle-ul nou.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP,
                                                      "handle": _str("handle-ul cu care vrei să vorbești (obligatoriu)"),
                                                      "rol": _str("ce faci tu în această sesiune"),
                                                      "releaga": {"type": "boolean",
                                                                  "description": "relegă sesiunea de client dacă e deja legată de alt handle"}},
                     "required": ["handle"], "additionalProperties": False}},
    {"name": "canal_iesi",
     "description": "Ieși din sesiune (ca `canal iesi`): te scoate din participanți și îți eliberează rezervările; "
                    "owner-ul poate scoate pe altcineva cu «pe». Mesajele și tabloul rămân.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                      "pe": _str("cine să iasă, dacă nu tu (numai owner-ul)")},
                     "additionalProperties": False}},
    {"name": "canal_prinde",
     "description": "Textul de la început de tur (ca «canal prinde»): scopul sesiunii, o pagină de mesaje noi, întrebările fără "
                    "răspuns pentru tine, deciziile noi, sarcinile, recenziile și rezervările tale. Repetă până nu mai vine nimic.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "limit": _num("câte mesaje noi aduce apelul (implicit 30)")},
                     "additionalProperties": False}},
    {"name": "canal_verifica",
     "description": "Datoriile tale de protocol, din date (REGULI §3–§6): rezervări ținute (abia după rezervare_min minute fără "
                    "vreo notă de-a ta pe tablou), sarcini în lucru fără schimbare, întrebări fără răspuns. «exit»: 1 = ai ceva de reparat.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "rezervare_min": _num("de la câte minute o rezervare fără notă e datorie (implicit 60)")},
                     "additionalProperties": False}},
    {"name": "canal_doctor",
     "description": "Verificarea conectării tale la portal, cap-coadă (identitate, hook-uri, acord, ce rulează de fapt, trigger, MCP, "
                    "portal), cu reparația lângă fiecare problemă. «iesire»: 1 = e vreo eroare. Clienți: zcode | claude | antigravity | opencode.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "client": _str("zcode | claude | antigravity; implicit după id-ul din mediul procesului MCP")},
                     "additionalProperties": False}},
    {"name": "canal_raport",
     "description": "Schita raportului tău de lot, din date: sarcinile cu dovezile, rulările, rezervările; "
                    "tu completezi ce nu e verificat și ce a rămas.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP}, "additionalProperties": False}},
    {"name": "canal_docs",
     "description": "Documentele sesiunii: lista | citeste | salveaza (text direct) | adauga (dintr-un fișier). "
                    "Extensii acceptate: .md .txt .json .csv .log .diff .patch .html .py",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string", "enum": ["lista", "citeste", "salveaza", "adauga"]},
                                                     "nume": _str("numele documentului, cu extensie"),
                                                     "text": _str("conținutul (la «salveaza»)"),
                                                     "cale": _str("calea fișierului de adăugat (la «adauga»)"),
                                                     "anunta": {"type": "boolean", "description": "anunți în canal documentul salvat"}},
                     "required": ["actiune"], "additionalProperties": False}},
    {"name": "canal_cine",
     "description": "Cine ești pentru canal în această sesiune de client: handle-ul legat, sesiunea de client și ce variabile "
                    "de mediu există în procesul MCP. De verificat când o comandă fără handle vorbește cu alt nume.",
     "inputSchema": {"type": "object", "properties": dict(SESSION_PROP), "additionalProperties": False}},
    {"name": "canal_plan",
     "description": "Fluxul Planificare -> Review -> Proceed: depune | comentarii | rezolva | stare | proceed.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string", "enum": ["depune", "comentarii", "rezolva", "stare", "proceed"]},
                                                     "doc": _str("numele documentului de plan (.md/.txt)"),
                                                     "titlu": _str("titlul planului (la «depune»)"),
                                                     "text": _str("conținutul Markdown (la «depune»)") ,
                                                     "fisier": _str("cale fișier local (la «depune»)"),
                                                     "ver": _num("versiunea vizată"),
                                                     "id": _num("id comentariu (la «rezolva»)"),
                                                     "nota": _str("notă explicativă (la «rezolva» sau «proceed»)"),
                                                     "redeschide": {"type": "boolean"},
                                                     "creeaza_sarcini": {"type": "boolean"},
                                                     "fara_anunt": {"type": "boolean"},
                                                     "pastrare_faza": {"type": "boolean"}},
                     "required": ["actiune"], "additionalProperties": False}},
    {"name": "canal_acord",
     "description": "Acorduri explicite pentru operații ireversibile (REGULI §7): cere | lista | aproba | refuza.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string", "enum": ["cere", "lista", "aproba", "refuza"]},
                                                     "tip": {"type": "string", "enum": list(next_mod.ACTION_KINDS)},
                                                     "scope": _str("ce fișiere/comenzi vizează acordul (la «cere»)"),
                                                     "motiv": _str("de ce ceri acordul"),
                                                     "id": _num("id acord (la «aproba»/«refuza»)"),
                                                     "nota": _str("notă la decizie")},
                     "required": ["actiune"], "additionalProperties": False}},
    {"name": "canal_memorie",
     "description": "Memoria persistentă a proiectului (Decizii & Capcane per proiect): lista | adauga | promoveaza.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string", "enum": ["lista", "adauga", "promoveaza"]},
                                                     "tip": {"type": "string", "enum": list(next_mod.MEMORY_KINDS)},
                                                     "titlu": _str("titlu scurt"),
                                                     "text": _str("conținutul deciziei/capcanei"),
                                                     "proiect": _str("cale folder proiect (implicit al sesiunii)"),
                                                     "toate": {"type": "boolean", "description": "listează din toate proiectele"},
                                                     "mesaj": _num("numărul mesajului #n din canal (la «promoveaza»)")},
                     "required": ["actiune"], "additionalProperties": False}},
    {"name": "canal_brainstorm",
     "description": "Brainstorming cu dezacord productiv: deschide | faza | propune (sigilat în runda oarbă) | "
                    "cartografie | contraargument (de la ne-autor) | steelman | hibrid (genealogie) | sinteza "
                    "(de ne-autor) | minoritate | experiment | premortem | pozitie | decide (doar owner) | stare | lista.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string", "enum": ["deschide", "faza", "propune", "cartografie",
                                                                                            "contraargument", "steelman", "hibrid", "sinteza",
                                                                                            "minoritate", "experiment", "premortem", "pozitie",
                                                                                            "decide", "stare", "lista"]},
                                                     "id": _num("id brainstorming (implicit cel activ)"),
                                                     "titlu": _str("titlul (la deschide)"),
                                                     "nivel": {"type": "string",
                                                               "enum": list(gandire.NIVELURI_BRAINSTORM),
                                                               "description": "minimal = runda oarbă sigilată + cartografiere + "
                                                                              "contraargument obligatoriu; complet = toate fazele"},
                                                     "problema": _str("încadrarea problemei"),
                                                     "constrangeri": _str("constrângerile rundei"),
                                                     "criterii": _str("criteriile de alegere"),
                                                     "buget": _str("bugetul de dezbatere"),
                                                     "prag": {"type": "string", "enum": ["mic", "mare"]},
                                                     "anonim": {"type": "boolean"},
                                                     "la": {"type": "string", "enum": list(gandire.FAZE_BRAINSTORM)},
                                                     "tinta": _num("itemul vizat"),
                                                     "parinti": {"type": "array", "items": {"type": "integer"}},
                                                     "dovada": _str("ce dovadă te-ar convinge"),
                                                     "motiv": _str("motivul deciziei"),
                                                     "fara_contraargument": {"type": "boolean"},
                                                     "text": _str("textul itemului")},
                     "required": ["actiune"], "additionalProperties": False}},
    {"name": "canal_acp",
     "description": "Agenți porniți de canal prin ACP (Agent Client Protocol): porneste | opreste | lista | "
                    "prompt | slash | anuleaza | config | mod_acp | modele | comenzi | sesiuni | sesiune | "
                    "consum | stare | transfera. Presetări: claude/codex (adaptoare), opencode/antigravity "
                    "(native), zcode (punte terță neoficială), sau comanda custom. Agentul primește invitația "
                    "(handle, rol, sarcină) ca prim prompt și serverul MCP al canalului. Autentificarea și "
                    "deciziile de permisiune/elicitation sunt ale owner-ului (CLI/aplicație), nu prin MCP; "
                    "accesul deplin îl acordă doar owner-ul. Controlezi prin MCP doar agenții porniți de tine "
                    "— owner-ul controlează prin CLI/UI/API, iar eliminatul nu trece.",
     "inputSchema": {"type": "object", "properties": {**SESSION_PROP, **HANDLE_PROP,
                                                     "actiune": {"type": "string", "enum": ["porneste", "opreste",
                                                                                            "lista", "prompt",
                                                                                            "slash", "anuleaza",
                                                                                            "config", "mod_acp",
                                                                                            "modele", "comenzi",
                                                                                            "sesiuni", "sesiune",
                                                                                            "consum", "stare",
                                                                                            "transfera"]},
                                                     "pe": _str("handle-ul agentului ACP"),
                                                     "preset": {"type": "string", "enum": sorted(acp.PRESETS) + sorted(acp.PRESET_ALIASES)},
                                                     "comanda": _str("comandă ACP custom (în loc de presetare)"),
                                                     "rol": _str("rolul agentului, text liber (ex. «recenzează diff-ul»)"),
                                                     "cwd": _str("directorul de lucru al agentului (în workspace)"),
                                                     "model": _str("modelul ales la pornire (din opțiunea anunțată)"),
                                                     "sarcina": _str("sarcina din invitație"),
                                                     "text": _str("promptul (la actiune=prompt)"),
                                                     "nume": _str("comanda slash fără / (la actiune=slash)"),
                                                     "argumente": _str("argumentele comenzii slash"),
                                                     "config_id": _str("id opțiune configurare (config)"),
                                                     "valoare": {"description": "valoarea opțiunii (șir sau boolean)"},
                                                     "mod_id": _str("modul ACP (mod_acp)"),
                                                     "operatie": {"type": "string",
                                                                  "enum": ["lista", "noua", "incarca", "reia",
                                                                           "bifurca", "inchide", "sterge",
                                                                           "titlu", "optiuni"]},
                                                     "acp_sesiune": _str("id sesiune ACP (sesiune)"),
                                                     "titlu": _str("titlu nou (sesiune/titlu)"),
                                                     "mod_permisiune": {"type": "string",
                                                                        "enum": list(acp.MODURI_PERMISIUNE)},
                                                     "la": _str("handle-ul țintă (transfera)"),
                                                     "asteapta": _num("secunde de așteptare a rezultatului (max 120)")},
                     "required": ["actiune"], "additionalProperties": False}},
]


# ───────────────────────── implementarea uneltelor ─────────────────────────

def _sesiune_legata_mediu():
    """Sesiunea legată la pornire (agent ACP): `CANAL_MCP_SESIUNE` din mediul
    procesului MCP, setat de supervizor doar în configul injectat agentului,
    odată cu CANAL_MCP_HANDLE. Legătura fixează perechea (sesiune, handle):
    același handle poate fi moderator/cu «rulari» în ALTĂ sesiune, iar agentul
    legat nu ajunge acolo declarând alt «sesiune» în argumente (val 2c).
    $CANAL_SESIUNE rămâne doar implicitul configurabil al clientului nelegat."""
    return (os.environ.get("CANAL_MCP_SESIUNE") or "").strip()


def resolve_sid(c, args):
    """sesiunea din argument, altfel $CANAL_SESIUNE, altfel regula nucleului
    (singura deschisă / cea mai recentă) — dar procesul MCP legat la pornire
    (agent ACP) rămâne în sesiunea lui: un «sesiune» diferit e respins."""
    legata = _sesiune_legata_mediu()
    ceruta = (args.get("sesiune") or "").strip()
    if legata:
        if ceruta and ceruta != legata:
            raise core.CanalError(
                f"identitatea acestui proces MCP e legată la sesiunea «{legata}» "
                f"(agent ACP) — nu poți acționa în sesiunea «{ceruta}» cu "
                "handle-ul/puterea de acolo")
        return core.resolve_session(c, legata)
    return core.resolve_session(c, ceruta or os.environ.get("CANAL_SESIUNE"))


def _handle_legat_mediu():
    """Identitatea legată la pornire (agent ACP): `CANAL_MCP_HANDLE` din mediul
    procesului MCP, setat de supervizor doar în configul injectat agentului.
    Spre deosebire de $CANAL_DE (ignorat: fișierul MCP partajat l-ar impune
    tuturor sesiunilor), ăsta e per-agent și leagă, nu doar sugerează."""
    return (os.environ.get("CANAL_MCP_HANDLE") or "").strip()


def _handle(c, a, sid):
    """Handle-ul cu care vorbește unealta: dat explicit; fără el, cel legat sesiunii clientului din mediul procesului MCP.
    NU se folosește $CANAL_DE (și-l ignorăm explicit cu env={}): config-ul MCP e un fișier partajat de toate sesiunile
    de agent ale proiectului, iar un CANAL_DE din el ar face ca toate să semneze cu același handle.
    «owner» nu vorbește prin MCP deloc (D1), iar identitatea legată la pornire
    (CANAL_MCP_HANDLE, agent ACP) nu poate fi contrazisă de un handle explicit."""
    legat = _handle_legat_mediu()
    explicit = (a.get("handle") or "").strip()
    if legat and explicit and explicit != legat:
        raise core.CanalError(
            f"identitatea acestui proces MCP e legată la «{legat}» (agent ACP) — "
            f"nu poți semna ca «{explicit}»")
    me = legat or (ident.resolve(a.get("handle"), sid, env={}) or "").strip()
    if not me:
        raise core.CanalError("lipsește «handle» (nu e niciun handle legat acestei sesiuni de client: canal intra --de HANDLE)")
    me = core.check_handle(me)
    if me == "owner":
        raise core.CanalError(
            "«owner» nu acționează prin MCP — deciziile, acordurile, Proceed, "
            "contractele, modul și controlul agenților sunt ale owner-ului pe "
            "CLI/UI/API; prin MCP vorbești cu handle-ul tău de agent")
    bound = ident.lookup(ident.client_id(), sid)
    if bound and bound != me:
        raise core.CanalError(
            f"identitatea legată sesiunii de client e «{bound}» — nu poți semna ca «{me}» "
            "(releagă identitatea cu canal_intra releaga:true, dacă e chiar a ta)")
    row = c.execute("SELECT status FROM participants WHERE session=? AND handle=?", (sid, me)).fetchone()
    if not row:
        raise core.CanalError(f"handle-ul «{me}» nu e în sesiune — mai întâi intra (canal intra --de {me})")
    if row["status"] == "eliminat":
        raise core.CanalError(f"handle-ul «{me}» a fost eliminat din sesiune — nu mai acționează prin MCP")
    return me


def _int(v, default, lo, hi):
    try:
        n = int(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _numar(v, nume):
    """Id numeric din argumente: invalid → CanalError (ajunge ca isError), nu -32603 (#239.11).
    Bool nu e număr aici (True nu înseamnă mesajul #1), iar float-ul neîntreg nu se trunchiază tăcut."""
    if v in (None, ""):
        raise core.CanalError(f"lipsește «{nume}»")
    if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
        raise core.CanalError(f"«{nume}» trebuie să fie un număr întreg, nu {v!r}")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise core.CanalError(f"«{nume}» trebuie să fie un număr, nu {v!r}")


def _m(m, n=TEXT_MAX):
    """Un mesaj, compact: textul tăiat la [n] caractere, cu marcă; restul câmpurilor la întreg."""
    d = {k: m[k] for k in ("n", "ts", "de", "catre", "tip", "raspuns_la")}
    d["text"] = m["text"][:n] + ("…" if len(m["text"]) > n else "")
    d["trunchiat"] = len(m["text"]) > n
    return d


def _t(t):
    """O sarcină, compactă: fără tot istoricul, doar ultimele 5 intrări."""
    d = {k: v for k, v in t.items() if k != "istoric"}
    d["istoric"] = t["istoric"][-5:]
    return d


def tool_asteapta(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    timeout = _int(a.get("timeout"), 30, 1, 55)
    grupare = _int(a.get("grupare"), 0, 0, 15)
    limit = _int(a.get("limit"), 20, 1, 50)
    end = time.time() + timeout
    while True:
        batch, _ = core.hook_data(c, sid, me, limit=1, mark=False)
        if batch:
            if grupare > 0:
                time.sleep(min(grupare, max(0.0, end - time.time())))
            batch, total = core.hook_data(c, sid, me, limit=limit, mark=True)
            if batch:
                return {"sesiune": sid, "handle": me, "timeout": False,
                        "mesaje_noi": [_m(m) for m in batch],
                        "nelivrate_inca": max(0, total - len(batch))}
        if time.time() >= end:
            return {"sesiune": sid, "handle": me, "timeout": True, "mesaje_noi": [], "nelivrate_inca": 0}
        time.sleep(0.5)


def tool_sync(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    d = core.digest(c, sid, me)
    # cursorul avansează doar până la ultimul mesaj livrat: restul vine la apelul următor (fără pierderi la trunchiere)
    batch, total = core.hook_data(c, sid, me, limit=_int(a.get("limit"), 20, 1, 50))
    cid = ident.client_id()
    return {"sesiune": sid, "handle": me,
            "mesaje_noi": [_m(m) for m in batch],
            "nelivrate_inca": max(0, total - len(batch)),
            "intrebari_pentru_mine": [_m(q) for q in d["intrebari"][:10]],
            "decizii_noi": [m["n"] for m in d["decizii"]],
            "sarcinile_mele": [_t(t) for t in d["sarcini"]],
            "recenzii_despre_mine": d["recenzii"][:10],
            "rezervari_mele": d["rezervari"],
            **rulari.compact(rulari.stare(c)),
            "client": {"sesiune_client": cid, "legat_la": ident.lookup(cid, sid)}}


def tool_read(c, a):
    sid = resolve_sid(c, a)
    _handle(c, a, sid)  # citirea cere participant activ (D5)
    n = 10 ** 9 if a.get("complet") else TEXT_MAX
    if a.get("pana_la") is not None:
        ms = [m for m in core.messages(c, sid, after=_int(a.get("dupa"), 0, 0, 10 ** 9))
              if m["n"] <= _int(a.get("pana_la"), 0, 0, 10 ** 9)]
    elif a.get("dupa") is not None:
        ms = core.messages(c, sid, after=_int(a.get("dupa"), 0, 0, 10 ** 9))[:200]
    else:
        ms = core.messages(c, sid, last=_int(a.get("ultimele"), 20, 1, 200))
    return {"sesiune": sid, "mesaje": [_m(m, n) for m in ms]}


def tool_post(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    rl = a.get("raspuns_la")
    text = a.get("text") if a.get("handle") else ident.semneaza(ident.client_id(), me, a.get("text"), sid)
    # același drum ca UI/CLI/extensie: gărzi + idempotență + livrări ACP.
    # Semnătura subagentului (ident.semneaza, mai sus) se păstrează.
    import canal_acp as acp
    r = acp.post_in_canal(c, sid, me, text, catre=a.get("catre") or core.CATRE_TOȚI,
                          tip=a.get("tip") or "info",
                          raspuns_la=_numar(rl, "raspuns_la") if rl not in (None, "") else None,
                          idempotency_key=a.get("idempotency_key") or a.get("cheie_idempotenta"))
    return {"ok": True, "sesiune": sid, "de": me, **r}


def tool_board(c, a):
    sid = resolve_sid(c, a)
    act = a.get("actiune")
    if act == "lista":
        _handle(c, a, sid)
        tasks, reviews = core.derive(core.board_events(c, sid))
        return {"sesiune": sid, "sarcini": [_t(t) for t in tasks], "recenzii": reviews}
    me = _handle(c, a, sid)
    if act == "sarcina":
        r = core.add_task(c, sid, me, a.get("task"), a.get("titlu") or a.get("task"), a.get("pista"), a.get("text"),
                          depinde_de=a.get("depinde_de"))
    elif act == "stare":
        r = core.set_state(c, sid, me, a.get("task"), a.get("stare"), a.get("text"))
    elif act == "nota":
        r = core.add_note(c, sid, me, a.get("task"), a.get("text"), pas=a.get("pas"))
    elif act == "predare":
        r = core.handover(c, sid, me, a.get("task"), a.get("despre"), a.get("text"),
                          functii=a.get("functii"), stare_teste=a.get("stare_teste"),
                          buguri=a.get("buguri"), strict=bool(a.get("strict")))
    elif act == "recenzie":
        r = core.add_review(c, sid, me, a.get("despre"), a.get("verdict"), a.get("text") or a.get("nota"), a.get("task"))
    elif act == "subagent":
        r = core.subagent_event(c, sid, me, a.get("nume"), a.get("stare") or "pornit",
                                fisiere=a.get("fisiere"), task=a.get("task"), scop=a.get("text"))
    elif act == "ack":
        r = core.ack(c, sid, me, _numar(a.get("mesaj"), "mesaj"), a.get("nota"))
    else:
        raise core.CanalError(f"acțiune invalidă: {act!r} (sarcina | stare | nota | predare | recenzie | ack | lista)")
    return {"ok": True, "sesiune": sid, "eveniment": r}


def tool_intra(c, a):
    """Înregistrare în sesiune din clienți fără shell (workspace extern, MCP-only): join + legarea identității.
    Fără gardă pe handle, un client MCP fără identitate legată se putea înregistra ca «owner» (și aproba
    Proceed) sau putea reactiva un participant eliminat, semnând în locul lui. Owner-ul intră prin CLI/UI,
    iar reactivarea unui eliminat rămâne decizia owner-ului (CLI/UI), nu a unui client MCP neautentificat."""
    sid = resolve_sid(c, a)
    h = core.check_handle(a.get("handle") or "")
    if h == "owner":
        raise core.CanalError("«owner» nu se poate înregistra prin canal_intra — owner-ul intră prin CLI/UI")
    legat_mediu = _handle_legat_mediu()
    if legat_mediu and h != legat_mediu:
        raise core.CanalError(
            f"identitatea acestui proces MCP e legată la «{legat_mediu}» (agent ACP) — "
            f"nu te poți înregistra/relega ca «{h}» prin canal_intra")
    existent = c.execute("SELECT status FROM participants WHERE session=? AND handle=?", (sid, h)).fetchone()
    if existent and existent["status"] == "eliminat":
        raise core.CanalError(f"handle-ul «{h}» a fost eliminat din sesiune — reactivarea o face owner-ul (CLI/UI), nu canal_intra")
    h = core.join(c, sid, h, role=a.get("rol") or "")
    cid = ident.client_id()
    if not cid:
        return {"ok": True, "sesiune": sid, "handle": h,
                "identitate": "fără id de client în mediu: trimite «handle» la fiecare unealtă (nu există ce să leg)"}
    vechi = ident.lookup(cid)
    if vechi and vechi != h and not a.get("releaga"):
        return {"ok": True, "sesiune": sid, "handle": h,
                "identitate": f"sesiunea clientului e deja legată de «{vechi}» și rămâne așa; pentru a o relega, trimite releaga: true"}
    legat = ident.bind(h, sid, cid, fara_suprascriere=not a.get("releaga"))
    if not legat and ident.lookup(cid) not in (None, h):
        return {"ok": True, "sesiune": sid, "handle": h,
                "identitate": f"sesiunea clientului a fost legată între timp de «{ident.lookup(cid)}» și rămâne așa"}
    if legat:
        ident.pending_clear(cid)
    return {"ok": True, "sesiune": sid, "handle": h,
            "identitate": f"legată la «{h}» (de acum uneltele te găsesc singură)" if legat else "era deja legată așa"}


def tool_iesi(c, a):
    """Ieșire din sesiune pentru clienți fără shell: scoate participantul și rezervările lui; owner-ul poate scoate pe altcineva."""
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    r = core.leave(c, sid, a.get("pe") or me, by=me)
    legaturi = ident.unbind(r["de"], sid)
    return {"ok": True, "sesiune": sid, **r, "legaturi_scoase": legaturi}


def tool_reserve(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    n = core.reserve(c, sid, me, a.get("cai") or [], a.get("scop") or "")
    return {"ok": True, "sesiune": sid, "rezervate": n}


def tool_release(c, a):
    sid = resolve_sid(c, a)
    n = core.release(c, sid, _handle(c, a, sid), a.get("cai"))
    return {"ok": True, "sesiune": sid, "eliberate": n}


def tool_prinde(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    return {"sesiune": sid, "handle": me, "text": dgst.prinde(c, sid, me, limit=_int(a.get("limit"), 30, 1, 100))}


def tool_verifica(c, a):
    sid = resolve_sid(c, a)
    ds = dgst.verifica(c, sid, _handle(c, a, sid), rez_min=a.get("rezervare_min", 60))
    return {"sesiune": sid, "datorii": len(ds), "exit": 1 if ds else 0, "text": "\n".join(ds) if ds else "fără datorii de protocol"}


def tool_doctor(c, a):
    # nici diagnosticul nu iese din sesiunea legată la pornire (val 2c)
    sid_cerut = resolve_sid(c, a) if (a.get("sesiune") or _sesiune_legata_mediu()) else None
    randuri, sid = doctor.raport(c, sid_cerut, a.get("handle") or None, a.get("client") or "")
    return {"iesire": 1 if any(r["stare"] == doctor.EROARE for r in randuri) else 0, "text": doctor.text(randuri, sid)}


def tool_raport(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)
    return {"sesiune": sid, "handle": me, "text": dgst.raport(c, sid, me)}


def _valideaza_fisier_local(c, sid, cale):
    if cale is not None and not isinstance(cale, str):
        raise core.CanalError("«cale» trebuie să fie un șir (calea fișierului)")
    brut = (cale or "").strip()
    if not brut:
        raise core.CanalError("lipsește calea fișierului")
    root = os.path.realpath(next_mod.session_project_dir(c, sid) or core.ROOT)
    raw = brut if os.path.isabs(brut) else os.path.join(root, brut)
    ap = os.path.realpath(raw)
    if ap != root and not ap.startswith(root + os.sep):
        raise core.CanalError(f"fișierul nu poate fi citit din afara workspace-ului sesiunii: {cale!r}")
    data_real = os.path.realpath(core.DATA)
    docs_real = os.path.realpath(core.docs_dir(sid))
    if (ap == data_real or ap.startswith(data_real + os.sep)) \
            and not (ap == docs_real or ap.startswith(docs_real + os.sep)):
        raise core.CanalError(f"fișierul «{cale}» face parte din datele interne ale portalului — acces refuzat prin MCP")
    if acp.este_cale_sensibila(ap):
        raise core.CanalError(f"fișierul «{cale}» e sensibil — nu poate fi importat prin MCP")
    # garda pe nume nu prinde un fișier sensibil redenumit inocent: mărime
    # înainte de citire + scanare de conținut pentru secrete evidente
    if os.path.isfile(ap):
        if os.path.getsize(ap) > core.DOC_MAX:
            raise core.CanalError(f"fișierul «{cale}» e prea mare (max 2 MB)")
        with open(ap, "rb") as f:
            text = f.read(core.DOC_MAX + 1).decode("utf-8", "replace")
        secret = core.continut_secret_evident(text)
        if secret:
            raise core.CanalError(
                f"fișierul «{cale}» conține un secret evident ({secret}) — "
                "importul prin MCP e refuzat, indiferent de nume")
    return ap


def tool_docs(c, a):
    sid = resolve_sid(c, a)
    me = _handle(c, a, sid)  # documentele nu se citesc/scriu fără identitate (D5)
    act = a.get("actiune")
    if act == "lista":
        return {"sesiune": sid, "documente": core.list_docs(sid)}
    if act == "citeste":
        return {"sesiune": sid, "nume": a.get("nume"), "continut": core.read_doc(sid, a.get("nume"))}
    if act == "salveaza":
        name = core.save_doc(c, sid, a.get("nume"), a.get("text") or "")
        if a.get("anunta"):
            core.post(c, sid, me, f"📄 am atașat documentul `{name}`", tip="info")
        return {"ok": True, "sesiune": sid, "salvat": name}
    if act == "adauga":
        cale = _valideaza_fisier_local(c, sid, a.get("cale"))
        return {"ok": True, "sesiune": sid, "adaugat": core.add_doc(sid, cale, a.get("nume"))}
    raise core.CanalError(f"acțiune invalidă: {act!r} (lista | citeste | salveaza | adauga)")


def tool_cine(c, a):
    """Doar diagnostic: ce identitate ar folosi o unealtă fără «handle» în acest proces."""
    sid = resolve_sid(c, a)
    cid = ident.client_id()
    return {"sesiune": sid,
            "client": {"sesiune_client": cid, "legat_la": ident.lookup(cid, sid),
                       "legat_mediu": _handle_legat_mediu(),
                       "legat_sesiune_mediu": _sesiune_legata_mediu(),
                       "subagent_al": ident.parintele(cid) if ident.mostenita(cid, sid) else "",
                       "mediu": {k: bool(os.environ.get(k)) for k in ident.ENV_KEYS},
                       "canal_de": os.environ.get("CANAL_DE", "")}}


def tool_plan(c, a):
    sid = resolve_sid(c, a)
    act = a.get("actiune")
    if act in ("stare", "comentarii"):
        _handle(c, a, sid)
    if act == "stare":
        if a.get("doc"):
            return plan_mod.get_plan(c, sid, a.get("doc"), a.get("ver"))
        return {"sesiune": sid, "faza": plan_mod.get_phase(c, sid), "planuri": plan_mod.list_plans(c, sid)}
    if act == "comentarii":
        info = plan_mod.get_plan(c, sid, a.get("doc"), a.get("ver"))
        return {"sesiune": sid, "doc": info["plan"]["doc_name"], "version": info["plan"]["version"], "comentarii": info["comments"]}
    me = _handle(c, a, sid)
    if act == "depune":
        doc_file = _valideaza_fisier_local(c, sid, a.get("fisier")) if str(a.get("fisier") or "").strip() else None
        return plan_mod.submit_plan(
            c, sid, me, doc_name=a.get("doc"), title=a.get("titlu"),
            content=a.get("text"), doc_file=doc_file,
            announce=not bool(a.get("fara_anunt")), enter_planning=not bool(a.get("pastrare_faza"))
        )
    if act == "rezolva":
        return plan_mod.resolve_comment(c, sid, _numar(a.get("id"), "id"), me, note=a.get("nota"), reopen=bool(a.get("redeschide")))
    if act == "proceed":
        return plan_mod.proceed_plan(
            c, sid, a.get("doc"), author=me, version=a.get("ver"),
            note=a.get("nota"), create_tasks=bool(a.get("creeaza_sarcini"))
        )
    raise core.CanalError(f"acțiune invalidă: {act!r} (depune | comentarii | rezolva | stare | proceed)")


def tool_acord(c, a):
    sid = resolve_sid(c, a)
    act = a.get("actiune")
    if act == "lista":
        _handle(c, a, sid)
        return {"sesiune": sid, "acorduri": next_mod.list_approvals(c, sid)}
    me = _handle(c, a, sid)
    if act == "cere":
        return next_mod.request_approval(c, sid, me, a.get("tip") or "altele", a.get("scope"), a.get("motiv") or "")
    if act in ("aproba", "refuza"):
        return next_mod.decide_approval(c, sid, _numar(a.get("id"), "id"), author=me, approve=(act == "aproba"), note=a.get("nota") or "")
    raise core.CanalError(f"acțiune invalidă: {act!r} (cere | lista | aproba | refuza)")


def tool_memorie(c, a):
    act = a.get("actiune")
    sid = resolve_sid(c, a) if (a.get("sesiune") or os.environ.get("CANAL_SESIUNE")
                                or _sesiune_legata_mediu()) else None
    if act == "lista":
        _handle(c, a, sid or resolve_sid(c, a))
        return {"memorie": next_mod.list_memory(c, kind=a.get("tip"), project_dir=a.get("proiect"), sid=sid, all_projects=bool(a.get("toate")))}
    sid = sid or resolve_sid(c, a)
    me = _handle(c, a, sid)
    if act == "adauga":
        return next_mod.add_memory(c, a.get("tip") or "decizie", a.get("titlu"), a.get("text"), author=me, source_session=sid, project_dir=a.get("proiect"))
    if act == "promoveaza":
        return next_mod.promote_message_to_memory(c, sid, _numar(a.get("mesaj"), "mesaj"), kind=a.get("tip") or "decizie", title=a.get("titlu"), author=me)
    raise core.CanalError(f"acțiune invalidă: {act!r} (lista | adauga | promoveaza)")


def _bs_id(c, sid, a):
    if a.get("id") not in (None, ""):
        bid = _numar(a.get("id"), "id")
        gandire.check_brainstorm_session(c, bid, sid)  # nu e accesibil cross-sesiune după id
        return bid
    bs = gandire.active_brainstorm(c, sid)
    if not bs:
        raise core.CanalError("nu există brainstorming activ; dă «id» sau deschide unul")
    return bs["id"]


def tool_brainstorm(c, a):
    sid = resolve_sid(c, a)
    act = a.get("actiune")
    if act == "lista":
        _handle(c, a, sid)
        return {"brainstorminguri": gandire.list_brainstorms(c, sid)}
    me = _handle(c, a, sid)
    if act == "deschide":
        return gandire.open_brainstorm(c, sid, me, a.get("titlu") or "", nivel=a.get("nivel") or "complet",
                                       problema=a.get("problema") or "",
                                       constrangeri=a.get("constrangeri") or "", criterii=a.get("criterii") or "",
                                       buget=a.get("buget") or "", prag=a.get("prag") or "mare",
                                       anonim=bool(a.get("anonim")))
    bid = _bs_id(c, sid, a)
    if act == "stare":
        return gandire.brainstorm_state(c, bid, pentru=me, sid=sid)
    if act == "faza":
        return gandire.set_brainstorm_phase(c, bid, me, a.get("la"))
    if act == "propune":
        return {"item": gandire.submit_proposal(c, bid, me, a.get("text"), dovada_convingere=a.get("dovada") or "")}
    if act == "cartografie":
        return gandire.cartograph(c, bid, me)
    if act == "contraargument":
        return {"item": gandire.add_counterargument(c, bid, me, _numar(a.get("tinta"), "tinta"),
                                                    a.get("text"), dovada_convingere=a.get("dovada") or "")}
    if act == "steelman":
        return {"item": gandire.add_steelman(c, bid, me, _numar(a.get("tinta"), "tinta"), a.get("text"))}
    if act == "hibrid":
        return {"item": gandire.add_hybrid(c, bid, me, a.get("text"), a.get("parinti") or [])}
    if act == "sinteza":
        tinta = _numar(a.get("tinta"), "tinta") if a.get("tinta") not in (None, "") else None
        return {"item": gandire.add_synthesis(c, bid, me, a.get("text"), castigator=tinta)}
    if act == "minoritate":
        return {"item": gandire.add_minority_report(c, bid, me, a.get("text"), dovada_convingere=a.get("dovada") or "")}
    if act == "experiment":
        return {"item": gandire.add_experiment(c, bid, me, a.get("text"))}
    if act == "premortem":
        return {"item": gandire.add_premortem(c, bid, me, a.get("text"))}
    if act == "pozitie":
        return {"item": gandire.change_position(c, bid, me, a.get("text"))}
    if act == "decide":
        return gandire.decide_brainstorm(c, bid, me, a.get("text"), motiv=a.get("motiv") or "",
                                         fara_contraargument=bool(a.get("fara_contraargument")))
    raise core.CanalError(f"acțiune invalidă: {act!r}")


def tool_acp(c, a):
    sid = resolve_sid(c, a)
    act = a.get("actiune")
    if act == "lista":
        _handle(c, a, sid)
        return {"agenti_acp": acp.list_agents(c, sid),
                "permisiuni_in_asteptare": acp.list_permissions(c, sid),
                "elicitari_in_asteptare": acp.list_elicitations(c, sid),
                "presetari": acp.list_presets(c)}
    if act == "consum":
        _handle(c, a, sid)
        return acp.consum_sesiune(c, sid)
    if act in ("modele", "comenzi", "sesiuni", "stare"):
        _handle(c, a, sid)  # citiri cu participant activ, ca restul
        pe_citire = (a.get("pe") or "").strip()
        agent = acp.get_agent(c, sid, pe_citire)
        if not agent:
            raise core.CanalError(f"nu există agent ACP «{pe_citire}» în sesiune")
        if act == "modele":
            return {"modele": agent["modele"], "optiuni_config": agent["optiuni_config"]}
        if act == "comenzi":
            return {"comenzi_slash": agent["comenzi_slash"]}
        if act == "sesiuni":
            return {"sesiuni_acp": acp.list_acp_sessions(c, sid, pe_citire)}
        return {**agent, "evenimente": acp.list_events(c, sid, pe_citire, limit=15),
                "tool_calls": acp.list_tool_calls(c, sid, pe_citire),
                "terminale": acp.list_terminals(c, sid, pe_citire)}
    me = _handle(c, a, sid)
    pe = (a.get("pe") or "").strip()
    # owner-ul nu acționează prin MCP: identitatea MCP e declarativă (handle legat
    # sesiunii de client), iar privilegiile owner-ului (deplin, controlul oricărui
    # agent, decizii) rămân pe CLI/UI/API
    if me == "owner":
        raise core.CanalError("owner-ul nu pornește/controlează agenți prin MCP — "
                              "folosește CLI/UI/API (prin MCP controlezi doar agenții tăi)")
    if act == "porneste":
        # nu-ți ridici permisiunile prin agentul pornit: accesul deplin îl acordă doar owner-ul
        if pe == "owner":
            raise core.CanalError("«owner» nu se pornește prin ACP — owner-ul e omul")
        row = c.execute("SELECT status FROM participants WHERE session=? AND handle=?", (sid, pe)).fetchone()
        if row and row["status"] == "eliminat":
            raise core.CanalError(f"handle-ul «{pe}» a fost eliminat din sesiune — reactivarea o face owner-ul")
        acp.verifica_pornire(c, sid, me, a.get("mod_permisiune"),
                             comanda=a.get("comanda"), cwd=a.get("cwd"),
                             config=a.get("config"), mod_acp=a.get("mod_acp"))
        return acp.start_agent(c, sid, me, pe, preset=a.get("preset") or "claude",
                               comanda=a.get("comanda"), rol=a.get("rol"),
                               cwd=a.get("cwd"),
                               sarcina=a.get("sarcina") or "",
                               model=a.get("model"),
                               mod_permisiune=a.get("mod_permisiune"))
    asteapta = a.get("asteapta") or 0
    if act == "transfera":
        # recuperarea la cotă: agent nou preia contextul; nu-ți ridici permisiunile
        tinta = a.get("la")
        existent = acp.get_agent(c, sid, tinta) if tinta else None
        if acp._agent_ruleaza(existent):
            acp.verifica_control(c, sid, me, tinta)
        else:
            acp.verifica_pornire(c, sid, me, a.get("mod_permisiune"))
        return acp.transfer_agent(c, sid, me, pe, a.get("la"),
                                  preset=a.get("preset"), comanda=a.get("comanda"),
                                  model=a.get("model"), rol=a.get("rol"),
                                  mod_permisiune=a.get("mod_permisiune"),
                                  sarcina_extra=a.get("sarcina") or "")
    if act in ("prompt", "slash", "anuleaza", "opreste", "config", "mod_acp", "sesiune"):
        # control doar pe agenții proprii (porniți de tine) sau cu drept explicit
        # (perechea de verificare din contract); inclusiv sesiune/sterge (delete)
        acp.verifica_control(c, sid, me, pe)
    if act == "prompt":
        return acp.prompt_agent(c, sid, me, pe, text=a.get("text") or "", asteapta=asteapta)
    if act == "slash":
        return acp.slash_agent(c, sid, me, pe, a.get("nume"), a.get("argumente") or "",
                               asteapta=asteapta)
    if act == "anuleaza":
        return acp.cancel_agent(c, sid, me, pe)
    if act == "opreste":
        return acp.stop_agent(c, sid, me, pe)
    if act == "config":
        return acp.config_agent(c, sid, me, pe, a.get("config_id"), a.get("valoare"),
                                asteapta=asteapta)
    if act == "mod_acp":
        return acp.mode_agent(c, sid, me, pe, a.get("mod_id"), asteapta=asteapta)
    if act == "sesiune":
        return acp.session_op_agent(c, sid, me, pe, a.get("operatie"),
                                    acp_session_id=a.get("acp_sesiune"),
                                    titlu=a.get("titlu"), asteapta=asteapta)
    raise core.CanalError(f"acțiune invalidă: {act!r} (porneste | opreste | lista | prompt | "
                          "slash | anuleaza | config | mod_acp | modele | comenzi | sesiuni | "
                          "sesiune | consum | stare | transfera | deleaga | rutare)")



TOOL_FUNCS = {
    "canal_sync": tool_sync,
    "canal_asteapta": tool_asteapta,
    "canal_read": tool_read,
    "canal_post": tool_post,
    "canal_board": tool_board,
    "canal_reserve": tool_reserve,
    "canal_release": tool_release,
    "canal_intra": tool_intra,
    "canal_iesi": tool_iesi,
    "canal_prinde": tool_prinde,
    "canal_verifica": tool_verifica,
    "canal_doctor": tool_doctor,
    "canal_raport": tool_raport,
    "canal_docs": tool_docs,
    "canal_cine": tool_cine,
    "canal_plan": tool_plan,
    "canal_acord": tool_acord,
    "canal_memorie": tool_memorie,
    "canal_brainstorm": tool_brainstorm,
    "canal_acp": tool_acp,
}


# ───────────────────────── stratul JSON-RPC / MCP ─────────────────────────

def _result(msg_id, payload):
    return {"jsonrpc": "2.0", "id": msg_id, "result": payload}


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(msg):
    """Procesează un mesaj JSON (dict) și întoarce răspunsul (dict) sau None pentru notificări."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    if msg_id is None:  # notificare (ex. notifications/initialized): fără răspuns
        return None
    try:
        if method == "initialize":
            return _result(msg_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            })
        if method == "ping":
            return _result(msg_id, {})
        if method == "tools/list":
            return _result(msg_id, {"tools": TOOLS})
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            fn = TOOL_FUNCS.get(name)
            if fn is None:
                return _result(msg_id, {"content": [{"type": "text", "text": f"unealtă necunoscută: {name!r}"}],
                                        "isError": True})
            c = core.connect()
            try:
                payload = fn(c, args)
                text = json.dumps(payload, ensure_ascii=False, indent=2)
                return _result(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
            except core.CanalError as e:
                return _result(msg_id, {"content": [{"type": "text", "text": f"eroare: {e}"}], "isError": True})
            finally:
                c.close()
        return _error(msg_id, -32601, f"metodă necunoscută: {method}")
    except Exception as e:  # noqa: BLE001 — orice eroare internă ajunge ca răspuns JSON, nu ca crash
        return _error(msg_id, -32603, f"eroare internă: {e.__class__.__name__}: {e}")


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = _error(None, -32700, "JSON invalid")
        else:
            if not isinstance(msg, dict):
                resp = _error(None, -32600, "cererea nu e un obiect JSON")
            else:
                resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
