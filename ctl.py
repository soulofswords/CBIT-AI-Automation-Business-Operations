"""Handy CLI for poking the hotel API by hand while a day is running."""
import json
import os
import sys

from hotel_bot.api import Api

HERE = os.path.dirname(os.path.abspath(__file__))


def get_key():
    k = os.environ.get("HOTEL_API_KEY", "").strip()
    if k:
        return k
    p = os.path.join(HERE, "key.txt")
    if os.path.exists(p):
        return open(p).read().strip()
    raise SystemExit("Set HOTEL_API_KEY or create key.txt")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    api = Api(get_key())
    cmd = sys.argv[1].lower()
    if cmd == "status":
        print(json.dumps(api.get("/status"), indent=1))
    elif cmd == "rooms":
        print(json.dumps(api.get("/rooms"), indent=1))
    elif cmd == "bookings":
        page = 1
        while True:
            d = api.get(f"/bookings?page={page}")
            print(json.dumps(d, indent=1))
            if not isinstance(d, dict) or page >= int(d.get("pages", 1) or 1):
                break
            page += 1
    elif cmd == "events":
        after = sys.argv[2] if len(sys.argv) > 2 else "0"
        print(json.dumps(api.get(f"/events?after={after}"), indent=1))
    elif cmd == "assign":
        bid, room = sys.argv[2], sys.argv[3]
        body = {"booking_id": bid, "room": int(room) if room.isdigit() else room}
        print(json.dumps(api.post("/assign", body), indent=1))
    elif cmd == "clean":
        room = sys.argv[2]
        print(json.dumps(api.post("/clean", {"room": int(room) if room.isdigit() else room}), indent=1))
    elif cmd == "repair":
        room = sys.argv[2]
        print(json.dumps(api.post("/repair", {"room": int(room) if room.isdigit() else room}), indent=1))
    elif cmd == "reply":
        mid = sys.argv[2]
        text = sys.argv[3]
        topics = sys.argv[4].split(",") if len(sys.argv) > 4 and sys.argv[4] else ["question"]
        esc = (sys.argv[5].lower() in ("1", "true", "yes")) if len(sys.argv) > 5 else False
        print(json.dumps(api.post("/reply", {"message_id": mid, "text": text,
                                             "topics": topics, "escalate": esc}), indent=1))
    else:
        print("unknown command", cmd)
        print(__doc__)


if __name__ == "__main__":
    main()
