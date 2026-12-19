# API local — contractul dintre nucleu și aplicația nativă

*Definit 18 decembrie 2026, înainte de implementare, ca aplicația nativă să poată
construi pe el cu mock-uri. Implementat în `lib/canal_api.py`, montat de
`lib/canal_server.py` pe același server existent (`127.0.0.1:8766`). Panoul web și
endpoint-urile vechi (`/api/state`, `/api/post`, …) rămân funcționale (dualitate
web/desktop asumată); API-ul nou trăiește sub `/api/v1/…`, inclusiv echivalentele v1
ale răsfoirii de foldere și salvării de skill-uri (`/api/v1/rasfoieste`, `/api/v1/skill`),
ca aplicația Tauri să nu mai depindă de rutele vechi.*

## Principii

1. **HTTP JSON pe loopback.** Serverul ascultă doar pe `127.0.0.1`. Fără token/parolă
   locală — **decizie confirmată de owner la 18 decembrie 2026, datorie asumată
   conștient, nu scăpare**: server personal, iar un token într-un fișier local (chiar
   0600) ar fi citibil de un agent cu shell ca același utilizator, deci n-ar opri
   amenințarea reală (vezi «Model de încredere» mai jos). Protecția e loopback +
   validarea `Host` + `Origin` restrâns pe rute + `Content-Type: application/json`
   la POST + declarația explicită `de: "owner"` pe rutele sensibile.
2. **Origin-uri acceptate, restrânse pe rute** (reparat după review-ul pe `5a1acfb9`):
   fără `Origin` (curl, proces local), același host (panoul web),
   `chrome-extension://…` **doar** pe rutele extensiei consilier
   (`GET /api/sessions`, `GET /api/state`, `POST /api/join`, `POST /api/post`) și
   origin-urile Tauri (`tauri://localhost`, `http://tauri.localhost`,
   `https://tauri.localhost`) **doar** pe `/api/v1/…`. O extensie sau o aplicație
   străină nu ajunge la ștergere de sesiune, reguli, înghețare, decizii sau agenți ACP.
   CORS se răspunde doar pentru combinațiile permise mai sus. Care extensie e «a
   noastră»: `CANAL_CHROME_EXTENSION_ID` (id-uri separate prin virgulă) suprascrie;
   fără variabilă, **prima extensie văzută pe rutele de consilier se fixează** în
   `data/chrome-extension-id` (TOFU) și de atunci doar ea trece — schimbi
   extensia/profilul, ștergi fișierul sau setezi variabila (`canal doctor` arată
   id-ul fixat).
3. **Actorul e explicit, iar pe rutele sensibile declarația e obligatorie.** Nu mai
   există `de` implicit `"owner"` pe: `POST /api/v1/inghetare`,
   `POST …/sesiuni/{s}/sterge|reguli|actualizeaza|inchide`,
   `POST …/participanti/{handle}/stare`, `POST …/acorduri/{id}/decide`,
   `POST …/memorie/{id}/sterge`, `POST /api/v1/opreste`, `POST /api/v1/skill` (și vechile
   `/api/session/delete`, `/api/session/update`, `/api/participant`, `/api/freeze`,
   `/api/rules`, `/api/skill`, `/api/memory/delete`, `/api/approval/decide`,
   `/api/opreste`) — toate cer `de: "owner"` în corp, altfel `400`/`403`.
   Pornirea/controlul agenților ACP cer `de` explicit (nu implicit);
   controlul (prompt/slash/config/mod-acp/sesiuni-acp/opreste/anuleaza/autentifica…)
   e doar al owner-ului sau al celui care a pornit agentul. Ieșirea din sesiune cere
   `de` = participantul însuși sau `"owner"`.
   Nu există sesiune de autentificare a API-ului: `de` e declarația clientului local
   de încredere, exact ca la CLI (`--de`).

## Model de încredere (onest)

API-ul e pentru clientul local al owner-ului (aplicația nativă, panoul web, extensia
consilier pe rutele ei). **Ce rămâne încredere locală:** un proces local fără `Origin`
(inclusiv un agent ACP cu shell/fetch, ca același utilizator) poate apela API-ul și
declara `de: "owner"` — la fel cum poate citi baza SQLite direct. Politicile canalului
(legea permisiunilor, rezervări, proprietate, `allow_once`) sunt coordonare între agenți
cooperanți, nu un sandbox contra unui agent ostil cu shell. Ce am închis: site-urile
și extensiile/aplicațiile străine din browser (Origin pe rute), acțiunile sensibile
fără declarație explicită, escaladarea prin MCP/API (modul `deplin` și comenzile
permissive sunt verificate la pornire/transfer — doar owner-ul le poate acorda)
și citirea rundei
oarbe sigilate prin snapshot/API (sigilatele apar doar ca existență; `?pentru=` prin
API acceptă doar lipsa sau `owner`, vederea căruia păstrează sigilatele ascunse).
4. **Aceeași stare, aceleași gărzi.** API-ul cheamă aceleași funcții ca CLI-ul și
   MCP-ul (gărzi de postare, faze brainstorming, rezervări). Nimic nu
   ocolește politicile: permisiunile ACP trec prin legea celor două stări
   (`deplin` = allow; altfel owner-ul decide fiecare cerere), iar decizia
   finală e a owner-ului.
