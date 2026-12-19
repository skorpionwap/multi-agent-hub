"""Teste ACP complet + API local (docs/api-local.md).

Agentul e fals, scriptat, și vorbește tot protocolul v1: sesiuni
list/load/resume/fork/close/delete/set_title/options, config/modele/moduri,
comenzi slash, elicitation form/url, terminal gestionat, conținut bogat,
usage/compactare/notice, autentificare. Nu se rulează agenți reali.
"""
import atexit
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
TMP = tempfile.mkdtemp(prefix="canal-acp-complet-")
atexit.register(shutil.rmtree, TMP, True)
os.environ["CANAL_DATA"] = TMP
import canal_core as core  # noqa: E402
core.DATA = TMP
import canal_acp as acp  # noqa: E402
import canal_api as api  # noqa: E402
import canal_gandire as g  # noqa: E402
import canal_mcp as mcp  # noqa: E402
import canal_server as server  # noqa: E402

FAKE = r'''
import json, os, sys
AUTH_FIRST = os.environ.get("FAKE2_AUTH_FIRST") == "1"
MINIMAL = os.environ.get("FAKE2_MINIMAL") == "1"
state = {"auth": not AUTH_FIRST, "n": 0, "sessions": {}, "current": ""}
config = [
  {"id": "model", "name": "Model", "category": "model", "type": "select",
   "currentValue": "model-a",
   "options": [{"value": "model-a", "name": "Model A"},
               {"value": "model-b", "name": "Model B", "description": "mai mare"}]},
  {"id": "thought_level", "name": "Efort", "category": "thought_level", "type": "select",
   "currentValue": "low",
   "options": [{"value": "low", "name": "Mic"}, {"value": "high", "name": "Mare"}]},
  {"id": "brave", "name": "Curajos", "type": "boolean", "currentValue": False},
]
modes = {"availableModes": [{"id": "default", "name": "Implicit"},
                            {"id": "plan", "name": "Plan"}], "currentModeId": "default"}
def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
def result(mid, res):
    send({"jsonrpc": "2.0", "id": mid, "result": res})
def error(mid, code, msg):
    send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}})
def update(upd, sid=None):
    send({"jsonrpc": "2.0", "method": "session/update",
          "params": {"sessionId": sid or state["current"], "update": upd}})
def chunk(text):
    update({"sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text}})
def cere(mid_cerere, method, params):
    send({"jsonrpc": "2.0", "id": mid_cerere, "method": method, "params": params})
    resp = json.loads(sys.stdin.readline())
    return resp
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        caps = {"loadSession": False} if MINIMAL else {
            "loadSession": True,
            "promptCapabilities": {"image": True, "audio": True, "embeddedContext": True},
            "mcpCapabilities": {"http": False, "sse": False},
            "sessionCapabilities": {"list": {}, "resume": {}, "close": {}, "delete": {},
                                    "fork": {}, "title": {}, "options": {}},
            "auth": {"logout": {}, "status": {}}}
        result(mid, {"protocolVersion": 1, "agentCapabilities": caps,
                     "agentInfo": {"name": "fake-complet", "version": "2.0"},
                     "authMethods": [] if MINIMAL else [
                         {"id": "cont", "name": "Cont fake", "type": "agent"},
                         {"id": "term", "name": "Login terminal", "type": "terminal",
                          "args": ["--login"]}]})
    elif method == "authenticate":
        state["auth"] = True
        result(mid, {})
    elif method == "logout":
        state["auth"] = False
        result(mid, {})
    elif method == "auth/status":
        result(mid, {"state": "signed_in" if state["auth"] else "sign_in_required",
                     "accounts": [{"label": "Cont fake", "active": True}]})
    elif method == "session/new":
        if not state["auth"]:
            error(mid, -32000, "auth_required")
            continue
        state["n"] += 1
        sid = f"fake-{state['n']}"
        state["sessions"][sid] = {"sessionId": sid, "cwd": params["cwd"],
                                  "title": f"Sesiunea {state['n']}",
                                  "updatedAt": "2026-12-18T10:00:00Z"}
        state["current"] = sid
        result(mid, {"sessionId": sid, "configOptions": config, "modes": modes})
    elif method == "session/list":
        result(mid, {"sessions": list(state["sessions"].values()), "nextCursor": None})
    elif method == "session/load":
        sid = params["sessionId"]
        state["current"] = sid
        update({"sessionUpdate": "user_message_chunk",
                "content": {"type": "text", "text": "întrebare veche"}}, sid)
        update({"sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "răspuns vechi"}}, sid)
        result(mid, {"configOptions": config, "modes": modes})
    elif method == "session/resume":
        state["current"] = params["sessionId"]
        result(mid, {"configOptions": config, "modes": modes})
    elif method == "session/fork":
        state["n"] += 1
        sid = f"fake-{state['n']}"
        state["sessions"][sid] = {"sessionId": sid, "cwd": params["cwd"],
                                  "title": "Bifurcată", "updatedAt": "2026-12-18T11:00:00Z"}
        state["current"] = sid
        result(mid, {"sessionId": sid, "configOptions": config, "modes": modes})
    elif method == "session/close":
        if state["current"] == params["sessionId"]:
            state["current"] = ""
        result(mid, {})
    elif method == "session/delete":
        state["sessions"].pop(params["sessionId"], None)
        result(mid, {})
    elif method == "session/set_title":
        titlu = params["title"].strip()
        if params["sessionId"] in state["sessions"]:
            state["sessions"][params["sessionId"]]["title"] = titlu
        result(mid, {"title": titlu})
    elif method == "session/options":
        result(mid, {"configOptions": config, "modes": modes})
    elif method == "session/set_config_option":
        for opt in config:
            if opt["id"] == params["configId"]:
                opt["currentValue"] = params["value"]
        result(mid, {"configOptions": config})
    elif method == "session/set_mode":
        modes["currentModeId"] = params["modeId"]
        update({"sessionUpdate": "current_mode_update", "currentModeId": params["modeId"]})
        result(mid, {})
    elif method == "session/cancel":
        continue
    elif method == "session/prompt":
        blocuri = params["prompt"]
        text = "".join(b.get("text", "") for b in blocuri if b.get("type") == "text")
        if "ELICITARE_FORM" in text:
            resp = cere("el-1", "elicitation/create", {
                "mode": "form", "sessionId": state["current"],
                "message": "Am nevoie de detalii",
                "requestedSchema": {"type": "object",
                    "properties": {"nume": {"type": "string", "title": "Nume"},
                                   "nivel": {"type": "string", "enum": ["mic", "mare"]}},
                    "required": ["nume"]}})
            r = resp.get("result") or {}
            chunk(f"elicitation: {r.get('action')} {json.dumps(r.get('content') or {})}")
        elif "ELICITARE_URL" in text:
            resp = cere("el-2", "elicitation/create", {
                "mode": "url", "sessionId": state["current"], "elicitationId": "url-1",
                "message": "Autorizează în browser", "url": "https://example.invalid/auth"})
            r = resp.get("result") or {}
            chunk(f"elicitation url: {r.get('action')}")
            send({"jsonrpc": "2.0", "method": "elicitation/complete",
                  "params": {"elicitationId": "url-1"}})
        elif "TERMINAL_PERICULOS" in text:
            resp = cere("t-1", "terminal/create", {
                "sessionId": state["current"], "command": "git",
                "args": ["push", "origin", "master"], "cwd": os.getcwd()})
            chunk("terminal periculos: " + json.dumps(resp.get("error") or resp.get("result")))
        elif "TERMINAL_ENV" in text:
            resp = cere("t-2", "terminal/create", {
                "sessionId": state["current"], "command": "python3", "args": ["-c", "pass"],
                "cwd": os.getcwd(), "env": [{"name": "LD_PRELOAD", "value": "/tmp/x.so"}]})
            chunk("terminal env: " + json.dumps(resp.get("error") or resp.get("result")))
        elif "TERMINAL" in text:
            resp = cere("t-3", "terminal/create", {
                "sessionId": state["current"], "command": sys.executable,
                "args": ["-c", "print('salut din terminal')"], "cwd": os.getcwd(),
                "outputByteLimit": 100000})
            tid = (resp.get("result") or {}).get("terminalId")
            if not tid:
                chunk("terminal eșuat: " + json.dumps(resp.get("error")))
            else:
                cere("t-4", "terminal/wait_for_exit",
                     {"sessionId": state["current"], "terminalId": tid})
                out = cere("t-5", "terminal/output",
                           {"sessionId": state["current"], "terminalId": tid})
                cere("t-6", "terminal/release",
                     {"sessionId": state["current"], "terminalId": tid})
                o = out.get("result") or {}
                chunk(f"terminal ok: {o.get('output', '').strip()} "
                      f"exit={(o.get('exitStatus') or {}).get('exitCode')}")
        elif "BOGAT" in text:
            chunk("blocuri: " + ",".join(b.get("type", "?") for b in blocuri))
        elif "COTA" in text:
            error(mid, -32000, "rate limit exceeded (429): quota")
            continue
        elif text.startswith("/compact"):
            chunk("compactat la cerere")
        else:
            update({"sessionUpdate": "agent_thought_chunk",
                    "content": {"type": "text", "text": "mă gândesc…"}})
            update({"sessionUpdate": "available_commands_update", "availableCommands": [
                {"name": "compact", "description": "Compactează contextul"},
                {"name": "plan", "description": "Planifică",
                 "input": {"hint": "subiectul"}}]})
            update({"sessionUpdate": "usage_update", "used": 45000, "size": 100000,
                    "cost": {"amount": 1.8, "currency": "USD"}})
            update({"sessionUpdate": "session_info_update", "title": "Titlu din update"})
            update({"sessionUpdate": "compaction_update", "compactionId": "c1",
                    "status": "completed", "summary": [{"type": "text", "text": "rezumat"}]})
            update({"sessionUpdate": "notice", "severity": "info", "title": "Notificare fake"})
            update({"sessionUpdate": "tool_call", "toolCallId": "tc1", "title": "editează x.py",
                    "kind": "edit", "status": "in_progress",
                    "locations": [{"path": os.path.join(os.getcwd(), "x.py"), "line": 3}],
                    "content": [{"type": "diff", "path": os.path.join(os.getcwd(), "x.py"),
                                 "oldText": "a", "newText": "b"}],
                    "rawInput": {"path": "x.py"}})
            update({"sessionUpdate": "tool_call_update", "toolCallId": "tc1",
                    "status": "completed", "rawOutput": {"ok": True}})
            update({"sessionUpdate": "plan", "entries": [
                {"content": "pasul 1", "status": "completed", "priority": "high"}]})
            chunk("răspuns: " + text[:60])
        result(mid, {"stopReason": "end_turn"})
    else:
        error(mid, -32601, f"metodă necunoscută {method}")
'''


