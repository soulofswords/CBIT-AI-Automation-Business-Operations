"""Room rules, comment parsing, message classification and notice parsing.
Hotel times are minutes since 00:00 (can go past 1440 on a long day)."""
import re
from datetime import date

RANK = {"single": 1, "double": 2, "family": 3}
TYPE_BY_RANK = {1: "single", 2: "double", 3: "family"}
INF = 10 ** 9


def _has(text, phrases):
    """Phrase match with word boundaries; a trailing * allows any suffix."""
    for p in phrases:
        p = p.strip()
        if not p:
            continue
        if p.endswith("*"):
            if re.search(r"(?<![a-z0-9])" + re.escape(p[:-1]) + r"[a-z]*", text):
                return True
        elif re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", text):
            return True
    return False


# ------------------------------------------------------------------ basics

def norm_room(x):
    """'101', 101, 'Room 101' -> '101'."""
    s = str(x).strip()
    m = re.search(r"\d{3}", s)
    return m.group(0) if m else s


def canon_id(x):
    """'B1735' / 1735 / '1735' -> '1735' (canonical booking key)."""
    if x is None:
        return ""
    s = str(x).strip()
    if len(s) > 1 and s[0] in "Bb" and s[1:].isdigit():
        return s[1:]
    return s


def room_type(room_no):
    try:
        d = int(norm_room(room_no)[-1])
    except Exception:
        return "single"
    return "single" if d <= 2 else "double" if d <= 4 else "family"


def rank_of(room_no):
    return RANK[room_type(room_no)]


def floor_of(room_no):
    try:
        return int(norm_room(room_no)[0])
    except Exception:
        return 1


def parse_time(t, last=None):
    """Hotel time string -> minutes since 00:00. Handles HH:MM[:SS], am/pm, ISO."""
    if t is None:
        return None
    if isinstance(t, (int, float)):
        return int(t)
    s = str(t).strip()
    m = re.search(r"(\d{1,2}):(\d{2})(?::\d{2})?\s*(am|pm)?", s, re.I)
    if m:
        h = int(m.group(1))
        mi = int(m.group(2))
        ap = (m.group(3) or "").lower()
    else:
        m2 = re.search(r"\b(\d{1,2})\s*(am|pm)\b", s, re.I)
        if not m2:
            return None
        h = int(m2.group(1))
        mi = 0
        ap = m2.group(2).lower()
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    mins = h * 60 + mi
    if last is not None and mins < last - 720:
        mins += 1440
    return mins


def parse_checkout(s, today=None):
    """checkout_due -> (minutes, is_today). Date part compared to today if present."""
    if s is None:
        return None, True
    txt = str(s)
    is_today = True
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", txt)
    if m and today is not None:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            is_today = (d == today)
        except Exception:
            pass
    return parse_time(txt), is_today


# ------------------------------------------------------------ comments

MOBILITY_PHRASES = (
    "wheelchair", "wheel chair", "step-free", "step free", "no stairs",
    "can't do stairs", "cannot do stairs", "can't manage stairs", "cannot manage stairs",
    "can't climb", "cannot climb", "can't use stairs", "cannot use stairs",
    "mobility", "disab*", "walking frame", "walking aid", "walking stick",
    "crutches", "walker", "rollator", "scooter", "bad knees", "knee replacement",
    "hip replacement", "can't walk", "cannot walk", "difficulty walking",
    "trouble walking", "hard to walk", "unable to walk", "accessible",
    "silla de ruedas", "discapacidad", "sin escaleras", "muletas", "andador",
)
FAMILY_PHRASES = (
    "family room", "family of", "young children", "small children", "our children",
    "the children", "with children", "with kids", "with a baby", "with our baby",
    "two kids", "three kids", "four kids", "baby", "toddler", "cot", "crib",
    "high chair", "kids",
)
QUIET_PHRASES = (
    "quiet", "peaceful", "away from the lift", "away from the elevator",
    "away from lift", "away from elevator", "not near the lift", "not near the elevator",
    "far from the lift", "far from the elevator", "away from the street",
    "away from the road", "not facing the street", "light sleeper", "tranquil",
    "silencioso", "tranquilo", "silenciosa", "tranquila",
)
HIGH_PHRASES = (
    "top floor", "highest floor", "top of the hotel", "as high as possible",
    "highest possible", "uppermost", "high floor", "higher floor", "upper floor",
    "high up", "nice view", "great view", "best view", "good view", "with a view",
    "room with a view", "piso alto", "último piso", "ultimo piso", "planta alta",
    "top half", "upper half", "top part", "upper part", "higher up", "top floors",
    "upper floors",
)
# (low-floor phrases are handled in comment_prefs)
LOW_PHRASES = ("low floor", "lower floor", "lowest floor", "low level", "piso bajo")