5. **Capabilități negociate cinstit.** Funcțiile ACP (list/load/resume/fork/close,
   config, moduri, modele, comenzi slash, elicitation, terminal, conținut bogat,
   autentificare) se activează doar dacă agentul le anunță la `initialize`.
   API-ul expune capabilitățile anunțate; o cerere pentru o funcție neanunțată
   primește eroare clară, nu o simulare.
6. **Comenzile către agenții ACP sunt asincrone.** Agentul trăiește într-un proces
   supervizor; API-ul pune comanda în coadă (`acp_commands`) și întoarce imediat.
   Cu `asteapta` (secunde, max 120) API-ul așteaptă rezultatul supervizorului.

## Convenții

- **Bază:** `http://127.0.0.1:8766`. Toate căile de mai jos sunt relative la ea.
  Serverul poate porni pe alt port (`./canal start --port N`, panou web/CLI), dar
  aplicația nativă (Rust + frontend + CSP) e fixată pe 8766 și **nu respectă
  `CANAL_PORT`** (scos din Rust, review pct. 22; mediul copilului e fixat la
  8766). Variabila rămâne doar pentru pornirea manuală (`porneste-canal.sh`);
  un nucleu pornit manual pe alt port nu e folosit de desktop.
- **`{s}`** = id-ul sesiunii de canal (slug, ex. `acp-complet`). Acolo unde e
  opțional, lipsa lui înseamnă: `$CANAL_SESIUNE`, altfel singura sesiune deschisă,
  altfel cea mai recentă deschisă (aceeași rezolvare ca CLI-ul).
- **Corpuri POST:** obiect JSON. Răspunsuri: JSON, `Cache-Control: no-store`.
- **Erori:** `{"error": "mesaj pentru om"}` cu cod HTTP:
  `400` validare/stare (mesajul spune exact ce e greșit și cum se repară),
  `403` origin/host refuzat, `404` rută necunoscută, `411` fără `Content-Length`,
  `413` corp > 2 MB, `415` `Content-Type` nu e `application/json`,
  `500` eroare internă neașteptată.
- **Comenzi ACP în coadă:** răspuns `202` cu
  `{"comanda_id": N, "actiune": "…", "handle": "…", "supervizor_viu": true|false,
  "status": "in_coada"}`. Cu `asteapta: S` în corp: dacă supervizorul termină în
  S secunde, răspuns `200` cu `status: "procesata"` și `rezultat: {…}` (sau
  `status: "eroare"` și `eroare: "…"`); altfel `202` ca mai sus. Starea unei
  comenzi se poate citi oricând (vezi `GET …/acp/comenzi/{id}`).
- **Timp:** marcaje ISO 8601 cu fus (`2026-12-18T12:47:02+02:00`), ca în bază.
- **Enum-uri:** `GET /api/v1/capabilitati` dă toate listele (fazele sesiunii, fazele
  și nivelele brainstormingului, tipuri de item, tipuri de mesaj, stări de
  sarcină, verdicte, tipuri de memorie, tipuri de acord, modurile de permisiune
  ACP, presetări ACP) — interfața nu le hardcodează.

## Evenimente în timp real (SSE)

### `GET /api/v1/evenimente?s={s}`
Flux `text/event-stream`. La conectare și la fiecare schimbare de stare (contorul
de versiune al bazei, mesaje, tablou, rezervări, documente) trimite un eveniment:

```
event: state
data: { …instantaneul complet de la GET /api/v1/sesiuni/{s}/stare… }
```

Ping de menținere (`: ping`) la 15 s. Clientul poate reconecta oricând; instantaneul
e complet, nu delta, deci nu se pierde nimic între reconectări. Parametri opționali
de cursor ca la vechiul `/api/events`: `c` (ultimul mesaj văzut), `b` (ultimul
eveniment de tablou), `r` (numărul de rezervări), `v` (versiunea) — cu ei,
`messages`/`events` din instantaneu conțin doar ce e după cursor.

## Meta

### `GET /api/v1/sanatate`
→ `{"ok": true, "versiune_api": 1, "protocol_acp": 1, "port": 8766}`

### `GET /api/v1/capabilitati`
→ `{faze_sesiune, faze_brainstorm, nivele_brainstorm: [minimal|complet],
tipuri_item_brainstorm, tipuri_mesaj, stari_sarcina, verdicte,
tipuri_memorie, tipuri_acord, moduri_permisiune_acp: [intreaba|deplin],
presetari_acp: [{nume, comanda, descriere, aliasuri}]}`

### `GET /api/v1/proiecte`
→ listă de căi de proiect cunoscute (din sesiuni și memorie).

### `GET /api/v1/setari?s={s}`
→ `{playbooks, role_presets, skills, integrations, extension_path}` (ca vechiul
`/api/settings`).

### `POST /api/v1/opreste` `{de: "owner"}`
Oprește serverul local (același comportament ca `/api/opreste`; query-ul e ignorat,
ex. `?x=1` merge). Fără declarația explicită `de: "owner"` → `403`. → `{"ok": true}`

### `GET /api/v1/inghetare` · `POST /api/v1/inghetare` `{de: "owner", motiv}` (gol = dezgheață)
→ `{"freeze": "motiv sau ''"}` — înghețarea build-urilor (poarta serială).

