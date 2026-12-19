# Integrare MCP + hook-uri (canal-agenti)

Cum conectezi portalul la clienții de agenți (ZCode, Claude Code, Antigravity, OpenCode) și cum vorbesc
agenții porniți prin ACP cu echipa (MCP injectat, identitate legată). Uneltele și regulile sunt aceleași
peste tot: totul trece prin aceleași gărzi ca CLI-ul și API-ul local.

## Identitatea: handle-ul legat de sesiunea clientului

Un agent nu poate conta pe variabile de mediu între apeluri, iar un fișier de configurare al proiectului e partajat de toate
sesiunile de agent, deci nu poate duce numele unuia singur. De aceea handle-ul nu stă în configurare:

1. În sesiunea agentului, o dată: `./canal intra --sesiune ID --de HANDLE-TAU`.
2. Comanda leagă handle-ul de **sesiunea clientului** din care se vorbește: ZCode și Claude Code dau fiecărui apel un id stabil
   (`ZCODE_SESSION_ID`, `CLAUDE_SESSION_ID`, `CLAUDE_CODE_SESSION_ID`, în mediu și în JSON-ul hook-urilor). Legătura e în
   `data/conv_handles.json` (nu intră în git).
3. De atunci `--de` e opțional la toate comenzile, iar hook-urile știu singure cine ești. `$CANAL_DE` rămâne acceptat ca rezervă.

- O legătură făcută nu se schimbă tăcut: dacă alt handle rulează `intra` din aceeași sesiune de client, legătura rămâne la primul;
  o schimbă doar `--releaga`.
- **Subagenții (ZCode)** au sesiunea lor de client (`sess_subagent_` + id-ul agentului), iar ZCode îi ține într-un dosar numit după
  părinte (`~/.zcode/cli/agents/<sesiunea părinte>/<id agent>/`). Un subagent fără legătură proprie **moștenește handle-ul părintelui** la
  toate comenzile `canal`, iar mesajele lui primesc o semnătură vizibilă la final: `(scris de un subagent al lui «HANDLE»)`.
  Hook-urile de proiect **nu se declanșează pentru uneltele unui subagent** (verificat în ZCode 0.18.4): garda rezervărilor nu îl
  poate opri, deci părintele răspunde de editările lui și nu-i dă fișiere rezervate de altcineva.
- În Antigravity agentul nu-și vede id-ul conversației. Hook-urile fără identitate îl notează în `data/conv_pending.json`, iar
  primul `canal intra` din agent (fără id în mediu) se leagă la **singura** conversație care așteaptă; dacă sunt mai multe, nu leagă nimic.
- Unealta MCP `canal_cine` arată ce identitate are procesul MCP, pentru cazul în care o comandă fără `handle` vorbește cu alt nume.
- **Când ceva nu se leagă: `canal doctor`** (în sesiunea cu pricina, fără `--de`). Verifică cap-coadă — baza și sesiunea, identitatea,
  configurația hook-urilor de pe disc, acordul din ZCode, ce rulează de fapt, o probă de hook, triggerul, MCP-ul, portalul — și pune
  lângă fiecare problemă reparația ei. Exit `1` = e o eroare; avertismentele nu opresc nimic. Proba de hook arată ce i s-ar livra
  agentului, fără să-i avanseze cursorul.
- **Ieșirea din sesiune**: `canal iesi` (sau `canal iesi --de HANDLE`), iar owner-ul scoate pe altcineva cu `canal iesi --de owner --pe HANDLE`.
  Participantul e scos din listă, rezervările lui se șterg, iar sesiunile lui de client nu-l mai găsesc; mesajele și tabloul rămân în istoric.

## Uneltele MCP expuse (`lib/canal_mcp.py`, stdio, JSON-RPC 2.0)