def comment_prefs(comment, booking=None):
    """Extract room constraints/preferences from a booking comment + fields."""
    c = " " + (comment or "").lower().strip() + " "
    b = booking or {}
    need = RANK.get(str(b.get("room_type") or "single").lower(), 1)
    p = {
        "step_free": bool(b.get("step_free")),
        "min_rank": need,
        "floor_exact": None,
        "floor_min": None,
        "floor_max": None,
        "prefer_high": False,
        "prefer_low": False,
        "prefer_quiet": False,
        "needs_family": False,
    }
    try:
        if int(b.get("children") or 0) > 0:
            p["min_rank"] = max(p["min_rank"], 3)
            p["needs_family"] = True
    except Exception:
        pass
    if _has(c, MOBILITY_PHRASES):
        p["step_free"] = True
    if _has(c, FAMILY_PHRASES):
        p["min_rank"] = max(p["min_rank"], 3)
        p["needs_family"] = True
    if _has(c, ("twin beds", "two beds", "separate beds", "extra bed",
                "extra beds", "rollaway", "sofa bed")):
        p["min_rank"] = max(p["min_rank"], 2)
    # "we need a bigger bed/room than I booked" -> one size up
    if _has(c, ("bigger bed", "bigger room", "larger bed", "larger room",
                "more space", "extra space", "need more room", "needs more room",
                "need a bigger", "needs a bigger", "upgrade", "upgraded",
                "spacious", "roomy", "double bed instead", "king bed", "queen bed")):
        p["min_rank"] = min(3, max(p["min_rank"] + 1, 2))
    # "booked for one but my partner got the days off too" -> needs at least a double
    if _has(c, ("partner got the days off", "partner is joining", "partner will be joining",
                "partner is coming", "plus one", "another person", "two of us",
                "joining me", "joining us", "coming too", "staying with me",
                "booked for one but", "booked a single but", "friend is joining",
                "sister is joining", "brother is joining", "wife is joining",
                "husband is joining", "my partner", "need a double", "need a twin",
                "twin room", "my friend is staying", "with my friend")):
        if p["min_rank"] < 2:
            p["min_rank"] = 2

    # explicit floor
    m = re.search(r"\bfloor\s+(\d)\b", c)
    if m:
        n = int(m.group(1))
        if 1 <= n <= 4:
            if any(k in c for k in ("or higher", "or above", "or more", "or up")):
                p["floor_min"] = n
            else:
                p["floor_exact"] = n
    if p["floor_exact"] is None and p["floor_min"] is None:
        m = re.search(r"\b(\d)(?:st|nd|rd|th)\s+floor\b", c)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 4:
                p["floor_exact"] = n
    if p["floor_exact"] is None and p["floor_min"] is None:
        for word, n in (("first", 1), ("second", 2), ("third", 3), ("fourth", 4)):
            if f"{word} floor" in c:
                p["floor_exact"] = n
                break
    # "the two lowest levels" / "lowest floor" -> cap the floor
    if _has(c, ("two lowest levels", "two lowest floors", "lowest two levels",
                "lowest two floors", "first two floors", "bottom two floors",
                "bottom two levels", "lowest levels", "lowest level",
                "lowest floors", "lowest floor", "bottom floor", "bottom level")):
        p["floor_max"] = 2 if ("two" in c or "levels" in c) else 1
        p["floor_exact"] = None
        p["prefer_low"] = True
    # "nothing above the second floor" / "no higher than floor 2"
    m = re.search(r"(?:nothing|not|no)\s+(?:above|higher than|over|beyond)\s+(?:the\s+)?"
                  r"(first|second|third|fourth|\d)(?:st|nd|rd|th)?\s*floor", c)
    if not m:
        m = re.search(r"(?:up to|at most|max(?:imum)?(?: of)?|no higher than)\s+(?:the\s+)?floor\s+(\d)", c)
    if not m and p["floor_max"] is None:
        m = re.search(r"(?:cannot|can't|won't|will not|doesn't|does not|don't|do not)\s+(?:sleep|stay|be)\s+(?:on|above)\s+(?:the\s+)?(first|second|third|fourth|\d)(?:st|nd|rd|th)?\s*floor", c)
    if m:
        w = m.group(1)
        n = int(w) if w.isdigit() else {"first": 1, "second": 2, "third": 3, "fourth": 4}.get(w, 0)
        if 1 <= n <= 4:
            p["floor_max"] = n
            p["floor_exact"] = None
    if _has(c, HIGH_PHRASES) and p["floor_max"] is None:
        p["prefer_high"] = True
    if _has(c, LOW_PHRASES):
        p["prefer_low"] = True
    if _has(c, ("ground floor", "first floor", "street level", "planta baja")):
        p["floor_exact"] = 1
        p["step_free"] = True
    if _has(c, QUIET_PHRASES):
        p["prefer_quiet"] = True
    return p