### `GET /api/v1/rasfoieste?de=owner&path=…`
Răsfoire de foldere pentru folder picker-ul aplicației native (echivalentul v1 al
vechiului `GET /api/browse?de=owner`, care rămâne pentru panoul web; origin-ul Tauri
nu are acces la ruta veche). Listarea discului cere declarația `de=owner`, ca
salvarea de skill. → `{path, parent, dirs: [{name, path, is_git}]}` (doar directoare
neascunse; fără `path`, pornește de la părintele rădăcinii canalului).

### `POST /api/v1/skill` `{de: "owner", name, text}`
Salvează un skill în `.agents/skills/<name>/SKILL.md` (echivalentul v1 al vechiului
`POST /api/skill`; scriere atomică cu backup). Cere `de: "owner"` explicit.
→ `{id, path, size}`

## Sesiuni de canal

### `GET /api/v1/sesiuni`
→ `[{id, name, goal, rules, created_at, closed_at, phase, project_dir,
mesaje, ultimul}]` (deschise întâi, apoi după ultima activitate).

### `POST /api/v1/sesiuni`
Corp: `{nume, scop?, project_dir?, playbook?}` → `{"id": "slug"}`.
Owner-ul e participant automat.

### `GET /api/v1/sesiuni/{s}`
→ `{session: {id, name, goal, phase, project_dir, closed, created_at},
participants: […], counts: {c, b, r}, version}`

### `POST /api/v1/sesiuni/{s}/actualizeaza`
Corp (orice subset, `de: "owner"` obligatoriu): `{de: "owner", goal, project_dir, phase, playbook, closed}`.
`phase` ∈ `planificare|analiza|implementare|verificare`; `closed: true|false` închide/redeschide.
→ `{"ok": true, "session": {…}}`

### `POST /api/v1/sesiuni/{s}/inchide` `{de: "owner", redeschide?: bool}` → `{"ok": true}`
### `POST /api/v1/sesiuni/{s}/sterge` `{de: "owner"}` — șterge definitiv sesiunea și datele ei.
→ `{"ok": true, "deleted": "{s}"}`

### `GET /api/v1/sesiuni/{s}/reguli` → `{"rules": "…"}`
### `POST /api/v1/sesiuni/{s}/reguli` `{de: "owner", text}` → `{"ok": true}`

### Faza
- `POST /api/v1/sesiuni/{s}/faza` `{de: "owner", faza}` → `{"faza": "…"}`

### Participanți
- `GET /api/v1/sesiuni/{s}/participanti` → `[{handle, kind, role, color, status,
  joined_at, last_seen, last_read_n, last_board_n}]`
  (`role` e text liber, stabilit la intrare).
- `POST /api/v1/sesiuni/{s}/participanti` `{handle, role?}` → `{"handle": "…"}`
  (intrare în sesiune; reactivarea unui eliminat o face doar owner-ul prin CLI/UI —
  aici handle-ul eliminat primește eroare dacă `de` nu e owner).
- `POST /api/v1/sesiuni/{s}/participanti/{handle}/stare` `{de: "owner", status: activ|inactiv|eliminat}`
  → `{"ok": true}` (eliminarea eliberează rezervările).
- `POST /api/v1/sesiuni/{s}/participanti/{handle}/iesire` `{de}` →
  `{de, rezervari_eliberate, sarcini_deschise}` (doar el însuși sau owner-ul).

### Invitație
- `GET /api/v1/sesiuni/{s}/invitatie?handle=&role=&cu_stare=1&preia_de=` → `{"text": "…"}`

## Canal (mesaje)

### `GET /api/v1/sesiuni/{s}/mesaje?dupa=N&ultimele=M`
→ `[{n, ts, de, catre, tip, raspuns_la, text}]` în ordine. `dupa` = doar `n > N`;
`ultimele` = ultimele M.

### `POST /api/v1/sesiuni/{s}/mesaje`
Corp: `{de, text, catre? ("toți" implicit, sau handle), tip? (info implicit;
propunere|întrebare|decizie|info|blocaj), raspuns_la?, idempotency_key?}` →
`{n, ts, livrari, rulat_catre}`.
Gărzile se aplică: `decizie` doar owner-ul,
garda de fază a brainstormingului activ, acordul scump (în dezbatere).
**Chat comun:** fiecare agent ACP pornit primește mesajul prin canalul de așteptare,
indiferent de mențiune (`@handle` e adresare, nu trigger). `livrari` arată starea reală
per agent (`in_asteptare | agent_oprit | in_lucru | livrat | esuat`); `rulat_catre`
rămâne pentru compatibilitate (agenții cu livrare în așteptare). Cu aceeași
`idempotency_key` retrimiterea întoarce același mesaj (`duplicat: true`), fără dublură.

### `POST /api/v1/sesiuni/{s}/mesaje/{n}/ack` `{de, nota?}` → `{n, ts}` (eveniment de tablou)
### `GET /api/v1/sesiuni/{s}/ack?dupa=N` → `[{n, ts, de, mesaj, nota}]`
### `GET /api/v1/sesiuni/{s}/intrebari-deschise?pentru=H` → mesaje-întrebare fără răspuns/ack.

## Tablou (sarcini și recenzii)

### `GET /api/v1/sesiuni/{s}/tablou?dupa=N`
→ `{tasks: [{task, titlu, pista, stare, la, de, depinde_de, blocat_de, istoric,
pasi, recenzii, predare?}], reviews: […], events: […după N…], subagents: […]}`