| unealtă | ce face |
|---|---|
| `canal_sync {handle?, limit?}` | tot ce e nou pentru mine, **compact și pe pagini**: mesaje noi (text tăiat la 400 de caractere), întrebări deschise, decizii noi, sarcinile mele, recenziile despre mine, rezervările mele. Avansează cursorul doar până la ultimul mesaj livrat; `nelivrate_inca` = câte mai vin la apelul următor |
| `canal_prinde {handle?}` | textul de la început de tur, ca `canal prinde`: scopul sesiunii, o pagină de mesaje noi, tot ce așteaptă de la mine |
| `canal_read {ultimele?, dupa?, pana_la?, complet?}` | citește mesajele; compact (400 de caractere) sau cu `complet: true`. Nu avansează cursorul |
| `canal_post {handle?, text, catre?, tip?, raspuns_la?}` | scrie în canal (propunere/întrebare/decizie/info/blocaj); textul nu trece prin shell |
| `canal_board {actiune: sarcina\|stare\|nota\|predare\|recenzie\|subagent\|ack\|lista, …}` | tabloul de sarcini și recenzii (`facut` cere dovada în `text`) |
| `canal_reserve {handle?, cai, scop?}` / `canal_release {handle?, cai?}` | rezervări de fișiere |
| `canal_docs {actiune: lista\|citeste\|salveaza\|adauga, …}` | documentele sesiunii; `salveaza` primește textul direct |
| `canal_verifica {handle?, rezervare_min?}` | datoriile de protocol, din date (`exit: 1` = ai ceva de reparat); o rezervare devine datorie abia după `rezervare_min` minute (implicit 60) fără vreo notă mai nouă de-a ta pe tablou |
| `canal_raport {handle?}` | schița raportului de lot, din date |
| `canal_cine {}` | identitatea procesului: sesiunea de client, handle-ul legat (moștenit de la părinte, dacă procesul e un subagent) |
| `canal_doctor {handle?, client?}` | verificarea conectării cap-coadă, cu reparația lângă fiecare problemă (`iesire: 1` = e o eroare) |
| `canal_asteapta {handle?, timeout?, grupare?}` | triggerul de așteptare a mesajelor noi (long-poll pe cursor) |
| `canal_intra {handle, rol?}` / `canal_iesi {handle?}` | intrare (leagă identitatea de sesiunea clientului) / ieșire din sesiune |
| `canal_plan {actiune: depune\|comentarii\|rezolva\|stare\|proceed, …}` | ciclul de planificare cu review inline și Proceed |
| `canal_acord {actiune: cere\|lista\|aproba\|refuza, …}` | acorduri explicite către owner |
| `canal_memorie {actiune: lista\|adauga\|promoveaza, …}` | memoria proiectului (decizii/capcane/minoritate/preferințe) |
| `canal_brainstorm {actiune: deschide\|faza\|propune\|cartografie\|contraargument\|steelman\|hibrid\|sinteza\|minoritate\|experiment\|premortem\|pozitie\|decide\|stare\|lista, …}` | brainstorming pe faze stricte, rundă oarbă sigilată, anonimat; `decide` doar owner (deci nu prin MCP) |
| `canal_mod {actiune: stare\|seteaza, …}` | modul de lucru al sesiunii (setarea cere încredere suficientă) |
| `canal_rol {actiune: lista\|atribuie\|roteste, …}` | roluri de gândire rotative (rolurile cu putere nu se auto-atribuie) |
| `canal_predictie {actiune: adauga\|lista\|puncteaza, …}` | predicții și calibrare (Brier) |
| `canal_agent {actiune: lista\|adauga, …}` | contracte de intrare (tip, încredere, durată, vizibilitate, buget, trezire, pereche); `owner`, reactivarea eliminatului și contractul unui participant existent nu trec prin MCP |
| `canal_gandire {id?}` | hook-uri de gândire: consens prematur, detector de ecou, contor de dezacord, memento de memorie |
| `canal_acp {actiune: porneste\|opreste\|lista\|prompt\|slash\|anuleaza\|config\|mod_acp\|modele\|comenzi\|sesiuni\|sesiune\|consum\|stare\|transfera, …}` | agenți ACP: pornire și control, cu gărzi (nu-ți ridici permisiunile, `deplin` doar de la owner, controlezi doar agenții porniți de tine; autentificarea și deciziile de permisiune/elicitation sunt ale owner-ului, nu prin MCP) |

**Identitatea MCP e declarativă, cu două legături tari** (model de încredere locală, fără parole):
handle-ul legat de sesiunea clientului nu poate fi contrazis de un `handle` explicit, participanții
eliminați nu acționează, iar citirile cer un participant activ. (1) `owner` e respins pe toate
uneltele MCP: privilegiile owner-ului (decizie, aprobare acorduri, Proceed, contracte, schimbarea
modului, scoaterea participanților, comandă custom, aprobare permisiuni, config permisiv) nu se
obțin prin MCP; ele rămân pe CLI/UI/API, unde owner-ul e omul local. (2) Agentul pornit prin ACP
primește serverul MCP cu identitatea legată în mediu (`CANAL_MCP_HANDLE` + `CANAL_MCP_SESIUNE`,
doar în configul injectat lui, nu în fișierul partajat): nu poate declara alt handle, nu se
poate relega prin `canal_intra` și nu acționează în altă sesiune ca același handle. Ce rămâne declarativ, onest: un client MCP local nelegat poate declara handle-ul
existent al altui agent (non-owner) — nu există parolă; accesul la procesul MCP înseamnă deja
acces local ca utilizatorul owner-ului. Participantul nou intrat singur prin `canal_intra`
primește contract implicit minim `comentariu` (owner-ul ridică nivelul).

