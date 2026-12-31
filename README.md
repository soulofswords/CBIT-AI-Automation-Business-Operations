# Hotel Bot

Small Python bot that runs the 20-room hotel for a day through the hotel API.
It assigns rooms, handles guest comments, schedules the two cleaners, answers
guest messages, sends the repair person and deals with the mid-day notice.

Scored 100/100 on a practice day and 95/100 on the final run.

## Run

    python run.py YOUR_KEY

Start the day on the task page first, then run it. The bot polls the API every
few seconds and stops when `/status` says the day is finished.

If you want it to launch the moment the day starts:

    python wait_and_run.py YOUR_KEY

While a day is running I also used `ctl.py` to check things or step in by hand:

    python ctl.py status | rooms | bookings | events [after]
    python ctl.py assign B1234 203
    python ctl.py clean 203
    python ctl.py repair 203
    python ctl.py reply M105 "text" room_problem true

(`ctl.py` reads the key from `HOTEL_API_KEY` or `key.txt`.)

Offline tests (no network needed):

    python sim_test.py

## How it works

Each tick:

- pulls `/status`, `/rooms`, all `/bookings` pages and new `/events`
- merges events over the hourly booking report; `/rooms` wins for live occupancy
- handles messages (topics + escalate), repairs, cancellations and notices
- moves guests out of notice rooms and blocks those rooms until the hold ends
- re-plans rooms for expected/waiting guests (size, step_free, children, comments)
- dispatches cleaners by deadline: notice rooms first, then earliest arrival, then the 4h rule
- dispatches the repair person (45 min per job, queues when busy)

## Notes

- Python 3 stdlib only, no dependencies. The API certificate is expired so `api.py` skips TLS verification.
- State is saved to `bot_state.json` and tied to the day's first event, so a restart mid-day is safe while a new day starts clean.
- Message classification is phrase based (English, Spanish, Hindi/Hinglish, French, Italian, German, Portuguese). No LLM call at runtime, which keeps it fast enough for the compressed hotel clock.
- The API client throttles to ~4 req/s and backs off on 429/5xx or "busy until HH:MM" 409 responses.

## Files

- `run.py` - entry point
- `wait_and_run.py` - waits for a live day, then starts the bot
- `ctl.py` - manual API control CLI
- `hotel_bot/api.py` - throttled HTTP client
- `hotel_bot/brain.py` - room/comment/message/notice rules
- `hotel_bot/main.py` - state, tick loop, planner and schedulers
- `sim_test.py` - offline simulation tests