# ------------------------------------------------------------ messages

SAFETY_PHRASES = (
    "hurt", "injur*", "bleed*", "blood", "burning", "burnt", "scald", "smoke",
    "smoking", "fire", "flame", "gas leak", "gas smell", "smell of gas", "smell gas",
    "carbon monoxide", "fumes", "dizzy", "faint", "unconscious", "can't breathe",
    "cannot breathe", "chest pain", "heart attack", "medical", "ambulance",
    "poison*", "electrocut*", "electric shock", "exposed wire", "exposed wires",
    "loose wire", "loose wires", "sparking", "sparks", "fell", "fallen",
    "slipped", "slip on", "slippery", "flood", "flooding", "flooded",
    "broken glass", "choking", "trapped", "locked in", "stuck in the lift",
    "stuck in the elevator", "lift is stuck", "elevator is stuck", "railing",
    "banister", "handrail", "collaps*", "ceiling fell",
    "ceiling is falling", "unsafe", "danger", "dangerous", "hazard*", "mould",
    "mold", "asbestos", "sewage", "heater is smoking", "overheat", "melting",
    "explod*", "on fire", "can't get out", "cannot get out", "won't open",
    "can't open the door", "cannot open the door",
    "khatra", "aag", "dhuan", "chot", "jhatka", "danger immédiat", "fumée",
    "incendie", "fuite de gaz", "pericolo", "fumo", "incendio", "gefahr",
    "rauch", "brand", "gasaustritt", "perigo", "fumaça", "incêndio",
)
REFUND_PHRASES = (
    "refund*", "money back", "compensat*", "reimburse*", "free night", "free stay",
    "credit", "discount", "refunded", "chargeback", "charge back", "not paying",
    "won't pay", "will not pay", "don't want to pay", "do not want to pay",
    "waive", "deduct", "voucher", "goodwill",
    "paisa wapas", "paise wapas", "remboursement", "rembourser", "rimborso",
    "rückerstattung", "erstattung", "reembolso", "devolução", "devolucao",
    # indirect ways of asking for money back / not paying
    "shouldn't have to pay", "should not have to pay", "shouldn't pay",
    "should not pay", "not have to pay", "not going to pay", "not pay for",
    "refuse to pay", "off the bill", "off our bill", "off my bill",
    "take it off the bill", "take it off our bill", "on the house",
    "free of charge", "no charge", "reduce the bill", "reduce our bill",
    "don't think we should", "don't think i should", "not worth paying",
    "won't be paying", "will not be paying", "complain about the bill",
    "dispute the charge", "dispute the bill", "reverse the charge",
)
PROBLEM_PHRASES = (
    "broken", "not working", "isn't working", "is not working", "doesn't work",
    "does not work", "won't work", "will not work", "stopped working",
    "no longer works", "not functioning", "malfunction", "no hot water",
    "no cold water", "no water", "low water pressure", "water pressure",
    "little water", "poca agua", "no hay agua", "no sale agua", "leak",
    "leaking", "dripping", "drip", "fuga", "gotea", "toilet", "flush",
    "shower", "ducha", "sink", "tap", "faucet", "grifo", "tv ", "television",
    "televisión", "remote control", "remote is", "remote doesn't", "remote won't",
    "air con", "aircon", "air conditioning", "aire acondicionado", "a/c",
    "heating", "heater", "calefacción", "radiator", "door won't", "door doesn't",
    "door is stuck", "door stuck", "door not", "door lock", "lock is", "lock won't",
    "lock doesn't", "lock isn't", "can't lock", "cannot lock", "door handle", "cerradura",
    "window won't", "window doesn't", "window is stuck", "window stuck", "ventana",
    "blind", "blinds", "curtain", "curtains", "the light is", "light doesn't", "light won't", "light isn't",
    "lights are", "lights don't", "bulb", "lamp", "bombilla", "no light", "socket", "plug",
    "no power", "power cut", "electric", "wifi", "wi-fi", "internet",
    "phone is", "phone doesn't", "teléfono", "fridge", "minibar", "kettle",
    "hairdryer", "hair dryer", "ventilat*", "fan is", "fan doesn't", "fan won't",
    "stuck door", "door is stuck", "door stuck", "window is stuck", "window stuck",
    "lock stuck", "key stuck", "stuck in the lock", "stuck in the door",
    "drawer stuck", "stuck drawer", "toilet stuck", "stuck in the toilet",
    "stuck in the bathroom", "stuck in the room", "jammed", "clog*", "blocked",
    "dirty", "stain*", "unclean", "not clean",
    "smell*", "stink*", "odour", "odor", "mouldy", "moldy", "mildew", "cockroach",
    "cockroaches", "ants", "insects", "bed bugs", "bedbugs", "no funciona",
    "no enciende", "no calienta", "rota", "roto", "averiado", "averiada",
    "atascado", "atascada", "no va", "está sucio", "está roto", "cold shower",
    "cold water", "cracked", "crack", "chipped", "loose", "wobbly", "flimsy",
    "broken", "torn", "ripped", "flicker*", "noisy fan", "slow drain",
    # Hindi / Hinglish
    "lock nahi", "nahi ho raha", "nahi ho rahi", "nahi ho rahe", "kaam nahi kar",
    "kaam nahi kar raha", "kaam nahi kar rahi", "kharab", "kharab hai", "toot*",
    "tuta", "toota", "tuti", "darwaza", "darwaja", "khidki", "pankha", "bijli",
    "geyser", "nal", "paani", "pani nahi", "paani nahi", "thanda pani",
    "garam pani nahi", "nahi chal raha", "nahi chal rahi", "band nahi",
    "khul nahi", "nahi khul", "theek se lock nahi", "theek nahi", "bhejiye",
    "bhejo", "bhej dijiye", "chhat", "deewar", "deewaar", "kamre mein",
    "kamre me", "tapak raha", "boo aa rahi", "badboo",
    # French
    "ne fonctionne pas", "ne marche pas", "ne s'allume pas", "cassé", "cassée",
    "fuite", "climatisation", "chauffage", "douche", "toilettes", "serrure",
    "ne se ferme pas", "ne s'ouvre pas", "pas d'eau chaude", "pas d'eau",
    "bouché", "bouchée", "sale", "odeur", "moisi", "ampoule", "prise",
    # Italian
    "non funziona", "non va", "rotto", "rotta", "perdita", "condizionatore",
    "riscaldamento", "doccia", "serratura", "non si chiude", "non si apre",
    "niente acqua calda", "niente acqua", "intasato", "intasata", "sporco",
    "sporca", "odore", "lampadina", "presa",
    # German
    "funktioniert nicht", "geht nicht", "kaputt", "undicht", "heizung",
    "klimaanlage", "dusche", "schloss", "kein warmwasser", "kein wasser",
    "verstopft", "schmutzig", "geruch", "glühbirne", "steckdose", "tür",
    # Portuguese
    "não funciona", "não está funcionando", "quebrado", "quebrada",
    "vazamento", "ar condicionado", "aquecimento", "chuveiro", "fechadura",
    "não fecha", "não abre", "sem água quente", "sem água", "entupido",
    "sujo", "suja", "cheiro", "lâmpada", "tomada",
    # indirect heating / air-conditioning complaints
    "blows warm air", "blowing warm air", "warm air", "cold air", "like an oven",
    "like a fridge", "like a freezer", "too hot", "too cold", "freezing",
    "boiling", "stuffy", "thermostat", "no air", "unit on the wall", "wall unit",
    "heating won't", "heating doesn't", "heating isn't", "heating is not",
    "heating not working", "air con isn't", "air con won't", "air con doesn't",
    "air con not", "air con stopped", "ac isn't", "ac won't", "ac doesn't",
    "ac not working", "ac stopped", "a/c isn't", "a/c won't", "a/c doesn't",
    "radiator won't", "radiator doesn't", "radiator isn't", "radiator is cold",
    "heater won't", "heater doesn't", "heater isn't", "heater stopped",
    "no heating", "no cooling", "not cooling", "isn't cooling", "not heating",
    "isn't heating", "blowing cold", "blows cold",
)
NOISE_PHRASES = (
    "noise", "noisy", "loud", "shout*", "yell*",
    "scream*", "party", "partying", "music", "disturb", "banging",
    "bang", "construction", "drilling", "drill", "vacuum", "barking",
    "dog barking", "thin walls", "next door", "neighbour", "neighbor", "ruido",
    "vecinos", "fiesta", "música", "música alta", "bulla", "escándalo",
    "shor", "awaaz", "padosi", "bruit", "voisin*", "musique", "fort",
    "rumore", "vicini", "musica", "lärm", "musik", "nachbarn", "barulho",
    "vizinhos", "música alta",
    # other ways guests describe noise
    "bass", "upstairs", "room above", "above my room", "above our room",
    "above us", "thumping", "thudding", "stomping", "footsteps",
    "woke my", "woken my", "woke us", "woken us", "woke me", "woken me",
    "keeps me awake", "keep me awake", "can't sleep", "cannot sleep",
    "couldn't sleep", "could not sleep", "banging from", "music from",
    "tv from", "television from", "screaming from", "children running",
    "kids running", "running up and down", "thin walls",
)
LATE_PHRASES = (
    "late arrival", "arriving late", "arrive late", "will be late", "be late",
    "running late", "running behind", "delay*", "flight is delayed",
    "flight delayed", "flight was delayed", "train is delayed", "train delayed",
    "stuck in traffic", "traffic", "won't make it", "will not make it",
    "can't make it", "cannot make it", "missed my flight", "missed the flight",
    "missed my train", "get to you around", "get there around", "get in around",
    "only get to", "arriving after", "arrive after", "later tonight",
    "late tonight", "late check-in", "late check in", "check in late",
    "checking in late", "llegaré tarde", "retrasado", "vuelo retrasado",
    "get there late", "arrive at night",
    "stuck behind", "motorway", "highway", "roadworks", "road works",
    "traffic jam", "held up", "a bit later", "a bit late", "a little late",
    "later than we said", "later than planned", "later than expected",
    "may be late", "might be late", "don't give our room away",
    "dont give our room away", "don't give away our room", "keep our room",
    "arriving later", "arrive later", "get in later", "getting in later",
    "will be arriving later", "won't be on time", "not be on time",
    "running behind schedule", "delayed flight", "delayed train",
)
EARLY_PHRASES = (
    "early check-in", "early checkin", "early check in", "check in early",
    "check-in early", "checking in early", "check in earlier", "check-in earlier",
    "arrive early", "arriving early", "arrive earlier", "arriving earlier",
    "early arrival", "arrive before", "arriving before", "get there early",
    "get in early", "before check-in", "before checkin", "ahead of schedule",
    "earlier than expected", "llegar antes", "check-in temprano",
    "entrada anticipada", "early than planned", "arrive sooner",
)
LOST_PHRASES = (
    "lost my", "lost our", "lost a", "lost his", "lost her", "i lost", "we lost",
    "have lost", "has lost", "missing", "can't find", "cannot find",
    "couldn't find", "left behind", "left my", "left our", "left it", "left a ",
    "left the", "forgot", "forgotten", "handed in", "handed it in",
    "has anyone handed", "has anyone seen", "misplaced", "can't locate",
    "cannot locate", "perdí", "perdi", "perdido", "perdida", "olvidé", "olvide",
    "kho gaya", "kho diya", "kho gayi", "gum ho gaya", "bhool gaya", "bhool gayi",
    "oublié", "égaré", "perdu", "smarr*", "verloren", "vergessen", "perdido",
    "esqueci", "perdi",
)