class Baza(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="canal-acp2-ws-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.fake = os.path.join(self.dir, "fake_complet.py")
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write(FAKE)
        self.db_path = os.path.join(TMP, f"t{time.time_ns()}.db")
        os.environ["CANAL_DB"] = self.db_path
        self.addCleanup(os.environ.pop, "CANAL_DB", None)
        for cheie in ("FAKE2_AUTH_FIRST", "FAKE2_MINIMAL"):
            os.environ.pop(cheie, None)
            self.addCleanup(os.environ.pop, cheie, None)
        self.c = core.connect(self.db_path)
        self.sid = core.new_session(self.c, "ACP complet", "scop", project_dir=self.dir)
        core.join(self.c, self.sid, "A")

    def tearDown(self):
        self.c.close()

    def client(self, **env):
        updates = []
        cl = acp.AcpClient([sys.executable, self.fake], self.dir,
                           env=dict(os.environ, **env),
                           on_update=lambda p: updates.append(p.get("update") or {}),
                           on_permission=lambda p: acp.choose_option(p["options"], True),
                           on_elicitation=lambda p, rid: {"action": "cancel"},
                           on_terminal=lambda m, p: {})
        cl.start()
        self.addCleanup(cl.close)
        return cl, updates

    def porneste(self, handle="agent2", **kw):
        r = acp.start_agent(self.c, self.sid, "owner", handle,
                            comanda=[sys.executable, self.fake], cwd=self.dir, **kw)
        self.addCleanup(self._opreste, handle)
        return r

    def _opreste(self, handle):
        c = core.connect(self.db_path)
        try:
            agent = acp.get_agent(c, self.sid, handle) or {}
            pid = agent.get("pid")
            try:
                acp.stop_agent(c, self.sid, "owner", handle)
            except Exception:
                pass
            termen = time.time() + 8
            while pid and acp._pid_alive(pid) and time.time() < termen:
                time.sleep(0.2)
            if pid and acp._pid_alive(pid):
                import signal as _signal
                try:
                    os.killpg(os.getpgid(pid), _signal.SIGKILL)
                except OSError:
                    pass
        finally:
            c.close()

    def asteapta(self, conditie, descriere, timeout=20):
        termen = time.time() + timeout
        while time.time() < termen:
            if conditie():
                return
            time.sleep(0.2)
        self.fail(f"timeout: {descriere}")

    def asteapta_mesaj(self, fragment, timeout=20):
        self.asteapta(lambda: any(fragment in m["text"]
                                  for m in core.messages(self.c, self.sid)),
                      f"mesajul «{fragment}»", timeout)

    def asteapta_status(self, handle, statusuri, timeout=20):
        self.asteapta(lambda: (acp.get_agent(self.c, self.sid, handle) or {})
                      .get("status") in statusuri, f"status {statusuri}", timeout)


class ClientComplet(Baza):
    def test_sesiuni_config_modele_comenzi(self):
        cl, updates = self.client()
        cl.initialize()
        self.assertTrue(cl.supports("sessionCapabilities.fork"))
        self.assertEqual(cl.new_session([acp.canal_mcp_server(self.sid, "A")]), "fake-1")
        # modele din opțiunea category=model
        modele = acp.models_from_config(cl.config_options)
        self.assertEqual([m["id"] for m in modele], ["model-a", "model-b"])
        self.assertTrue(modele[0]["curent"])
        # config select + boolean, cu validare înainte de fir
        cl.set_config_option("model", "model-b")
        self.assertTrue(acp.models_from_config(cl.config_options)[1]["curent"])
        cl.set_config_option("brave", True)
        with self.assertRaises(acp.AcpError):
            cl.set_config_option("model", "model-inexistent")
        with self.assertRaises(acp.AcpError):
            cl.set_config_option("necunoscut", "x")
        # mod ACP
        cl.set_mode("plan")
        self.assertEqual(cl.modes["currentModeId"], "plan")
        with self.assertRaises(acp.AcpError):
            cl.set_mode("inexistent")
        # prompt: gânduri, comenzi slash, usage, titlu, tool call cu diff
        self.assertEqual(cl.prompt("salut"), "end_turn")
        feluri = [u["sessionUpdate"] for u in updates]
        for fel in ("agent_thought_chunk", "available_commands_update", "usage_update",
                    "session_info_update", "compaction_update", "notice", "tool_call", "plan"):
            self.assertIn(fel, feluri)
        self.assertEqual([x["name"] for x in cl.available_commands], ["compact", "plan"])
        self.assertEqual(cl.usage["used"], 45000)
        self.assertEqual(cl.title, "Titlu din update")
        # sesiuni: list/fork/load/resume/title/options/close/delete
        lista = cl.list_sessions()
        self.assertEqual([s["sessionId"] for s in lista["sessions"]], ["fake-1"])
        fork = cl.fork_session("fake-1", [])
        self.assertEqual(fork["sessionId"], "fake-2")
        self.assertEqual(cl.session_id, "fake-2")
        updates.clear()
        cl.load_session("fake-1", [])
        self.assertIn("user_message_chunk", [u["sessionUpdate"] for u in updates])
        cl.resume_session("fake-2", [])
        self.assertEqual(cl.set_title("fake-2", "  Titlu nou ")["title"], "Titlu nou")
        optiuni = cl.session_options()
        self.assertEqual(len(optiuni["configOptions"]), 3)
        cl.close_session("fake-2")
        self.assertEqual(cl.session_id, "")
        cl.delete_session("fake-2")
        self.assertEqual([s["sessionId"] for s in cl.list_sessions()["sessions"]], ["fake-1"])

    def test_continut_bogat_si_validare(self):
        cl, updates = self.client()
        cl.initialize()
        cl.new_session([])
        blocuri = [{"type": "text", "text": "BOGAT"},
                   {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"},
                   {"type": "audio", "data": "aGVsbG8=", "mimeType": "audio/wav"},
                   {"type": "resource", "resource": {"uri": "file:///x.md", "text": "ctx"}},
                   {"type": "resource_link", "uri": "file:///y.md", "name": "y.md"}]
        cl.prompt_blocks(blocuri)
        text = "".join((u.get("content") or {}).get("text", "") for u in updates
                       if u["sessionUpdate"] == "agent_message_chunk")
        self.assertIn("blocuri: text,image,audio,resource,resource_link", text)
        with self.assertRaises(acp.AcpError):
            acp.validate_content_blocks([{"type": "image", "data": "x"}])
        with self.assertRaises(acp.AcpError):
            acp.validate_content_blocks(
                [{"type": "image", "data": "x", "mimeType": "image/png"}],
                {"promptCapabilities": {"image": False}})

    def test_gating_pe_capabilitati_neanuntate(self):
        cl, _ = self.client(FAKE2_MINIMAL="1")
        cl.initialize()
        cl.new_session([])
        for chemare in (lambda: cl.list_sessions(), lambda: cl.load_session("fake-1"),
                        lambda: cl.resume_session("fake-1"), lambda: cl.fork_session(),
                        lambda: cl.close_session(), lambda: cl.delete_session("fake-1"),
                        lambda: cl.set_title("fake-1", "x"), lambda: cl.session_options(),
                        lambda: cl.logout(), lambda: cl.auth_status()):
            with self.assertRaises(acp.AcpError):
                chemare()

    def test_autentificare(self):
        cl, _ = self.client(FAKE2_AUTH_FIRST="1")
        cl.initialize()
        with self.assertRaises(acp.AcpError) as ctx:
            cl.new_session([])
        self.assertIn("-32000", str(ctx.exception))
        with self.assertRaises(acp.AcpError) as ctx:
            cl.authenticate("term")  # terminal: nu se conduce prin canal
        self.assertIn("interactiv", str(ctx.exception))
        with self.assertRaises(acp.AcpError):
            cl.authenticate("necunoscut")
        cl.authenticate("cont")
        self.assertEqual(cl.auth_status()["state"], "signed_in")
        self.assertEqual(cl.new_session([]), "fake-1")
        cl.logout()
        self.assertEqual(cl.auth_status()["state"], "sign_in_required")

class SupervizorComplet(Baza):
    def test_invitaie_cu_model_config_si_flux(self):
        self.porneste(rol="executor", model="model-b",
                      config={"thought_level": "high"}, sarcina="lucrează")
        self.asteapta_status("agent2", ("activ",))
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        agent = acp.get_agent(self.c, self.sid, "agent2")
        self.assertEqual(agent["capabilitati"]["loadSession"], True)
        self.assertTrue(next(m for m in agent["modele"] if m["id"] == "model-b")["curent"])
        self.assertEqual([x["name"] for x in agent["comenzi_slash"]], ["compact", "plan"])
        self.assertEqual(agent["consum"]["used"], 45000)
        self.assertEqual(agent["titlu"], "Titlu din update")
        # consumul: raportat per agent; totalul de cost rămâne
        consum = acp.consum_sesiune(self.c, self.sid)
        self.assertEqual(consum["agenti"][0]["consum"]["used"], 45000)
        self.assertEqual(consum["total_cost"], [{"currency": "USD", "amount": 1.8}])
        # tool call structurat cu diff + locații
        tc = acp.list_tool_calls(self.c, self.sid, "agent2")
        self.assertEqual(tc[0]["content"][0]["type"], "diff")
        self.assertEqual(tc[0]["locations"][0]["line"], 3)
        self.assertEqual(tc[0]["status"], "completed")
        # gândurile sunt eveniment, nu mesaj
        evenimente = acp.list_events(self.c, self.sid, "agent2", limit=50)
        self.assertIn("gandire", [e["tip"] for e in evenimente])
        # slash prin comandă, cu așteptare
        r = acp.slash_agent(self.c, self.sid, "owner", "agent2", "compact", asteapta=15)
        self.assertEqual(r["status"], "procesata")
        self.asteapta_mesaj("compactat la cerere")
        with self.assertRaises(core.CanalError):
            acp.slash_agent(self.c, self.sid, "owner", "agent2", "inexistenta")
        # config + mod prin coadă, cu rezultat
        r = acp.config_agent(self.c, self.sid, "owner", "agent2", "model", "model-a",
                             asteapta=15)
        self.assertEqual(r["status"], "procesata")
        self.assertTrue(next(m for m in r["rezultat"]["modele"]
                             if m["id"] == "model-a")["curent"])
        r = acp.mode_agent(self.c, self.sid, "owner", "agent2", "plan", asteapta=15)
        self.assertEqual(r["rezultat"]["moduri_acp"]["currentModeId"], "plan")
        # sesiuni ACP: lista, bifurca, incarca (istoric ca eveniment), inchide, noua
        r = acp.session_op_agent(self.c, self.sid, "owner", "agent2", "lista", asteapta=15)
        self.assertEqual(len(r["rezultat"]["sesiuni"]), 1)
        r = acp.session_op_agent(self.c, self.sid, "owner", "agent2", "bifurca", asteapta=15)
        bifurcata = r["rezultat"]["acp_session_id"]
        self.assertNotEqual(bifurcata, "fake-1")
        r = acp.session_op_agent(self.c, self.sid, "owner", "agent2", "incarca",
                                 acp_session_id="fake-1", asteapta=15)
        self.assertGreater(r["rezultat"]["istoric_lungime"], 0)
        self.assertIn("istoric", [e["tip"] for e in
                                  acp.list_events(self.c, self.sid, "agent2", limit=50)])
        mapare = acp.list_acp_sessions(self.c, self.sid, "agent2")
        self.assertEqual({s["acp_session_id"] for s in mapare}, {"fake-1", bifurcata})
        self.assertTrue(next(s for s in mapare if s["acp_session_id"] == "fake-1")["activa"])
        r = acp.session_op_agent(self.c, self.sid, "owner", "agent2", "inchide", asteapta=15)
        self.assertEqual(r["status"], "procesata")
        r = acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="salut", asteapta=15)
        self.assertEqual(r["status"], "eroare")  # nicio sesiune activă: eroare clară, nu crash
        self.assertIn("nicio sesiune ACP activă", r["eroare"])
        r = acp.session_op_agent(self.c, self.sid, "owner", "agent2", "noua", asteapta=15)
        self.assertEqual(r["status"], "procesata")
        # oprire curată (session/close anunțat)
        acp.stop_agent(self.c, self.sid, "owner", "agent2")
        self.asteapta_status("agent2", ("oprit",))

    def test_elicitation_form_si_url(self):
        self.porneste()
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="ELICITARE_FORM")
        self.asteapta(lambda: acp.list_elicitations(self.c, self.sid), "elicitation form")
        el = acp.list_elicitations(self.c, self.sid)[0]
        self.assertEqual(el["mod"], "form")
        self.assertIn("nume", el["schema"]["properties"])
        with self.assertRaises(core.CanalError):
            acp.answer_elicitation(self.c, self.sid, "A", el["id"], "accept",
                                   continut={"nume": "X"})  # doar owner
        acp.answer_elicitation(self.c, self.sid, "owner", el["id"], "accept",
                               continut={"nume": "Mircea", "nivel": "mare"})
        self.asteapta_mesaj('elicitation: accept {"nume": "Mircea"')
        acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="ELICITARE_URL")
        self.asteapta(lambda: acp.list_elicitations(self.c, self.sid), "elicitation url")
        el = acp.list_elicitations(self.c, self.sid)[0]
        self.assertEqual(el["mod"], "url")
        acp.answer_elicitation(self.c, self.sid, "owner", el["id"], "accept")
        self.asteapta_mesaj("elicitation url: accept")
        self.asteapta(lambda: acp.list_elicitations(self.c, self.sid, doar_asteapta=False)
                      [0]["status"] == "completata", "elicitation completata")

    def aproba_permisiune(self):
        """Legea (18 dec 2026): fără deplin, owner-ul aprobă în chat fiecare operație."""
        self.asteapta(lambda: acp.list_permissions(self.c, self.sid), "permisiune")
        perm = acp.list_permissions(self.c, self.sid)[0]
        acp.decide_permission(self.c, self.sid, "owner", perm["id"], allow=True)

    def test_terminal_gestionat_si_garzi(self):
        # agent fără acces deplin (intreaba explicit; implicitul de invitare
        # de owner e deplin): fiecare terminal îi cere acordul owner-ului
        self.porneste(mod_permisiune="intreaba")
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="TERMINAL")
        self.aproba_permisiune()
        self.asteapta_mesaj("terminal ok: salut din terminal exit=0")
        terminale = acp.list_terminals(self.c, self.sid, "agent2")
        self.assertEqual(terminale[0]["status"], "eliberat")
        # jurnalul de rulări a văzut terminalul (poarta serială)
        rulari = core.list_runs(self.c, self.sid)
        self.assertTrue(any(r["nume"] == "acp-terminal" and r["exit"] == 0 for r in rulari))
        # mediu periculos refuzat de canal FĂRĂ acord: validarea env e înaintea porții
        acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="TERMINAL_ENV")
        self.asteapta_mesaj("terminal env:")
        self.asteapta_mesaj("LD_PRELOAD")
        # ireversibilul la fel: owner-ul decide — și refuză
        acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="TERMINAL_PERICULOS")
        self.asteapta(lambda: acp.list_permissions(self.c, self.sid), "permisiune terminal")
        perm = acp.list_permissions(self.c, self.sid)[0]
        self.assertIn("git push", perm["titlu"])
        acp.decide_permission(self.c, self.sid, "owner", perm["id"], allow=False)
        self.asteapta_mesaj("terminal periculos:")

    def test_autentificare_prin_supervizor(self):
        os.environ["FAKE2_AUTH_FIRST"] = "1"
        self.porneste()
        self.asteapta_status("agent2", ("autentificare_necesara",))
        self.asteapta_mesaj("cere autentificare")
        with self.assertRaises(core.CanalError):
            acp.auth_agent(self.c, self.sid, "A", "agent2", "cont")  # doar owner
        r = acp.auth_agent(self.c, self.sid, "owner", "agent2", "cont", asteapta=15)
        self.assertEqual(r["status"], "procesata")
        self.asteapta_status("agent2", ("activ",))
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        r = acp.auth_status_agent(self.c, self.sid, "owner", "agent2", asteapta=15)
        self.assertEqual(r["rezultat"]["stare_autentificare"]["state"], "signed_in")
        r = acp.logout_agent(self.c, self.sid, "owner", "agent2", asteapta=15)
        self.assertEqual(r["status"], "procesata")

    def test_sondare_presetare_modele(self):
        sonda = acp.probe_preset(self.c, comanda=[sys.executable, self.fake], cwd=self.dir)
        self.assertEqual([m["id"] for m in sonda["modele"]], ["model-a", "model-b"])
        self.assertEqual(sonda["agent_info"]["name"], "fake-complet")
        presetari = acp.list_presets(self.c)
        self.assertEqual({p["nume"] for p in presetari},
                         {"claude", "opencode", "codex", "antigravity", "zcode"})
        self.assertTrue(all("instalat" in p and "sonda" in p for p in presetari))


