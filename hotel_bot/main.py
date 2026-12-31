"""Runs the hotel day: syncs state, assigns rooms, schedules cleaners and
repairs, answers messages and handles notices."""
import json
import os
import re
import sys
import time
import traceback
from datetime import date, datetime

from .api import Api
from .brain import (
    RANK, INF, parse_time, parse_checkout, norm_room, canon_id, room_type,
    rank_of, floor_of, comment_prefs, classify_message, reply_for, parse_notice,
)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(HERE, "bot_state.json")
LOG_DIR = os.path.join(HERE, "logs")


class HotelBot:
    def __init__(self, key, log_dir=LOG_DIR, state_file=STATE_FILE, quiet=False):
        self.api = Api(key)
        self.state_file = state_file
        self.log_dir = log_dir
        self.today = date.today()
        self.quiet = quiet
        self.hotel_time = "??:??"
        self.now = 0
        self.tick_no = 0
        self.finished_at_start = False
        self._reset()
        os.makedirs(self.log_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_path = os.path.join(self.log_dir, f"run_{ts}.log")
        self.raw_path = os.path.join(self.log_dir, f"run_{ts}_raw.json")
        self.raw_dumped = False
        self._init_day()

    # ------------------------------------------------------------ logging
    def log(self, msg):
        line = f"[{self.hotel_time}] {msg}"
        if not self.quiet:
            print(line, flush=True)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    # ------------------------------------------------------------ state
    def _reset(self):
        self.fingerprint = None
        self.events_after = 0
        self.responded = set()
        self.assigned = {}
        self.cancelled = set()
        self.checked_out = set()
        self.lost = set()
        self.arrived = set()
        self.arrived_at = {}
        self.notices = []
        self.clean_dispatch = {}
        self.cleaner_next_free = 0
        self.dirty_since = {}
        self.repairs = {}          # room -> {"start": hotel min}
        self.pending_repairs = []
        self.repair_next_free = 0
        self.pending_replies = []
        self.bk = {}               # canon id -> booking dict
        self.raw_ids = {}          # canon id -> id exactly as the API gave it
        self.ev_fields = {}        # canon id -> fields supplied by events
        self.seen_events = []
        self.assign_fail = {}

    def _state_dict(self):
        return {
            "fingerprint": self.fingerprint,
            "events_after": self.events_after,
            "responded": sorted(self.responded),
            "assigned": self.assigned,
            "cancelled": sorted(self.cancelled),
            "checked_out": sorted(self.checked_out),
            "lost": sorted(self.lost),
            "arrived": sorted(self.arrived),
            "arrived_at": self.arrived_at,
            "notices": self.notices,
            "clean_dispatch": self.clean_dispatch,
            "cleaner_next_free": self.cleaner_next_free,
            "dirty_since": self.dirty_since,
            "repairs": self.repairs,
            "pending_repairs": self.pending_repairs,
            "repair_next_free": self.repair_next_free,
            "pending_replies": self.pending_replies,
            "bk": self.bk,
            "raw_ids": self.raw_ids,
            "ev_fields": self.ev_fields,
            "seen_events": self.seen_events[-500:],
        }

    def _save_state(self):
        try:
            with open(self.state_file, "w", encoding="utf-8") as f:
                json.dump(self._state_dict(), f)
        except Exception as e:
            self.log(f"[warn] could not save state: {e}")

    def _read_state(self):
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _restore(self, d):
        self.fingerprint = d.get("fingerprint")
        self.events_after = int(d.get("events_after", 0) or 0)
        self.responded = set(d.get("responded", []))
        self.assigned = {str(k): str(v) for k, v in (d.get("assigned") or {}).items()}
        self.cancelled = set(d.get("cancelled", []))
        self.checked_out = set(d.get("checked_out", []))
        self.lost = set(d.get("lost", []))
        self.arrived = set(d.get("arrived", []))
        self.arrived_at = {str(k): int(v) for k, v in (d.get("arrived_at") or {}).items()}
        self.notices = d.get("notices", [])
        self.clean_dispatch = {str(k): int(v) for k, v in (d.get("clean_dispatch") or {}).items()}
        self.cleaner_next_free = int(d.get("cleaner_next_free", 0) or 0)
        self.dirty_since = {str(k): int(v) for k, v in (d.get("dirty_since") or {}).items()}
        self.repairs = d.get("repairs", {}) or {}
        self.pending_repairs = [str(r) for r in (d.get("pending_repairs") or [])]
        self.repair_next_free = int(d.get("repair_next_free", 0) or 0)
        self.pending_replies = d.get("pending_replies", []) or []
        self.bk = d.get("bk", {}) or {}
        self.raw_ids = d.get("raw_ids", {}) or {}
        self.ev_fields = d.get("ev_fields", {}) or {}
        self.seen_events = d.get("seen_events", []) or []

    @staticmethod
    def _fingerprint(events):
        if not events:
            return None
        e = events[0]
        d = e.get("data") or {}
        key = d.get("booking_id") or d.get("message_id") or d.get("room") or d.get("text", "")
        return f"{e.get('event_id')}|{e.get('type')}|{e.get('occurred_at')}|{str(key)[:60]}"

    def _init_day(self):
        st = self.api.get("/status")
        if isinstance(st, dict) and "error" not in st and st.get("finished"):
            self.hotel_time = st.get("hotel_time", "??:??")
            self.log("hotel day is already finished at startup")
            self.finished_at_start = True
            return
        ev = self.api.get("/events?after=0")
        events = ev.get("events", []) if isinstance(ev, dict) else []
        fp = self._fingerprint(events)
        saved = self._read_state()
        if saved and fp and saved.get("fingerprint") == fp:
            self._restore(saved)
            self.log(f"restored state from previous run (events_after={self.events_after})")
        else:
            self._reset()
            self.fingerprint = fp
            self.log("starting fresh for this day")

    # ------------------------------------------------------------ helpers
    def _active(self, bid):
        if bid in self.cancelled or bid in self.checked_out or bid in self.lost:
            return False
        b = self.bk.get(bid)
        if not b:
            return False
        st = str(b.get("status") or "").lower()
        if st in ("cancelled", "canceled", "checked_out", "lost", "left", "no_show", "noshow"):
            return False
        return True

    def _inhouse_map(self, rooms):
        out = {}
        for rm, r in rooms.items():
            ob = r.get("occupied_by")
            if ob not in (None, "", 0, "None"):
                out[canon_id(ob)] = rm
        return out

    def _room_of(self, bid, rooms):
        for rm, r in rooms.items():
            ob = r.get("occupied_by")
            if ob not in (None, "", 0, "None") and canon_id(ob) == bid:
                return rm
        return None

    def _assign(self, bid, room):
        payload_id = self.raw_ids.get(bid, bid)
        try:
            payload_room = int(room)
        except Exception:
            payload_room = room
        res = self.api.post("/assign", {"booking_id": payload_id, "room": payload_room})
        if isinstance(res, dict) and "error" not in res:
            return True
        self.log(f"    POST /assign {bid}->{room} failed: {res}")
        return False

    def _send_reply(self, mid, text, topics, escalate):
        res = self.api.post("/reply", {"message_id": mid, "text": text,
                                       "topics": topics, "escalate": escalate})
        if isinstance(res, dict) and "error" not in res:
            return True
        err = str(res.get("error", "") if isinstance(res, dict) else res).lower()
        if "already" in err:
            return True
        self.log(f"    reply {mid} failed: {res}")
        return False

    # ------------------------------------------------------------ fetching
    def _fetch_bookings(self):
        all_b = []
        report_time = None
        page = 1
        while page <= 30:
            bd = self.api.get(f"/bookings?page={page}")
            if not isinstance(bd, dict) or "error" in bd:
                if page == 1:
                    self.log(f"[err] /bookings: {bd}")
                break
            if report_time is None:
                report_time = bd.get("report_time")
            all_b.extend(bd.get("bookings", []) or [])
            pages = int(bd.get("pages", 1) or 1)
            if page >= pages:
                break
            page += 1
        return all_b, report_time

    def _fetch_events(self):
        out = []
        for _ in range(10):
            ev = self.api.get(f"/events?after={self.events_after}")
            if not isinstance(ev, dict) or "error" in ev:
                if isinstance(ev, dict) and ev.get("status") == 410:
                    return out
                if ev:
                    self.log(f"[err] /events: {ev}")
                break
            batch = ev.get("events", []) or []
            out.extend(batch)
            nxt = ev.get("next")
            try:
                nxt_i = int(nxt) if nxt is not None else 0
            except Exception:
                nxt_i = 0
            max_id = max((e.get("event_id", 0) for e in batch if isinstance(e.get("event_id"), int)), default=0)
            new_after = max(nxt_i, max_id, self.events_after)
            if not batch:
                break
            if new_after == self.events_after:
                break
            self.events_after = new_after
            if len(batch) < 50:
                break
        return out

    # ------------------------------------------------------------ model merge
    def _merge_report(self, report, now):
        for rb in report:
            bid = canon_id(rb.get("booking_id"))
            if not bid:
                continue
            raw = rb.get("booking_id")
            if raw is not None:
                self.raw_ids[bid] = raw
            b = self.bk.setdefault(bid, {"id": bid})
            evf = set(self.ev_fields.get(bid, []))
            for k in ("guest", "room_type", "children", "step_free", "nights", "comment"):
                if k in rb and rb[k] is not None and k not in evf:
                    b[k] = rb[k]
            if rb.get("checkout_due") is not None:
                b["checkout_due"] = rb["checkout_due"]
                co, is_today = parse_checkout(rb["checkout_due"], self.today)
                b["checkout"] = co
                b["checkout_today"] = is_today
            if rb.get("arrival_time") is not None and "arrival" not in evf:
                b["arrival_str"] = rb["arrival_time"]
                b["arrival"] = parse_time(rb["arrival_time"])
            st = str(rb.get("status") or "").lower()
            if st in ("cancelled", "canceled"):
                self.cancelled.add(bid)
            elif st == "checked_out":
                self.checked_out.add(bid)
            elif st in ("lost", "left", "no_show", "noshow", "no-show"):
                self.lost.add(bid)
            rroom = rb.get("room")
            if rroom not in (None, "", 0) and bid not in self.cancelled:
                rr = norm_room(rroom)
                if bid not in self.assigned and bid not in self.checked_out and bid not in self.lost:
                    self.assigned[bid] = rr

    def _apply_booking_event(self, d, now):
        bid = canon_id(d.get("booking_id"))
        if not bid:
            return
        self.raw_ids[bid] = d.get("booking_id")
        b = self.bk.setdefault(bid, {"id": bid})
        evf = set(self.ev_fields.get(bid, []))
        for k in ("guest", "room_type", "children", "step_free", "nights", "comment"):
            if k in d and d[k] is not None:
                b[k] = d[k]
                evf.add(k)
        if d.get("arrival_time") is not None:
            b["arrival_str"] = d["arrival_time"]
            b["arrival"] = parse_time(d["arrival_time"])
            evf.add("arrival")
            evf.add("arrival_str")
        if d.get("checkout_due") is not None:
            b["checkout_due"] = d["checkout_due"]
            co, is_today = parse_checkout(d["checkout_due"], self.today)
            b["checkout"] = co
            b["checkout_today"] = is_today
        st = str(d.get("status") or "").lower()
        if st in ("cancelled", "canceled"):
            self.cancelled.add(bid)
        elif st == "checked_out":
            self.checked_out.add(bid)
        elif st in ("lost", "left", "no_show", "noshow"):
            self.lost.add(bid)
        if d.get("room") not in (None, "", 0) and bid not in self.cancelled:
            self.assigned[bid] = norm_room(d["room"])
        self.ev_fields[bid] = sorted(evf)

    def _brief_booking(self, d):
        keep = ("booking_id", "guest", "room_type", "children", "step_free", "nights",
                "arrival_time", "checkout_due", "comment", "room", "status")
        return {k: d[k] for k in keep if k in d}

    # ------------------------------------------------------------ events
    def _process_event(self, ev, rooms, now):
        eid = ev.get("event_id")
        if eid is not None:
            if eid in self.seen_events:
                return
            self.seen_events.append(eid)
            if len(self.seen_events) > 2000:
                self.seen_events = self.seen_events[-1000:]
        if self.fingerprint is None:
            self.fingerprint = self._fingerprint([ev])
        etype = ev.get("type")
        d = ev.get("data") or {}
        etime = parse_time(ev.get("occurred_at"))
        if etime is None:
            etime = now

        if etype in ("booking.created", "booking.changed"):
            self._apply_booking_event(d, now)
            self.log(f"EVENT {etype}: {self._brief_booking(d)}")
        elif etype == "booking.cancelled":
            bid = canon_id(d.get("booking_id"))
            if bid:
                self.cancelled.add(bid)
                self.assigned.pop(bid, None)
                b = self.bk.setdefault(bid, {"id": bid})
                b["status"] = "cancelled"
                self.log(f"EVENT booking.cancelled: {bid} ({b.get('guest', '')})")
        elif etype == "guest.arrived":
            bid = canon_id(d.get("booking_id"))
            if bid:
                self.arrived.add(bid)
                self.arrived_at.setdefault(bid, etime)
                self.log(f"EVENT guest.arrived: {bid} ({self.bk.get(bid, {}).get('guest', '')})")
        elif etype == "guest.checked_out":
            bid = canon_id(d.get("booking_id"))
            rm = norm_room(d.get("room")) if d.get("room") is not None else None
            if bid:
                self.checked_out.add(bid)
                self.assigned.pop(bid, None)
                b = self.bk.setdefault(bid, {"id": bid})
                b["status"] = "checked_out"
            if rm:
                if rm in rooms:
                    rooms[rm]["occupied_by"] = None
                    rooms[rm]["clean"] = False
                    rooms[rm]["cleaner_inside"] = False
                self.dirty_since[rm] = etime
                self.clean_dispatch.pop(rm, None)
            self.log(f"EVENT guest.checked_out: {bid} room {rm}")
        elif etype == "message.received":
            self._handle_message(d, rooms, now)
        elif etype == "cleaning.finished":
            rm = norm_room(d.get("room")) if d.get("room") is not None else None
            if rm:
                if rm in rooms:
                    rooms[rm]["clean"] = True
                    rooms[rm]["cleaner_inside"] = False
                self.clean_dispatch.pop(rm, None)
                self.dirty_since.pop(rm, None)
            self.log(f"EVENT cleaning.finished: {rm}")
        elif etype == "repair.finished":
            rm = norm_room(d.get("room")) if d.get("room") is not None else None
            if rm:
                self.repairs.pop(rm, None)
                if rm in self.pending_repairs:
                    self.pending_repairs.remove(rm)
            self.log(f"EVENT repair.finished: {rm}")
        elif etype == "notice":
            text = d.get("text", "")
            rooms_n, dl, hu, _ = parse_notice(text, now)
            if not any(n.get("id") == eid for n in self.notices):
                self.notices.append({"id": eid, "rooms": rooms_n, "deadline": dl,
                                     "hold_until": hu, "text": text, "received": now})
            self.log(f"*** NOTICE: {text}")
            self.log(f"    parsed rooms={rooms_n} deadline={dl} hold_until={hu}")
        else:
            self.log(f"EVENT {etype}: {d}")

    def _handle_message(self, d, rooms, now):
        mid_raw = d.get("message_id")
        if mid_raw is None:
            return
        mid = str(mid_raw)
        if mid in self.responded or any(p.get("message_id") == mid for p in self.pending_replies):
            return
        bid = canon_id(d.get("booking_id"))
        text = d.get("text", "")
        topics, escalate, needs_repair = classify_message(text)
        b = self.bk.get(bid, {})
        room = (self._room_of(bid, rooms) or self.assigned.get(bid)
                or (norm_room(b["room"]) if b.get("room") else None))
        reply = reply_for(topics, room)
        self.log(f"EVENT message.received {mid} from {bid} ({b.get('guest', '?')}): {text!r}")
        self.log(f"--> reply {mid}: topics={topics} escalate={escalate} room={room} repair={needs_repair}")
        ok = self._send_reply(mid, reply, topics, escalate)
        if ok:
            self.responded.add(mid)
            if needs_repair and room:
                self._request_repair(norm_room(room), now)
            self._save_state()
        else:
            self.pending_replies.append({"message_id": mid, "text": reply, "topics": topics,
                                         "escalate": escalate, "room": room, "repair": needs_repair})

    def _retry_replies(self, rooms, now):
        for p in list(self.pending_replies):
            mid = p.get("message_id")
            if mid in self.responded:
                self.pending_replies.remove(p)
                continue
            if self._send_reply(mid, p["text"], p["topics"], p["escalate"]):
                self.responded.add(mid)
                self.pending_replies.remove(p)
                self.log(f"--> reply {mid} sent on retry")
                if p.get("repair") and p.get("room"):
                    self._request_repair(norm_room(p["room"]), now)

    def _request_repair(self, room, now):
        room = norm_room(room)
        if room in self.repairs or room in self.pending_repairs:
            return
        self.pending_repairs.append(room)
        self.log(f"--> repair queued for room {room}")

    # ------------------------------------------------------------ tick steps
    def _sync_cleaning(self, rooms, now):
        for rm in list(self.clean_dispatch):
            r = rooms.get(rm)
            if r is None:
                self.clean_dispatch.pop(rm, None)
                continue
            if r["clean"] and not r["cleaner_inside"]:
                self.clean_dispatch.pop(rm, None)
            elif now > self.clean_dispatch[rm] + 35:
                self.clean_dispatch.pop(rm, None)
        for rm, r in rooms.items():
            if r["cleaner_inside"] and rm not in self.clean_dispatch:
                self.clean_dispatch[rm] = now
        for rm, r in rooms.items():
            if r["clean"]:
                self.dirty_since.pop(rm, None)
            elif not r["occupied_by"] and rm not in self.dirty_since:
                self.dirty_since[rm] = now

    def _update_lost(self, rooms, now):
        inhouse = self._inhouse_map(rooms)
        for bid, b in list(self.bk.items()):
            if not self._active(bid) or bid in inhouse:
                continue
            arr = b.get("arrival")
            if arr is None:
                continue
            if arr <= now and now > arr + 31:
                self.lost.add(bid)
                self.assigned.pop(bid, None)
                self.log(f"--> booking {bid} ({b.get('guest', '')}) lost: waited 30 min past arrival {arr} (now {now})")

    def _handle_notices(self, rooms, now):
        self.notices = [n for n in self.notices if now < n["hold_until"]]
        if not self.notices:
            return
        blocked = set()
        for n in self.notices:
            blocked.update(n["rooms"])
        for n in self.notices:
            for rm in n["rooms"]:
                r = rooms.get(rm)
                if not r:
                    continue
                ob = r.get("occupied_by")
                if ob not in (None, "", 0, "None"):
                    bid = canon_id(ob)
                    self._move_notice_occupant(bid, rm, rooms, blocked, now)

    def _move_notice_occupant(self, bid, src, rooms, blocked, now):
        b = self.bk.get(bid)
        if not b:
            b = {"id": bid, "room_type": "single", "step_free": False, "children": 0, "nights": 1}
        target = self._pick_target_room(b, rooms, blocked, now, exclude={src}, reserved_ok=False)
        if target is None:
            target = self._pick_target_room(b, rooms, blocked, now, exclude={src}, reserved_ok=True)
        if target is None:
            self.log(f"    notice: NO room to move occupant {bid} out of {src}; retrying next tick")
            return
        if self._assign(bid, target):
            rooms[src]["occupied_by"] = None
            rooms[src]["clean"] = False
            rooms[src]["cleaner_inside"] = False
            self.dirty_since[src] = now
            self.clean_dispatch.pop(src, None)
            rooms[target]["occupied_by"] = self.raw_ids.get(bid, bid)
            self.assigned[bid] = target
            b["room"] = target
            self.log(f"--> moved occupant {bid} ({b.get('guest', '')}) out of notice room {src} to {target}")
        else:
            self.log(f"    notice: move {bid} {src}->{target} failed")

    def _pick_target_room(self, b, rooms, blocked, now, exclude=None, reserved_ok=False):
        exclude = exclude or set()
        p = comment_prefs(b.get("comment"), b)
        inhouse_rooms = set(rm for rm, r in rooms.items()
                            if r.get("occupied_by") not in (None, "", 0, "None"))
        reserved = set()
        for obid, orm in self.assigned.items():
            if obid != b.get("id") and self._active(obid) and orm:
                reserved.add(orm)
        best = None
        best_cost = None
        for rm, r in rooms.items():
            if rm in exclude or rm in blocked or rm in inhouse_rooms:
                continue
            if r.get("cleaner_inside"):
                continue
            rk = rank_of(rm)
            if rk < p["min_rank"]:
                continue
            fl = floor_of(rm)
            if p["step_free"] and fl != 1:
                continue
            if not reserved_ok and rm in reserved:
                continue
            cost = (rk - p["min_rank"]) * 100
            if not p["step_free"] and fl == 1:
                cost += 30
            if rk == 3 and p["min_rank"] < 3:
                cost += 20
            if p["floor_exact"]:
                cost += -80 if fl == p["floor_exact"] else 40
            if p["floor_min"]:
                cost += -20 if fl >= p["floor_min"] else 50
            if p.get("floor_max"):
                cost += -20 if fl <= p["floor_max"] else 60
            if p["prefer_high"]:
                cost -= 12 * fl
            if p["prefer_low"]:
                cost += 12 * fl
            if not r.get("clean"):
                cost += 60
            if rm in reserved:
                cost += 40
            if best_cost is None or cost < best_cost:
                best_cost, best = cost, rm
        return best

    def _fix_inhouse_rooms(self, rooms, now):
        for rm in list(rooms.keys()):
            r = rooms.get(rm)
            if not r:
                continue
            ob = r.get("occupied_by")
            if ob in (None, "", 0, "None"):
                continue
            bid = canon_id(ob)
            b = self.bk.get(bid)
            if not b:
                continue
            p = comment_prefs(b.get("comment"), b)
            fl = floor_of(rm)
            unsuitable = (rank_of(rm) < p["min_rank"]) or (p["step_free"] and fl != 1)
            if not unsuitable:
                continue
            notice_blocked = set()
            for n in self.notices:
                if now < n["hold_until"]:
                    notice_blocked.update(n["rooms"])
            target = self._pick_target_room(b, rooms, notice_blocked, now, exclude={rm}, reserved_ok=True)
            if not target:
                continue
            if self._assign(bid, target):
                rooms[rm]["occupied_by"] = None
                rooms[rm]["clean"] = False
                self.dirty_since[rm] = now
                rooms[target]["occupied_by"] = self.raw_ids.get(bid, bid)
                self.assigned[bid] = target
                b["room"] = target
                self.log(f"--> moved in-house {bid} ({b.get('guest', '')}) {rm} -> {target} (room no longer suitable)")

    def _plan_and_assign(self, rooms, now):
        inhouse = self._inhouse_map(rooms)
        inhouse_rooms = set(inhouse.values())
        blocked_until = {}
        for n in self.notices:
            if now < n["hold_until"]:
                for rm in n["rooms"]:
                    blocked_until[rm] = max(blocked_until.get(rm, 0), n["hold_until"])

        # ---- room readiness ----
        ready = {}
        slots = []
        for rm, start in list(self.clean_dispatch.items()):
            r = rooms.get(rm)
            if not r:
                self.clean_dispatch.pop(rm, None)
                continue
            if r["cleaner_inside"] or not r["clean"]:
                slots.append(max(now, start + 30))
            else:
                self.clean_dispatch.pop(rm, None)
        for rm, r in rooms.items():
            if r["cleaner_inside"] and rm not in self.clean_dispatch:
                self.clean_dispatch[rm] = now
                slots.append(now + 30)
        while len(slots) < 2:
            slots.append(now)
        if self.cleaner_next_free > now:
            slots = [max(s, self.cleaner_next_free) for s in slots]
        slots.sort()

        for rm, r in rooms.items():
            if rm in inhouse_rooms:
                bid = canon_id(r["occupied_by"])
                b = self.bk.get(bid, {})
                co = b.get("checkout")
                is_today = b.get("checkout_today", True)
                # Only rely on a checkout that is still in the future: an
                # overdue guest may be extending / late, so never count on
                # their room freeing up for an arriving guest.
                if co is not None and is_today and co > now - 2:
                    ready[rm] = max(now, co) + 30
                else:
                    ready[rm] = INF
            elif r["clean"] and not r["cleaner_inside"]:
                ready[rm] = now
            elif r["cleaner_inside"]:
                ready[rm] = max(now, self.clean_dispatch.get(rm, now) + 30)
            else:
                ready[rm] = None

        def base_deadline(rm):
            if rm in blocked_until:
                return blocked_until[rm]
            best = None
            for bid, arm in self.assigned.items():
                if arm != rm:
                    continue
                if not self._active(bid) or bid in inhouse:
                    continue
                arr = self.bk.get(bid, {}).get("arrival")
                d = now if arr is None or arr <= now else arr
                best = d if best is None else min(best, d)
            if best is not None:
                return best
            return self.dirty_since.get(rm, now) + 240

        dirty = [rm for rm, r in rooms.items()
                 if not r["clean"] and not r["occupied_by"] and not r["cleaner_inside"]
                 and rm not in self.clean_dispatch]
        dirty.sort(key=lambda rm: (base_deadline(rm), self.dirty_since.get(rm, now), rm))
        for rm in dirty:
            slots.sort()
            finish = max(slots[0], now) + 30
            slots[0] = finish
            ready[rm] = finish

        for rm, hu in blocked_until.items():
            if rm in ready and ready[rm] is not None and ready[rm] < INF:
                ready[rm] = max(ready[rm], hu)

        # ---- bookings that need a room ----
        needs = []
        for bid, b in self.bk.items():
            if not self._active(bid) or bid in inhouse:
                continue
            if b.get("arrival") is None and not b.get("arrival_str"):
                continue
            needs.append(bid)

        def is_waiting(bid):
            b = self.bk[bid]
            arr = b.get("arrival")
            return (bid in self.arrived) or (arr is not None and arr <= now)

        def sort_key(bid):
            b = self.bk[bid]
            p = comment_prefs(b.get("comment"), b)
            cons = (3 if p["min_rank"] >= 3 else 0) + (2 if p["step_free"] else 0) + \
                   (1 if (p["floor_exact"] or p["prefer_high"]) else 0)
            arr = b.get("arrival")
            arr = now if arr is None else arr
            return (0 if is_waiting(bid) else 1, -cons, arr)

        taken = set(rm for rm, rd in ready.items() if rd >= INF)
        plan = {}
        for bid in sorted(needs, key=sort_key):
            b = self.bk[bid]
            arr = b.get("arrival")
            arr = now if arr is None else arr
            waiting = is_waiting(bid)
            p = comment_prefs(b.get("comment"), b)
            cur = self.assigned.get(bid)
            tol = 26 if waiting else 18
            best = None
            best_cost = None
            for rm, r in rooms.items():
                if rm in taken:
                    continue
                hu = blocked_until.get(rm)
                if hu is not None and hu > (now if waiting else arr):
                    continue
                rk = rank_of(rm)
                if rk < p["min_rank"]:
                    continue
                fl = floor_of(rm)
                if p["step_free"] and fl != 1:
                    continue
                rd = ready.get(rm)
                if rd is None:
                    rd = now + 30
                if rd > arr + tol:
                    continue
                af = self.assign_fail.get(bid)
                if af and af[0] == rm and now < af[1]:
                    continue
                cost = (rk - p["min_rank"]) * 100
                if not p["step_free"] and fl == 1:
                    cost += 30
                if rk == 3 and p["min_rank"] < 3:
                    cost += 20
                if p["floor_exact"]:
                    cost += -80 if fl == p["floor_exact"] else 40
                if p["floor_min"]:
                    cost += -20 if fl >= p["floor_min"] else 50
                if p.get("floor_max"):
                    cost += -20 if fl <= p["floor_max"] else 60
                if p["prefer_high"]:
                    cost -= 12 * fl
                if p["prefer_low"]:
                    cost += 12 * fl
                if rd > arr:
                    cost += (rd - arr) * 6 + 10
                if waiting and rd > now:
                    cost += (rd - now) * 4
                if not r["clean"]:
                    cost += 8
                if cur == rm:
                    cost -= 15
                if best_cost is None or cost < best_cost:
                    best_cost, best = cost, rm
            if best is not None:
                plan[bid] = best
                taken.add(best)

        for bid, rm in plan.items():
            cur = self.assigned.get(bid)
            if cur == rm:
                continue
            b = self.bk.get(bid, {})
            if self._assign(bid, rm):
                self.assigned[bid] = rm
                b["room"] = rm
                self.assign_fail.pop(bid, None)
                why = "waiting guest" if is_waiting(bid) else "expected"
                extra = f" (was {cur})" if cur and cur != rm else ""
                self.log(f"--> assigned {bid} ({b.get('guest', '')}, {why}, arr={b.get('arrival_str', b.get('arrival'))}) -> {rm}{extra}")
            else:
                self.assign_fail[bid] = (rm, now + 3)

        for bid in needs:
            if bid not in plan and self.assigned.get(bid) is None:
                b = self.bk[bid]
                self.log(f"    no feasible room for {bid} ({b.get('guest', '')}, {b.get('room_type')}, "
                         f"children={b.get('children')}, step_free={b.get('step_free')}, "
                         f"arr={b.get('arrival_str', b.get('arrival'))})")

    def _dispatch_cleaning(self, rooms, now):
        inhouse = self._inhouse_map(rooms)
        # count busy cleaners
        busy = 0
        for rm, start in self.clean_dispatch.items():
            r = rooms.get(rm)
            if r and (r["cleaner_inside"] or not r["clean"]) and start + 32 > now:
                busy += 1
        if now < self.cleaner_next_free:
            return
        slots_free = 2 - busy
        if slots_free <= 0:
            return

        blocked = {}
        for n in self.notices:
            if now < n["hold_until"]:
                for rm in n["rooms"]:
                    blocked[rm] = n["deadline"]

        def deadline(rm):
            if rm in blocked:
                return blocked[rm]
            best = None
            for bid, arm in self.assigned.items():
                if arm != rm:
                    continue
                if not self._active(bid) or bid in inhouse:
                    continue
                arr = self.bk.get(bid, {}).get("arrival")
                d = now if arr is None or arr <= now else arr
                best = d if best is None else min(best, d)
            if best is not None:
                return best
            return self.dirty_since.get(rm, now) + 240

        for _ in range(slots_free):
            cands = [rm for rm, r in rooms.items()
                     if not r["clean"] and not r["occupied_by"] and not r["cleaner_inside"]
                     and rm not in self.clean_dispatch]
            if not cands:
                break
            cands.sort(key=lambda rm: (deadline(rm), self.dirty_since.get(rm, now), rm))
            rm = cands[0]
            dl = deadline(rm)
            res = self.api.post("/clean", {"room": int(rm) if rm.isdigit() else rm})
            if isinstance(res, dict) and "error" not in res:
                start = parse_time(res.get("hotel_time")) if res.get("hotel_time") else None
                if start is None:
                    start = now
                self.clean_dispatch[rm] = start
                rooms[rm]["cleaner_inside"] = True
                self.log(f"--> cleaner dispatched to room {rm} (needed by {dl}, start={start})")
            else:
                err = str(res.get("error", "") if isinstance(res, dict) else res)
                low = err.lower()
                m = re.search(r"until\s+(\d{1,2}:\d{2}\s*(?:am|pm)?)", low)
                if m:
                    t = parse_time(m.group(1))
                    if t is not None:
                        self.cleaner_next_free = max(self.cleaner_next_free, t)
                    self.log(f"    cleaners busy: next free {m.group(1)} ({err[:120]})")
                elif "already" in low:
                    self.clean_dispatch[rm] = now
                    rooms[rm]["cleaner_inside"] = True
                    self.log(f"    cleaner already in room {rm}")
                else:
                    self.log(f"    /clean {rm} failed: {err[:160]}")
                    self.cleaner_next_free = now + 3
                break

    def _dispatch_repairs(self, now):
        for rm in list(self.repairs):
            info = self.repairs[rm]
            start = info.get("start", now) if isinstance(info, dict) else now
            if now >= start + 45:
                self.repairs.pop(rm, None)
                self.log(f"    repair on {rm} assumed finished (45 min elapsed)")
        if not self.pending_repairs:
            return
        if self.repairs:
            return
        if now < self.repair_next_free:
            return
        rm = self.pending_repairs[0]
        res = self.api.post("/repair", {"room": int(rm) if rm.isdigit() else rm})
        if isinstance(res, dict) and "error" not in res:
            self.pending_repairs.pop(0)
            self.repairs[rm] = {"start": now}
            self.log(f"--> repair person sent to room {rm}")
        else:
            err = str(res.get("error", "") if isinstance(res, dict) else res)
            low = err.lower()
            m = re.search(r"until\s+(\d{1,2}:\d{2}\s*(?:am|pm)?)", low)
            if m:
                t = parse_time(m.group(1))
                self.repair_next_free = max(self.repair_next_free, t if t is not None else now + 10)
                self.log(f"    repair person busy until {m.group(1)}")
            elif "already" in low or "in progress" in low:
                self.pending_repairs.pop(0)
                self.repairs[rm] = {"start": now}
                self.log(f"    repair already in progress for room {rm}")
            else:
                self.log(f"    /repair {rm} failed: {err[:160]}")
                self.repair_next_free = now + 3

    # ------------------------------------------------------------ tick
    def run_tick(self):
        self.tick_no += 1
        st = self.api.get("/status")
        if not isinstance(st, dict) or "error" in st:
            if isinstance(st, dict) and st.get("status") == 410:
                self.log("hotel day is over (410)")
                return True
            self.log(f"[err] /status: {st}")
            return False
        if st.get("finished"):
            self.hotel_time = st.get("hotel_time", self.hotel_time)
            self.log("hotel day has finished")
            return True
        self.hotel_time = st.get("hotel_time") or self.hotel_time
        now = parse_time(self.hotel_time)
        if now is None:
            now = self.now
        self.now = now

        rooms_resp = self.api.get("/rooms")
        rooms = {}
        if isinstance(rooms_resp, dict) and isinstance(rooms_resp.get("rooms"), list):
            for r in rooms_resp["rooms"]:
                rm = norm_room(r.get("room"))
                rooms[rm] = {
                    "room": rm,
                    "floor": r.get("floor", floor_of(rm)),
                    "type": r.get("type", room_type(rm)),
                    "occupied_by": r.get("occupied_by"),
                    "clean": bool(r.get("clean", True)),
                    "cleaner_inside": bool(r.get("cleaner_inside", False)),
                }
        else:
            if isinstance(rooms_resp, dict) and rooms_resp.get("status") == 410:
                self.log("hotel day is over (410 on /rooms)")
                return True
            self.log(f"[err] /rooms: {rooms_resp}")
            return False

        report, report_time = self._fetch_bookings()
        events = self._fetch_events()

        if not self.raw_dumped:
            self.raw_dumped = True
            try:
                with open(self.raw_path, "w", encoding="utf-8") as f:
                    json.dump({"status": st, "rooms": rooms_resp, "bookings": report,
                               "report_time": report_time, "events": events}, f, indent=1)
            except Exception:
                pass

        self._merge_report(report, now)
        for ev in events:
            self._process_event(ev, rooms, now)

        # live occupancy wins
        inhouse = self._inhouse_map(rooms)
        for bid, rm in inhouse.items():
            self.assigned[bid] = rm
            b = self.bk.setdefault(bid, {"id": bid})
            b["room"] = rm
        for bid in list(self.assigned):
            if bid in self.cancelled or bid in self.checked_out or bid in self.lost:
                self.assigned.pop(bid, None)

        self._sync_cleaning(rooms, now)
        self._update_lost(rooms, now)
        self._handle_notices(rooms, now)
        self._fix_inhouse_rooms(rooms, now)
        self._plan_and_assign(rooms, now)
        self._dispatch_cleaning(rooms, now)
        self._dispatch_repairs(now)
        self._retry_replies(rooms, now)

        inhouse = self._inhouse_map(rooms)
        dirty_free = sum(1 for r in rooms.values()
                         if not r["clean"] and not r["occupied_by"] and not r["cleaner_inside"])
        waiting = 0
        unassigned = 0
        for bid, b in self.bk.items():
            if not self._active(bid) or bid in inhouse:
                continue
            if self.assigned.get(bid) is None:
                unassigned += 1
            arr = b.get("arrival")
            if bid in self.arrived or (arr is not None and arr <= now):
                waiting += 1
        self.log(f"tick: ev={len(events)} rooms={len(rooms)} dirty_free={dirty_free} "
                 f"notices={len(self.notices)} waiting={waiting} unassigned={unassigned} "
                 f"cleaners_busy={len(self.clean_dispatch)} repairs={len(self.pending_repairs) + len(self.repairs)}")

        self._save_state()
        return False

    def run(self, poll=1.2):
        if self.finished_at_start:
            return
        while True:
            try:
                if self.run_tick():
                    break
            except Exception as e:
                self.log(f"[err] exception in tick: {e}\n{traceback.format_exc()}")
            time.sleep(poll)
        self._save_state()


def main():
    key = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("HOTEL_API_KEY", "")
    if not key:
        key = input("API key: ").strip()
    bot = HotelBot(key)
    bot.log(f"starting hotel bot (key {key[:10]}...)")
    bot.run()


if __name__ == "__main__":
    main()