- `POST /api/v1/sesiuni/{s}/tablou/sarcini` `{de, task, titlu, pista?, text?, depinde_de?}`
  → `{n, ts}`
- `POST /api/v1/sesiuni/{s}/tablou/sarcini/{task}/stare`
  `{de, stare, text?, fara_dovada?}` → `{n, ts}` (`facut` cere dovadă în `text`)
- `POST /api/v1/sesiuni/{s}/tablou/sarcini/{task}/nota` `{de, text, pas?}` → `{n, ts}`
- `POST /api/v1/sesiuni/{s}/tablou/sarcini/{task}/predare`
  `{de, catre, text?, functii?, stare_teste?, buguri?, strict?}` → `{n, ts, task, catre, cache, schema}`
- `POST /api/v1/sesiuni/{s}/tablou/recenzii` `{de, despre, verdict, text, task?}` → `{n, ts}`
  (`verdict` ∈ `ok|obiecții|de_corectat`)

## Rezervări

- `GET /api/v1/sesiuni/{s}/rezervari` → `[{path, handle, scope, ts}]`
- `POST /api/v1/sesiuni/{s}/rezervari` `{de, cai: […], scop?}` → `{"rezervate": N}`
  (conflictul cu rezervarea altuia e eroare 400 cu numele lui)
- `POST /api/v1/sesiuni/{s}/rezervari/elibereaza` `{de, cai?}` → `{"eliberate": N}`
  (fără `cai`: ale lui `de`; owner-ul eliberează ale tuturor)

## Agenți ACP — presetări, detectare, modele

### `GET /api/v1/acp/presetari`
→ `[{nume, descriere, comanda: […], aliasuri: […], binar, instalat: bool,
sonda: null | {ts, agent_info, capabilitati, metode_autentificare, optiuni_config,
moduri_acp, modele: [{id, nume, descriere, curent}], comenzi_slash: […]}}]`

`instalat` = binarul e în `PATH` acum. `sonda` e ultimul rezultat al sondării
explicite (vezi mai jos), din cache; `null` = nesondat încă — interfața arată
cinstit „modele necunoscute până la sondare/pornire”, nu inventează liste.

### `POST /api/v1/acp/presetari/sondeaza`
Corp: `{de: "owner", preset | comanda, cwd?, s?}`. Pornește procesul agentului
**doar** pentru `initialize` + descoperirea opțiunilor (`session/options` dacă e
anunțat, altfel `session/new` fără prompt, închis cu `session/close` dacă e
anunțat), apoi îl oprește. Nu se trimite niciun prompt — nu se consumă modelul.
Rezultatul se cache-uiește și se întoarce ca la `GET …/presetari` (o singură intrare).
Doar owner-ul sondează (pornește un proces cu contul lui).

**Modelele** vin din opțiunea de configurare cu `category: "model"` anunțată de
agent (fallback: opțiune al cărei id/nume conține `model`). Dacă agentul nu anunță
opțiuni de configurare, lista e goală și modelul e cel implicit al uneltei.

### `GET /api/v1/acp/lansatoare?s={s}`
→ `{lansatoare: [{binar, instalat, cale, preset}], skill_uri_locale:
[{id, name, description, path}], presetari: […]}` — detectare de lansatoare ACP
cunoscute în `PATH` (claude/codex/opencode/agy/zcode-agent/zcode-acp-server/npx)
și inventarul skill-urilor locale `.agents/skills` ale proiectului sesiunii
(fără conținut). Doar detectare: nu pornește nimic.

### Chat comun: trezire la orice mesaj
Regulile de rutare per tip de sarcină și delegarea au fost eliminate (decizia
owner-ului, 18 decembrie 2026). Agenții ACP porniți sunt treziți de canalul de
așteptare la orice mesaj nou (mai puțin propriul și mesajele de sistem), cu
adresarea spusă explicit și regula de tăcere `[[tac]]`. Starea livrării:
`GET /api/v1/sesiuni/{s}/mesaje/{n}/livrari`. Fără endpoint-uri de rutare
(`/acp/rutare*`, `/acp/delegare` au fost scoase).

## Agenți ACP — ciclul de viață

### `GET /api/v1/sesiuni/{s}/acp/agenti`
→ `[agent]` unde agent =
```json
{
  "handle": "claude-rev", "preset": "claude", "status": "activ",
  "rol": "reviewer",
  "cwd": "/cale/proiect", "pid": 1234, "acp_session_id": "…", "titlu": "",
  "sarcina": "…", "pornit_de": "owner", "detalii": "…", "ts": "…", "actualizat": "…",
  "mod_permisiune": "intreaba",
  "agent_info": {"name": "…", "title": "…", "version": "…"},
  "capabilitati": { "loadSession": true, "promptCapabilities": {"image": true, "audio": false, "embeddedContext": true},
                    "sessionCapabilities": {"list": {}, "resume": {}, "close": {}},
                    "auth": {"logout": {}} },
  "metode_autentificare": [{"id": "…", "name": "…", "type": "agent|terminal", "description": "…"}],
  "stare_autentificare": null,
  "optiuni_config": [{"id": "model", "name": "Model", "category": "model", "type": "select",
                      "currentValue": "…", "options": [{"value": "…", "name": "…"}]}],
  "modele": [{"id": "…", "nume": "…", "descriere": "", "curent": true}],
  "moduri_acp": {"availableModes": [{"id": "…", "name": "…"}], "currentModeId": "…"},
  "comenzi_slash": [{"name": "compact", "description": "…", "input": {"hint": "…"}}],
  "consum": {"used": 12345, "size": 200000, "cost": {"amount": 0.42, "currency": "USD"}, "ts": "…"},
  "supervizor_viu": true
}
```
`status` ∈ `pornire | activ | autentificare_necesara | oprit | eroare | mort`
(`mort` = supervizorul nu mai trăiește deși starea spunea activ).