INFO_RE = re.compile(
    r"\b(what time|what are|what is|what's|whats|how much|how many|how long|how far|"
    r"how do i|how can i|where is|where are|where can|where do|when is|when does|"
    r"when do|which|is there|are there|do you have|do you offer|do you provide|"
    r"does the hotel|is the|are the|"
    r"will there be|can you tell me|could you tell me|what do you|is breakfast|"
    r"is parking|is wifi|is the wifi|do you sell|can i buy|is there a|"
    r"(?:is|are)\s+(?:friday|saturday|sunday|monday|tuesday|wednesday|thursday|tomorrow|tonight|next\s+\w+|this\s+\w+)\s+(?:free|available|open)|"
    r"is breakfast included|is parking free|is wifi free|is the pool open|is the gym open)\b",
    re.I,
)
INFO_TOPIC = (
    "breakfast", "parking", "pool", "gym", "spa", "wifi", "wi-fi", "password",
    "checkout time", "check-out time", "checkout", "check out time",
    "check in time", "check-in time", "airport", "taxi", "transfer", "pet",
    "dog", "smoking", "laundry", "room service", "minibar", "mini bar",
    "luggage", "storage", "restaurant", "bar ", "menu", "vegan", "vegetarian",
    "gluten", "allerg", "extra bed", "cot", "crib", "high chair",
    "late checkout", "late check-out", "early check-in", "early checkin",
    "visitor", "day guest", "safe", "deposit", "city tax", "tourist tax",
    "opening hours", "check-in", "check in",
)
SAFETY_FIXTURE = (
    "socket", "wire", "plug", "electric", "smoke", "burn", "fire", "heater",
    "heating", "air con", "aircon", "lamp", "light", "bulb", "water", "leak",
    "flood", "pipe", "tap", "shower", "bath", "toilet", "door", "lock",
    "window", "balcony", "railing", "handrail", "stair", "floor", "ceiling",
    "glass", "mirror", "lift", "elevator", "gas", "cooker", "hob", "oven",
    "kettle", "fridge", "fan", "bed", "wardrobe", "curtain", "blind", "smell",
)


