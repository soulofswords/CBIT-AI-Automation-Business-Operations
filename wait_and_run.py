"""Polls /status and starts the bot as soon as a day goes live."""
import sys
import time

from hotel_bot.api import Api
from hotel_bot.main import HotelBot


def main():
    key = sys.argv[1] if len(sys.argv) > 1 else ""
    if not key:
        raise SystemExit("key required")
    api = Api(key, min_gap=0.5)
    print("waiting for the hotel day to start...", flush=True)
    while True:
        st = api.get("/status")
        if isinstance(st, dict) and "error" not in st and not st.get("finished"):
            break
        time.sleep(0.4)
    bot = HotelBot(key)
    bot.log("live day detected - starting hotel bot")
    bot.run()


if __name__ == "__main__":
    main()
