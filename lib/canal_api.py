#!/usr/bin/env python3
"""API-ul local v1 (contractul cu aplicația nativă, docs/api-local.md).

Funcții pure peste aceeași bază SQLite ca CLI-ul/MCP-ul: `handle(c, method, path,
query, body)` întoarce (cod_http, obiect_json). Serverul HTTP (canal_server) doar
montează rutele /api/v1/… aici și ține SSE-ul; toată logica e aici, testabilă fără
socket. Aceleași gărzi ca în restul canalului: legea permisiunilor (deplin vs
întreabă), rezervări, owner pentru decizii.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import canal_acp as acp  # noqa: E402
import canal_core as core  # noqa: E402
import canal_doctor as doctor  # noqa: E402
import canal_gandire as gandire  # noqa: E402
import canal_invitatie as inv  # noqa: E402
import canal_next as next_mod  # noqa: E402
import canal_plan as plan_mod  # noqa: E402
import canal_rulari as rulari  # noqa: E402


def _int(v, implicit=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return implicit


def _bool(v):
    return v in (True, 1, "1", "true", "da")


def browse_folders(raw_path=None):
    if raw_path is not None and not isinstance(raw_path, str):
        raise core.CanalError("«path» trebuie să fie un șir (calea folderului)")
    rawp = (raw_path or "").strip() or os.path.dirname(core.ROOT)
    ap = os.path.abspath(os.path.expanduser(rawp))
    if not os.path.isdir(ap):
        ap = core.ROOT
    dirs = []
    try:
        for ent in sorted(os.scandir(ap), key=lambda x: x.name.lower()):
            if ent.is_dir() and not ent.name.startswith("."):
                dirs.append({"name": ent.name, "path": ent.path,
                             "is_git": os.path.isdir(os.path.join(ent.path, ".git"))})
    except OSError:
        pass
    return {"path": ap, "parent": os.path.dirname(ap), "dirs": dirs}


def _cere_owner(d, actiune):
    """Rutele sensibile cer declarația EXPLICITĂ `de: "owner"` în corp — lipsa ei
    nu mai înseamnă owner implicit. (Identitatea rămâne declarație a clientului
    local de încredere; vezi docs/api-local.md, «Model de încredere».)"""
    if (d or {}).get("de") != "owner":
        raise core.CanalError(
            f"{actiune} cere declarația explicită de: \"owner\" în corpul cererii")
    return "owner"


def _cere_de(d, actiune):
    """Controlul/pornirea agenților ACP cere `de` explicit (nu owner implicit)."""
    de = (d or {}).get("de")
    if not de:
        raise core.CanalError(f"{actiune} cere «de» explicit în corpul cererii")
    return de


def participants_view(c, sid):
    return [dict(p) for p in core.participants(c, sid)]


def session_view(c, sid):
    s = core.get_session(c, sid)
    return {"id": s["id"], "name": s["name"], "goal": s["goal"],
            "phase": s["phase"] if "phase" in s.keys() and s["phase"] else "implementare",
            "project_dir": next_mod.session_project_dir(c, sid),
            "closed": bool(s["closed_at"]), "created_at": s["created_at"]}


def snapshot(c, sid, cm=0, cb=0, cr=-1, cv=None, dsig=None):
    """Instantaneul complet pentru interfață (SSE + /stare + vechiul /api/state extins).
    Câmpurile vechi rămân neschimbate; cele noi sunt adiționale."""
    cnt = core.counts(c, sid)
    ver = core.version(c)
    docs = core.list_docs(sid)
    cur_dsig = [(d["name"], d["size"], d["mtime_ns"]) for d in docs]
    tasks, reviews = core.derive(core.board_events(c, sid))
    rc = rulari.compact(rulari.stare(c))
    bs_activ = gandire.active_brainstorm(c, sid)
    return {
        "session": session_view(c, sid),
        "participants": participants_view(c, sid),
        "messages": core.messages(c, sid, after=cm),
        "events": core.board_events(c, sid, after=cb),
        "tasks": tasks,
        "reviews": reviews,
        "acks": core.acks(c, sid),
        "runs": core.list_runs(c, sid),
        "docs": docs,
        "docs_sig": cur_dsig,
        "plans": plan_mod.list_plans(c, sid),
        "approvals": next_mod.list_approvals(c, sid),
        "memory": next_mod.list_memory(c, sid=sid),
        "projects": next_mod.list_known_projects(c),
        "dod": next_mod.definition_of_done(c, sid),
        "freeze": rc["inghetat"] or core.get_freeze(c),
        "ruleaza_acum": rc["ruleaza_acum"],
        "subagents": core.active_subagents(c, sid),
        "reservations": core.reservations(c, sid),
        # — extinderi v1 (adiționale) —
        "acp_agents": acp.list_agents(c, sid),
        "acp_presetari": acp.list_presets(c),
        "permisiuni_in_asteptare": acp.list_permissions(c, sid),
        "elicitari_in_asteptare": acp.list_elicitations(c, sid),
        "brainstorming": gandire.list_brainstorms(c, sid),
        # runda oarbă rămâne sigilată în snapshot pentru ORICE client (pentru=None):
        # propunerile sigilate apar doar ca existență, fără text/autor la anonim
        "brainstorming_activ": (gandire.brainstorm_state(c, bs_activ["id"], pentru=None, sid=sid)
                                if bs_activ else None),
        "consum": acp.consum_sesiune(c, sid),
        "counts": cnt,
        "version": ver,
        "changed": (cnt["c"] != cm or cnt["b"] != cb or cnt["r"] != cr
                    or (cv is not None and ver != cv)
                    or (dsig is not None and cur_dsig != dsig)),
    }


def capabilities(c):
    return {
        "faze_sesiune": list(plan_mod.PHASES),
        "faze_brainstorm": list(gandire.FAZE_BRAINSTORM),
        "nivele_brainstorm": list(gandire.NIVELURI_BRAINSTORM),
        "tipuri_item_brainstorm": list(gandire.TIPURI_ITEM),
        "tipuri_mesaj": list(core.TIPURI),
        "stari_sarcina": list(core.STARI),
        "verdicte": sorted(set(core.VERDICTE.values())),
        "tipuri_memorie": list(next_mod.MEMORY_KINDS),
        "tipuri_acord": list(next_mod.ACTION_KINDS),
        "moduri_permisiune_acp": list(acp.MODURI_PERMISIUNE),
        "presetari_acp": [{"nume": p["nume"], "comanda": p["comanda"],
                           "descriere": p["descriere"], "aliasuri": p["aliasuri"]}
                          for p in acp.list_presets(c)],
    }


def _command_response(r):
    """202 dacă e în coadă, 200 dacă supervizorul a terminat în fereastra de așteptare."""
    return (202 if r.get("status") == "in_coada" else 200), r


def handle(c, method, path, query, body, port=8766):
    """O cerere API v1 -> (cod, obiect). Ridică CanalError pentru 400, KeyError-rută
    pentru 404 (serverul le traduce). `path` fără query, segmente decodificate."""
    q = query or {}
    d = body or {}
    seg = [s for s in path.split("/") if s != ""]
    if seg[:2] != ["api", "v1"]:
        raise _RutaNecunoscuta(path)
    seg = seg[2:]

    # ── meta ──
    if seg == ["sanatate"] and method == "GET":
        return 200, {"ok": True, "versiune_api": 1, "protocol_acp": acp.PROTOCOL_VERSION,
                     "port": port}
    if seg == ["capabilitati"] and method == "GET":
        return 200, capabilities(c)
    if seg == ["proiecte"] and method == "GET":
        return 200, next_mod.list_known_projects(c)
    if seg == ["setari"] and method == "GET":
        ssid = core.resolve_session(c, q.get("s")) if q.get("s") else None
        sroot = next_mod.session_project_dir(c, ssid) if ssid else core.ROOT
        return 200, {"playbooks": next_mod.TEAM_PLAYBOOKS,
                     "role_presets": next_mod.ROLE_PRESETS,
                     "skills": next_mod.list_skills(core.ROOT),
                     "integrations": next_mod.client_integrations_status(sroot),
                     "extension_path": os.path.join(core.ROOT, "extensions", "canal-consilier-chrome")}
    if seg == ["inghetare"] and method == "GET":
        return 200, {"freeze": core.get_freeze(c)}
    if seg == ["inghetare"] and method == "POST":
        _cere_owner(d, "înghețarea build-urilor")
        core.set_freeze(c, d.get("motiv"))
        return 200, {"freeze": core.get_freeze(c)}
    if seg == ["rulari"] and method == "GET":
        return 200, rulari.compact(rulari.stare(c))

    # ── presetări ACP (detectare + sondare) ──
    if seg == ["acp", "presetari"] and method == "GET":
        return 200, acp.list_presets(c)
    if seg == ["acp", "presetari", "sondeaza"] and method == "POST":
        if d.get("de") != "owner":
            raise core.CanalError("sondarea presetărilor o face doar owner-ul "
                                  "(pornește procesul agentului cu contul lui)")
        cwd = d.get("cwd")
        if not cwd and d.get("s"):
            cwd = next_mod.session_project_dir(c, core.resolve_session(c, d.get("s")))
        sonda = acp.probe_preset(c, preset=d.get("preset") or "claude",
                                 comanda=d.get("comanda"), cwd=cwd, de="owner")
        return 200, {"preset": d.get("preset"), "sonda": sonda}

    if seg == ["acp", "lansatoare"] and method == "GET":
        sroot = None
        if q.get("s"):
            sroot = next_mod.session_project_dir(c, core.resolve_session(c, q.get("s")))
        return 200, {"lansatoare": acp.detect_launchers(),
                     "skill_uri_locale": acp.local_skills(sroot),
                     "presetari": acp.list_presets(c)}
    # ── răsfoire foldere + skill-uri (pentru Tauri /api/v1/*) ──
    if seg == ["rasfoieste"] and method == "GET":
        # listarea discului e a owner-ului (ca salvarea de skill): picker-ul
        # trimite de=owner; fără declarație nu listăm căi arbitrare
        if q.get("de") != "owner":
            raise core.CanalError("răsfoirea folderelor cere declarația explicită de=owner")
        return 200, browse_folders(q.get("path"))
    if seg == ["skill"] and method == "POST":
        _cere_owner(d, "salvarea unui skill")
        return 200, next_mod.save_skill(d.get("name"), d.get("text") or "", root=core.ROOT)

    # ── sesiuni ──
    if seg == ["sesiuni"] and method == "GET":
        out = [dict(s) for s in core.list_sessions(c)]
        return 200, out
    if seg == ["sesiuni"] and method == "POST":
        sid = core.new_session(c, d.get("nume"), d.get("scop") or "",
                               project_dir=d.get("project_dir") or "")
        if d.get("playbook"):
            next_mod.apply_playbook(c, sid, d.get("playbook"))
        return 201, {"id": sid}
    if len(seg) < 2 or seg[0] != "sesiuni":
        raise _RutaNecunoscuta(path)
    sid = core.resolve_session(c, seg[1])
    rest = seg[2:]

    if not rest and method == "GET":
        return 200, {"session": session_view(c, sid),
                     "participants": participants_view(c, sid),
                     "counts": core.counts(c, sid), "version": core.version(c)}
    if rest == ["stare"] and method == "GET":
        cv = _int(q["v"], None) if q.get("v") not in (None, "") else None
        return 200, snapshot(c, sid, _int(q.get("c")), _int(q.get("b")),
                             _int(q.get("r"), -1), cv)
    if rest == ["actualizeaza"] and method == "POST":
        _cere_owner(d, "actualizarea sesiunii")
        if d.get("goal") is not None:
            core.update_session(c, sid, goal=d.get("goal"))
        if d.get("project_dir") is not None:
            core.update_session(c, sid, project_dir=d.get("project_dir"))
        if d.get("phase") is not None:
            plan_mod.set_phase(c, sid, d.get("phase"))
        if d.get("playbook"):
            next_mod.apply_playbook(c, sid, d.get("playbook"))
        if "closed" in d:
            core.close_session(c, sid, reopen=not _bool(d.get("closed")))
        return 200, {"ok": True, "session": session_view(c, sid)}
    if rest == ["inchide"] and method == "POST":
        _cere_owner(d, "închiderea/redeschiderea sesiunii")
        core.close_session(c, sid, reopen=_bool(d.get("redeschide")))
        return 200, {"ok": True}
    if rest == ["sterge"] and method == "POST":
        _cere_owner(d, "ștergerea sesiunii")
        core.delete_session(c, sid)
        try:
            import canal_identitate as ident
            ident.unbind_session(sid)
        except Exception:  # noqa: BLE001
            pass
        return 200, {"ok": True, "deleted": sid}
    if rest == ["reguli"] and method == "GET":
        return 200, {"rules": core.get_session(c, sid)["rules"]}
    if rest == ["reguli"] and method == "POST":
        _cere_owner(d, "schimbarea regulilor sesiunii")
        core.set_rules(c, sid, str(d.get("text") or ""))
        return 200, {"ok": True}
    if rest == ["faza"] and method == "POST":
        _cere_owner(d, "schimbarea fazei sesiunii")
        return 200, {"faza": plan_mod.set_phase(c, sid, d.get("faza"))}
    if rest == ["invitatie"] and method == "GET":
        return 200, {"text": inv.build(c, sid, q.get("handle") or None,
                                       q.get("role") or None, f"http://127.0.0.1:{port}/",
                                       cu_stare=(q.get("cu_stare", "1") != "0"),
                                       preia_de=q.get("preia_de") or None)}

    # ── participanți ──
    if rest == ["participanti"] and method == "GET":
        return 200, participants_view(c, sid)
    if rest == ["participanti"] and method == "POST":
        de_join = _cere_de(d, "adăugarea unui participant")
        handle_nou = core.check_handle(d.get("handle"))
        if de_join not in ("owner", handle_nou):
            raise core.CanalError("un participant nou îl adaugă owner-ul sau el însuși (de = handle)")
        existent = c.execute("SELECT status FROM participants WHERE session=? AND handle=?",
                             (sid, handle_nou)).fetchone()
        if existent and existent["status"] == "eliminat" and d.get("de") != "owner":
            raise core.CanalError(f"handle-ul «{handle_nou}» a fost eliminat — "
                                  "reactivarea o face owner-ul")
        handle = core.join(c, sid, handle_nou, role=d.get("role") or "")
        return 201, {"handle": handle}
    if len(rest) == 3 and rest[0] == "participanti" and rest[2] == "stare" and method == "POST":
        _cere_owner(d, "schimbarea stării unui participant")
        core.set_participant_status(c, sid, rest[1], d.get("status"))
        return 200, {"ok": True}
    if len(rest) == 3 and rest[0] == "participanti" and rest[2] == "iesire" and method == "POST":
        de_iesire = _cere_de(d, "ieșirea din sesiune")
        if de_iesire not in ("owner", rest[1]):
            raise core.CanalError("ieșirea o face participantul însuși sau owner-ul "
                                  "(de: \"owner\")")
        r = core.leave(c, sid, rest[1], by=de_iesire)
        try:
            import canal_identitate as ident
            ident.unbind(r["de"], sid)
        except Exception:  # noqa: BLE001
            pass
        return 200, r
    # ── canal (mesaje) ──
    if rest == ["mesaje"] and method == "GET":
        return 200, core.messages(c, sid, after=_int(q.get("dupa")),
                                  last=_int(q.get("ultimele")))
    if rest == ["mesaje"] and method == "POST":
        de = _cere_de(d, "operația")
        rl = d.get("raspuns_la")
        r = acp.post_in_canal(
            c, sid, de, d.get("text"), catre=d.get("catre") or "toți",
            tip=d.get("tip") or "info",
            raspuns_la=int(rl) if isinstance(rl, (int, float)) and rl > 0 else None,
            idempotency_key=d.get("idempotency_key") or d.get("cheie_idempotenta"))
        return 201, r
    if len(rest) == 3 and rest[0] == "mesaje" and rest[2] == "livrari" and method == "GET":
        return 200, {"n": _int(rest[1]), "livrari": core.livrari_mesaj(c, sid, _int(rest[1]))}
    if len(rest) == 3 and rest[0] == "mesaje" and rest[2] == "ack" and method == "POST":
        return 201, core.ack(c, sid, _cere_de(d, "operația"), _int(rest[1]), d.get("nota"))
    if rest == ["ack"] and method == "GET":
        return 200, core.acks(c, sid, after=_int(q.get("dupa")))
    if rest == ["intrebari-deschise"] and method == "GET":
        return 200, core.open_questions(c, sid, me=q.get("pentru") or None)

    # ── tablou ──
    if rest == ["tablou"] and method == "GET":
        tasks, reviews = core.derive(core.board_events(c, sid))
        return 200, {"tasks": tasks, "reviews": reviews,
                     "events": core.board_events(c, sid, after=_int(q.get("dupa"))),
                     "subagents": core.active_subagents(c, sid)}
    if rest == ["tablou", "sarcini"] and method == "POST":
        return 201, core.add_task(c, sid, _cere_de(d, "operația"), d.get("task"),
                                  d.get("titlu"), d.get("pista"), d.get("text"),
                                  depinde_de=d.get("depinde_de"))
    if len(rest) == 4 and rest[:2] == ["tablou", "sarcini"] and method == "POST":
        task, actiune = rest[2], rest[3]
        de = _cere_de(d, "operația")
        if actiune == "stare":
            return 200, core.set_state(c, sid, de, task, d.get("stare"), d.get("text"),
                                       fara_dovada=_bool(d.get("fara_dovada")))
        if actiune == "nota":
            return 201, core.add_note(c, sid, de, task, d.get("text"), pas=d.get("pas"))
        if actiune == "predare":
            return 200, core.handover(c, sid, de, task, d.get("catre"), d.get("text"),
                                      functii=d.get("functii"), stare_teste=d.get("stare_teste"),
                                      buguri=d.get("buguri"), strict=_bool(d.get("strict")))
    if rest == ["tablou", "recenzii"] and method == "POST":
        return 201, core.add_review(c, sid, _cere_de(d, "operația"), d.get("despre"),
                                    d.get("verdict"), d.get("text"), d.get("task"))

    # ── rezervări ──
    if rest == ["rezervari"] and method == "GET":
        return 200, core.reservations(c, sid)
    if rest == ["rezervari"] and method == "POST":
        de = _cere_de(d, "operația")
        cai = d.get("cai") or []
        return 200, {"rezervate": core.reserve(c, sid, de, cai, d.get("scop") or "")}
    if rest == ["rezervari", "elibereaza"] and method == "POST":
        return 200, {"eliberate": core.release(c, sid, _cere_de(d, "operația"), d.get("cai"))}

    # ── agenți ACP ──
    if rest and rest[0] == "acp":
        return _acp(c, sid, rest[1:], method, q, d)

    # ── permisiuni / elicitation / acorduri ──
    if rest == ["permisiuni"] and method == "GET":
        return 200, acp.list_permissions(c, sid, doar_asteapta=not _bool(q.get("toate")))
    if len(rest) == 3 and rest[0] == "permisiuni" and rest[2] == "decide" and method == "POST":
        return 200, acp.decide_permission(c, sid, d.get("de") or "", _int(rest[1]),
                                          allow=_bool(d.get("aproba")))
    if rest == ["elicitari"] and method == "GET":
        return 200, acp.list_elicitations(c, sid, doar_asteapta=not _bool(q.get("toate")))
    if len(rest) == 3 and rest[0] == "elicitari" and rest[2] == "raspunde" and method == "POST":
        return 200, acp.answer_elicitation(c, sid, d.get("de") or "", _int(rest[1]),
                                           d.get("actiune"), continut=d.get("continut"))
    if rest == ["acorduri"] and method == "GET":
        return 200, next_mod.list_approvals(c, sid,
                                            only_pending=_bool(q.get("doar_in_asteptare")))
    if rest == ["acorduri"] and method == "POST":
        return 201, next_mod.request_approval(c, sid, _cere_de(d, "operația"),
                                              d.get("tip_actiune") or "altele",
                                              d.get("scope"), d.get("motiv") or "",
                                              options=d.get("optiuni"))
    if len(rest) == 3 and rest[0] == "acorduri" and rest[2] == "decide" and method == "POST":
        return 200, next_mod.decide_approval(c, sid, _int(rest[1]),
                                             author=_cere_owner(d, "decizia unui acord"),
                                             approve=_bool(d.get("aproba")),
                                             note=d.get("nota") or "")

    # ── brainstorming ──
    if rest and rest[0] == "brainstorming":
        return _brainstorm(c, sid, rest[1:], method, q, d)
    # ── planuri ──
    # Datorie asumată (pct. 5, model identitate declarată): rutele API de plan
    # nu cer încredere «comentariu» ca MCP-ul — oricine poate declara un handle
    # local de încredere oricum. Nu redeschide fără schimbarea modelului.
    if rest == ["planuri"] and method == "GET":
        return 200, plan_mod.list_plans(c, sid)
    if rest == ["planuri"] and method == "POST":
        return 201, plan_mod.submit_plan(
            c, sid, _cere_de(d, "operația"), doc_name=d.get("doc") or d.get("doc_name"),
            title=d.get("titlu") or d.get("title"),
            content=d.get("text") if "text" in d else d.get("content"),
            announce=_bool(d.get("announce", True)),
            enter_planning=_bool(d.get("enter_planning", True)))
    if len(rest) == 4 and rest[:2] == ["planuri", "comentarii"] and rest[3] == "rezolva" \
            and method == "POST":
        return 200, plan_mod.resolve_comment(c, sid, _int(rest[2]), _cere_de(d, "operația"),
                                             note=d.get("nota"), reopen=_bool(d.get("redeschide")))
    if len(rest) == 2 and rest[0] == "planuri" and method == "GET":
        return 200, plan_mod.get_plan(c, sid, rest[1], q.get("v"))
    if len(rest) == 3 and rest[0] == "planuri" and method == "POST":
        doc, actiune = rest[1], rest[2]
        de = _cere_de(d, "operația")
        if actiune == "comentarii":
            return 201, plan_mod.add_comment(
                c, sid, doc, section_anchor=d.get("section_anchor") or "sec-general",
                section_title=d.get("section_title") or "General", author=de,
                text=d.get("text"), version=d.get("version") or d.get("v"),
                quote=d.get("quote") or "")
        if actiune == "modificari":
            return 200, plan_mod.request_changes(c, sid, doc, author=de,
                                                 version=d.get("version") or d.get("v"),
                                                 summary=d.get("rezumat") or d.get("summary"))
        if actiune == "proceed":
            return 200, plan_mod.proceed_plan(
                c, sid, doc, author=de, version=d.get("version") or d.get("v"),
                note=d.get("nota"), create_tasks=_bool(d.get("create_tasks")),
                next_phase=d.get("next_phase") or "implementare")

    # ── memorie ──
    if rest == ["memorie"] and method == "GET":
        return 200, next_mod.list_memory(c, kind=q.get("tip") or None, sid=sid)
    if rest == ["memorie"] and method == "POST":
        return 201, next_mod.add_memory(c, d.get("tip") or "decizie", d.get("titlu"),
                                        d.get("text"), author=_cere_de(d, "operația"),
                                        source_session=sid, project_dir=d.get("project_dir"))
    if rest == ["memorie", "promoveaza"] and method == "POST":
        return 201, next_mod.promote_message_to_memory(
            c, sid, d.get("mesaj"), kind=d.get("tip") or "decizie",
            title=d.get("titlu"), author=_cere_de(d, "operația"))
    if len(rest) == 3 and rest[0] == "memorie" and rest[2] == "sterge" and method == "POST":
        return 200, {"ok": next_mod.delete_memory(c, _int(rest[1]),
                                                  author=_cere_owner(d, "ștergerea din memorie"))}

    # ── consum / rulări / doctor / documente ──
    if rest == ["consum"] and method == "GET":
        return 200, acp.consum_sesiune(c, sid)
    if rest == ["rulari"] and method == "GET":
        return 200, {"jurnal": core.list_runs(c, sid, limit=_int(q.get("limita"), 10)),
                     "stare": rulari.compact(rulari.stare(c))}
    if rest == ["doctor"] and method == "GET":
        randuri, sid_verificat = doctor.raport(c, sid, q.get("de") or None,
                                               q.get("client") or None,
                                               _int(q.get("port"), port))
        return 200, {"sesiune": sid_verificat, "randuri": randuri,
                     "erori": sum(1 for r in randuri if r["stare"] == doctor.EROARE),
                     "avertismente": sum(1 for r in randuri if r["stare"] == doctor.AVERTISMENT)}
    if rest == ["documente"] and method == "GET":
        return 200, core.list_docs(sid)
    if len(rest) == 2 and rest[0] == "documente" and method == "GET":
        return 200, {"name": rest[1], "text": core.read_doc(sid, rest[1])}
    if rest == ["documente"] and method == "POST":
        de_doc = core._actor(c, sid, _cere_de(d, "salvarea unui document"))
        name = core.save_doc(c, sid, d.get("name"), d.get("text"))
        if d.get("announce"):
            core.post(c, sid, de_doc,
                      f"📄 am atașat documentul `{name}`", tip="info")
        return 201, {"ok": True, "name": name}

    raise _RutaNecunoscuta(path)


class _RutaNecunoscuta(Exception):
    pass


def _acp(c, sid, rest, method, q, d):
    if rest == ["agenti"] and method == "GET":
        return 200, acp.list_agents(c, sid)
    if rest == ["agenti"] and method == "POST":
        r = acp.start_agent(
            c, sid, _cere_de(d, "pornirea unui agent ACP"), d.get("pe"),
            preset=d.get("preset") or "claude", comanda=d.get("comanda"),
            rol=d.get("rol"), sarcina=d.get("sarcina") or "",
            cwd=d.get("cwd"), timeout_permisiune=_int(d.get("timeout_permisiune"), 120),
            model=d.get("model"),
            config=d.get("config"), mod_acp=d.get("mod_acp"),
            mod_permisiune=d.get("mod_permisiune"))
        return 201, r
    if len(rest) == 2 and rest[0] == "comenzi" and method == "GET":
        return 200, acp.get_command(c, sid, _int(rest[1]))
    if len(rest) < 2 or rest[0] != "agenti":
        raise _RutaNecunoscuta("/acp/" + "/".join(rest))
    handle_agent = rest[1]
    sub = rest[2:]
    de = d.get("de")
    asteapta = d.get("asteapta") or 0
    if not sub and method == "GET":
        agent = acp.get_agent(c, sid, handle_agent)
        if not agent:
            raise core.CanalError(f"nu există agent ACP «{handle_agent}» în sesiune")
        return 200, {**agent,
                     "evenimente": acp.list_events(c, sid, handle_agent, limit=30),
                     "tool_calls": acp.list_tool_calls(c, sid, handle_agent),
                     "terminale": acp.list_terminals(c, sid, handle_agent),
                     "sesiuni_acp": acp.list_acp_sessions(c, sid, handle_agent),
                     "permisiuni_in_asteptare": [p for p in acp.list_permissions(c, sid)
                                                 if p["handle"] == handle_agent],
                     "elicitari_in_asteptare": [e for e in acp.list_elicitations(c, sid)
                                                if e["handle"] == handle_agent]}
    if sub == ["evenimente"] and method == "GET":
        return 200, acp.list_events(c, sid, handle_agent,
                                    limit=_int(q.get("limita"), 50), dupa=_int(q.get("dupa")))
    if sub == ["tool-calls"] and method == "GET":
        return 200, acp.list_tool_calls(c, sid, handle_agent, limit=_int(q.get("limita"), 50))
    if sub == ["terminale"] and method == "GET":
        return 200, acp.list_terminals(c, sid, handle_agent)
    if sub == ["sesiuni-acp"] and method == "GET":
        return 200, acp.list_acp_sessions(c, sid, handle_agent)
    if method != "POST":
        raise _RutaNecunoscuta("/acp/agenti/" + "/".join(rest[1:]))
    de = _cere_de(d, "controlul unui agent ACP")
    if sub == ["mod-permisiune"] and method == "POST":
        # legea permisiunilor: deplin = lege, acordat/retras live doar de owner
        # (mai strict decât proprietatea: nici proprietarul nu-și acordă singur deplin)
        return 200, acp.seteaza_mod_permisiune(
            c, sid, de, handle_agent,
            d.get("mod") or d.get("mod_permisiune") or "intreaba")
    if sub != ["transfer"]:
        # prompt/slash/anuleaza/opreste/config/mod-acp/optiuni/sesiuni-acp/auth:
        # owner-ul sau proprietarul agentului (pornit_de/pereche), nu oricine
        acp.verifica_control(c, sid, de, handle_agent)
    if sub == ["prompt"]:
        return _command_response(acp.prompt_agent(
            c, sid, de, handle_agent, text=d.get("text"), continut=d.get("continut"),
            asteapta=asteapta))
    if sub == ["transfer"]:
        return 201, acp.transfer_agent(
            c, sid, de, handle_agent, d.get("la"), preset=d.get("preset"),
            comanda=d.get("comanda"), model=d.get("model"),
            rol=d.get("rol"), mod_permisiune=d.get("mod_permisiune"),
            sarcina_extra=d.get("sarcina") or "")
    if sub == ["comanda-slash"]:
        return _command_response(acp.slash_agent(
            c, sid, de, handle_agent, d.get("nume"), d.get("argumente") or "",
            asteapta=asteapta))
    if sub == ["anuleaza"]:
        return _command_response(acp.cancel_agent(c, sid, de, handle_agent))
    if sub == ["opreste"]:
        return _command_response(acp.stop_agent(c, sid, de, handle_agent))
    if sub == ["config"]:
        return _command_response(acp.config_agent(
            c, sid, de, handle_agent, d.get("config_id"), d.get("valoare"),
            asteapta=asteapta))
    if sub == ["mod-acp"]:
        return _command_response(acp.mode_agent(c, sid, de, handle_agent,
                                                d.get("mod_id"), asteapta=asteapta))
    if sub == ["optiuni"]:
        return _command_response(acp.session_op_agent(
            c, sid, de, handle_agent, "optiuni", cwd=d.get("cwd"), asteapta=asteapta))
    if sub == ["autentifica"]:
        return _command_response(acp.auth_agent(c, sid, de, handle_agent,
                                                d.get("method_id"), asteapta=asteapta))
    if sub == ["deconecteaza"]:
        return _command_response(acp.logout_agent(c, sid, de, handle_agent,
                                                  asteapta=asteapta))
    if sub == ["auth-stare"]:
        return _command_response(acp.auth_status_agent(c, sid, de, handle_agent,
                                                       asteapta=asteapta))
    if len(sub) == 2 and sub[0] == "sesiuni-acp":
        return _command_response(acp.session_op_agent(
            c, sid, de, handle_agent, sub[1], acp_session_id=d.get("acp_session_id"),
            titlu=d.get("titlu"), cwd=d.get("cwd"), cursor=d.get("cursor"),
            asteapta=asteapta))
    raise _RutaNecunoscuta("/acp/agenti/" + "/".join(rest[1:]))


def _brainstorm(c, sid, rest, method, q, d):
    de = _cere_de(d, "operația") if method == "POST" else (d.get("de") or "owner")
    if not rest and method == "GET":
        return 200, gandire.list_brainstorms(c, sid)
    if not rest and method == "POST":
        return 201, gandire.open_brainstorm(
            c, sid, de, d.get("titlu"), nivel=d.get("nivel") or "complet",
            problema=d.get("problema") or "",
            constrangeri=d.get("constrangeri") or "", criterii=d.get("criterii") or "",
            buget=d.get("buget") or "", prag=d.get("prag") or "mare",
            anonim=_bool(d.get("anonim")))
    if rest == ["ruleta"] and method == "POST":
        return 200, {"constrangere": gandire.roulette_constraint(seed=d.get("seed"))}
    if not rest or not rest[0].isdigit():
        raise _RutaNecunoscuta("/brainstorming/" + "/".join(rest))
    bid = int(rest[0])
    gandire.check_brainstorm_session(c, bid, sid)
    sub = rest[1:]
    if not sub and method == "GET":
        pentru = q.get("pentru") or None
        if pentru not in (None, "owner"):
            # prin API nu te poți da drept autorul unei propuneri sigilate ca s-o
            # citești în runda oarbă; vederea owner păstrează sigilatele ascunse
            raise core.CanalError("prin API, brainstormingul se citește fără «pentru» "
                                  "sau cu pentru=owner (runda oarbă rămâne sigilată)")
        return 200, gandire.brainstorm_state(c, bid, pentru=pentru, sid=sid)
    if method != "POST" or len(sub) != 1:
        raise _RutaNecunoscuta("/brainstorming/" + "/".join(rest))
    actiune = sub[0]
    text = d.get("text") or ""
    dovada = d.get("dovada") or ""
    if actiune == "faza":
        return 200, gandire.set_brainstorm_phase(c, bid, de, d.get("la"))
    if actiune == "propuneri":
        return 201, {"id": gandire.submit_proposal(c, bid, de, text, dovada_convingere=dovada)}
    if actiune == "cartografie":
        return 200, gandire.cartograph(c, bid, de,
                                       prag_similaritate=float(d.get("prag") or 0.45))
    if actiune == "contraargumente":
        return 201, {"id": gandire.add_counterargument(c, bid, de, _int(d.get("tinta")),
                                                       text, dovada_convingere=dovada)}
    if actiune == "steelman":
        return 201, {"id": gandire.add_steelman(c, bid, de, _int(d.get("tinta")), text)}
    if actiune == "hibrizi":
        return 201, {"id": gandire.add_hybrid(c, bid, de, text, d.get("parinti") or [])}
    if actiune == "sinteza":
        return 201, {"id": gandire.add_synthesis(c, bid, de, text,
                                                 castigator=d.get("castigator"))}
    if actiune == "minoritate":
        return 201, {"id": gandire.add_minority_report(c, bid, de, text,
                                                       dovada_convingere=dovada)}
    if actiune == "experiment":
        return 201, {"id": gandire.add_experiment(c, bid, de, text)}
    if actiune == "premortem":
        return 201, {"id": gandire.add_premortem(c, bid, de, text)}
    if actiune == "pozitie":
        return 201, {"id": gandire.change_position(c, bid, de, text)}
    if actiune == "decide":
        return 200, gandire.decide_brainstorm(
            c, bid, de, d.get("decizie"), motiv=d.get("motiv") or "",
            fara_contraargument=_bool(d.get("fara_contraargument")))
    raise _RutaNecunoscuta("/brainstorming/" + "/".join(rest))