class ApiLocal(Baza):
    def cere(self, method, path, body=None, query=None):
        return api.handle(self.c, method, path, query or {}, body or {})

    def test_meta_sesiuni_canal_tablou(self):
        cod, r = self.cere("GET", "/api/v1/sanatate")
        self.assertEqual((cod, r["versiune_api"]), (200, 1))
        cod, r = self.cere("GET", "/api/v1/capabilitati")
        self.assertIn("complet", r["nivele_brainstorm"])
        self.assertIn("claude", [p["nume"] for p in r["presetari_acp"]])
        cod, r = self.cere("POST", "/api/v1/sesiuni", {"nume": "Din API", "scop": "test"})
        self.assertEqual(cod, 201)
        sid2 = r["id"]
        cod, r = self.cere("GET", f"/api/v1/sesiuni/{sid2}")
        self.assertEqual(r["session"]["name"], "Din API")
        cod, r = self.cere("POST", f"/api/v1/sesiuni/{sid2}/mesaje",
                           {"de": "owner", "text": "salut API", "tip": "info"})
        self.assertEqual(cod, 201)
        cod, r = self.cere("POST", f"/api/v1/sesiuni/{sid2}/mesaje/1/ack",
                           {"de": "owner", "nota": "văzut"})
        self.assertEqual(cod, 201)
        cod, r = self.cere("GET", f"/api/v1/sesiuni/{sid2}/mesaje")
        self.assertEqual(r[0]["text"], "salut API")
        # tablou + rezervări cu gărzi
        self.cere("POST", f"/api/v1/sesiuni/{self.sid}/tablou/sarcini",
                  {"de": "owner", "task": "T1", "titlu": "Sarcina 1", "pista": "A"})
        cod, r = self.cere("GET", f"/api/v1/sesiuni/{self.sid}/tablou")
        self.assertEqual(r["tasks"][0]["task"], "T1")
        cod, r = self.cere("POST", f"/api/v1/sesiuni/{self.sid}/rezervari",
                           {"de": "A", "cai": ["lib/x.py"], "scop": "test"})
        self.assertEqual(r["rezervate"], 1)
        with self.assertRaises(core.CanalError):
            self.cere("POST", f"/api/v1/sesiuni/{self.sid}/rezervari",
                      {"de": "owner", "cai": ["lib/x.py"]})
        # rută necunoscută
        with self.assertRaises(api._RutaNecunoscuta):
            self.cere("GET", "/api/v1/nu-exista")

    def test_brainstorm_planuri_memorie(self):
        s = f"/api/v1/sesiuni/{self.sid}"
        cod, bs = self.cere("POST", s + "/brainstorming",
                            {"de": "owner", "titlu": "Decizie API", "prag": "mare"})
        bid = bs["id"]
        self.cere("POST", f"{s}/brainstorming/{bid}/faza", {"de": "owner", "la": "generare"})
        self.cere("POST", f"{s}/brainstorming/{bid}/propuneri",
                  {"de": "A", "text": "propunerea lui A", "dovada": "date"})
        cod, stare = self.cere("GET", f"{s}/brainstorming/{bid}", query={"pentru": "owner"})
        # sigilată pentru alții, vizibilă autorului
        self.assertIn("sigilat", stare["itemi"][0]["text"])
        # prin API nu te poți da drept autor ca să citești propunerea sigilată
        with self.assertRaises(core.CanalError):
            self.cere("GET", f"{s}/brainstorming/{bid}", query={"pentru": "A"})
        stare_a = {"itemi": stare["itemi"]}
        for faza in ("cartografiere", "atac"):
            self.cere("POST", f"{s}/brainstorming/{bid}/faza", {"de": "owner", "la": faza})
        item = stare_a["itemi"][0]["id"]
        self.cere("POST", f"{s}/brainstorming/{bid}/contraargumente",
                  {"de": "owner", "tinta": item, "text": "dar costul?", "dovada": "buget"})
        for faza in ("polenizare", "sinteza"):
            self.cere("POST", f"{s}/brainstorming/{bid}/faza", {"de": "owner", "la": faza})
        self.cere("POST", f"{s}/brainstorming/{bid}/minoritate",
                  {"de": "A", "text": "rămân sceptic", "dovada": "teste verzi"})
        cod, r = self.cere("POST", f"{s}/brainstorming/{bid}/decide",
                           {"de": "owner", "decizie": "mergem înainte", "motiv": "dovezi"})
        self.assertEqual(r["rapoarte_minoritare"], 1)
    def test_acp_prin_api_si_stare(self):
        s = f"/api/v1/sesiuni/{self.sid}"
        cod, presetari = self.cere("GET", "/api/v1/acp/presetari")
        self.assertIn("antigravity", [p["nume"] for p in presetari])
        with self.assertRaises(core.CanalError):
            self.cere("POST", "/api/v1/acp/presetari/sondeaza",
                      {"de": "A", "comanda": [sys.executable, self.fake]})
        cod, r = self.cere("POST", "/api/v1/acp/presetari/sondeaza",
                           {"de": "owner", "comanda": [sys.executable, self.fake],
                            "cwd": self.dir})
        self.assertEqual([m["id"] for m in r["sonda"]["modele"]], ["model-a", "model-b"])
        cod, agent = self.cere("POST", s + "/acp/agenti",
                               {"de": "owner", "pe": "api-agent",
                                "comanda": [sys.executable, self.fake], "tip": "executor",
                                "model": "model-b", "buget": "50000 tokeni", "cwd": self.dir})
        self.assertEqual(cod, 201)
        self.addCleanup(self._opreste, "api-agent")
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        cod, agent = self.cere("GET", s + "/acp/agenti/api-agent")
        self.assertEqual(agent["status"], "activ")
        self.assertTrue(agent["modele"][1]["curent"])
        self.assertIn("tool_calls", agent)
        cod, r = self.cere("POST", s + "/acp/agenti/api-agent/config",
                           {"de": "owner", "config_id": "model", "valoare": "model-a",
                            "asteapta": 15})
        self.assertEqual((cod, r["status"]), (200, "procesata"))
        cod, r = self.cere("POST", s + "/acp/agenti/api-agent/prompt",
                           {"de": "owner", "text": "salut din API"})
        self.assertEqual(cod, 202)
        cod, r = self.cere("GET", f"{s}/acp/comenzi/{r['comanda_id']}")
        self.assertIn(r["status"], ("asteapta", "in_lucru", "procesata"))
        cod, consum = self.cere("GET", s + "/consum")
        cod, stare = self.cere("GET", s + "/stare")
        for cheie in ("session", "participants", "messages", "tasks", "acp_agents",
                      "permisiuni_in_asteptare", "elicitari_in_asteptare",
                      "brainstorming", "consum", "counts", "version"):
            self.assertIn(cheie, stare)
        cod, doctor_r = self.cere("GET", s + "/doctor", query={"de": "owner"})
        self.assertIn("randuri", doctor_r)
        cod, r = self.cere("POST", s + "/acp/agenti/api-agent/opreste", {"de": "owner"})
        self.asteapta_status("api-agent", ("oprit",))


