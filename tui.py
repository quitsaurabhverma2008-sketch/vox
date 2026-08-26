"""VOX Terminal UI — full-screen dashboard for the running agent.

    python tui.py          # while `python main.py` serves localhost:8000

Built with Textual (reactive TUI). This process is a *client*: every
panel polls the REST API / log WebSocket of the server, so the TUI can
run on this machine or over SSH pointing at a headless box
(VOX_URL=http://192.168.x.x:8000 python tui.py).
"""
from __future__ import annotations

import asyncio
import json
import os
import time

import httpx
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Label,
    RichLog,
    Static,
)

VOX_URL = os.getenv("VOX_URL", "http://127.0.0.1:8000").rstrip("/")
POLL_S = 3.0


def _fmt_dur(s: float | None) -> str:
    if s is None:
        return "–"
    m, r = divmod(int(s), 60)
    return f"{m}m{r:02d}s" if m else f"{r}s"


class StatCard(Static):
    DEFAULT_CSS = """
    StatCard {
        border: round $accent;
        padding: 0 1;
        width: 1fr;
        height: auto;
    }
    """


class StatusPane(Vertical):
    DEFAULT_CSS = """
    StatusPane { padding: 1 2; }
    #stat-row { height: auto; }
    #engines   { margin-top: 1; }
    """

    def compose(self) -> ComposeResult:
        yield Horizontal(
            StatCard(id="c-cpu"), StatCard(id="c-ram"),
            StatCard(id="c-calls"), StatCard(id="c-sess"),
            id="stat-row",
        )
        yield Static("", id="engines")

    def render_health(self, h: dict) -> None:
        def card(sel: str, title: str, value: str, sub: str = "") -> None:
            self.query_one(sel).update(
                f"[b]{title}[/]\n[bold cyan]{value}[/]"
                + (f"\n[dim]{sub}[/]" if sub else ""))

        card("#c-cpu", "CPU", f"{h.get('cpu_percent', 0):.0f}%")
        card("#c-ram", "RAM", f"{h.get('ram_percent', 0):.0f}%",
             f"{h.get('ram_used_mb', 0)}MB")
        card("#c-calls", "Calls", str(h.get("active_calls", 0)),
             f"{h.get('sessions', 0)} sessions")
        card("#c-sess", "Uptime", _fmt_dur(h.get("uptime_s")))

        eng = h.get("engines", {})
        stt = eng.get("stt", {})
        llm = eng.get("llm", {})

        def dot(ok: bool) -> str:
            return "[green]●[/]" if ok else "[red]●[/]"

        primary = llm.get("primary", "–")
        chain = " → ".join(llm.get("chain", [])[:5])
        self.query_one("#engines").update(
            f"\n[bold]ENGINES[/]\n"
            f"  {dot(stt.get('status') == 'ready')} Whisper [dim]{stt.get('model','')}"
            f" · {str(stt.get('device','')).upper()}[/]\n"
            f"  {dot(bool(llm.get('ollama_available')))} Ollama "
            f"[dim]{llm.get('ollama_model','')}[/]   "
            f"{dot(bool(llm.get('groq_configured')))} Groq\n"
            f"  {dot(True)} Edge-TTS   {dot(True)} Extensions"
            f"[dim] ({h.get('extensions', 0)})[/]\n"
            f"\n[bold]ACTIVE BRAIN[/]  [yellow]{primary}[/]\n"
            f"[dim]chain: {chain}…[/]"
        )