### `POST /api/v1/sesiuni/{s}/acp/agenti` — invită/pornește un agent
Corp:
```json
{"de": "owner", "pe": "claude-rev", "preset": "claude", "comanda": null,
 "rol": "reviewer", "sarcina": "recenzie PR", "cwd": null,
 "model": "id-model-ales", "config": {"thought_level": "high"},
 "mod_acp": null, "mod_permisiune": "intreaba", "timeout_permisiune": 120}
```
- `preset` ∈ presetările cunoscute (alias `agy` = antigravity) sau `comanda`
  (șir shell sau listă) pentru un agent custom — `comanda` doar de owner.
- `rol` e text liber; `sarcina` e invitația tipizată (prim prompt); `cwd` arbitrar
  doar de owner (implicit: proiectul sesiunii).
- `model` / `config` / `mod_acp`: aplicate după deschiderea sesiunii ACP, prin
  `session/set_config_option` / `session/set_mode`, **doar** dacă agentul anunță
  opțiunea/modul; altfel avertisment vizibil în canal + eveniment, agentul rămâne pornit.
- `mod_permisiune` ∈ `intreaba | deplin` — legea permisiunilor (vezi `docs/acp.md`):
  «deplin» îl acordă doar owner-ul (un non-owner cu `deplin` → eroare); valorile
  vechi `auto|plan` se tratează `intreaba`. **Lipsa câmpului la invitare de owner
  înseamnă `deplin`** (încrederea e în invitație); `intreaba` se cere explicit.
  Repornirea fără câmp păstrează modul existent. Apare și în obiectul agentului.
- Binar lipsă din PATH → eroare 400 înainte de orice scriere.
- `owner` nu se pornește; eliminatul nu se reactivează; un agent deja activ cu
  același handle → eroare.
→ `201` cu agentul (ca mai sus, `status: "pornire"`).

### `GET /api/v1/sesiuni/{s}/acp/agenti/{handle}`
→ agentul + `{evenimente: […ultimele 30…], tool_calls: […], terminale: […],
sesiuni_acp: […], permisiuni_in_asteptare: […], elicitari_in_asteptare: […]}`

### `POST /api/v1/sesiuni/{s}/acp/agenti/{handle}/transfer` — fork/quota relay pe alt agent
Corp: `{de, la, preset?, comanda?, model?, rol?, mod_permisiune?, sarcina?}`.
Contextul predat e starea canalului (scop, faza,
tablou, rezervări, ultimele mesaje, ultimele tool calls ale sursei, consum),
nu transcriptul brut al furnizorului. Dacă ținta rulează, primește contextul ca
prompt; altfel e invitată ca agent nou (handle + rol + contextul ca sarcină).
→ `201 {de_la, la, mod_transfer: invitare|prompt, rezultat}`. Transferul nu e
niciodată automat: la limită de cotă/rate limit supervizorul postează blocaj cu
propunerea, owner-ul decide (abonamentele sunt ale lui).

### `POST /api/v1/sesiuni/{s}/acp/agenti/{handle}/prompt`
Corp: `{de, text?, continut?, asteapta?}`. `continut` = blocuri ACP brute
(`[{"type":"text","text":"…"}, {"type":"image","data":"<base64>","mimeType":"image/png"},
{"type":"audio","data":"<base64>","mimeType":"audio/wav"},
{"type":"resource","resource":{"uri":"file:///…","text":"…"}},
{"type":"resource_link","uri":"…","name":"…"}]`).
Validare după capabilitățile anunțate: `text` și `resource_link` mereu;
`image` cere `promptCapabilities.image`, `audio` cere `.audio`,
`resource` cere `.embeddedContext` — altfel eroare 400 înainte de coadă
(dacă capabilitățile nu sunt încă cunoscute, validarea o face supervizorul și
comanda ajunge în `eroare`). Răspunsul agentului ajunge în canal ca mesaj;
gândurile/tool call-urile/consumul ajung ca evenimente (vezi mai jos).

### `POST …/acp/agenti/{handle}/comanda-slash` `{de, nume, argumente?, asteapta?}`
Trimite `/nume argumente` ca prompt. Dacă lista de comenzi anunțate e cunoscută
și `nume` nu e în ea → eroare 400 cu lista disponibilă.

