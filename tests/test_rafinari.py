"""Rafinările viziunii (19 dec 2026): trezire la orice mesaj cu `@` doar
adresare + tăcere, livrare confirmată/idempotentă, toate căile prin același
drum, implicit `deplin` la invitare de owner, `minimal` cu nucleul
dezacordului, plus igiena restaurată (redactare, garda fs, timeout=refuz)
și păstrarea skill-urilor/PreToolUse/detectării subagenților."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
TMP = tempfile.mkdtemp(prefix="canal-rafinari-")
atexit.register(shutil.rmtree, TMP, True)
os.environ["CANAL_DATA"] = TMP
os.environ["CANAL_ACP_GRUPARE_SEC"] = "0"
import canal_core as core  # noqa: E402
core.DATA = TMP
import canal_acp as acp  # noqa: E402
import canal_api as api  # noqa: E402
import canal_gandire as g  # noqa: E402
import canal_mcp as mcp  # noqa: E402
import canal_server as server  # noqa: E402


class Baza(unittest.TestCase):
    def setUp(self):
        self.c = core.connect()
        self.sid = core.new_session(self.c, f"Rafinări {self._testMethodName}", "test")
        for h in ("A", "B"):
            core.join(self.c, self.sid, h, role="agent")
        acp.ensure_schema(self.c)

    def agent_acp(self, handle, status="activ", pid=None, mod="deplin", pornit_de="owner"):
        self.c.execute(
            "INSERT INTO acp_agents(session,handle,pornit_de,status,pid,mod_permisiune,ts,actualizat) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (self.sid, handle, pornit_de, status, pid if pid is not None else os.getpid(),
             mod, core.now(), core.now()))
        self.c.commit()

    def livrari(self, n):
        return {l["handle"]: l for l in core.livrari_mesaj(self.c, self.sid, n)}


class TrezireSiAdresare(Baza):
    def test_orice_mesaj_trezeste_fara_mentiune(self):
        self.agent_acp("A"); self.agent_acp("B")
        r = acp.post_in_canal(self.c, self.sid, "owner", "salut tuturor, fără mențiune")
        liv = self.livrari(r["n"])
        self.assertEqual(set(liv), {"A", "B"})
        self.assertTrue(all(l["status"] == "in_asteptare" for l in liv.values()))

    def test_mesajul_propriu_nu_trezeste_autorul(self):
        self.agent_acp("A"); self.agent_acp("B")
        r = acp.post_in_canal(self.c, self.sid, "A", "am terminat bucata mea")
        self.assertEqual(set(self.livrari(r["n"])), {"B"})

    def test_mesaj_de_sistem_nu_trezeste(self):
        self.agent_acp("A")
        r = core.post(self.c, self.sid, "owner", "anunț intern", sistem=True)
        self.assertEqual(self.livrari(r["n"]), {})

    def test_adresare_tie_echipa_altcuiva(self):
        self.agent_acp("A"); self.agent_acp("B")
        m = {"de": "owner", "catre": "toți", "text": "@A, poți verifica?"}
        self.assertEqual(acp.adresare_mesaj(self.c, self.sid, m, "A"), "tie")
        self.assertEqual(acp.adresare_mesaj(self.c, self.sid, m, "B"), "altcuiva")
        m2 = {"de": "owner", "catre": "toți", "text": "întrebare pentru echipă"}
        self.assertEqual(acp.adresare_mesaj(self.c, self.sid, m2, "A"), "echipa")
        m3 = {"de": "owner", "catre": "B", "text": "fără mențiune, dar destinatar B"}
        self.assertEqual(acp.adresare_mesaj(self.c, self.sid, m3, "B"), "tie")
        self.assertEqual(acp.adresare_mesaj(self.c, self.sid, m3, "A"), "altcuiva")

    def test_mentiuni_tolerante_si_tokenuri_tehnice(self):
        handles = ["A", "B"]
        self.assertEqual(acp.mentiuni("@A, salut", handles), ["A"])
        self.assertEqual(acp.mentiuni("salut @B: ce faci", handles), ["B"])
        self.assertEqual(acp.mentiuni("text @media (max-width: 600px) și @decorator", handles), [])
        r = acp.post_in_canal(self.c, self.sid, "owner", "regula @media rămâne în text")
        text = self.c.execute("SELECT text FROM messages WHERE session=? AND n=?",
                              (self.sid, r["n"])).fetchone()[0]
        self.assertIn("@media", text)


class LivrareIdempotenta(Baza):
    def test_idempotent_acelasi_autor(self):
        self.agent_acp("A")
        r1 = acp.post_in_canal(self.c, self.sid, "owner", "o dată", idempotency_key="k1")
        r2 = acp.post_in_canal(self.c, self.sid, "owner", "o dată", idempotency_key="k1")
        self.assertEqual(r1["n"], r2["n"])
        self.assertTrue(r2.get("duplicat"))
        n = self.c.execute("SELECT COUNT(*) FROM messages WHERE session=? AND text='o dată'",
                           (self.sid,)).fetchone()[0]
        self.assertEqual(n, 1)

    def test_aceeasi_cheie_alt_autor_mesaj_separat(self):
        r1 = acp.post_in_canal(self.c, self.sid, "owner", "x", idempotency_key="k")
        r2 = acp.post_in_canal(self.c, self.sid, "A", "x", idempotency_key="k")
        self.assertNotEqual(r1["n"], r2["n"])

    def test_agent_oprit_stare_onesta_si_livrare_la_pornire(self):
        self.agent_acp("A", status="oprit", pid=999999)
        r = acp.post_in_canal(self.c, self.sid, "owner", "te așteaptă")
        liv = self.livrari(r["n"])["A"]
        self.assertEqual(liv["status"], "agent_oprit")
        self.assertIn("așteaptă la pornire", liv["detalii"])
        # la pornire supervizorul livrează lotul rămas, o singură dată
        sup = acp.Supervisor(self.sid, "A")
        prompturi = []
        sup._ruleaza_prompt = lambda blocuri, eticheta="prompt": prompturi.append(blocuri[0]["text"]) or "ok"
        self.assertEqual(sup._livreaza_mesaje(), 1)
        self.assertIn("te așteaptă", prompturi[0])
        self.assertEqual(self.livrari(r["n"])["A"]["status"], "livrat")
        self.assertEqual(sup._livreaza_mesaje(), 0)

    def test_tacerea_nu_se_posteaza(self):
        self.agent_acp("A"); self.agent_acp("B")
        sup = acp.Supervisor(self.sid, "A")

        class ClientFals:
            def prompt_blocks(self, blocuri, timeout=None):
                sup._text_curent = [acp.TACERE]
                return {"stopReason": "end_turn"}
        sup.client = ClientFals()
        sup.acp_session_id = "fake"
        inainte = self.c.execute("SELECT COUNT(*) FROM messages WHERE session=?",
                                 (self.sid,)).fetchone()[0]
        sup._ruleaza_prompt_locked([{"type": "text", "text": "mesaj neadresat"}])
        dupa = self.c.execute("SELECT COUNT(*) FROM messages WHERE session=?",
                              (self.sid,)).fetchone()[0]
        self.assertEqual(inainte, dupa)

    def test_promptul_de_trezire_arata_adresarea_si_regula(self):
        self.agent_acp("A"); self.agent_acp("B")
        r = acp.post_in_canal(self.c, self.sid, "owner", "@B, verifică tu")
        sup = acp.Supervisor(self.sid, "A")
        prompt, adresat = sup._prompt_livrari(sup._livrari_in_asteptare())
        self.assertFalse(adresat)
        self.assertIn("adresat altcuiva", prompt)
        self.assertIn(acp.TACERE, prompt)
        self.assertEqual(self.livrari(r["n"])["A"]["status"], "in_asteptare")


class ToateCaile(Baza):
    def test_api_mcp_legacy_cli_acelasi_drum(self):
        self.agent_acp("A")
        # API v1
        st, body = api.handle(self.c, "POST", f"/api/v1/sesiuni/{self.sid}/mesaje", {},
                              {"de": "owner", "text": "prin api", "idempotency_key": "api1"})
        self.assertIn(st, (200, 201))
        n_api = body["n"]
        st, body2 = api.handle(self.c, "POST", f"/api/v1/sesiuni/{self.sid}/mesaje", {},
                               {"de": "owner", "text": "prin api", "idempotency_key": "api1"})
        self.assertEqual(body2["n"], n_api)
        self.assertEqual(set(self.livrari(n_api)), {"A"})
        st, liv = api.handle(self.c, "GET", f"/api/v1/sesiuni/{self.sid}/mesaje/{n_api}/livrari", {}, {})
        self.assertEqual(liv["livrari"][0]["handle"], "A")
        # MCP
        r = mcp.tool_post(self.c, {"sesiune": self.sid, "handle": "B", "text": "prin mcp",
                                   "idempotency_key": "m1"})
        self.assertEqual(set(self.livrari(r["n"])), {"A"})
        r2 = mcp.tool_post(self.c, {"sesiune": self.sid, "handle": "B", "text": "prin mcp",
                                    "idempotency_key": "m1"})
        self.assertEqual(r2["n"], r["n"])
        # legacy /api/post (extensia): aceleași gărzi + livrare
        body = server.handle_legacy_post(
            self.c, self.sid, {"de": "B", "text": "prin legacy", "idempotency_key": "l1"})
        self.assertEqual(set(self.livrari(body["n"])), {"A"})
        with self.assertRaises(core.CanalError):
            server.handle_legacy_post(self.c, self.sid, {"de": "owner", "text": "x"},
                                      origin="chrome-extension://abc")
        # CLI
        env = dict(os.environ, CANAL_DATA=core.DATA)
        cmd = [sys.executable, os.path.join(ROOT, "canal"), "post", "--sesiune", self.sid,
               "--de", "owner", "--cheie-idempotenta", "c1", "--text", "-"]
        out = subprocess.run(cmd, input="prin cli", capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        out2 = subprocess.run(cmd, input="prin cli", capture_output=True, text=True, env=env)
        self.assertIn("duplicat", out2.stdout)
        n_cli = self.c.execute("SELECT n FROM messages WHERE session=? AND text='prin cli'",
                               (self.sid,)).fetchone()[0]
        self.assertEqual(set(self.livrari(n_cli)), {"A"})


class ImplicitInvitare(Baza):
    def test_owner_fara_mod_primeste_deplin(self):
        self.assertEqual(acp.rezolva_mod_permisiune(self.c, self.sid, "owner", "nou"), "deplin")
        self.assertEqual(acp.rezolva_mod_permisiune(self.c, self.sid, "owner", "nou", "intreaba"),
                         "intreaba")

    def test_non_owner_fara_mod_intreaba_si_nu_poate_deplin(self):
        self.assertEqual(acp.rezolva_mod_permisiune(self.c, self.sid, "B", "nou"), "intreaba")
        with self.assertRaises(core.CanalError):
            acp.verifica_pornire(self.c, self.sid, "B", mod_permisiune="deplin")

    def test_repornirea_pastreaza_modul_existent(self):
        self.agent_acp("A", mod="deplin")
        self.assertEqual(acp.rezolva_mod_permisiune(self.c, self.sid, "owner", "A"), "deplin")
        self.agent_acp("B", mod="intreaba")
        self.assertEqual(acp.rezolva_mod_permisiune(self.c, self.sid, "owner", "B"), "intreaba")

    def test_valori_vechi_normalizate_la_afisare(self):
        self.agent_acp("A", mod="auto")
        view = acp.get_agent(self.c, self.sid, "A")
        self.assertEqual(view["mod_permisiune"], "intreaba")


class MinimalBrainstorm(Baza):
    def _minimal(self):
        bs = g.open_brainstorm(self.c, self.sid, "owner", "Minimal", nivel="minimal")
        return bs["id"]

    def test_fara_salt_peste_runda_oarba(self):
        bid = self._minimal()
        with self.assertRaises(core.CanalError):
            g.set_brainstorm_phase(self.c, bid, "owner", "decizie")
        g.set_brainstorm_phase(self.c, bid, "owner", "generare")
        with self.assertRaises(core.CanalError):
            g.set_brainstorm_phase(self.c, bid, "owner", "decizie")
        g.set_brainstorm_phase(self.c, bid, "owner", "cartografiere")
        g.set_brainstorm_phase(self.c, bid, "owner", "decizie")  # fazele opționale se sar

    def test_decizie_cere_propunere_dezvaluita_si_contraargument(self):
        bid = self._minimal()
        g.set_brainstorm_phase(self.c, bid, "owner", "generare")
        g.submit_proposal(self.c, bid, "A", "ideea mea")
        g.set_brainstorm_phase(self.c, bid, "owner", "cartografiere")
        with self.assertRaises(core.CanalError):  # fără contraargument, nici cu scăpare
            g.decide_brainstorm(self.c, bid, "owner", "facem", fara_contraargument=True)
        itemi = g._items(self.c, bid)
        prop = [i for i in itemi if i["tip"] == "propunere"][0]
        g.add_counterargument(self.c, bid, "B", prop["id"], "contraargument serios")
        g.add_minority_report(self.c, bid, "B", "rămân sceptic", "dovada care m-ar convinge")
        g.decide_brainstorm(self.c, bid, "owner", "facem")
        self.assertEqual(g._bs(self.c, bid)["faza"], "inchis")

    def test_nimic_dupa_inchis_si_fara_redecizie(self):
        bid = self._minimal()
        g.set_brainstorm_phase(self.c, bid, "owner", "generare")
        g.submit_proposal(self.c, bid, "A", "ideea")
        g.set_brainstorm_phase(self.c, bid, "owner", "cartografiere")
        prop = [i for i in g._items(self.c, bid) if i["tip"] == "propunere"][0]
        g.add_counterargument(self.c, bid, "B", prop["id"], "contra")
        g.add_minority_report(self.c, bid, "B", "sceptic", "dovada")
        g.decide_brainstorm(self.c, bid, "owner", "facem")
        with self.assertRaises(core.CanalError):
            g.decide_brainstorm(self.c, bid, "owner", "altceva")
        with self.assertRaises(core.CanalError):
            g.add_counterargument(self.c, bid, "B", prop["id"], "prea târziu")
        with self.assertRaises(core.CanalError):
            g.add_minority_report(self.c, bid, "B", "minoritate", "dovada")
        with self.assertRaises(core.CanalError):
            g.set_brainstorm_phase(self.c, bid, "owner", "decizie")


class IgienaRestaurata(Baza):
    def test_redactarea_secretelor(self):
        cazuri = [
            "Authorization: Bearer abc123secret",
            "--api-key xyzsecret",
            "token=abcsecret",
            '"password": "parolasecreta"',
            "https://user:parola@example.com/x",
            "Cookie: sesiune=abcsecret; alt=1",
        ]
        for text in cazuri:
            out = acp.redacteaza(text)
            self.assertIn("***", out, text)
            for secret in ("abc123secret", "xyzsecret", "abcsecret", "parolasecreta", "parola@"):
                self.assertNotIn(secret, out, text)

    def test_garda_fs_symlink_env_si_limita(self):
        self.agent_acp("A")
        sup = acp.Supervisor(self.sid, "A")
        ws = tempfile.mkdtemp(dir=TMP)
        sup.cwd = ws
        afara = os.path.join(TMP, "afara.txt")
        with open(afara, "w") as f:
            f.write("secret din afara")
        os.symlink(afara, os.path.join(ws, "legatura.txt"))
        with self.assertRaises(acp.AcpError):
            sup._cale_in_workspace("legatura.txt")
        with open(os.path.join(ws, ".env"), "w") as f:
            f.write("CHEIE=valoare\n")
        self.assertTrue(acp.este_cale_sensibila(os.path.join(ws, ".env")))
        mare = os.path.join(ws, "mare.txt")
        with open(mare, "w") as f:
            f.write("x" * (acp.Supervisor.FS_READ_MAX + 10))
        sup._gate_fs = lambda ap, rel, scrie: None  # garda de permisiune testată separat
        with self.assertRaises(acp.AcpError):
            sup._fs_read({"path": "mare.txt"})
        self.assertEqual(sup._fs_read({"path": "mare.txt", "line": 1, "limit": 0}), "")

    def test_timeout_permisiune_refuz_implicit(self):
        self.agent_acp("A", mod="intreaba")
        self.c.execute("UPDATE acp_agents SET timeout_permisiune=1 WHERE session=? AND handle='A'",
                       (self.sid,))
        self.c.commit()
        sup = acp.Supervisor(self.sid, "A")
        sup.agent = acp.get_agent(self.c, self.sid, "A")
        self.assertFalse(sup._asteapta_owner("titlu", "motiv"))
        stare = self.c.execute("SELECT status FROM acp_permissions WHERE session=?",
                               (self.sid,)).fetchone()[0]
        self.assertEqual(stare, "expirata")
        # cererea + expirarea sunt mesaje de sistem: nu trezesc ceilalți agenți
        self.agent_acp("B")
        n = self.c.execute("SELECT MAX(n) FROM messages WHERE session=?", (self.sid,)).fetchone()[0]
        self.assertEqual(self.livrari(n), {})


class Pastrate(Baza):
    """Skill-urile, PreToolUse și detectarea subagenților rămân (precizarea owner-ului)."""

    def test_skillurile_exista(self):
        skills = sorted(os.listdir(os.path.join(ROOT, ".agents", "skills")))
        self.assertEqual(len(skills), 12)
        for nume in ("canal-agenti", "canal-brainstorm", "canal-review"):
            self.assertIn(nume, skills)

    def test_hook_pretooluse_si_garda_rezervari(self):
        hook = os.path.join(ROOT, ".agents", "hooks", "check_rezerva.sh")
        self.assertTrue(os.access(hook, os.X_OK))
        gasit = False
        for dirpath, _dirs, fisiere in os.walk(os.path.join(ROOT, ".agents")):
            for f in fisiere:
                with open(os.path.join(dirpath, f), errors="ignore") as fh:
                    if "PreToolUse" in fh.read():
                        gasit = True
        self.assertTrue(gasit, "hook-ul PreToolUse lipsește din .agents")

    def test_subagentul_se_semneaza_in_postare(self):
        import canal_identitate as ident
        self.assertTrue(hasattr(ident, "semneaza"))
        with open(os.path.join(ROOT, "lib", "canal_identitate.py")) as fh:
            sursa = fh.read()
        self.assertIn("sess_subagent_", sursa)


if __name__ == "__main__":
    unittest.main()
