# ACP — agenți porniți de canal (Agent Client Protocol)

*Implementat 18 decembrie 2026, la cererea owner-ului; completat în aceeași zi la
tot ACP v1 + API local pentru aplicația nativă. Protocol: **ACP v1**
(`protocolVersion: 1`, JSON-RPC 2.0 peste stdio, NDJSON), specificația
[agentclientprotocol.com](https://agentclientprotocol.com/protocol/v1/schema)
(verificată la implementare; v2 e Preview, nu se implementează). Client stdlib
propriu (`lib/canal_acp.py`), fără dependență nouă — proiectul rămâne
stdlib + SQLite, schema aditivă.*

## Ideea: ACP = control, MCP = colaborare

Până acum, fiecare agent se pornea manual în programul lui (Claude Code, ZCode, OpenCode,
Antigravity) și primea invitația lipită de mână. Cu ACP, **canalul pornește agentul**:
îl lansează ca subproces, îi deschide sesiunea și îi dă invitația tipizată (handle +
rol + sarcină + workspace + modul de permisiune) ca prim prompt, îi vede activitatea
în timp real și îi arbitrează permisiunile.

- **ACP — planul de control.** Canalul → agent: `initialize`, sesiuni, prompt, config,
  autentificare. Agent → canal: `session/update`, `session/request_permission`,
  `fs/*`, `terminal/*`, `elicitation/create`.
- **MCP — planul de colaborare.** În `session/new` (și load/resume/fork), canalul
  injectează serverul MCP al canalului (`lib/canal_mcp.py`, cu identitatea legată
  `CANAL_MCP_HANDLE` + `CANAL_MCP_SESIUNE`), ca agentul pornit să vorbească cu ceilalți,
  să rezerve fișiere, să-și declare sarcina și să participe la brainstorming.

**Regula de rutare ACP/MCP** (decizia owner-ului, 18 decembrie 2026; `REGULI.md` §10):
**owner → agent anume prin ACP** (prompt direct, marcat vizibil ca nepostat în canal);
**agent → echipă / alt agent prin canal/MCP** (sursa unică de adevăr a colaborării);
trezirea unui agent ACP se face cu un **prompt scurt prin ACP**, fără conținut duplicat din canal;
**niciodată același mesaj pe ambele canale**.

Un agent ACP trăiește într-un **proces supervizor detașat** (`lib/canal_acp.py serve`),
care deține subprocesul agentului. CLI-ul, MCP-ul și API-ul local îi trimit comenzi prin
SQLite (`acp_commands`, cu rezultat/eroare persistate) și citesc starea din
`acp_agents`/`acp_events` + tabelele de detaliu. Fără daemon central; agentul
supraviețuiește comenzii care l-a pornit, iar logul supervizorului e în
`data/acp-<sesiune>-<handle>.log`.

**Capabilități negociate cinstit:** o funcție se activează doar dacă agentul o anunță
la `initialize` (sau în răspunsurile de sesiune). Clientul declară doar ce implementează:
`fs.readTextFile/writeTextFile`, `terminal`, `elicitation.form/url`, `plan`,
`session.configOptions.boolean`, `session.compaction`, `session.notices`.
Nu declară `subagents` (neimplementat) și nu conduce login interactiv
(`auth.terminal: false`).

## Suprafața de protocol implementată

| Zonă | Metode / update-uri | Gating (anunțul agentului) |
|---|---|---|
| Ciclu de viață | `initialize`, `session/new`, `session/prompt`, `session/cancel` (notificare) | bază v1 |
| Sesiuni | `session/list`, `session/load` (istoric rejucat ca eveniment, nu ca mesaje), `session/resume`, `session/close`, `session/delete`, `session/set_title`, `session/options` | `sessionCapabilities.{list,close,delete,title,options,resume}`; load pe `loadSession: true` |
| Bifurcare | `session/fork` | `sessionCapabilities.fork` — **instabil/draft în spec**, implementat gated, marcat ca atare |
| Configurare | `session/set_config_option` (select + boolean), `session/set_mode`, `config_option_update`, `current_mode_update` | opțiunile/modurile anunțate în răspunsul de sesiune; validare client-side înainte de fir |
| Comenzi slash | `available_commands_update` colectat + expus; trimitere prin prompt (`/nume argumente`) | anunțate de agent; comanda necunoscută e refuzată înainte de coadă |
| Elicitation | `elicitation/create` form + url, `elicitation/complete`, `$/cancel_request` | clientul declară form/url; răspunsul e al owner-ului, timeout = cancel implicit |
| Terminal gestionat | `terminal/create|output|wait_for_exit|kill|release` | clientul declară `terminal: true`; politicile canalului (mai jos) |
| Conținut bogat | prompt: text, `resource_link` (bază), image/audio/`resource` încorporat | `promptCapabilities.{image,audio,embeddedContext}` |
| Tool calls | `tool_call`/`tool_call_update` cu diff-uri, locații, raw input/output — stocate structurat (`acp_tool_calls`) | — |
| Actualizări fine | `agent_thought_chunk` (eveniment `gandire`, nu mesaj), `usage_update` (consum), `compaction_update`/`compaction_summary_chunk`, `session_info_update` (titlu), `notice`, `plan`/`plan_update`/`plan_removed` | plan/notice/compactare declarate de client |
| Autentificare | `authMethods` anunțate, `authenticate`, `logout`, `auth/status`, `auth/status_update` | `auth.{logout,status}`; metodele de tip `terminal` nu se conduc prin canal |

Maparea sesiunilor ACP pe sesiunile canalului stă în `acp_agent_sessions`
(handle ↔ `acp_session_id`, sursă new/load/resume/fork/list, care e activă).

### Modele, efort, moduri — descoperite, nu presupuse

Modelele vin din opțiunea de configurare cu `category: "model"` (fallback: id/nume
conține `model`); efortul din `thought_level`, modurile de aprobare/sandbox din
opțiuni `category: "mode"` sau din `modes` (`availableModes`/`currentModeId`).
Dacă agentul nu anunță opțiuni, lista e goală și rămâne modelul implicit al uneltei —
interfața nu inventează liste. Selecția se face la invitare (`--model`,
`--config-acp id=valoare`, `--mod-acp`) și în timpul sesiunii (`canal acp config`,
`canal acp mod-acp`, API, MCP); ce nu e anunțat produce avertisment vizibil în canal,
agentul rămâne pornit. Sondarea unei presetări (`canal acp sondeaza`, doar owner)
face `initialize` + `session/options` (sau `session/new` fără prompt + close) și
cache-uiește modelele/opțiunile — fără prompt, fără consum de model.

### Elicitation

Formularul (schema plată ACP) sau cererea URL ajung la owner: rând în
`acp_elicitations`, mesaj în canal cu instrucțiuni, răspuns prin
`canal acp elicitare --id N --actiune accept|decline|cancel [--continut JSON]`,
API sau aplicație. Doar owner-ul răspunde. Timeout (`--timeout-permisiune`) =
`cancel` implicit + status expirat. La URL, `accept` = consimțământ de deschidere,
nu finalizare; `elicitation/complete` marchează completarea. Datele de formular
sunt nesensibile prin spec; secretele merg pe URL/OAuth, nu prin canal.

### Terminal gestionat

`terminal/*` e implementat de canal, nu de agent: aceeași lege de permisiune ca
orice cerere a agentului («deplin» = allow; altfel owner-ul decide fiecare rulare,
în chat), plus: înghețarea refuză,
`cwd` doar în workspace-ul agentului, mediu cu denylist (`PATH`, `LD_*`, `DYLD_*`,
`PYTHONPATH`, `NODE_OPTIONS` etc.), ieșire trunchiată de la început la limită
(implicit 1 MB, clamp 1 KB–4 MB), proces în grup propriu (kill = SIGTERM→SIGKILL
pe grup), jurnal de rulări (`acp-terminal`) și **poarta serială**: un singur terminal
ACP rulează o dată (flock ținut de la create până la ieșirea procesului; al doilea
create așteaptă). Limite: fără stdin interactiv (procesele care cer intrare nu merg),
create blocant până la eliberarea porții.

### Consum

`usage_update` se stochează pe agent și în `acp_usage`. Semantica, cinstit: `used`/`size`
sunt **tokenii din contextul curent** (cât de plină e fereastra acum), nu consum cumulat pe
sesiune; doar `cost` e cumulat. Eticheta «consum» din interfață poate induce în eroare aici
(datorie cunoscută din review-ul extern, pct. 23 — semantica nu e încă reparată în UI).
Bugetele de tokeni au fost eliminate (decizia owner-ului de dezmembrare, 18 decembrie 2026):
consumul se afișează, dar nu se mai compară cu praguri și nu mai declanșează avertizări.

### Autentificare

Metodele anunțate (`authMethods`) se persistă și se expun în API/CLI. La
`auth_required` (`-32000`) la deschiderea sesiunii, agentul intră în
`autentificare_necesara`, canalul postează metodele + instrucțiunile, iar owner-ul
conduce `canal acp autentifica --pe H --metoda ID` (sau API/aplicație); după succes,
sesiunea se deschide și invitația pleacă. Metodele de tip `terminal` nu se conduc
prin canal: login-ul se face o dată, interactiv, în unealta agentului. Niciun secret
nu trece prin canal sau bază; `auth/status` e doar stare + conturi de afișat.
Prin MCP nu se face autentificare și nu se decid permisiuni/elicitation — sunt ale
owner-ului.

## Presetări și matrice de capabilități

| Presetare | Comandă | Fel | Login | Ce se descoperă la runtime |
|---|---|---|---|---|
| `claude` | `npx -y @agentclientprotocol/claude-agent-acp` | Claude Code prin adaptorul oficial ACP | în Claude Code | modele/config/moduri/comenzi anunțate de adaptor |
| `codex` | `npx -y @agentclientprotocol/codex-acp` | Codex prin adaptorul oficial ACP | în Codex | idem, anunțate de adaptor |
| `opencode` | `opencode acp` | OpenCode, ACP nativ | în OpenCode | anunțate de OpenCode (garda fail-closed existentă rămâne) |
| `antigravity` (alias `agy`) | `agy acp --process-per-session` | Antigravity CLI, ACP **nativ oficial** | o dată, `agy` interactiv sau `agy acp --login` | moduri proprii (`default`/`accept-edits`/`plan`); modelele terțe pot fi restricționate per client |
| `zcode` | `zcode-agent acp` | ZCode prin punte **terță, neoficială** | cheia din aplicația ZCode, neafișată | anunțate de punte; poate întârzia față de ZCode |
| custom | `--comanda "…"` | orice agent ACP v1 pe stdio | al uneltei | anunțate de agent |

Matricea e cinstită: canalul nu promite per presetare ce nu a verificat live.
Capabilitățile reale ale fiecărui agent (sesiuni list/load/fork, opțiuni de model,
comenzi slash, elicitation, usage) se citesc din anunțul lui la `initialize`/sondare
și se afișează ca atare în API/aplicație. Adaptoarele și puntea ZCode pot diferi de
spec; erorile lor apar ca erori ACP clare, nu ca eșecuri tăcute.

Fără chei în cod sau config versionat: autentificarea e a fiecărei unelte (login-ul ei,
contul/abonamentul owner-ului). Dacă binarul lipsește din PATH, pornirea eșuează clar,
înainte de orice scriere. Detectarea lansatoarelor + skill-urilor locale:
`GET /api/v1/acp/lansatoare`, `canal acp presetari`.

**Corecție (18 decembrie 2026):** o versiune anterioară a acestui document spunea că
Antigravity și ZCode nu vorbesc ACP. Era greșit pentru Antigravity și incomplet pentru
ZCode; starea verificată în documentație:

- **Antigravity CLI vorbește ACP nativ și oficial**: `agy acp` pornește serverul ACP
  (JSON-RPC pe stdio, protocol v1, din v1.5.0). Presetarea adaugă `--process-per-session`
  (cum îl lansează registrul ACP în Zed/JetBrains), ca fiecare agent din canal să aibă
  procesul lui izolat; `agy acp` simplu merge la fel prin `--comanda`. Login: o dată,
  cu o sesiune interactivă `agy` sau `agy acp --login`; credențialele sunt refolosite.
  Sesiunile au moduri proprii (`default` / `accept-edits` / `plan`), distincte de modurile
  canalului — permisiunile trec în continuare prin politicile canalului. Modelele terțe
  (Claude/GPT) apar doar în anumiți clienți, după surse secundare; nu te baza pe ele aici.
- **ZCode nu are ACP oficial de la Z.ai** (CLI-ul lui vorbește protocolul intern
  `zcode app-server --stdio`, iar registrul ACP nu are intrare ZCode), dar există punți
  terțe mature. Presetarea implicită e cea mai simplă: `zcode-agent acp` (pachetul npm
  `zcode-agent`, motor headless ZCode, citește cheia din aplicația ZCode fără s-o afișeze).
  Alternativa, care conduce harness-ul oficial prin `zcode app-server --stdio`, se dă prin
  `--comanda "zcode-acp-server"` (pachetele npm `zcode-acp-server` / `acp-extension-zcode`).
  Ambele sunt proiecte independente, nu Z.ai: pot întârzia față de actualizările ZCode,
  deci fixează versiunea testată. Invitația manuală/extensia rămân valabile ca rezervă.

## Folosire

```bash
# pornește un reviewer Claude, cu model ales la invitare
./canal agent adauga --de owner --pe claude-rev --via acp --preset claude \
    --rol reviewer --sarcina "recenzie PR #1" \
    --model <id-model>

./canal acp lista                       # agenți + permisiuni/elicitation în așteptare
./canal acp presetari                   # presetări, instalare, modele sondate, lansatoare
./canal acp sondeaza --de owner --preset antigravity   # descoperă modele/opțiuni, fără prompt
./canal acp prompt --de owner --pe claude-rev --text "verifică și testele" [--imagine f.png]
./canal acp slash --de owner --pe claude-rev --nume compact
./canal acp modele --de owner --pe claude-rev
./canal acp config --de owner --pe claude-rev --config-id model --valoare <id> --asteapta 30
./canal acp mod-acp --de owner --pe claude-rev --mod-id plan
./canal acp mod-permisiune --de owner --pe claude-rev --mod-permisiune deplin  # legea accesului (doar owner)
./canal acp sesiuni --de owner --pe claude-rev --lista-acp
./canal acp bifurca --de owner --pe claude-rev
./canal acp autentifica --de owner --pe claude-rev --metoda <id>
./canal acp consum
./canal acp transfera --de owner --pe claude-rev --la codex-rev --preset codex
./canal acp anuleaza --de owner --pe claude-rev
./canal acp opreste --de owner --pe claude-rev
```

**Chat comun (decizia owner-ului, 19 decembrie 2026):** fiecare agent ACP pornit primește
mesajele noi din sesiune prin canalul de așteptare, la orice mesaj, pe toate căile de postare
(UI/API v1, MCP, legacy, CLI — aceeași funcție `acp.post_in_canal`). `@handle` e adresare, nu
trigger; adresarea (ție / echipei / altcuiva) ajunge la agent ca informație, iar regula de
tăcere (`[[tac]]`, nepostat) ține zgomotul jos. Livrarea e confirmată per agent și idempotentă.

Din MCP: unealta `canal_acp` (`porneste | opreste | lista | prompt | slash | anuleaza |
config | mod_acp | modele | comenzi | sesiuni | sesiune | consum | stare | transfera`),
cu gărzi aplicate (reparate după review-ul pe `5a1acfb9`):
`owner` nu se pornește, eliminatul nu se reactivează, **nu-ți poți ridica permisiunile
pornind/transferând un agent** — nici modul de
permisiune (`deplin` îl acordă doar owner-ul, prin CLI/UI/API). **Controlul
(prompt/slash/config/mod_acp/sesiune inclusiv ștergere/opreste/anuleaza) e doar pe
agenții porniți de tine** (`pornit_de`); owner-ul controlează prin CLI/UI/API, nu prin
MCP, și identitatea `owner` declarată prin MCP nu dă privilegii. Autentificarea,
deciziile de permisiune/elicitation și sondarea sunt ale owner-ului
(CLI/API/aplicație), nu prin MCP.

API-ul local complet (contractul cu aplicația nativă) e în `docs/api-local.md`:
HTTP JSON pe `127.0.0.1:8766`, `/api/v1/…` + SSE `event: state` cu instantaneu
complet; endpoint-urile vechi ale panoului web rămân funcționale.

Activitatea agentului e vizibilă în canal, fără zgomot: pornirea (cu modelul curent),
tool call-urile (titlu), răspunsul de la finalul turului, `stopReason`-ul,
permisiunile refuzate/cerute, elicitation, notificările și
picajele (`blocaj`). Detaliul fin (gânduri, plan, diff-uri, consum) stă în evenimente
și tabelele de detaliu (`canal acp stare`, API).

## Permisiuni aplicate, nu declarative

Fiecare `session/request_permission` (și fiecare `terminal/create`, și scrierea prin
`fs/write_text_file`) trece prin **legea permisiunilor** (decizia owner-ului,
18 decembrie 2026) — doar două stări:

1. **«deplin»** (acordat de owner prin CLI/UI/API) = lege: `allow` la orice, fără
   nicio poartă și fără nicio excepție — nici tip necunoscut, nici rețea, nici
   ireversibil (push, `rm -rf`, deploy, ștergeri), nici uneltele canalului însuși.
2. **Fără «deplin»** = `ask` la tot: **owner-ul decide fiecare operație**, în chat.
   Cererea apare în canal cu id; owner-ul răspunde
   `canal acp aproba --id N` / `canal acp refuza --id N` sau din aplicație. Fără decizie
   în `--timeout-permisiune` secunde (implicit 120): **refuz implicit**. Acordul e mereu
   `allow_once` — **niciodată `allow_always`, nici ca fallback**: dacă agentul oferă
   doar `allow_always`, cererea nu se aprobă și canalul spune clar de ce (o aprobare
   per operație nu devine acord pentru restul sesiunii).

Accesul se acordă și i se retrage oricând de owner (`canal acp mod-permisiune`,
`acp.seteaza_mod_permisiune`); supervizorul citește modul din bază la fiecare decizie,
deci schimbarea e imediată. Modurile vechi `auto|plan` nu mai există; valorile rămase
în bază se tratează «intreaba». Contractele de intrare (tip invitație, nivel de
încredere), modurile de lucru care blocau scrierea și rolurile fixe au fost eliminate
(decizia owner-ului de dezmembrare, 18 decembrie 2026): nu mai filtrează nimic la
permisiuni. Rezervările fișierelor și fazele brainstormingului rămân coordonare între
agenți (conflictul de rezervare e eroare, fazele se păzesc de `phase_guard`), iar
`decizie` o postează doar owner-ul (`guard_post`, CLI + MCP); brainstormingul nu e
citibil/accesibil cross-sesiune după id.

`fs/read_text_file` / `fs/write_text_file`: căi doar în workspace-ul agentului
(`--cwd`, implicit proiectul sesiunii), verificate cu `realpath` (un symlink spre
exterior e respins la citire, scriere și cwd de terminal). Citirea și scrierea trec
prin aceeași lege de permisiune (două stări, mai sus); citirea e limitată la 1 MB per
cerere (felii cu `line`/`limit`), iar fișierele sensibile (`.env*`, chei private,
`.ssh`/`.aws`/`.gnupg`, credențiale, `.git/config`, `.agents/hooks.json`,
`.codex/config.toml`, orice nume cu `token`/`secret`) se citesc/scriu doar în
modul `deplin` acordat de owner — fără el, owner-ul decide fiecare cerere și
agentul nu citește secrete din workspace pe cont propriu. Aceeași listă de căi
sensibile dă `ask` la `session/request_permission`. Fetch-ul fără URL http(s) declarat, URL-ul ne-http(s)
(`file://` etc.) sau extern pe fetch/read/search/think și URL-ul către
API-ul canalului însuși (`localhost:8766`) cer owner-ul (`ask`); doar
http(s) către alt localhost trece ca citire. Căile sensibile se recunosc
normalizate POSIX (`//`, `/./`), din titlu/comanda execute și din
`filename`/`file`/`paths`/`input.path`/`target`. Intrarea uneltelor
(`rawInput`), titlul, content-ul, evenimentele, postările supervizorului și
cererea către owner se stochează/arată redactate: secretul de după
`Authorization`/`Bearer:`/`Cookie:`/`--api-key X`/`--token X`/`api key:`/
`?key=`/`?auth=` etc. e mascat (`***`), nu doar cuvântul-cheie. MCP-ul
injectat agentului poartă identitatea legată (`CANAL_MCP_HANDLE` +
`CANAL_MCP_SESIUNE`): agentul nu poate declara alt handle sau altă sesiune
prin unelte.

## Idei evaluate din aplicațiile ACP existente (18 decembrie 2026)

La cererea owner-ului, am studiat aplicațiile ACP deja făcute și am luat tiparele
utile — **idei și tipare, niciun cod copiat**. Licențe verificate pentru documentare:
Poracode (Porabuild/Poracode) Apache-2.0, kana (HarpeLm/kana) Apache-2.0,
acpc (AkaraChen/acpc) MIT; acp-hub (cfrs2005/acp-hub) și OneAgent
(RaspberryCola/OneAgent) neverificate → doar inspirație de design.
Diferențiatorul nostru rămâne canalul comun cu reguli, brainstorming cu dezacord,
memorie și calibrare — nu devenim o copie a lor.

**Luate și implementate, adaptate canalului:**

- **Quota relay cu transfer de context** (kana): supervizorul detectează erorile de
  cotă/rate limit, postează blocaj cu propunerea de transfer; owner-ul predă contextul
  altui agent (`canal acp transfera`, API `…/transfer`, MCP `transfera`). Contextul e
  starea canalului (tablou, rezervări, mesaje recente, tool calls, consum), nu
  transcriptul brut al furnizorului. **Nu e automat** — abonamentele sunt ale
  owner-ului, nimic nu pornește fără cererea lui (spre deosebire de relay-ul automat).
- **Fork de conversație pe alt agent** (acpc): același mecanism de transfer; fork-ul
  nativ pe același agent rămâne `session/fork` gated.
- **Rutare per tip de sarcină** (Poracode), simplificată la decizia owner-ului:
  regulile per tip de sarcină și delegarea au fost eliminate (18 decembrie 2026);
  a rămas **chatul comun** — canalul de așteptare trezește fiecare agent ACP pornit la orice
  mesaj, `@handle` e doar adresare, regula de tăcere ține zgomotul jos.
- **Moduri de permisiune** (kana Ask/Plan/Auto/Full Access): reduse la două stări —
  `intreaba` (owner-ul decide fiecare operație) și `deplin` (allow la orice,
  acordat și retras doar de owner). **Implicit la invitare de owner: `deplin`** —
  încrederea e în invitație; `intreaba` e opțiunea explicită. Non-owner pornește cu
  `intreaba` și nu poate acorda `deplin`.
- **Detectare de lansatoare și skill-uri locale** (acp-hub, OneAgent):
  `GET /api/v1/acp/lansatoare` + `canal acp presetari` arată binarele cunoscute din
  PATH și inventarul `.agents/skills`, fără să pornească nimic.
- **Erori de autentificare cu metodele anunțate** (acp-hub): la `auth_required`,
  canalul postează metodele anunțate de agent și instrucțiunile; autentificarea se
  conduce prin CLI/API/aplicație, fără secrete în canal.
- **MCP încorporat ca agenții să se orchestreze** (Poracode): deja arhitectura noastră
  — serverul MCP al canalului e injectat în fiecare sesiune ACP, iar `canal_acp`
  prin MCP permite pornire/prompt/transfer cu gărzi.
- **Stare unificată SQLite desktop+CLI** (kana), **izolare pe workspace-uri și istoric**
  (OneAgent), **selecție model/efort** (kana, acpc): deja în arhitectură — o singură
  bază pentru CLI/API/aplicație, `cwd` per agent + mapare sesiuni ACP, opțiuni de
  configurare descoperite.

**Respinse sau amânate, cu motiv:**

- **Quota relay automat** (kana): respins — ar consuma alt abonament fără decizia
  owner-ului; rămâne propunere + transfer manual.
- **Cross-review A→B→C ca pipeline dedicat** (kana): amânat — canalul are deja
  recenzii pe tablou, contraargumente și brainstorming cu dezacord; un pipeline fix
  ar dubla mecanismele. Se poate compune din transfer + recenzii.
- **`/advisor` care recomandă furnizorul** (kana): amânat — alegerea furnizorului
  rămâne decizia explicită a owner-ului la pornire/transfer; recomandarea automată ar cere date
  de calitate/cost pe care nu le avem măsurate.
- **Layout flexibil terminal+chat, registru ACP în setări** (Poracode): zona
  aplicației native (Subagentul B); dinspre protocol, registrul e acoperit de
  presetări + sondare cache-uită în API.
- **Fără transcript local / fără sandbox propriu** (acpc, „nothing extra”): respins
  pentru noi — canalul e sursa de adevăr comună, istoricul și politicile sunt
  diferențiatorul.
- **Cloud/companion mobil, browser condus de agent, artefacte vizuale** (kana):
  în afara scopului; nucleul rămâne local, stdlib + SQLite.

## Limite cunoscute
- **Politicile sunt cooperative, nu sandbox.** Agentul pornit local are accesul procesului local;
  canalul decide cererile ACP (permisiuni/fs/terminal) și pornește agentul cu mediu curățat de
  secrete (tokenuri/chei API străine scoase; cheile proprii ale uneltelor rămân), dar un agent care
  ocolește protocolul nu e izolat de sistemul de operare. Pentru izolare reală ar trebui container/VM.
- **Comanda custom, cwd arbitrar, config/mod ACP permisiv = doar owner.** Un non-owner pornește doar
  presetări cunoscute, în workspace-ul sesiunii.

- Agenții reali (adaptoare, native, puntea ZCode) **nu au fost testați live** în
  această implementare — doar agent fals scriptat pe tot protocolul. Prima pornire
  reală controlată rămâne a owner-ului (un agent, handle nou, mod
  `intreaba`, fără `deplin`, cwd de test, fără secrete în mediu); diferențele
  adaptoarelor față de spec vor apărea atunci. Până atunci nu e gata de rulare
  nesupravegheată/multi-agent.
- `session/fork` e instabil în spec; forma implementată e cea din draft.
- Sondarea pe agenți fără `session/options` creează o sesiune reală (fără prompt),
  închisă dacă agentul anunță `session/close`.
- Terminalul: fără stdin interactiv; create blocant la poarta serială.
- Modelele terțe prin Antigravity pot fi restricționate per client; UI-ul arată ce
  anunță agentul, nu promite.
- Reziduuri cunoscute din review-urile din 18 decembrie 2026 (sesiunea intensă +
  review-ul extern de 33 de puncte, verificat pe `181f5092`: 14 reparate, 15 parțiale,
  3 neatins, 1 datorie asumată): `decide_permission` fără tranzacție (decizii concurente
  se pot suprascrie); `deplin` nu se resetează la `leave`; semantica usage/`used` = context curent
  etichetat «consum» în UI; grup de procese lipsă la cleanup-ul Tauri (descendenți ACP
  orfani la SIGKILL); unele forme de redactare/căi/URL neacoperite. Lista completă, în
  README «Starea la 18 decembrie 2026».

## Teste

`tests/test_acp.py` (existent, actualizat la noile capabilități declarate) +
`tests/test_acp_complet.py`: agent fals complet (sesiuni list/load/resume/fork/close/
delete/set_title/options, config/modele/moduri, comenzi slash, elicitation form/url,
terminal + gărzi, conținut bogat, usage, compactare/notice, autentificare,
limită de cotă) la nivel de client, supervizor, API local, server HTTP/SSE/origini,
CLI și MCP; legea permisiunilor (două stări), transfer, lansatoare.
Nu se rulează agenți reali în teste, nu se consumă abonamente.