### `POST …/acp/agenti/{handle}/anuleaza` `{de}` — `session/cancel` pe turul curent.
### `POST …/acp/agenti/{handle}/opreste` `{de}` — închide sesiunea ACP (dacă e
anunțat `session/close`) și oprește supervizorul.
### `POST …/acp/agenti/{handle}/config` `{de, config_id, valoare, asteapta?}`
`session/set_config_option`. `valoare` șir (select) sau boolean (opțiune boolean).
Validat contra opțiunilor anunțate: id necunoscut sau valoare nepermisă → 400.
Rezultatul conține `optiuni_config` actualizate complet.
### `POST …/acp/agenti/{handle}/mod-acp` `{de, mod_id, asteapta?}` — `session/set_mode`.
### `POST …/acp/agenti/{handle}/optiuni` `{de, asteapta?}` — `session/options`
(doar dacă e anunțat): opțiunile cu care ar porni o sesiune, fără a crea una.

### Sesiunile ACP ale agentului (maparea pe sesiunea de canal)
Un agent ACP are o sesiune ACP activă, mapată pe sesiunea de canal `{s}`; istoricul
mapărilor (new/load/resume/fork/list) e vizibil și persistă între porniri.

- `GET …/acp/agenti/{handle}/sesiuni-acp` →
  `[{acp_session_id, cwd, titlu, sursa, activa, actualizat_la, ts}]`
- `POST …/sesiuni-acp/lista` `{de, cwd?, cursor?, asteapta?}` — `session/list`
  (cere `sessionCapabilities.list`); rezultatul `{sesiuni: [{sessionId, cwd, title,
  updatedAt}], next_cursor}` și maparea se actualizează.
- `POST …/sesiuni-acp/noua` `{de, asteapta?}` — `session/new` proaspătă (MCP injectat).
- `POST …/sesiuni-acp/incarca` `{de, acp_session_id, asteapta?}` — `session/load`
  (cere `loadSession`): istoricul se reia ca evenimente `istoric`, nu ca mesaje noi.
- `POST …/sesiuni-acp/reia` `{de, acp_session_id, asteapta?}` — `session/resume`
  (cere `sessionCapabilities.resume`): fără reluarea istoricului.
- `POST …/sesiuni-acp/bifurca` `{de, acp_session_id?, asteapta?}` — `session/fork`
  (cere `sessionCapabilities.fork`, marcat instabil în specificație): noua sesiune
  devine activă, sursa rămâne în mapare.
- `POST …/sesiuni-acp/inchide` `{de, acp_session_id?, asteapta?}` — `session/close`
  (cere `sessionCapabilities.close`); fără id = sesiunea activă. Agentul rămâne
  pornit, fără sesiune activă, până la `noua|incarca|reia`.
- `POST …/sesiuni-acp/sterge` `{de, acp_session_id, asteapta?}` — `session/delete`
  (cere `sessionCapabilities.delete`).
- `POST …/sesiuni-acp/titlu` `{de, acp_session_id?, titlu, asteapta?}` —
  `session/set_title` (cere `sessionCapabilities.title`).

### Autentificare ACP
- `POST …/acp/agenti/{handle}/autentifica` `{de: "owner", method_id, asteapta?}` —
  `authenticate` cu o metodă anunțată de tip `agent` (sau fără `type`). Metodele de
  tip `terminal` nu se conduc prin API: răspunsul spune comanda interactivă de rulat
  manual (login-ul e al uneltei; niciun secret nu trece prin canal/bază/API).
- `POST …/acp/agenti/{handle}/deconecteaza` `{de: "owner", asteapta?}` — `logout`
  (cere `agentCapabilities.auth.logout`).
- `POST …/acp/agenti/{handle}/auth-stare` `{de, asteapta?}` — `auth/status`
  (cere `agentCapabilities.auth.status`); rezultatul se păstrează în
  `stare_autentificare` (fără secrete: doar stare și conturi de afișat).
- Dacă `session/new` răspunde `auth_required` (-32000), agentul intră în
  `autentificare_necesara`, anunță în canal metodele, și așteaptă `autentifica`;
  după succes deschide sesiunea și trimite invitația.

### Evenimente, tool calls, terminale ale agentului
- `GET …/acp/agenti/{handle}/evenimente?limita=50&dupa=ID` →
  `[{id, tip, text, date, ts}]` descrescător. `tip` ∈ `tool, plan, permisiune,
  prompt_gata, cancel, eroare, auth, gandire, istoric, comenzi_slash, config,
  mod_acp, sesiune_info, consum, compactare, notificare, elicitare, terminal,
  fs_write, sesiune_acp, transfer, …` (update-urile ACP necunoscute ajung cu numele lor).
  `date` = obiectul structurat al update-ului (JSON), când există.
- `GET …/acp/agenti/{handle}/tool-calls?limita=50` →
  `[{tool_call_id, titlu, kind, status, locations: [{path, line?}],
  content: [blocuri ACP, inclusiv {"type":"diff","path","oldText","newText"} și
  {"type":"terminal","terminalId"}], raw_input, raw_output, ts, actualizat}]`
- `GET …/acp/agenti/{handle}/terminale` →
  `[{terminal_id, comanda, cwd, pid, status: ruleaza|incheiat|ucis|eliberat,
  exit_code, semnal, ts, actualizat}]` (terminalele gestionate de canal la
  cererea agentului, prin poarta serială și jurnalul de rulări).

### Comenzi în coadă
- `GET /api/v1/sesiuni/{s}/acp/comenzi/{id}` →
  `{id, handle, actiune, status: asteapta|procesata|eroare, creat_de, ts,
  procesat_la, rezultat, eroare}`

## Permisiuni în așteptare