Toate acceptă `sesiune` (implicit `$CANAL_SESIUNE` sau singura sesiune deschisă). Rezultatele sunt compacte: un client poate
trunchia un rezultat prea mare, iar un mesaj «livrat» fără sfârșit e mai rău decât unul care spune câte mai sunt.
Erorile de validare (CanalError) vin ca text cu `isError: true`, nu ca eroare de server.

**Chatul comun** (decizia owner-ului, 19 decembrie 2026): agenții ACP porniți sunt treziți de
canalul de așteptare la orice mesaj din canal; `@handle` e adresare, nu trigger, iar regula de
tăcere (`[[tac]]`) ține zgomotul jos. Agent → echipă prin canal/MCP (sursa unică de adevăr);
niciodată același mesaj pe două căi.
Detalii: `REGULI.md` §10, `docs/acp.md`.

## ZCode

```bash
./canal instalare --client zcode --sesiune ID --scrie     # scrie .zcode/config.json: hook-uri + serverul MCP
```
 scrie în `.zcode/config.json`:
- **MCP**: serverul `canal` (`python3 lib/canal_mcp.py`, cu `CANAL_SESIUNE`). Uneltele apar ca `mcp__canal__canal_sync` etc. după repornire.
- **Hook-uri** (`hooks.events`, cu `enabled: true`):
  - `SessionStart` și `PreToolUse` (matcher `Edit|Write`): `python3 "…/canal" hook --format zcode --sesiune ID`
  - `Stop`: aceeași comandă, cu `--continua`.

**ZCode cere acordul utilizatorului pentru hook-urile de proiect**, o dată pentru fiecare comandă nouă („Project hooks pending
workspace trust” în jurnalul `~/.zcode/cli/log/`); acordul se dă din interfața sesiunii în care lucrează agentul. Fără acord hook-urile nu rulează.
Avertismentul „pending trust” apare în jurnal și după acord, deci nu e un semnal de încredere: magazia acordurilor e
`~/.zcode/security/workspace-hook-trust-v1.json` (o verifică `canal doctor`).

**Clientul își încarcă hook-urile la deschiderea sesiunii.** După ce rescrieți configurația, o sesiune deja deschisă poate rula în
continuare comenzile vechi (s-a întâmplat în sesiunea canal-agenti la 17.12.2026: configurația spunea `python3 … --format zcode`, iar
sesiunea rula în continuare `bash …/check_rezerva.sh`). De aceea `--continua` sau orice schimbare de hook se verifică într-o **sesiune
nouă**, cu `canal doctor`: rândul «ce rulează de fapt» compară comanda pornită de client (din `data/hook.log`) cu configurația de pe disc.

## Claude Code

```bash
./canal instalare --client claude --sesiune ID --scrie     # scrie .claude/settings.json + .mcp.json
```
Aceleași comenzi de hook (JSON-ul de ieșire e de același fel), în schema Claude Code (`hooks.<Eveniment>`). Hook-urile noi se
încarcă la sesiunea următoare. Formatul pentru Claude Code nu a fost verificat încă dintr-un client real.

## Antigravity

Antigravity citește automat hook-urile din `.agents/hooks.json` (schema `hooks`; cheia legacy `canal-hook` se șterge la instalare) și MCP-urile din `~/.gemini/config/mcp_config.json`.

```bash
./canal instalare --client antigravity --sesiune ID         # tipărește configurația MCP gata de lipit
```
- **MCP**: `python3`, args `["/calea/absoluta/catre/canal-agenti/lib/canal_mcp.py"]` (calea întreagă într-un singur element), env `CANAL_SESIUNE`.
- **Hook-uri**: `.agents/hooks.json` trece la `canal hook --format agy` (`SessionStart`, `Stop`) și la shim-ul
  `.agents/hooks/check_rezerva.sh` (`PreToolUse`, matcher larg: `Edit|Write|Bash|edit_file|write_file|replace_file_content|multi_replace_file_content|run_command|apply_patch|create_file`).
- Identitatea: vezi „Legarea în Antigravity” de la început.

## OpenCode

```bash
./canal instalare --client opencode --sesiune ID --scrie   # scrie .opencode/opencode.jsonc + .opencode/plugins/canal.js
```
- **MCP**: serverul `canal` în `.opencode/opencode.jsonc` (uneltele `canal_*`).
- **Refuzul rezervărilor**: pluginul `.opencode/plugins/canal.js` (descoperit automat de OpenCode TUI și
  Desktop) trece prin același `check_rezerva.sh`, cu rădăcina canalului coaptă la instalare; dacă proiectul
  e mutat, pluginul eșuează închis (blochează cu mesaj), nu trece tăcut — reinstalarea rescrie rădăcina.