class ServerHttp(Baza):
    def test_http_panou_api_sse_origin(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        server.Handler.port = port
        fir = threading.Thread(target=httpd.serve_forever, daemon=True)
        fir.start()
        self.addCleanup(httpd.shutdown)

        def cere(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request(method, path,
                         body=json.dumps(body) if body is not None else None,
                         headers={"Content-Type": "application/json", **(headers or {})})
            resp = conn.getresponse()
            date = resp.read()
            conn.close()
            return resp.status, resp.getheaders(), date

        cod, _, date = cere("GET", "/")
        self.assertEqual(cod, 200)
        self.assertIn(b"<html", date.lower())
        cod, _, date = cere("GET", "/api/v1/sanatate")
        self.assertEqual(json.loads(date)["ok"], True)
        cod, _, date = cere("GET", f"/api/state?s={self.sid}&t=0")
        stare = json.loads(date)
        self.assertIn("acp_agents", stare)  # extins, câmpurile vechi rămân
        self.assertIn("messages", stare)
        cod, _, date = cere("POST", f"/api/v1/sesiuni/{self.sid}/mesaje",
                            {"de": "owner", "text": "prin HTTP"})
        self.assertEqual(cod, 201)
        # origin Tauri acceptat cu CORS; origin străin refuzat
        cod, headere, _ = cere("GET", "/api/v1/sanatate",
                               headers={"Origin": "tauri://localhost"})
        self.assertEqual(cod, 200)
        self.assertIn(("Access-Control-Allow-Origin", "tauri://localhost"), headere)
        cod, _, _ = cere("GET", "/api/v1/sanatate",
                         headers={"Origin": "https://rau.example"})
        self.assertEqual(cod, 403)
        # SSE: primul eveniment e instantaneul complet
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", f"/api/v1/evenimente?s={self.sid}")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        linie = resp.readline()
        self.assertEqual(linie.strip(), b"event: state")
        date = resp.readline()
        self.assertTrue(date.startswith(b"data: "))
        instantaneu = json.loads(date[6:])
        self.assertIn("acp_agents", instantaneu)
        conn.close()


class CliSiMcp(Baza):
    def canal(self, *args, env=None):
        e = dict(os.environ, CANAL_DATA=TMP, **(env or {}))
        e.pop("CANAL_DB", None)
        return subprocess.run([sys.executable, os.path.join(ROOT, "canal"), *args],
                              capture_output=True, text=True, env=e, timeout=60)

    def test_cli_acp_extins(self):
        r = self.canal("sesiune", "nou", "acp2-cli", "--scop", "test")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.canal("acp", "sondeaza", "--sesiune", "acp2-cli", "--de", "owner",
                       "--comanda", f"{sys.executable} {self.fake}", "--cwd", self.dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("model-b", r.stdout)
        r = self.canal("agent", "adauga", "--sesiune", "acp2-cli", "--de", "owner",
                       "--pe", "cli2", "--via", "acp",
                       "--cwd", self.dir, "--model", "model-b",
                       "--comanda", f"{sys.executable} {self.fake}")
        self.assertEqual(r.returncode, 0, r.stderr)
        termen = time.time() + 20
        lista = ""
        while time.time() < termen:
            lista = self.canal("acp", "lista", "--sesiune", "acp2-cli").stdout
            if "cli2" in lista and "activ" in lista and "Model B" in lista:
                break
            time.sleep(0.3)
        self.assertIn("Model B", lista)
        r = self.canal("acp", "modele", "--sesiune", "acp2-cli", "--de", "owner",
                       "--pe", "cli2")
        self.assertIn("* model-b", r.stdout)
        r = self.canal("acp", "comenzi", "--sesiune", "acp2-cli", "--de", "owner",
                       "--pe", "cli2")
        self.assertIn("/compact", r.stdout)
        r = self.canal("acp", "config", "--sesiune", "acp2-cli", "--de", "owner",
                       "--pe", "cli2", "--config-id", "model", "--valoare", "model-a",
                       "--asteapta", "15")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("model-a", r.stdout)
        r = self.canal("acp", "consum", "--sesiune", "acp2-cli")
        self.assertIn('"used": 45000', r.stdout)
        r = self.canal("acp", "sesiuni", "--sesiune", "acp2-cli", "--de", "owner",
                       "--pe", "cli2", "--lista-acp", "--asteapta", "15")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.canal("acp", "opreste", "--sesiune", "acp2-cli", "--de", "owner",
                       "--pe", "cli2")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_mcp_acp_extins(self):
        # pornit de A: controlul prin MCP e al proprietarului, nu al owner-ului
        os.environ["FAKE_ACP_MODE"] = "normal"
        self.addCleanup(os.environ.pop, "FAKE_ACP_MODE", None)
        # comandă custom doar owner (B-C1); proprietatea lui A se setează după,
        # ca la pornirea din presetare
        acp.start_agent(self.c, self.sid, "owner", "mcp2",
                        comanda=[sys.executable, self.fake], cwd=self.dir)
        self.c.execute("UPDATE acp_agents SET pornit_de='A' WHERE session=? AND handle='mcp2'",
                       (self.sid,))
        self.c.commit()
        self.addCleanup(self._opreste, "mcp2")
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        r = mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A", "actiune": "modele", "pe": "mcp2"})
        self.assertEqual([m["id"] for m in r["modele"]], ["model-a", "model-b"])
        r = mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A",
                                  "actiune": "config", "pe": "mcp2", "config_id": "model",
                                  "valoare": "model-b", "asteapta": 15})
        self.assertEqual(r["status"], "procesata")
        r = mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A",
                                  "actiune": "sesiune", "pe": "mcp2", "operatie": "lista",
                                  "asteapta": 15})
        self.assertEqual(len(r["rezultat"]["sesiuni"]), 1)
        r = mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A", "actiune": "consum"})
        self.assertIn("agenti", r)


