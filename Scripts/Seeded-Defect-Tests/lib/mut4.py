"""Round 4: changes that act on required-action coverage (RAC)."""
import re, sys
from reqs import R
from coverage import COV
import config  # noqa: F401  (puts metrics/ on sys.path)
from ged_analysis import tokens, token_distance

SEED = 271828
TYPES = ["REPLACE_ONLY", "RESTORE", "EQUIV", "ADD_UNRELATED", "DUPLICATE", "VERB_OBJECT"]
NAMES = {"REPLACE_ONLY": "Replace the only action representing one required capability with an unrelated action",
         "RESTORE": "Starting from a deliberately incomplete version, restore the missing required action",
         "EQUIV": "Replace a covered action with an unambiguous equivalent expression",
         "ADD_UNRELATED": "Add an unrelated action that matches no uncovered requirement",
         "DUPLICATE": "Duplicate an already covered action",
         "VERB_OBJECT": "Keep the required verb but replace its object with an unrelated object"}
UNRELATED_ACTIONS = ["Water the office plants", "Order new printer toner", "Book the quarterly team lunch",
                     "Renew the parking permit", "Clean the break room fridge"]
UNRELATED_OBJECTS = ["the office plant watering schedule", "a printer toner order", "the cafeteria menu",
                     "the parking permit renewal", "the break room cleaning rota"]
SUBJECTS = {"system", "user", "admin", "administrator", "player", "patron", "teacher", "student", "staff", "manager",
            "site", "library", "developer", "coordinator", "training", "app", "application", "the"}
# meaning-preserving verb substitutions (unambiguous in context)
EQ = {"send": "dispatch", "sends": "dispatches", "notify": "inform", "notifies": "informs", "display": "show",
      "displays": "shows", "show": "display", "shows": "displays", "award": "grant", "assign": "give", "assigns": "gives",
      "approve": "accept", "approves": "accepts", "publish": "post", "publishes": "posts", "restrict": "limit",
      "deny": "refuse", "grant": "give", "update": "modify", "updates": "modifies", "identify": "determine",
      "identifies": "determines", "search": "look up", "searches": "looks up", "enter": "input", "enters": "inputs",
      "input": "enter", "select": "choose", "selects": "chooses", "choose": "select", "store": "save", "stores": "saves",
      "save": "store", "saves": "stores", "reject": "decline", "block": "prevent", "set": "configure",
      "create": "generate", "generate": "create", "submit": "send", "submits": "sends", "add": "append", "adds": "appends",
      "append": "add", "migrate": "move", "apply": "use", "preserve": "keep", "leave": "keep", "query": "interrogate",
      "monitor": "track", "view": "see", "record": "log", "issue": "make", "configure": "set", "configures": "sets",
      "enters": "inputs", "requests": "asks for", "request": "ask for", "compare": "contrast", "compares": "contrasts",
      "run": "execute", "validate": "check", "share": "post", "load": "fetch", "loads": "fetches", "fetch": "retrieve",
      "retrieve": "fetch", "reflect": "show", "activate": "enable", "schedule": "plan", "remove": "delete"}


def req_actions(num):
    return [x for x in R[num]["items"] if x[1] == "Action"]


def rac(bid, num, status):
    """status: rid -> Covered/Ambiguous/Missing. RAC = covered required actions / required actions."""
    acts = req_actions(num)
    c = sum(status[a[0]] == "Covered" for a in acts)
    return c, len(acts)


def carriers(bid, num, g):
    """rid -> list of Action node IDs carrying a Covered required action."""
    out = {}
    for rid, typ, *_ in req_actions(num):
        st, labels, _ = COV[(bid, rid)]
        if st == "Covered":
            out[rid] = [n["id"] for n in g["nodes"] if n["type"] == "Action" and n["label"] in labels]
    return out


def unrelated_to_story(text, num):
    """True if text shares no content token with any requirement or with the story's requirement texts."""
    tk = tokens(text)
    for _, _, rtxt, _, _ in R[num]["items"]:
        if tk & tokens(rtxt):
            return False
    return True


def verb_split(label):
    """(prefix incl. verb, rest) where the verb is the first word that is not a subject word."""
    w = label.split()
    for i, x in enumerate(w):
        if x.lower().strip(",.") not in SUBJECTS:
            return " ".join(w[:i + 1]), " ".join(w[i + 1:]), x
    return None


def equivalent(label):
    vs = verb_split(label)
    if not vs:
        return None
    pre, rest, verb = vs
    syn = EQ.get(verb.lower())
    if not syn:
        return None
    syn = syn.capitalize() if verb[0].isupper() else syn
    new = (pre[:len(pre) - len(verb)] + syn + (" " + rest if rest else "")).strip()
    return new if new != label else None


def verb_object(label, obj):
    vs = verb_split(label)
    if not vs or not vs[1] or vs[2].lower() not in EQ:     # the verb must be a recognised verb (not e.g. a passive subject noun)
        return None
    return f"{vs[0]} {obj}"