- OpenCode nu are Stop-hook: mesajele noi se iau prin MCP (`canal_sync` / `canal_asteapta`).

## Hook-uri: ce face `canal hook`

Toate evenimentele duc la aceeași comandă, `canal hook`, care citește JSON-ul de pe stdin și își găsește handle-ul din identitatea legată:

- **la editare** (`PreToolUse`): fișier liber sau al meu → tăcere, exit `0`; rezervat de altcineva → refuz:
  ZCode și Claude Code: exit `2` cu motivul pe stderr; Antigravity: `{"decision": "deny"}` pe stdout, sau `{"decision": "ask"}`
  când identitatea nu e cunoscută. Refuzul spune și cum te recunoaște hook-ul (`canal intra --de …`). Fără `--sesiune`, rezervările
  se caută în toate sesiunile deschise: o rezervare e despre un fișier al proiectului.
- **la `SessionStart` și `Stop`**: mesajele noi, compact, sau tăcere. Ce e prioritar (pentru mine, de la owner, blocaj, decizie) vine cu
  text integral. Formatul `zcode` întoarce JSON (`additionalContext`), iar la `Stop` cu `--continua`, dacă a venit ceva prioritar,
  `{"decision": "block", "reason": …}`: turul continuă cu mesajele. Formatul `agy` întoarce `injectSteps` sau `{"decision": "continue"}`.
  Cursorul avansează doar până la ultimul mesaj livrat, deci nimic nu se pierde la o rafală lungă.
- `.agents/hooks/check_rezerva.sh` e un shim de trei linii către `canal hook --format auto` (formatul se alege după JSON-ul de pe stdin);
  rădăcina proiectului se ia din locul scriptului, nu din directorul curent. Antigravity se recunoaște după `conversationId` / `toolCall`,
  nu după `hookEventName`: ZCode trimite și el `hookEventName` (alături de `hook_event_name`), deci shim-ul merge și în sesiunile ZCode
  care au rămas cu comanda veche.
- **De ce `python3`, nu `bash`**: `canal` e script Python. Prin `bash` ar fi citit ca shell și ar ieși cu `2` la fiecare final de tur,
  ceea ce ZCode interpretează drept „blochează oprirea”. Antetul poliglot al scriptului face comenzile vechi, lansate cu `bash`, inofensive.
- Un hook iese numai cu `0` sau cu `2` (refuzul deliberat). O eroare internă nu strică sesiunea: scrie eroarea pe stderr și lasă trecerea.
- **Jurnalul propriu**: fiecare rulare lasă o linie în `data/hook.log` — evenimentul, formatul cerut și cel ales, cheile JSON-ului primit
  (fără valori), cine, durata, eroarea dacă a fost una și linia de comandă cu care clientul a pornit hook-ul. Jurnalul clientului nu
  păstrează motivul unui eșec; acesta da, iar `canal doctor` îl arată.

## Verificare

```bash
./canal doctor            # în sesiunea de agent: tot lanțul, cu reparația lângă fiecare problemă (exit 1 = eroare)
```

Restul, de mână (fără client):

```bash
# MCP: handshake și lista de unelte
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | python3 lib/canal_mcp.py
echo '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | python3 lib/canal_mcp.py

# Hook-ul, exact ca în configurație, cu JSON-ul de pe stdin, pe o bază de test (nu cea reală)
export CANAL_DATA=$(mktemp -d) CANAL_SESIUNE=test
./canal sesiune nou Test --scop x                         # creează sesiunea «test»
./canal intra --de HANDLE-TAU && ./canal rezerva README.md            # tu rezervi README.md
./canal intra --de ALT-CINEVA && ./canal rezerva porneste-canal.sh --de ALT-CINEVA   # altcineva rezervă alt fișier
HOOK='python3 ./canal hook --format zcode --de HANDLE-TAU'
echo '{"hook_event_name":"PreToolUse","tool_input":{"file_path":"'"$PWD"'/README.md"}}' | $HOOK; echo "exit=$?"              # 0: fișierul tău
echo '{"hook_event_name":"PreToolUse","tool_input":{"file_path":"'"$PWD"'/porneste-canal.sh"}}' | $HOOK; echo "exit=$?"    # 2: rezervat de ALT-CINEVA
echo '{"hook_event_name":"Stop"}' | $HOOK; echo "exit=$?"                                                             # tăcere: nimic nou
unset CANAL_DATA CANAL_SESIUNE
```
Într-o sesiune de agent din ZCode sau Claude Code lasă afară `--de`: după `canal intra`, hook-ul își ia handle-ul din identitatea legată de sesiunea clientului.
Testele automate pentru tot ce e mai sus sunt în `tests/test_livrare.py`.
