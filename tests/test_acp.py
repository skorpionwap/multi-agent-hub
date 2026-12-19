"""Teste pentru clientul ACP (lib/canal_acp.py) și permisiunile aplicate.

Agentul ACP e fals, scriptat (subproces Python care vorbește protocolul v1 pe stdio):
nu se rulează agenți reali și nu se consumă abonamentele owner-ului.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
TMP = tempfile.mkdtemp(prefix="canal-acp-")
atexit.register(shutil.rmtree, TMP, True)
os.environ["CANAL_DATA"] = TMP
import canal_core as core  # noqa: E402
core.DATA = TMP
import canal_acp as acp  # noqa: E402
import canal_gandire as g  # noqa: E402
import canal_mcp as mcp  # noqa: E402

FAKE_AGENT = r'''
import json, os, sys
MODE = os.environ.get("FAKE_ACP_MODE", "normal")
def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
def update(upd):
    send({"jsonrpc": "2.0", "method": "session/update",
          "params": {"sessionId": "fake-1", "update": upd}})
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        assert params["protocolVersion"] == 1, params
        # clientul declară ce implementează: terminal gestionat + elicitation form/url
        assert params["clientCapabilities"]["terminal"] is True
        assert params["clientCapabilities"]["elicitation"] == {"form": {}, "url": {}}
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": 1, "agentCapabilities": {"loadSession": False},
            "agentInfo": {"name": "fake-acp", "version": "0.1"}, "authMethods": []}})
    elif method == "session/new":
        assert os.path.isabs(params["cwd"])
        names = [s["name"] for s in params.get("mcpServers") or []]
        assert "canal" in names, names  # serverul MCP al canalului e injectat
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "fake-1"}})
    elif method == "session/prompt":
        text = "".join(b.get("text", "") for b in params["prompt"])
        if MODE == "cancel":
            update({"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "lucrez…"}})
            for line2 in sys.stdin:  # așteaptă session/cancel
                m2 = json.loads(line2)
                if m2.get("method") == "session/cancel":
                    break
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "cancelled"}})
            continue
        update({"sessionUpdate": "plan", "entries": [
            {"content": "pasul 1", "status": "in_progress", "priority": "high"}]})
        update({"sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Am primit: " + text[:40]}})
        if MODE in ("normal", "ask", "refuz"):
            titlu = "git push origin master" if MODE == "ask" else "editează lib/x.py"
            kind = "execute" if MODE == "ask" else "edit"
            update({"sessionUpdate": "tool_call", "toolCallId": "t1", "title": titlu,
                    "kind": kind, "status": "pending",
                    "locations": [{"path": os.path.join(params.get("cwd") or os.getcwd(), "lib/x.py")}]})
            send({"jsonrpc": "2.0", "id": "perm-1", "method": "session/request_permission",
                  "params": {"sessionId": "fake-1",
                             "toolCall": {"toolCallId": "t1", "title": titlu, "kind": kind,
                                          "locations": [{"path": os.path.join(os.getcwd(), "lib/x.py")}]},
                             "options": [
                                 {"optionId": "allow", "name": "Allow once", "kind": "allow_once"},
                                 {"optionId": "allow-always", "name": "Always", "kind": "allow_always"},
                                 {"optionId": "reject", "name": "Reject", "kind": "reject_once"}]}})
            resp = json.loads(sys.stdin.readline())
            outcome = (resp.get("result") or {}).get("outcome") or {}
            update({"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f" [permisiune: {outcome.get('optionId')}]"}})
        if MODE == "fs":
            send({"jsonrpc": "2.0", "id": "fs-1", "method": "fs/read_text_file",
                  "params": {"sessionId": "fake-1", "path": os.path.join(os.getcwd(), "citit.txt")}})
            resp = json.loads(sys.stdin.readline())
            continut = (resp.get("result") or {}).get("content", "")
            send({"jsonrpc": "2.0", "id": "fs-2", "method": "fs/write_text_file",
                  "params": {"sessionId": "fake-1", "path": os.path.join(os.getcwd(), "scris.txt"),
                             "content": "copie: " + continut}})
            resp = json.loads(sys.stdin.readline())
            update({"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "fs ok: " + continut.strip()}})
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
'''


class Baza(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="canal-acp-ws-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.makedirs(os.path.join(self.dir, "lib"), exist_ok=True)
        self.fake = os.path.join(self.dir, "fake_acp.py")
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write(FAKE_AGENT)
        self.db_path = os.path.join(TMP, f"t{time.time_ns()}.db")
        os.environ["CANAL_DB"] = self.db_path
        self.addCleanup(os.environ.pop, "CANAL_DB", None)
        self.c = core.connect(self.db_path)
        self.sid = core.new_session(self.c, "ACP", "scop", project_dir=self.dir)
        for h in ("A", "B"):
            core.join(self.c, self.sid, h)

    def tearDown(self):
        self.c.close()

    def client(self, mode="normal", **kw):
        env = dict(os.environ, FAKE_ACP_MODE=mode)
        updates = []
        kw.setdefault("on_elicitation", lambda p, rid: {"action": "cancel"})
        kw.setdefault("on_terminal", lambda m, p: {})
        cl = acp.AcpClient([sys.executable, self.fake], self.dir, env=env,
                           on_update=lambda p: updates.append(p.get("update") or {}), **kw)
        cl.start()
        self.addCleanup(cl.close)
        return cl, updates


class Protocol(Baza):
    def test_handshake_sesiune_prompt_update(self):
        cl, updates = self.client(on_permission=lambda p: acp.choose_option(p["options"], True))
        init = cl.initialize()
        self.assertEqual(init["protocolVersion"], 1)
        self.assertEqual(cl.agent_info["name"], "fake-acp")
        self.assertEqual(cl.new_session([acp.canal_mcp_server(self.sid, "A")]), "fake-1")
        stop = cl.prompt("salut agent")
        self.assertEqual(stop, "end_turn")
        feluri = [u["sessionUpdate"] for u in updates]
        self.assertIn("plan", feluri)
        self.assertIn("tool_call", feluri)
        text = "".join((u.get("content") or {}).get("text", "") for u in updates
                       if u["sessionUpdate"] == "agent_message_chunk")
        self.assertIn("Am primit: salut agent", text)
        self.assertIn("[permisiune: allow]", text)  # allow_once, niciodată allow_always

    def test_permisiune_refuzata(self):
        cl, updates = self.client(on_permission=lambda p: acp.choose_option(p["options"], False))
        cl.initialize()
        cl.new_session([acp.canal_mcp_server(self.sid, "A")])
        cl.prompt("x")
        text = "".join((u.get("content") or {}).get("text", "") for u in updates
                       if u["sessionUpdate"] == "agent_message_chunk")
        self.assertIn("[permisiune: reject]", text)

    def test_cancel(self):
        cl, _ = self.client(mode="cancel")
        cl.initialize()
        cl.new_session([acp.canal_mcp_server(self.sid, "A")])
        rezultat = {}
        t = threading.Thread(target=lambda: rezultat.update(stop=cl.prompt("lung", timeout=10)))
        t.start()
        time.sleep(0.5)
        cl.cancel()
        t.join(timeout=10)
        self.assertEqual(rezultat.get("stop"), "cancelled")

    def test_binar_lipsa_eroare_clara(self):
        cl = acp.AcpClient(["binar-care-nu-exista-acp"], self.dir)
        with self.assertRaises(acp.AcpError) as ctx:
            cl.start()
        self.assertIn("nu e în PATH", str(ctx.exception))

    def test_fs_citire_scriere(self):
        # agentul are acces deplin (acordat de owner): fs/* trece fără întrebări
        acp.ensure_schema(self.c)
        self.c.execute(
            "INSERT INTO acp_agents(session,handle,mod_permisiune,ts,actualizat) "
            "VALUES(?,?,'deplin',?,?)", (self.sid, "A", core.now(), core.now()))
        with open(os.path.join(self.dir, "citit.txt"), "w", encoding="utf-8") as f:
            f.write("continut de proba\n")
        sup = acp.Supervisor.__new__(acp.Supervisor)
        sup.sid, sup.handle, sup.cwd = self.sid, "A", self.dir
        sup._local = threading.local()
        cl, updates = self.client(mode="fs", on_fs_read=sup._fs_read, on_fs_write=sup._fs_write)
        cl.initialize()
        cl.new_session([acp.canal_mcp_server(self.sid, "A")])
        cl.prompt("citeste si scrie")
        with open(os.path.join(self.dir, "scris.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "copie: continut de proba\n")

    def test_fs_in_afara_workspace_refuzat(self):
        sup = acp.Supervisor.__new__(acp.Supervisor)
        sup.sid, sup.handle, sup.cwd, sup.c = self.sid, "A", self.dir, self.c
        with self.assertRaises(acp.AcpError):
            sup._fs_read({"path": "/etc/passwd"})


class Presetari(Baza):
    def test_presetari_cunoscute(self):
        # gemini a fost scos din presetări — e înlocuit de antigravity (decizie owner)
        self.assertEqual(acp.preset_command("antigravity"),
                         ["agy", "acp", "--process-per-session"])
        with self.assertRaises(core.CanalError):
            acp.preset_command("gemini")
        self.assertEqual(acp.preset_command("opencode"), ["opencode", "acp"])
        self.assertIn("@agentclientprotocol/claude-agent-acp", acp.preset_command("claude"))
        self.assertIn("@agentclientprotocol/codex-acp", acp.preset_command("codex"))
        self.assertEqual(acp.preset_command("custom", "python3 agent.py --acp"),
                         ["python3", "agent.py", "--acp"])
        # Antigravity: ACP nativ oficial (agy acp, din v1.5.0), alias agy
        self.assertEqual(acp.preset_command("antigravity"),
                         ["agy", "acp", "--process-per-session"])
        self.assertEqual(acp.preset_command("agy"), acp.preset_command("antigravity"))
        self.assertEqual(acp.canonical_preset("AGY"), "antigravity")
        # ZCode: punte terță neoficială implicit, alternativa prin --comanda
        self.assertEqual(acp.preset_command("zcode"), ["zcode-agent", "acp"])
        self.assertIn("neoficială", acp.PRESETS["zcode"]["descriere"])
        self.assertEqual(acp.preset_command("zcode", "zcode-acp-server"),
                         ["zcode-acp-server"])
        with self.assertRaises(core.CanalError):
            acp.preset_command("necunoscut")

    def test_presetari_binar_lipsa_eroare_clara(self):
        # binar absent din PATH -> eroare clară înainte de contract, pentru ambele presetări noi
        import unittest.mock as mock
        for preset, binar in (("antigravity", "agy"), ("agy", "agy"),
                              ("zcode", "zcode-agent")):
            with mock.patch.object(acp.shutil, "which", return_value=None):
                with self.assertRaises(acp.AcpError) as ctx:
                    acp.start_agent(self.c, self.sid, "owner", f"lipsa-{preset}",
                                    preset=preset, spawn=False)
            self.assertIn(binar, str(ctx.exception))
            self.assertIn("nu e în PATH", str(ctx.exception))


class Politici(Baza):
    """Legea permisiunilor (owner, 18 dec 2026): doar două stări —
    «deplin» = lege (allow la orice); altfel owner-ul decide totul (ask)."""

    def perm(self, kind, titlu, cai=None):
        return {"toolCall": {"kind": kind, "title": titlu,
                             "locations": [{"path": p} for p in (cai or [])]}}

    def seteaza_mod(self, mod, handle="A"):
        acp.ensure_schema(self.c)
        self.c.execute(
            "INSERT INTO acp_agents(session,handle,mod_permisiune,ts,actualizat) VALUES(?,?,?,?,?)",
            (self.sid, handle, mod, core.now(), core.now()))

    def test_deplin_e_lege_allow_la_tot(self):
        self.seteaza_mod("deplin")
        cazuri = [("edit", "editează x.py", [os.path.join(self.dir, "lib/x.py")]),
                  ("execute", "git push origin master", None),          # ireversibil
                  ("other", "canal_board", None),                       # tip necunoscut
                  ("fetch", "deschide https://exemplu.ro", None),       # rețea
                  ("switch_mode", "schimbă modul", None)]
        for kind, titlu, cai in cazuri:
            decizie, _ = acp.evaluate_permission(self.c, self.sid, "A", self.perm(kind, titlu, cai))
            self.assertEqual(decizie, "allow", titlu)

    def test_fara_deplin_totul_la_owner(self):
        for kind, titlu, cai in [("read", "citește x.py", [os.path.join(self.dir, "lib/x.py")]),
                                 ("edit", "editează x.py", [os.path.join(self.dir, "lib/x.py")]),
                                 ("execute", "git push origin master", None),
                                 ("other", "unealtă necunoscută", None)]:
            decizie, motiv = acp.evaluate_permission(self.c, self.sid, "A", self.perm(kind, titlu, cai))
            self.assertEqual(decizie, "ask", titlu)
            self.assertIn("deplin", motiv)

    def test_deplin_se_acorda_si_se_retrage_doar_de_owner(self):
        self.seteaza_mod("intreaba")
        # nu-owner nu poate acorda
        with self.assertRaises(core.CanalError):
            acp.seteaza_mod_permisiune(self.c, self.sid, "B", "A", "deplin")
        # owner-ul acordă: efect imediat asupra deciziei
        r = acp.seteaza_mod_permisiune(self.c, self.sid, "owner", "A", "deplin")
        self.assertEqual(r["mod_permisiune"], "deplin")
        decizie, _ = acp.evaluate_permission(
            self.c, self.sid, "A", self.perm("execute", "git push origin master"))
        self.assertEqual(decizie, "allow")
        # owner-ul retrage: la fel de imediat
        r = acp.seteaza_mod_permisiune(self.c, self.sid, "owner", "A", "intreaba")
        self.assertEqual(r["mod_permisiune"], "intreaba")
        decizie, _ = acp.evaluate_permission(
            self.c, self.sid, "A", self.perm("edit", "editează x.py"))
        self.assertEqual(decizie, "ask")


class GarziAplicat(Baza):
    def test_brainstorming_nu_e_cross_sesiune(self):
        bs = g.open_brainstorm(self.c, self.sid, "owner", "Decizie")
        alta = core.new_session(self.c, "Alta", "scop")
        with self.assertRaises(core.CanalError):
            g.brainstorm_state(self.c, bs["id"], sid=alta)
        core.join(self.c, alta, "A")
        with self.assertRaises(core.CanalError):
            mcp.tool_brainstorm(self.c, {"sesiune": alta, "handle": "A",
                                         "actiune": "stare", "id": bs["id"]})


class McpAcp(Baza):
    def test_lista_si_garzi(self):
        r = mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A", "actiune": "lista"})
        self.assertIn("claude", [p["nume"] for p in r["presetari"]])
        with self.assertRaises(core.CanalError):
            mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A", "actiune": "porneste",
                                  "pe": "owner", "preset": "gemini"})

    def test_deplin_doar_owner(self):
        # accesul deplin prin MCP: doar owner-ul îl acordă; un agent nu-și ridică permisiunile
        with self.assertRaises(core.CanalError) as ctx:
            mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A", "actiune": "porneste",
                                  "pe": "nou", "comanda": f"{sys.executable} {self.fake}",
                                  "mod_permisiune": "deplin"})
        self.assertIn("deplin", str(ctx.exception))

    def test_porneste_prin_mcp(self):
        os.environ["FAKE_ACP_MODE"] = "normal"
        self.addCleanup(os.environ.pop, "FAKE_ACP_MODE", None)
        # comandă custom prin MCP: doar owner-ul (B-C1) — agentul cu încredere
        # minimă nu mai pornește execuție arbitrară
        with self.assertRaises(core.CanalError):
            mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "A", "actiune": "porneste",
                                  "pe": "mcp-agent",
                                  "comanda": f"{sys.executable} {self.fake}"})
        # nici owner-ul nu pornește prin MCP (identitate declarativă): comanda
        # custom rămâne pe CLI/UI/API, unde owner-ul e omul local
        with self.assertRaises(core.CanalError):
            mcp.tool_acp(self.c, {"sesiune": self.sid, "handle": "owner", "actiune": "porneste",
                                  "pe": "mcp-agent",
                                  "comanda": f"{sys.executable} {self.fake}"})
        r = acp.start_agent(self.c, self.sid, "owner", "mcp-agent",
                            rol="recenzează", comanda=[sys.executable, self.fake], cwd=self.dir)
        self.assertEqual(r["handle"], "mcp-agent")
        self.addCleanup(lambda: acp.stop_agent(core.connect(self.db_path), self.sid, "owner", "mcp-agent"))
        termen = time.time() + 15
        while time.time() < termen:
            if acp.get_agent(self.c, self.sid, "mcp-agent")["status"] == "activ":
                break
            time.sleep(0.2)
        self.assertEqual(acp.get_agent(self.c, self.sid, "mcp-agent")["status"], "activ")


class CliAcp(Baza):
    def canal(self, *args, env=None):
        e = dict(os.environ, CANAL_DATA=TMP, **(env or {}))
        e.pop("CANAL_DB", None)
        return subprocess.run([sys.executable, os.path.join(ROOT, "canal"), *args],
                              capture_output=True, text=True, env=e, timeout=30)

    def test_cli_presetari_si_flux(self):
        r = self.canal("acp", "presetari")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude", r.stdout)
        self.assertIn("antigravity", r.stdout)
        self.assertIn("agy acp --process-per-session", r.stdout)
        self.assertIn("zcode-agent acp", r.stdout)
        self.assertNotIn("gemini", r.stdout)  # scos din presetări (decizie owner)
        # baza CLI-ului e TMP/canal.db, alta decât baza de test: creăm sesiunea acolo prin CLI
        r = self.canal("sesiune", "nou", "acp-cli", "--scop", "test")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.canal("agent", "adauga", "--sesiune", "acp-cli", "--de", "owner",
                       "--pe", "cli-agent", "--via", "acp", "--rol", "recenzează",
                       "--cwd", self.dir,
                       "--comanda", f"{sys.executable} {self.fake}",
                       env={"FAKE_ACP_MODE": "normal"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("agent ACP cli-agent pornit", r.stdout)
        termen = time.time() + 15
        lista = ""
        while time.time() < termen:
            lista = self.canal("acp", "lista", "--sesiune", "acp-cli").stdout
            if "cli-agent" in lista and "activ" in lista:
                break
            time.sleep(0.3)
        self.assertIn("activ", lista)
        r = self.canal("acp", "opreste", "--sesiune", "acp-cli", "--de", "owner", "--pe", "cli-agent")
        self.assertEqual(r.returncode, 0, r.stderr)


class RutareMentiuni(Baza):
    """Chatul comun: `@handle` e adresare, nu trigger. Trezirea vine din
    canalul de așteptare (livrări per mesaj), la orice mesaj, pentru fiecare
    agent ACP pornit mai puțin autorul."""

    def _agent(self, handle="A", pornit_de="owner"):
        acp.ensure_schema(self.c)
        self.c.execute("INSERT INTO acp_agents(session,handle,pornit_de,mod_permisiune,ts,actualizat) "
                       "VALUES(?,?,?,?,?,?)", (self.sid, handle, pornit_de, "intreaba",
                                               core.now(), core.now()))

    def test_mentiunea_e_adresare_nu_prompt_separat(self):
        self._agent("A")
        self.assertEqual(acp.rutare_mentiuni(self.c, self.sid, "owner", "@A, ce faci?"), ["A"])
        # niciun prompt separat în coadă: livrarea se face prin canalul de așteptare
        self.assertEqual(self.c.execute(
            "SELECT COUNT(*) FROM acp_commands WHERE handle='A'").fetchone()[0], 0)
        # fără @: nimeni nu e adresat, dar mesajul tot trezește (livrare la postare)
        self.assertEqual(acp.rutare_mentiuni(self.c, self.sid, "owner", "salut tuturor"), [])
        r = acp.post_in_canal(self.c, self.sid, "owner", "salut tuturor")
        self.assertEqual([l["handle"] for l in r["livrari"]], ["A"])

    def test_mentiunea_catre_ne_agent_ramane_doar_mesaj(self):
        self.assertEqual(acp.rutare_mentiuni(self.c, self.sid, "owner", "@B ce faci?"), [])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM acp_commands WHERE handle='B'",
                                        ()).fetchone()[0], 0)

    def test_oricine_poate_adresa_un_agent(self):
        # adresarea nu e rutare privilegiată: B poate vorbi cu A în chatul comun;
        # garda rămâne la pornire/permisiuni, nu la vorbire
        self._agent("A", pornit_de="owner")
        self.assertEqual(acp.rutare_mentiuni(self.c, self.sid, "B", "@A hai la treabă"), ["A"])


if __name__ == "__main__":
    unittest.main()