def classify_message(text):
    """Return (topics, escalate, needs_repair) for a guest message."""
    raw = str(text or "")
    t = " " + raw.lower().strip() + " "
    has_q = "?" in raw

    safety = _has(t, SAFETY_PHRASES)
    # water + electricity / flickering lights = electrical hazard
    if not safety and re.search(r"water|drip|leak|flood", t) and re.search(r"light|socket|plug|electric|wire|switch|outlet|ceiling", t):
        safety = True
    # a chirping smoke detector is a room problem, not an emergency
    if safety and re.search(r"smoke (alarm|detector)", t) and not _has(
            t, ("fire", "burning", "smoke coming", "smoke in", "smell of smoke")):
        safety = False
    refund = _has(t, REFUND_PHRASES)
    # mentions of a refund that is NOT a request for money back
    if refund and re.search(
            r"(not a complaint|refund (?:from|at) (?:my|our|the) last|refund (?:came|has come|went) through|"
            r"received the refund|got the refund|already (?:got|received) the refund|refund arrived|"
            r"refund was approved|refund has been processed)", t):
        refund = False
    problem = _has(t, PROBLEM_PHRASES)
    noise = _has(t, NOISE_PHRASES)
    late = _has(t, LATE_PHRASES) and "late checkout" not in t and "late check-out" not in t
    early = _has(t, EARLY_PHRASES)
    lost = _has(t, LOST_PHRASES)

    info_q = bool(INFO_RE.search(raw))
    info_topic = _has(t, INFO_TOPIC)
    question = info_q or (info_topic and (has_q or re.match(
        r"\s*(can|could|is|are|do|does|will|would|what|how|where|when|which)\b", raw, re.I)))
    # if the only "question" is the request form of a complaint, don't add it
    if question and (problem or noise or late or early or lost or safety or refund):
        if not info_q:
            # e.g. "Can you fix the shower?" -> not a general question
            question = False

    topics = []
    for name, flag in (
        ("room_problem", problem),
        ("noise", noise),
        ("late_arrival", late),
        ("early_checkin", early),
        ("refund", refund),
        ("lost_property", lost),
        ("safety", safety),
        ("question", question),
    ):
        if flag:
            topics.append(name)
    if not topics:
        topics = ["question"]
    escalate = bool(refund or safety)
    needs_repair = bool(problem or (safety and _has(t, SAFETY_FIXTURE)))
    return topics, escalate, needs_repair