- `GET /api/v1/sesiuni/{s}/permisiuni?toate=1` →
  `[{id, handle, titlu, detalii, status: asteapta|aprobata|refuzata|expirata,
  decis_de, ts, decis_la}]` (implicit doar `asteapta`).
- `POST /api/v1/sesiuni/{s}/permisiuni/{id}/decide` `{de: "owner", aproba: bool}` →
  `{id, status, handle}`. Doar owner-ul; acordul e mereu `allow_once`, niciodată
  `allow_always` (nici ca fallback — dacă agentul oferă doar `allow_always`, cererea
  nu se aprobă și canalul spune clar de ce).
  Fără decizie în timeout: refuz implicit, `status: "expirata"`.

## Elicitation în așteptare

- `GET /api/v1/sesiuni/{s}/elicitari?toate=1` →
  `[{id, handle, mod: form|url, mesaj, schema, url, elicitation_id,
  status: asteapta|acceptata|refuzata|anulata|expirata|completata,
  raspuns, decis_de, ts, decis_la}]`
  `schema` = `requestedSchema` ACP (JSON Schema restrâns, obiect plat) pentru
  formular; `url` pentru modul URL.
- `POST /api/v1/sesiuni/{s}/elicitari/{id}/raspunde`
  `{de: "owner", actiune: accept|decline|cancel, continut?}` → `{id, status}`.
  `continut` = valorile formularului (obiect conform schemei). La modul URL,
  `accept` = consimțământul de a deschide URL-ul (deschiderea o face aplicația);
  completarea vine de la agent prin `elicitation/complete` → `status: "completata"`.
  Fără răspuns în timeout: `cancel` implicit (`status: "expirata"`).
  Cererea apare și ca mesaj în canal, ca owner-ul s-o vadă și fără aplicație.

## Acorduri explicite (operații ireversibile, REGULI §7)

- `GET /api/v1/sesiuni/{s}/acorduri?doar_in_asteptare=1` → `[{id, requester,
  action_kind, scope, reason, status, decided_by, decided_at, note, ts}]`
- `POST /api/v1/sesiuni/{s}/acorduri` `{de, tip_actiune, scope, motiv?, optiuni?}` → acordul
- `POST /api/v1/sesiuni/{s}/acorduri/{id}/decide` `{de: "owner", aproba, nota?}` → acordul

## Brainstorming

- `GET /api/v1/sesiuni/{s}/brainstorming` → `[{id, titlu, faza, prag, anonim,
  nivel, creat_de, ts, decizie, …}]`
- `POST /api/v1/sesiuni/{s}/brainstorming`
  `{de, titlu, problema?, constrangeri?, criterii?, buget?, prag?, anonim?,
  nivel?}` →
  brainstormingul + `memento` (precedentul din memorie). `nivel` ∈ `minimal`
  (runda oarbă sigilată + cartografiere + contraargument obligatoriu; fazele
  opționale se sar) | `complet` (toate fazele,
  în ordine — implicit).
- `GET /api/v1/sesiuni/{s}/brainstorming/{id}` (opțional `?pentru=owner`) →
  `{…, itemi: [{id, tip, autor, text, parinti, tinta, dovada_convingere, sigilat,
  familie, ts}], contor: {propuneri, autori_propuneri, contraargumente, hibrizi,
  rapoarte_minoritare, pozitii_schimbate, familii}}`
  Propunerile sigilate apar fără text (și fără autor, la anonim) până la
  dezvăluirea simultană, inclusiv în `brainstorming_activ` din snapshot.
  Prin API nu te poți da drept autor (`?pentru=<autor>` → eroare) ca să citești
  o propunere sigilată; autorul își vede propunerea prin MCP/CLI, ca el însuși.
- `POST …/brainstorming/{id}/faza` `{de, la}` → `{id, faza, dezvaluite}`
  (fazele merg doar înainte: incadrare → generare → cartografiere → atac →
  polenizare → sinteza → decizie → inchis; la nivel `complet` se succed strict,
  la `minimal` sari doar peste atac/polenizare/sinteză, niciodată peste
  generarea oarbă/cartografiere; după `inchis` nu se mai depun elemente)
- `POST …/brainstorming/{id}/propuneri` `{de, text, dovada?}` → `{"id": item}`
  (sigilată automat peste pragul mare)
- `POST …/brainstorming/{id}/cartografie` `{de, prag?}` → `{familii, ecou, …}`
- `POST …/brainstorming/{id}/contraargumente` `{de, tinta, text, dovada?}` → `{"id": item}`
- `POST …/brainstorming/{id}/steelman` `{de, tinta, text}` → `{"id": item}`
- `POST …/brainstorming/{id}/hibrizi` `{de, text, parinti: [id, id]}` → `{"id": item}`
- `POST …/brainstorming/{id}/sinteza` `{de, text, castigator?}` → `{"id": item}`
- `POST …/brainstorming/{id}/minoritate` `{de, text, dovada}` → `{"id": item}`
- `POST …/brainstorming/{id}/experiment` · `/premortem` · `/pozitie` `{de, text}` → `{"id": item}`
- `POST …/brainstorming/{id}/decide` `{de: "owner", decizie, motiv?, fara_contraargument?}`
  → `{id, memorie, rapoarte_minoritare, contraargumente}`
  (la nivel `complet`, decizia vine după sinteză; la `minimal`, decizia cere
  propunere dezvăluită + contraargument, fără scăpare; re-decizia e refuzată)
