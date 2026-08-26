"""Persistent call/conversation history.

Every softphone session and WhatsApp conversation lands here as a
CallRecord: who, when, how long, and the full transcript (caller vs
agent). Stored as JSON in data/ so it survives restarts — no DB needed
at this scale (capped rolling window).
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path

logger = logging.getLogger("vox.history")


class HistoryStore:
    def __init__(self, path: Path, max_records: int = 400):
        self.path = Path(path)
        self.max_records = max_records
        self._records: dict[str, dict] = {}
        self._order: list[str] = []            # newest last
        self._load()

    # ── persistence ────────────────────────────────────────────────────
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text())
            for r in raw:
                self._records[r["id"]] = r
                self._order.append(r["id"])
        except Exception:
            logger.exception("history file corrupt — starting fresh")

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = [self._records[rid] for rid in self._order]
            self.path.write_text(json.dumps(data, ensure_ascii=False))
        except OSError as exc:
            logger.warning("history save failed: %s", exc)

    def _prune(self) -> None:
        while len(self._order) > self.max_records:
            old = self._order.pop(0)
            self._records.pop(old, None)

    # ── write API ───────────────────────────────────────────────────────
    def begin(self, channel: str, peer: str, name: str = "",
              direction: str = "outbound", meta: dict | None = None) -> str:
        rid = uuid.uuid4().hex[:12]
        rec = {
            "id": rid,
            "channel": channel,                # softphone | whatsapp
            "peer": peer,                      # extension / jid / number
            "name": name,
            "direction": direction,
            "started_at": time.time(),
            "ended_at": None,
            "duration_s": None,
            "turns": [],                       # {role, text, ts}
            "meta": meta or {},                # providers used, ms totals…
        }
        self._records[rid] = rec
        self._order.append(rid)
        self._prune()
        self._save()
        return rid

    def add_turn(self, rid: str, role: str, text: str,
                 extra: dict | None = None) -> None:
        rec = self._records.get(rid)
        if not rec or not text:
            return
        turn = {"role": role, "text": text, "ts": time.time()}
        if extra:
            turn.update(extra)
        rec["turns"].append(turn)
        self._save()

    def finish(self, rid: str, duration_s: float | None = None,
               meta: dict | None = None) -> dict | None:
        rec = self._records.get(rid)
        if not rec:
            return None
        rec["ended_at"] = time.time()
        rec["duration_s"] = round(
            duration_s if duration_s is not None
            else rec["ended_at"] - rec["started_at"], 1)
        if meta:
            rec["meta"].update(meta)
        self._save()
        return rec

    def delete(self, rid: str) -> bool:
        if rid not in self._records:
            return False
        del self._records[rid]
        self._order.remove(rid)
        self._save()
        return True

    # ── read API ────────────────────────────────────────────────────────
    @staticmethod
    def _summary(rec: dict) -> dict:
        open_rec = rec["ended_at"] is None
        duration = rec["duration_s"]
        if duration is None:
            duration = round((rec.get("turns")[-1]["ts"]
                              if rec["turns"] else time.time())
                             - rec["started_at"], 1)
        return {
            "id": rec["id"],
            "channel": rec["channel"],
            "peer": rec["peer"],
            "name": rec["name"],
            "direction": rec["direction"],
            "started_at": rec["started_at"],
            "ended_at": rec["ended_at"],
            "open": open_rec,
            "duration_s": max(duration, 0),
            "turn_count": len(rec["turns"]),
            "last_text": rec["turns"][-1]["text"][:90] if rec["turns"] else "",
            "providers": sorted({t.get("provider") for t in rec["turns"]
                                 if t.get("provider")}),
        }

    def list_summaries(self, limit: int = 100, channel: str | None = None,
                       q: str | None = None) -> list[dict]:
        out = []
        needle = (q or "").lower()
        for rid in reversed(self._order):          # newest first
            rec = self._records[rid]
            if channel and rec["channel"] != channel:
                continue
            if needle and needle not in json.dumps(
                    [rec["peer"], rec["name"],
                     *(t["text"] for t in rec["turns"])]).lower():
                continue
            out.append(self._summary(rec))
            if len(out) >= limit:
                break
        return out

    def get_full(self, rid: str) -> dict | None:
        rec = self._records.get(rid)
        if not rec:
            return None
        return {**self._summary(rec), "turns": rec["turns"], "meta": rec["meta"]}