REPLIES = {
    "safety": ("I'm very sorry about this - I've alerted our team and the manager straight "
               "away, and someone is coming to your room now. Please keep away from the "
               "area and stay safe."),
    "refund": ("I've passed your request to our manager, who will review it and contact "
               "you directly."),
    "room_problem": ("I'm sorry for the trouble - I've sent our repair person to your room "
                     "and they'll take a look shortly."),
    "noise": ("I'm sorry about the noise - I'll ask our team to speak to the guests nearby "
              "right away."),
    "late_arrival": ("No problem - we'll keep your room ready for your late arrival, and "
                     "someone will be here to check you in."),
    "early_checkin": ("We'll do our best to have your room ready early; if it isn't quite "
                      "ready when you arrive, we'll store your bags and you're welcome to "
                      "wait in the lounge."),
    "lost_property": ("I'm sorry about that - our team is checking for it now and we'll let "
                      "you know as soon as we find it."),
    "question": ("Thanks for your message - our team will get back to you with the details "
                 "shortly."),
}
TOPIC_ORDER = ("room_problem", "noise", "late_arrival", "early_checkin", "refund",
               "lost_property", "safety", "question")


def reply_for(topics, room=None):
    ordered = [t for t in TOPIC_ORDER if t in topics]
    parts = [REPLIES[t] for t in ordered if t in REPLIES]
    if not parts:
        parts = [REPLIES["question"]]
    text = " ".join(parts)
    if room and len(ordered) > 1:
        text += f" (Your room is {room}.)"
    return text