class TipareExistente(Baza):
    """Tipare din aplicațiile ACP existente, adaptate canalului."""

    def test_moduri_permisiune_impuse(self):
        # legea permisiunilor (owner, 18 dec 2026): două stări —
        # deplin = lege (allow la orice, chiar ireversibil); altfel totul la owner
        def decizie(handle, kind, titlu="unealtă"):
            return acp.evaluate_permission(
                self.c, self.sid, handle,
                {"toolCall": {"title": titlu, "kind": kind}})[0]
        for handle, mod in (("p-vechi-plan", "plan"), ("p-vechi-auto", "auto"),
                            ("p-intreaba", "intreaba"), ("p-deplin", "deplin")):
            acp.start_agent(self.c, self.sid, "owner", handle,
                            comanda=[sys.executable, self.fake], cwd=self.dir,
                            spawn=False, mod_permisiune=mod)
        # valorile vechi («plan», «auto») se tratează «intreaba»
        for handle in ("p-vechi-plan", "p-vechi-auto", "p-intreaba"):
            self.assertEqual(acp.mod_permisiune_agent(self.c, self.sid, handle), "intreaba")
            self.assertEqual(decizie(handle, "read"), "ask")
            self.assertEqual(decizie(handle, "edit"), "ask")
            self.assertEqual(decizie(handle, "execute"), "ask")
        # deplin: lege, fără excepții
        self.assertEqual(decizie("p-deplin", "read"), "allow")
        self.assertEqual(decizie("p-deplin", "edit"), "allow")
        self.assertEqual(decizie("p-deplin", "execute", "git push origin master"), "allow")
        # o valoare necunoscută de mod se normalizează la «intreaba» (fail-safe)
        acp.start_agent(self.c, self.sid, "owner", "p-rau",
                        comanda=[sys.executable, self.fake], cwd=self.dir,
                        spawn=False, mod_permisiune="totul")
        self.assertEqual(acp.mod_permisiune_agent(self.c, self.sid, "p-rau"), "intreaba")

    def test_quota_relay_detectie_si_transfer(self):
        self.assertTrue(acp.is_quota_error("Rate limit exceeded (429)"))
        self.assertTrue(acp.is_quota_error("usage limit reached"))
        self.assertFalse(acp.is_quota_error("fișier negăsit"))
        self.porneste()
        self.asteapta_mesaj("răspuns: ")  # răspunsul agentului în chat (fără stări de proces)
        r = acp.prompt_agent(self.c, self.sid, "owner", "agent2", text="COTA",
                             asteapta=15)
        self.assertEqual(r["status"], "eroare")
        self.asteapta_mesaj("a lovit limita furnizorului")
        self.asteapta_mesaj("Quota relay")
        # transferul e decis de owner: contextul canalului merge la agentul nou
        r = acp.transfer_agent(self.c, self.sid, "owner", "agent2", "agent3",
                               comanda=[sys.executable, self.fake])
        self.addCleanup(self._opreste, "agent3")
        self.assertEqual(r["mod_transfer"], "invitare")
        self.asteapta_mesaj("Transfer de context")
        self.asteapta(lambda: (acp.get_agent(self.c, self.sid, "agent3") or {})
                      .get("status") == "activ", "agent3 activ")
        context = acp.build_transfer_context(self.c, self.sid, "agent2")
        self.assertIn("Predare de context", context)
        self.assertIn("Ultimele", context)
        with self.assertRaises(core.CanalError):
            acp.transfer_agent(self.c, self.sid, "owner", "agent2", "agent2")

if __name__ == "__main__":
    unittest.main()
    def test_lansatoare_si_capabilitati(self):
        lansatoare = {l["binar"]: l for l in acp.detect_launchers()}
        self.assertIn("agy", lansatoare)
        self.assertEqual(lansatoare["agy"]["preset"], "antigravity")
        cod, r = api.handle(self.c, "GET", "/api/v1/acp/lansatoare", {}, {})
        self.assertIn("lansatoare", r)
        self.assertIn("skill_uri_locale", r)
        cod, cap = api.handle(self.c, "GET", "/api/v1/capabilitati", {}, {})
        self.assertEqual(cap["moduri_permisiune_acp"], ["intreaba", "deplin"])


if __name__ == "__main__":
    unittest.main()