class VoxTUI(App):
    TITLE = "VOX · AI Calling Agent"
    SUB_TITLE = "terminal control room"

    CSS = """
    Screen { layout: vertical; }
    #panes { height: 1fr; }
    DataTable { height: 100%; }
    RichLog { border: round $accent; }
    .offline-msg { padding: 1 2; color: $error; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh", "Refresh"),
        Binding("b", "browser", "Open Web"),
        Binding("t", "test_brain", "Test brain"),
    ]

    panes = {
        "status": "① Status",
        "providers": "② Providers",
        "history": "③ History",
        "logs": "④ Live Logs",
    }

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Vertical(id="panes"):
            yield StatusPane(id="pane-status")
            yield DataTable(id="pane-providers")
            yield DataTable(id="pane-history")
            yield RichLog(id="pane-logs", wrap=True, markup=True)
        yield Footer()

    def on_mount(self) -> None:
        prov = self.query_one("#pane-providers", DataTable)
        prov.add_columns("Provider", "Tier", "Key", "Up", "Models")
        hist = self.query_one("#pane-history", DataTable)
        hist.add_columns("When", "Channel", "Peer", "Dur", "Turns", "Last said")

        self._switch("status")
        self.set_interval(POLL_S, self._tick_status)
        self.set_interval(POLL_S * 4, self.action_refresh)
        self.set_interval(1.0, self._drain_logs)
        self.action_refresh()
        self._start_log_ws()

    # ── pane switching ────────────────────────────────────────────────
    def _switch(self, name: str) -> None:
        ids = {"status": "#pane-status", "providers": "#pane-providers",
               "history": "#pane-history", "logs": "#pane-logs"}
        order = ["status", "providers", "history", "logs"]
        idx = order.index(name)
        self.sub_title = self.panes[name]
        for n, sel in ids.items():
            self.query_one(sel).display = n == name

    def key_1(self) -> None: self._switch("status")
    def key_2(self) -> None: self._switch("providers")
    def key_3(self) -> None: self._switch("history")
    def key_4(self) -> None: self._switch("logs")

    # ── data workers ──────────────────────────────────────────────────
    async def _tick_status(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=4) as c:
                h = (await c.get(f"{VOX_URL}/api/health")).json()
            self.query_one(StatusPane).render_health(h)
            self._primary = h.get("engines", {}).get("llm", {}).get("primary")
            self._online = True
        except Exception:
            if getattr(self, "_online", True):
                self._offline_note()
            self._online = False

    def _offline_note(self) -> None:
        try:
            self.query_one(StatusPane).query_one("#engines").update(
                "[red]✗ Server offline[/]\n[dim]Start it:"
                "  python main.py   (ya VOX_URL env se door ka box)[/]")
        except Exception:
            pass

    async def action_refresh(self) -> None:
        await self._fill_providers()
        await self._fill_history()

    async def _fill_providers(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                rows = (await c.get(f"{VOX_URL}/api/providers")).json()
        except Exception:
            return
        t = self.query_one("#pane-providers", DataTable)
        t.clear()
        for p in rows:
            t.add_row(
                p["name"],
                {"free": "[green]FREE[/]", "freemium": "[cyan]FREE-TIER[/]",
                 "paid": "[yellow]PAID[/]"}.get(p["tier"], p["tier"]),
                p["key_masked"] or ("—" if p["kind"] == "local" else "·"),
                "[green]●[/]" if p["reachable"] else "[red]●[/]",
                "",  # filled below from cache endpoint lazily
                key=p["id"],
            )

    async def _fill_history(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                rows = (await c.get(f"{VOX_URL}/api/history",
                                    params={"limit": 40})).json()
        except Exception:
            return
        t = self.query_one("#pane-history", DataTable)
        t.clear()
        tfmt = "%d %b %H:%M"
        for r in rows:
            t.add_row(
                time.strftime(tfmt, time.localtime(r["started_at"])),
                f"[cyan]{r['channel']}[/]",
                f"{r['peer']}" + (f" · {r['name']}" if r["name"] else ""),
                _fmt_dur(r["duration_s"]),
                str(r["turn_count"]),
                (r["last_text"][:60] + "…") if len(r["last_text"]) > 60
                else (r["last_text"] or "·"),
                key=r["id"],
            )

    # ── live logs over WebSocket ──────────────────────────────────────
    def _start_log_ws(self) -> None:
        self.run_worker(self._log_ws_worker(), exclusive=True, group="logs")

    async def _log_ws_worker(self) -> None:
        import websockets

        log = self.query_one("#pane-logs", RichLog)
        while True:
            try:
                async with websockets.connect(
                        VOX_URL.replace("http", "ws") + "/ws/logs",
                        open_timeout=5) as ws:
                    async for raw in ws:
                        d = json.loads(raw)
                        if d.get("type") != "log":
                            continue
                        colour = {"warn": "yellow", "error": "red",
                                  "ok": "green"}.get(d.get("level"), "white")
                        ts = time.strftime("%H:%M:%S",
                                           time.localtime(d.get("ts", 0)))
                        log.write(f"[dim]{ts}[/] [{colour}]{d['message']}[/]")
            except Exception:
                log.write("[red]log stream lost — retrying in 4s…[/]")
                await asyncio.sleep(4)

    # ── actions ───────────────────────────────────────────────────────
    async def action_test_brain(self) -> None:
        log = self.query_one("#pane-logs", RichLog)
        pid = getattr(self, "_primary", None) or "ollama"
        try:
            async with httpx.AsyncClient(timeout=40) as c:
                r = await c.post(f"{VOX_URL}/api/providers/{pid}/test")
                d = r.json()
            msg = (f"[bold green]brain OK[/] {pid}/{d.get('model')} · "
                   f"{d.get('latency_ms')}ms “{d.get('text', '')[:48]}”"
                   if r.status_code == 200
                   else f"[red]brain FAIL ({pid})[/] {d.get('detail', '')}")
        except Exception as exc:
            msg = f"[red]brain FAIL[/] {exc}"
        log.write(msg)

    def action_browser(self) -> None:
        import webbrowser
        webbrowser.open(VOX_URL)


def main() -> None:
    VoxTUI().run()


if __name__ == "__main__":
    main()
