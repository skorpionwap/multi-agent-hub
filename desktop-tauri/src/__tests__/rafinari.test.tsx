import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MockApi } from "../api/mock";
import type { ViewProps } from "../components/context";
import { Chat } from "../views/Chat";
import { InviteAgentDialog } from "../components/Dialogs";
import { setMentionNames } from "../lib/md";

async function makeCtx(overrides: Partial<ViewProps> = {}): Promise<ViewProps> {
  const api = new MockApi();
  const snap = await api.getSnapshot();
  setMentionNames(snap.participants.map((p) => p.handle));
  return {
    snap, api, sid: snap.session.id,
    act: async (fn, _success) => { await fn(); },
    toast: vi.fn(),
    openDoc: vi.fn(), goTab: vi.fn(), jumpMsg: vi.fn(), replyTo: vi.fn(),
    openDialog: vi.fn(), closeDialog: vi.fn(), ctxMenu: vi.fn(),
    dismissed: new Set(), setDismissed: vi.fn(),
    unreadDocs: new Set<string>(), markDocSeen: vi.fn(),
    docName: "", setDocName: vi.fn(),
    wideRead: false, setWideRead: vi.fn(),
    inspector: null, setInspector: vi.fn(),
    refresh: vi.fn(),
    ...overrides,
  };
}

describe("rafinări: adresare vizibilă în composer", () => {
  it("destinatar ACP (nu consilier) primește @handle vizibil + cheie de idempotență", async () => {
    const ctx = await makeCtx();
    const spy = vi.spyOn(ctx.api, "postMessage");
    render(<Chat ctx={ctx} onUnread={vi.fn()} />);
    const selects = document.querySelectorAll("select");
    fireEvent.change(selects[1], { target: { value: "claude-acp" } });
    const ta = screen.getByPlaceholderText(/Scrie ca owner/);
    fireEvent.change(ta, { target: { value: "verifică planul" } });
    fireEvent.keyDown(ta, { key: "Enter" });
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(spy.mock.calls[0][1]).toBe("@claude-acp verifică planul");
    expect(spy.mock.calls[0][6]).toBeTruthy(); // idempotencyKey
  });

  it("butonul @ inserează mențiunea destinatarului ales", async () => {
    const ctx = await makeCtx();
    render(<Chat ctx={ctx} onUnread={vi.fn()} />);
    const selects = document.querySelectorAll("select");
    fireEvent.change(selects[1], { target: { value: "opencode-verifier" } });
    fireEvent.click(screen.getByLabelText("Menționează un agent"));
    const ta = screen.getByPlaceholderText(/Scrie ca owner/) as HTMLTextAreaElement;
    await waitFor(() => expect(ta.value).toContain("@opencode-verifier "));
  });
});

describe("rafinări: implicit deplin la invitare", () => {
  it("dialogul de invitare pornește cu Acces deplin preselectat", async () => {
    const ctx = await makeCtx();
    render(<InviteAgentDialog ctx={ctx} />);
    const select = screen.getByDisplayValue(/Acces deplin/) as HTMLSelectElement;
    expect(select.value).toBe("deplin");
  });

  it("mock: invitarea fără mod dă deplin", async () => {
    const api = new MockApi();
    await api.inviteAgent("acp-complet", {
      preset: "opencode", model: "", handle: "nou-agent", role: "test",
      cwd: "/tmp/proiect", task: "Salut",
    });
    const snap = await api.getSnapshot();
    const agent = snap.agents.find((a) => a.handle === "nou-agent");
    expect(agent?.permissionMode).toBe("deplin");
  });
});