# ------------------------------------------------------------ notices

def parse_notice(text, now):
    """Parse a plain-English notice into rooms + deadline + hold_until (hotel minutes)."""
    low = (text or "").lower()
    rooms = set()

    # explicit rooms, including ranges like 301-305 or 301 to 305
    for m in re.finditer(r"\b([1-4]0[1-5])\s*(?:-|–|to|through|until)\s*([1-4]0[1-5])\b", low):
        a, b = m.group(1), m.group(2)
        if a[0] == b[0]:
            for d in range(int(a[-1]), int(b[-1]) + 1):
                rooms.add(f"{a[0]}0{d}")
    for m in re.finditer(r"\b([1-4]0[1-5])\b", low):
        rooms.add(m.group(1))

    # floor mentions -> all rooms on that floor, but only when the notice
    # clearly talks about the whole floor (not just naming one room's floor)
    fl = set()
    whole_floor = bool(re.search(r"(all|every|each)\s+(of\s+the\s+)?rooms?\s+on\s+(the\s+)?"
                                 r"(floor\s+\d|\d(?:st|nd|rd|th)\s+floor|first|second|third|fourth|ground)"
                                 r"|(all|every|each)\s+(of\s+the\s+)?(first|second|third|fourth|ground)\s+floor"
                                 r"|(the\s+)?(whole|entire)\s+(floor\s+\d|\d(?:st|nd|rd|th)\s+floor|first|second|third|fourth|ground)\s+floor"
                                 r"|floor\s+\d\s+(must|needs|should|will)", low))
    # "nobody can stay above that floor" -> floors strictly above the named floor
    above_ref = None
    if (re.search(r"(?:above|over|higher than)\s+(?:that|this|the)\s+floor", low)
            or re.search(r"above\s+floor\s+\d", low) or "floors above" in low
            or "higher floors" in low or "upper floors" in low):
        m = re.search(r"above\s+floor\s+(\d)", low)
        if m:
            above_ref = int(m.group(1))
        else:
            m = re.search(r"floor\s+(\d)", low)
            if m:
                above_ref = int(m.group(1))
            else:
                for word, n in (("first", 1), ("second", 2), ("third", 3), ("fourth", 4), ("ground", 1)):
                    if f"{word} floor" in low:
                        above_ref = n
                        break
    if above_ref is not None:
        rooms = set()
        for n in range(above_ref + 1, 5):
            for d in range(1, 6):
                rooms.add(f"{n}0{d}")
    elif whole_floor or not rooms:
        for m in re.finditer(r"floor\s+(\d)", low):
            fl.add(int(m.group(1)))
        for m in re.finditer(r"\b(\d)(?:st|nd|rd|th)\s+floor\b", low):
            fl.add(int(m.group(1)))
        for word, n in (("first", 1), ("second", 2), ("third", 3), ("fourth", 4), ("ground", 1)):
            if f"{word} floor" in low:
                fl.add(n)
        for n in fl:
            if 1 <= n <= 4:
                for d in range(1, 6):
                    rooms.add(f"{n}0{d}")

    # window first: "between 13:00 and 16:00" / "from 13:00 to 16:00"
    deadline = None
    hold_until = None
    m = re.search(r"(?:between|from)\s+(\d{1,2}:\d{2}\s*(?:am|pm)?)\s*(?:and|to|until|-|\u2013)\s*(\d{1,2}:\d{2}\s*(?:am|pm)?)", low)
    if m:
        a = parse_time(m.group(1))
        b = parse_time(m.group(2))
        if a is not None and b is not None:
            deadline = a
            hold_until = b if b >= a else b + 1440

    if deadline is None:
        for pat in (
            r"(?:at|by|before|starting|no later than)\s+(\d{1,2}:\d{2}\s*(?:am|pm)?)",
            r"(?:at|by|before|starting)\s+(\d{1,2}\s*(?:am|pm))",
        ):
            m = re.search(pat, low)
            if m:
                deadline = parse_time(m.group(1))
                break

    def _num(w):
        words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
        w = str(w).strip().lower()
        return int(w) if w.isdigit() else words.get(w, 0)

    if hold_until is None:
        m = re.search(r"(?:stay|remain|keep)\s+(?:that|it|them|this)\s+way\s+for\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(hour|hours|minute|minutes)", low)
        if m and deadline is not None:
            n = _num(m.group(1))
            hold_until = deadline + (n * 60 if "hour" in m.group(2) else n)
    if hold_until is None:
        m = re.search(r"(?:until|till)\s+(\d{1,2}:\d{2}\s*(?:am|pm)?)", low)
        if m:
            b = parse_time(m.group(1))
            if b is not None and deadline is not None and b >= deadline:
                hold_until = b
    if hold_until is None:
        m = re.search(r"for\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(hour|hours|minute|minutes)", low)
        if m and deadline is not None:
            n = _num(m.group(1))
            hold_until = deadline + (n * 60 if "hour" in m.group(2) else n)
    if re.search(r"(rest of the day|end of the day|until closing|until the end|tomorrow|until further notice)", low):
        hold_until = max(hold_until or 0, 22 * 60)
    if deadline is None:
        deadline = now + 60
    if hold_until is None:
        hold_until = deadline
    return sorted(rooms), deadline, hold_until, text
