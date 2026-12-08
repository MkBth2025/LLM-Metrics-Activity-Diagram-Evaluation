"""Round 5: changes acting on required-condition coverage (RCC)."""
import sys
from reqs import R
from coverage import COV
import config  # noqa: F401  (puts metrics/ on sys.path)
from ged_analysis import tokens, token_distance

SEED = 161803
TYPES = ["REPLACE_DEC", "RESTORE_COND", "EQUIV_COND", "ADD_UNRELATED_DEC", "DUPLICATE_COND", "NEGATE", "THRESHOLD_BOOL"]
NAMES = {"REPLACE_DEC": "Replace the only decision label covering a required condition with an unrelated condition",
         "RESTORE_COND": "Restore that matching condition label",
         "EQUIV_COND": "Rewrite the condition using an unambiguous equivalent expression",
         "ADD_UNRELATED_DEC": "Add an unrelated decision that covers no missing required condition",
         "DUPLICATE_COND": "Duplicate an already matched condition",
         "NEGATE": "Reverse a required condition's negation",
         "THRESHOLD_BOOL": "Change a required numerical threshold or Boolean relationship"}
UNRELATED_CONDS = ["Is it a public holiday?", "Is the coffee machine empty?", "Is the printer out of paper?"]
UNRELATED_ACT = "Log calendar check"
DUP_ACT = "Log condition check"
CONJ = " and is it a weekday?"
# label -> (equivalent, negation reversed, relation flipped or None)
V = {
 "New shop items available?": ("Are there new items in the shop?", "New shop items not available?", None),
 "New items available?": ("Are there new items in the shop?", "New items not available?", None),
 "Are new shop items available?": ("Are there new items in the shop?", "Are new shop items not available?", None),
 "Is user progressing toward milestones?": ("Is the user making progress toward the milestones?", "Is user not progressing toward milestones?", None),
 "Is progress behind schedule?": ("Is progress lagging the schedule?", "Is progress not behind schedule?", "Is progress ahead of schedule?"),
 "Is user progressing?": ("Is the user making progress?", "Is user not progressing?", None),
 "Not progressing adequately?": ("Is progress inadequate?", "Progressing adequately?", None),
 "Approve?": ("Is the ad approved?", "Not approved?", None),
 "Ad meets quality standards?": ("Does the ad satisfy the quality standards?", "Ad does not meet quality standards?", None),
 "Does ad meet quality standards?": ("Does the ad satisfy the quality standards?", "Does ad not meet quality standards?", None),
 "Meets quality standards?": ("Satisfies the quality standards?", "Does not meet quality standards?", None),
 "Book returned late?": ("Was the book returned after its due date?", "Book not returned late?", "Book returned early?"),
 "Is book returned late?": ("Was the book returned after its due date?", "Is book not returned late?", "Is book returned early?"),
 "Returned after due date?": ("Returned past the due date?", "Not returned after due date?", "Returned before due date?"),
 "Is the book returned late?": ("Is the book returned after its due date?", "Is the book not returned late?", "Is the book returned early?"),
 "Late returns found?": ("Any overdue returns found?", "No late returns found?", "Early returns found?"),
 "Publish status changed?": ("Publish status modified?", "Publish status unchanged?", None),
 "Has publish status changed?": ("Has the publish status been modified?", "Has publish status not changed?", None),
 "Publish Status Changed?": ("Publish Status Modified?", "Publish Status Unchanged?", None),
 "Milestone achieved?": ("Milestone reached?", "Milestone not achieved?", None),
 "Is profile blocked?": ("Has the profile been blocked?", "Is profile not blocked?", None),
 "Is account blocked?": ("Has the account been blocked?", "Is account not blocked?", None),
 "Profile blocked?": ("Has the profile been blocked?", "Profile not blocked?", None),
 "Has payment been made?": ("Has the user paid?", "Has payment not been made?", None),
 "Has user made payment?": ("Has the user paid?", "Has user not made payment?", None),
 "Payment completed?": ("Has payment been completed?", "Payment not completed?", None),
 "Is payment made?": ("Has the payment been made?", "Is payment not made?", None),
 "Has user paid?": ("Has the user made a payment?", "Has user not paid?", None),
 "Book unavailable?": ("Is the book not available?", "Book available?", None),
 "Book is available?": ("Is the book currently available?", "Book is not available?", None),
 "Is book currently unavailable?": ("Is the book currently not available?", "Is book currently available?", None),
 "Book available?": ("Is the book available?", "Book not available?", None),
}


def req_conds(num):
    return [x for x in R[num]["items"] if x[1] == "Condition"]


def carriers(bid, num, g):
    """rid -> list of (node id, type) carrying a Covered required condition."""
    out = {}
    for rid, *_ in req_conds(num):
        st, labels, _ = COV[(bid, rid)]
        if st == "Covered":
            out[rid] = [(n["id"], n["type"]) for n in g["nodes"] if n["label"] in labels]
    return out


def unrelated_to_story(text, num):
    tk = tokens(text)
    return not any(tk & tokens(x[2]) for x in R[num]["items"])


def threshold_bool(label):
    rel = V[label][2]
    if rel:
        return rel, "relation flipped"
    return label.rstrip("?") + CONJ, "Boolean form changed from p to p AND q"