- `POST /api/v1/sesiuni/{s}/brainstorming/ruleta` `{seed?}` → `{"constrangere": "…"}`

## Planuri

- `GET /api/v1/sesiuni/{s}/planuri` → `[{doc_name, version, title, status, author,
  open_comments, resolved_comments, versions, updated_at, …}]` (ultima versiune per document)
- `GET /api/v1/sesiuni/{s}/planuri/{doc}?v=N` → `{plan, versions, comments,
  all_open_comments, sections, diff, parsed_tasks, phase}`
- `POST /api/v1/sesiuni/{s}/planuri` `{de, doc?, titlu?, text, announce?, enter_planning?}`
  → rezultatul depunerii (versiune nouă)
- `POST /api/v1/sesiuni/{s}/planuri/{doc}/comentarii`
  `{de, section_anchor?, section_title?, text, version?, quote?}` → comentariul
- `POST /api/v1/sesiuni/{s}/planuri/comentarii/{id}/rezolva` `{de, nota?, redeschide?}` → comentariul
- `POST /api/v1/sesiuni/{s}/planuri/{doc}/modificari` `{de, version?, rezumat?}` → planul
- `POST /api/v1/sesiuni/{s}/planuri/{doc}/proceed`
  `{de, version?, nota?, create_tasks?, next_phase?}` → planul aprobat + sarcini create

## Memorie de proiect

- `GET /api/v1/sesiuni/{s}/memorie?tip=` → `[{id, kind, title, text, author,
  source_session, source_msg, project_dir, ts}]`
- `POST /api/v1/sesiuni/{s}/memorie` `{de, tip, titlu, text, project_dir?}` → intrarea
  (`tip` ∈ `decizie|capcana|minoritate|preferinta`)
- `POST /api/v1/sesiuni/{s}/memorie/promoveaza` `{de, mesaj, tip?, titlu?}` → intrarea
- `POST /api/v1/sesiuni/{s}/memorie/{id}/sterge` `{de}` → `{"ok": true}`
  (doar owner-ul sau autorul)

## Consum

### `GET /api/v1/sesiuni/{s}/consum`
→ `{agenti: [{handle, preset, status, consum: {used, size, cost, ts} | null}],
total_cost: [{currency, amount}]}`

Consumul vine din `usage_update` ACP: `used`/`size` sunt tokenii din **contextul
curent** (cât de plină e fereastra acum), nu consum cumulat pe sesiune; doar `cost`
e cumulat. (Eticheta «consum» din interfață poate induce în eroare — datorie
cunoscută din review-ul extern, pct. 23.) Bugetele de tokeni au fost eliminate
(decizia owner-ului de dezmembrare, 18 decembrie 2026): nu se mai compară cu
praguri și nu se mai postează avertizări; consumul e doar afișat.

## Rulări și doctor

- `GET /api/v1/sesiuni/{s}/rulari?limita=10` →
  `{jurnal: [{pk, de, nume, cmd, ts_start, ts_end, exit, durata, pid, ppid}],
  stare: {inghetat, ruleaza_acum: [{sursa, cine, ce, cmd, de_la, pid}]}}`
- `GET /api/v1/rulari` → `{inghetat, ruleaza_acum}` (global, toate sesiunile)
- `GET /api/v1/sesiuni/{s}/doctor?de=&client=&port=` →
  `{sesiune, randuri: [{stare: ok|avertisment|eroare, titlu, detaliu, reparatie, text}],
  erori, avertismente}`

## Documente

- `GET /api/v1/sesiuni/{s}/documente` → `[{name, size, mtime, mtime_ns}]`
- `GET /api/v1/sesiuni/{s}/documente/{name}` → `{"name": "…", "text": "…"}`
- `POST /api/v1/sesiuni/{s}/documente` `{de?, name, text, announce?}` →
  `{"ok": true, "name": "…"}` (scriere atomică, max 2 MB, extensii text)

## Instantaneul complet

### `GET /api/v1/sesiuni/{s}/stare?c=&b=&r=&v=`
Tot ce-i trebuie interfeței la pornire și la fiecare schimbare (același obiect ca
evenimentul SSE `state`): sesiune, participanți (îmbogățiți), mesaje (după `c`),
evenimente de tablou (după `b`), sarcini, recenzii, ack-uri, rezervări, rulări,
documente, planuri, acorduri, memorie, proiecte, DoD, înghețare, subagenți,
**agenți ACP, presetări ACP, permisiuni în așteptare, elicitări în așteptare,
brainstorming activ + listă, consum**,
`counts`, `version`, `changed`. Vechiul `GET /api/state?s=…` întoarce același
instantaneu extins (câmpurile vechi neschimbate; cele noi sunt adiționale).

## Ce NU face API-ul

- Nu expune secrete: metodele de autentificare sunt doar id/nume/tip; login-ul e
  al uneltei agentului. Răspunsurile de elicitation și conținutul prompturilor sunt
  datele owner-ului, pe loopback, ca restul canalului.
- Nu pornește agenți fără cerere explicită: sondarea și pornirea sunt POST-uri
  ale owner-ului; `GET`-urile nu lansează procese.
- Nu aprobă nimic singur: permisiunile ireversibile, acordurile și elicitation-ul
  așteaptă owner-ul, cu refuz/anulare implicită la timeout.
