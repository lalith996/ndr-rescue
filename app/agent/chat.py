"""The conversation itself: what to ask next, what to confirm, what to write to the TMS.

The agent builds up a small plan (address, payment, visit or return), reads it back, and
only writes after the customer says yes. This file decides; it never talks to the network
except through the `Desk` it is given, so tests and evals can run it on an in-memory TMS.
"""

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol
from zlib import crc32

from app.agent import replies
from app.agent.address import city_for, is_piece, merge_line, names_a_place
from app.agent.reading import Reading
from app.agent.slots import IST, SUNDAY, nearest, open_days, problem, suggest

# When the chat gets nowhere, a person takes over: after three messages we cannot read, five
# that change nothing ("yes", "yes", "yes"), or this many in all without a booking.
STUCK, MAX_TURNS = 5, 15


@dataclass
class Case:
    """One failed delivery, as the TMS describes it."""

    awb: str
    brand: str
    reason: str
    remark: str = ""
    name: str = ""
    item: str = ""
    amount: int = 0
    language: str | None = None
    address: dict = field(default_factory=dict)
    prepaid: bool = False
    failed_at: datetime | None = None
    status: str = "NDR"
    next_attempt: dict | None = None


@dataclass
class Brand:
    tone: str = "friendly"
    actions: tuple[str, ...] = ("reattempt", "address", "prepaid", "rto")
    languages: tuple[str, ...] = replies.LANGUAGES
    calls: bool = False  # ring once when nobody replies


REJECTS = {"refuse", "not_ordered"}  # the wishes that lead to a return


@dataclass
class Memory:
    """What the agent remembers between messages. Stored as JSON."""

    lang: str = "en"
    status: str = "open"  # open | human | resolved | closed | opted_out
    outcome: str | None = None  # reattempt | address | prepaid | rto
    handoff_reason: str | None = None
    # The last question: opening | keep | visit | slot | address | landmark | pincode |
    # confirm | confirm_return
    asked: str = "opening"
    plan: dict = field(default_factory=dict)  # agreed parts: address, prepaid, visit, return
    address: dict = field(default_factory=dict)  # address parts collected so far
    day: str | None = None  # asked for, but not complete yet
    slot: str | None = None
    declined: dict = field(default_factory=dict)  # a visit they chose and then said no to
    ruled_out: list[str] = field(default_factory=list)  # days the customer cannot do
    clock: str | None = None  # "after 7 pm"
    closest: str | None = None  # the slot next to an hour at which nobody delivers
    note: str = ""  # for the courier
    booked: dict | None = None
    turns: int = 0
    stuck: int = 0
    seen: list[int] = field(default_factory=list)  # points of the chat we have been at
    # An "ok" is no answer yet. "pause": we said "take your time". "doubt": there was a condition
    # in their message, or more than we understood.
    waiting: str = ""
    old_address: dict = field(default_factory=dict)  # read back, and they said no to it
    link_sent: bool = False  # the payment link, in this chat
    told_last_day: bool = False  # that the days they want are too far ahead
    said_no_sunday: bool = False  # they asked for a Sunday, and our last message turned it down
    new_phone: bool = False  # they gave another number. The TMS cannot take it, a person has to
    unchecked_pincode: str = ""  # the TMS did not answer, and we have said so
    refused_pincode: str = ""  # invalid | not_served: what was wrong with the last one
    asked_to_stop: bool = False  # we have told them how, because it sounded like it
    saving: bool = False  # the customer said yes and the TMS has not confirmed everything yet

    @property
    def is_settled(self) -> bool:
        """Booked or going back: there is nothing left to ask."""
        return bool(self.booked) or self.outcome == "rto"

    def dump(self) -> dict:
        return asdict(self)


LATE = "LANDED_LATE"  # they had changed their mind, and then the old request went through


@dataclass
class Written:
    """How one change to the TMS ended. The code says why not, or that it landed too late."""

    # done | rejected | pending | skipped (not sent: an earlier part was refused, or they
    # changed their mind in time)
    status: str
    code: str | None = None
    shipment: dict = field(default_factory=dict)
    action: str = ""
    body: dict = field(default_factory=dict)
    by_desk: bool = False
    withdrawn: bool = False  # the customer had changed their mind before it landed

    @property
    def unwanted(self) -> bool:
        return self.withdrawn or self.code == LATE


class Desk(Protocol):
    async def check_pincode(self, pincode: str) -> str: ...  # ok | invalid | not_served | unknown

    async def send(self, parts: list[tuple[str, dict]]) -> list[Written]:
        """Write the parts one by one, in this order, and stop at the first that fails."""

    async def withdraw(self) -> list[Written]:
        """Take back what has not landed yet. Anything still pending could not be checked."""


class Chat:
    def __init__(self, case: Case, brand: Brand, memory: Memory, desk: Desk, now: datetime):
        self.case = case
        self.brand = brand
        self.m = memory
        self.desk = desk
        self.now = now.astimezone(IST)
        self.said: list[str] = []
        self.named_day = False  # "come on 2 January" in this message, and not "after New Year"

    # Entry points. Each returns the one message to send, or None to stay silent.

    def open(self) -> str:
        known = self.case.language in self.brand.languages
        self.m.lang = self.case.language if known else self._default_language()
        self.say("greet", brand=self.case.brand)
        if self.case.next_attempt and self.case.status == "REATTEMPT_SCHEDULED":
            self.m.booked = dict(self.case.next_attempt)
            self.m.status, self.m.outcome = "resolved", "reattempt"
            self._say_visit("open_booked", self.m.booked)
        elif self.case.status == "RTO_CONFIRMED":
            self.m.status, self.m.outcome = "resolved", "rto"
            self.say("open_returned")
        else:
            self._ask_opening()
        if not self.case.language and len(self.brand.languages) > 1:
            self.say("language_line")
        self.say("stop_line")
        return self._message()

    def remind(self) -> str:
        self.m.waiting = ""
        self.say("reminder")
        self._ask_again()
        return self._message()

    async def hear(self, r: Reading) -> str | None:
        if self.m.status == "opted_out":
            return None
        if r.lang in self.brand.languages:
            self.m.lang = r.lang
        if r.opt_out:
            return self.goodbye()
        if self.m.status == "human":
            return None
        await self._respond(r)
        return self._message()

    def goodbye(self) -> str:
        """The one message that still goes out after STOP. Whoever runs the chat tells the TMS."""
        self.m.status, self.m.plan, self.m.saving = "opted_out", {}, False
        self.say("opted_out")
        return self._message()

    def ask_a_person(self, reason: str) -> str:
        self.hand_off(reason)
        return self._message()

    def heard_late(self, results: list[Written], *, too_slow: bool = False) -> str | None:
        """What the TMS did after we had told the customer that it is slow."""
        self._take_in(results)
        if too_slow and self.m.saving and self.m.status != "human":
            self.hand_off("tms_down")  # a person has to look at this one
        return self._message()

    def desk_acted(self, results: list[Written], own: Written) -> str | None:
        """A person at the desk changed the delivery. Tell the customer in their language."""
        m = self.m
        if own.status != "rejected":  # the desk decided, so older plans no longer count
            for part in (
                ("visit", "return", "offered", "unsure")
                if own.action != "prepaid"
                else ("prepaid",)
            ):
                m.plan.pop(part, None)
        self._take_in([w for w in results if w is not own or w.status != "rejected"])
        if own.status == "done" and own.action in ("reattempt", "rto"):
            m.status, m.handoff_reason = "resolved", None
        return self._message()

    # Deciding

    async def _respond(self, r: Reading) -> None:
        m = self.m
        m.turns += 1
        m.said_no_sunday = False
        await self._decide(r)
        if m.status not in ("open", "resolved") or m.saving:
            return
        # Coming back to a point we have been at before ("yes", "no", "yes") is no progress.
        point = crc32(repr(self._progress()).encode())
        if self._understood(r) and point not in m.seen:
            m.stuck = 0
            m.seen.append(point)
        elif not self.m.is_settled or not self._understood(r):
            m.stuck += 1 if self._understood(r) else 2
        if m.stuck >= STUCK or (m.turns > MAX_TURNS and not self.m.is_settled):
            self.said = []
            self.hand_off("not_understood")
        elif r.maybe_stop and m.asked_to_stop:
            self.said = []
            self.hand_off("may_want_to_stop")  # twice is no accident
        elif r.maybe_stop:
            m.asked_to_stop = True
            self.say("stop_line")

    def _progress(self) -> tuple:
        m = self.m
        return m.asked, repr(self._facts()), m.outcome, m.note

    def _facts(self) -> tuple:
        """What the customer told us so far. Whose idea the slot was does not matter here."""
        m = self.m
        plan = {k: v for k, v in m.plan.items() if k != "offered"}
        return plan, dict(m.address), m.day, m.slot

    @staticmethod
    def _understood(r: Reading) -> bool:
        return bool(
            r.usable or r.yes or r.no or r.wants or r.note or r.concession or r.maybe_stop
            or r.condition or r.closed
        )  # fmt: skip

    async def _decide(self, r: Reading) -> None:
        m = self.m
        agreed = False
        waiting, m.waiting = m.waiting, ""
        if m.saving and "human" not in r.wants:
            if not self._changes_something(r):
                return self._still_saving(r)
            if not await self._take_back():
                return self.hand_off("change_while_saving")
            agreed = not m.booked  # to the plan as it stood before this message
        if "wrong_number" in r.wants:
            return self.hand_off("wrong_number", "handoff_wrong_number")
        if "human" in r.wants:
            return self.hand_off("asked_for_person")
        if "received" in r.wants:
            return self.hand_off("says_received")
        if "bad_item" in r.wants and not r.concession:
            return self.hand_off("wrong_or_damaged_item")
        if "already_paid" in r.wants and not self.case.prepaid:
            return self.hand_off("says_already_paid")
        if m.link_sent and "cash" in r.wants:  # the agent cannot switch an order back
            return self.hand_off("cash_after_link")
        if "payment_trouble" in r.wants:
            if self.case.prepaid:
                return self.hand_off("payment_trouble")
            if not r.usable:
                r.wants.add("prepaid")
        if switched_off := self._not_allowed(r):
            return self.hand_off(f"{switched_off}_not_allowed")
        if r.abuse and not r.usable and not r.yes:
            m.status, m.plan = "resolved" if self.m.is_settled else "closed", {}
            return self.say("close_politely")
        # A closed chat reopens when the customer comes back, but a booking stays a booking.
        m.status = "resolved" if self.m.is_settled else "open"
        if m.outcome == "rto":
            return self._after_return(r)
        if m.booked and self._wants_other_slot(r):
            # A second re-attempt would put the parcel on the courier's run twice.
            m.status, m.handoff_reason = "human", "change_after_booking"
            return self._say_visit("handoff_change", m.booked)
        if m.booked and "new_phone" in r.wants:
            return self.hand_off("new_phone_number")
        if m.booked and r.clock and not (r.note or r.condition):
            self.say("no_exact_time")  # "around 6" is in the slot they have
            return self._ask_visit()
        if m.booked and (r.note or r.condition):
            return self.hand_off("note_after_booking")
        if m.booked and r.pause:  # "wait, don't book it yet", and it is booked
            m.status, m.handoff_reason = "human", "change_after_booking"
            return self._say_visit("handoff_change", m.booked)

        self._settle_meaning(r)
        if "never_came" in r.wants:
            self.say("never_came")
        if "rider_number" in r.wants:
            self.say("rider_number")
            r.note = r.note or "Please call the customer before coming"
        if "new_phone" in r.wants and not m.new_phone:
            m.new_phone = True
            self.say("new_phone")
        if "what_time" in r.wants:
            self.say("no_exact_time")
        if r.note and r.note not in m.note:
            m.note = f"{m.note}; {r.note}".strip("; ")

        if r.closed:
            m.closest = r.closed
            self.say("no_such_hours")
        # "Ok, but give me 10% off" is not a yes.
        if r.concession:
            self.say("no_promise_short")
            if not (r.day or r.slot or r.address or r.wants & {"prepaid", "refuse", "not_ordered"}):
                if self.m.is_settled or m.asked != "opening":
                    return self._ask_again()
                self.said = []
                return self.say("no_promise")
        elif r.condition:
            by_the_clock = "no_exact_time" if r.clock else "only_if"  # "before 11 or cancel it"
            self.say("only_if_call" if r.condition == "call" else by_the_clock)

        # The day or the slot alone does not agree to a visit that was our idea, and an hour
        # alone ("after 7") does not agree to any.
        both = r.day and r.slot or r.any_time
        half_answer = not r.yes and (
            (m.plan.get("offered") and not both and (r.day or r.slot)) or (r.clock and not r.day)
        )
        changed = self._update_plan(r)
        if "wrong_address" in r.wants:
            m.plan.pop("address", None)
            m.address, m.asked = {}, "address"
            return self.say("ask_address")
        waits = r.hold and not changed and "deliver" not in r.wants
        if r.pause or waits or ("later" in r.wants and r.yes and not r.clear):
            return self._hold_on(changed)
        if m.asked in ("confirm", "confirm_return") and m.plan and not changed:
            nods = r.only_ok
            if waiting == "pause":  # nothing was asked, so "haan theek hai" is no answer either
                nods = r.clear and (r.nods or not r.says_yes)
                # "Take it back." "Wait." "Yes." Yes to what? A parcel cannot be called back.
                nods = nods or ("return" in m.plan and r.clear and not r.wants & REJECTS)
            if r.condition or (waiting and nods):
                # "I cannot promise that they call." "Take your time." An "ok" to either of these
                # may only mean that they have read it.
                m.waiting = "doubt" if r.condition else ""
                if not r.condition:
                    self.say("just_check")
                return self._ask_confirm()
            if (self._agrees(r) and not half_answer) or (agreed and not r.no):
                return await self._carry_out()
            if "reschedule" in r.wants and "visit" in m.plan:
                for part in ("visit", "offered"):
                    m.plan.pop(part, None)
                return self._ask_visit()
            if r.no and not r.yes and "later" not in r.wants:
                return self._declined()
        elif changed or self._answers_our_question(r):
            if "about_order" in r.wants:
                self._introduce()
            m.waiting = "doubt" if r.condition or r.vague else ""
            return await self._next_step()
        elif r.condition or r.closed:
            return self._ask_again()
        if m.status != "human":
            self._side_answer(r)

    def _hold_on(self, changed: bool) -> None:
        """ "Yes, but don't book it yet." From here on it takes a new yes."""
        m = self.m
        m.waiting = "pause"
        if changed and ("visit" in m.plan or m.day):
            m.asked = "visit"  # we have not read this back, so the next yes only gets them that
        self.say("take_your_time")

    def _settle_meaning(self, r: Reading) -> None:
        """Some words mean opposite things, depending on what we asked."""
        refused = self.case.reason == "CUSTOMER_REFUSED" and self.m.asked == "opening"
        # "Company ko bhej do" from someone who does not want it means the sender, not an office.
        if "to_sender" in r.wants and (refused or "return" in self.m.plan):
            r.wants -= {"deliver"}
            r.wants |= {"refuse"}
        if "changed_mind" in r.wants and not (r.usable or r.yes):
            r.wants.add("deliver" if refused or "return" in self.m.plan else "refuse")
        if refused and r.wants & {"not_refused", "never_came"}:
            r.no = False  # "No, nobody came" denies the refusal. It does not refuse the parcel.
            if not r.wants & REJECTS:
                r.wants.add("deliver")

    def _agrees(self, r: Reading) -> bool:
        """The only way to a TMS write. Anything short of a plain yes is asked again."""
        plan = self.m.plan
        if not r.clear or r.concession or r.question:
            return False
        rejects = r.wants & REJECTS
        insists = rejects and not r.hedged  # "yep sure, send it back"
        if plan.get("unsure") and not (r.says_yes or insists):  # nobody can call a parcel back
            return False
        if "return" in plan:
            return "deliver" not in r.wants and bool(rejects or (r.yes and not r.no))
        if r.no or rejects:
            return False
        # Saying the same thing again ("kal shaam bhej do") is a yes too.
        repeats = "visit" in plan and (r.day or r.slot)
        return bool(r.yes or repeats or ("prepaid" in plan and "prepaid" in r.wants))

    def _wants_other_slot(self, r: Reading) -> bool:
        booked = self.m.booked
        return bool(
            "reschedule" in r.wants
            or (r.day and r.day.isoformat() != booked["date"])
            or (r.slot and r.slot != booked["slot"])
            or booked["date"] in {d.isoformat() for d in r.avoid_days}
            or booked["slot"] in r.avoid_slots
        )

    def _not_allowed(self, r: Reading) -> str | None:
        """Something this brand has switched off for the agent. The desk decides instead."""
        allowed = self.brand.actions
        if "prepaid" in r.wants and "prepaid" not in allowed and not self.case.prepaid:
            return "prepaid"
        if (r.address or "wrong_address" in r.wants) and "address" not in allowed:
            return "address"
        return None

    def _update_plan(self, r: Reading) -> bool:
        """Fold the message into the plan. True if the customer told us something new."""
        m = self.m
        before = self._facts()
        wants_it = r.day or r.slot or r.any_time or "deliver" in r.wants

        if r.wants & REJECTS and not (r.day or r.slot):
            if "return" in m.plan:  # they insist, or say two things at once and we ask again
                r.no = False
                return False
            reason = "not_ordered" if "not_ordered" in r.wants else "refused"
            m.plan, m.day, m.slot = {"return": reason}, None, None
            if r.hedged:
                m.plan["unsure"] = True
            return True
        if "return" in m.plan and (wants_it or r.address or "prepaid" in r.wants):
            m.plan = {}
            if not (r.day or r.slot):
                self._offer_default()
        if m.old_address and r.address:  # "No", then "C-17 not B-17": the rest of it was right
            if r.swap or is_piece(r.address.get("line1", "")):
                m.address = m.old_address
            m.old_address = {}
        if r.swap and (line := self._corrected_line(*r.swap, r)):
            r.address = {k: v for k, v in r.address.items() if k == "pincode"} | {"line1": line}
            m.address.pop("line1", None)  # the new line is all of it
            if r.day and str(r.day.day) == r.swap[1]:  # "23 nahi 25" was about the house
                r.day = None
        if r.address:
            m.plan.pop("address", None)
            self._add_address(r.address)
        if "prepaid" in r.wants and not self.case.prepaid:
            took_it = r.day or r.slot or r.any_time or r.yes
            if m.plan.get("offered") and not took_it:  # the visit was our idea, not theirs
                m.plan.pop("offered"), m.plan.pop("visit", None)
            m.plan["prepaid"] = True
        if "cash" in r.wants:
            m.plan.pop("prepaid", None)
        if r.day or r.slot or r.any_time or r.avoid_days or r.avoid_slots or r.closed:
            self._update_visit(r)
        return before != self._facts()

    def _corrected_line(self, wrong: str, right: str, r: Reading) -> str | None:
        """ "Flat 19 not 9": put the right number where the wrong one stands."""
        m = self.m
        if not (m.address or "address" in m.plan or r.address):
            return None
        given = m.address.get("line1") or m.plan.get("address", {}).get("line1")
        line = given or self.case.address.get("line1", "")
        found = re.search(rf"(?<![\w-]){re.escape(wrong)}(?!\w)", line, re.IGNORECASE)
        if not found:
            return None
        before, after = line[: found.start()], line[found.end() :]
        first, _, last = right.rpartition(" ")
        if first and before.lower().endswith(f"{first.lower()} "):
            right = last  # "Shanti Niketan, not Sadan", and we have "Shanti Sadan"
        return f"{before}{right}{after}"

    def _add_address(self, new: dict) -> None:
        """Customers send an address in pieces, and correct one piece at a time."""
        address, new = self.m.address, dict(new)
        if line := new.get("line1"):
            new = {**new, "line1": merge_line(address.get("line1", ""), line)}
        if new.pop("rest", None) and self.case.address.get("pincode"):
            address.setdefault("pincode", self.case.address["pincode"])
        address.update(new)
        if address.get("pincode") == "":  # "the pincode is wrong", without the right one
            del address["pincode"]
            if line := self.case.address.get("line1"):
                address.setdefault("line1", line)

    def _update_visit(self, r: Reading) -> None:
        m = self.m
        if m.booked:
            return
        self.named_day = bool(r.day and not r.day_after)
        if (
            r.clock
            or r.closed
            or (r.slot and r.slot != (m.plan.get("visit") or m.declined).get("slot"))
        ):
            m.clock = r.clock  # "Make it evening instead" also drops the "at 10 am"
        m.ruled_out = sorted(
            {*m.ruled_out, *(d.isoformat() for d in r.avoid_days)} - {r.day and r.day.isoformat()}
        )
        m.plan.pop("offered", None)
        old = m.plan.pop("visit", None) or {"date": m.day, "slot": m.slot}
        if not (old["date"] or old["slot"]) and m.declined:
            old = m.declined  # "Friday evening", "no", "morning": they still mean Friday
        m.declined = {}
        day = r.day or (date.fromisoformat(old["date"]) if old["date"] else None)
        slot = r.slot or old["slot"]
        day = None if day in r.avoid_days else day
        slot = None if slot in r.avoid_slots or r.closed else slot
        if r.any_time or (r.avoid_days and not day) or (slot and not day):
            best_day, best_slot = self.suggest(slot)
            if not (day and slot):
                m.plan["offered"] = True  # our idea, not theirs, so word it as an offer
            day, slot = day or best_day, slot or best_slot
        if day and slot:
            m.plan["visit"] = {"date": day.isoformat(), "slot": slot}
            day = slot = None
        m.day, m.slot = day and day.isoformat(), slot

    def suggest(self, slot: str | None) -> tuple[date, str]:
        avoid = {date.fromisoformat(d) for d in self.m.ruled_out}
        slot = slot or self.m.closest
        return suggest(self.now, self.case.failed_at, slot, avoid)

    def _answers_our_question(self, r: Reading) -> bool:
        """A bare yes, no or "please deliver" only means something next to what we asked."""
        m = self.m
        if "prepaid" in r.wants:
            if self.case.prepaid:
                self.say("already_prepaid")
            return True
        if r.wants & {"charges", "rider_number", "later"} and not r.yes:
            return False
        if m.asked == "slot" and r.yes:  # "Morning, afternoon or evening?" "Yes"
            self._offer_default()
            return True
        if m.asked == "landmark" and (r.no or r.yes):
            m.address["landmark"] = ""
            return True
        same = r.yes or "right_address" in r.wants
        if m.asked == "pincode" and same and m.refused_pincode == "not_served":
            self.hand_off("pincode_not_served")  # it is right, and we do not go there
            return False
        if m.asked == "pincode" and same and m.refused_pincode:
            return False
        if m.asked == "pincode" and same and self.case.address.get("pincode"):
            m.address["pincode"] = self.case.address["pincode"]  # "same as before". We read it back
            return True
        if m.asked in ("address", "pincode", "landmark"):
            if "right_address" not in r.wants:
                return False
            m.address = {}
            self._offer_default()
            return True
        if "cash" in r.wants or "deliver" in r.wants:
            self._offer_default()
            return not m.booked
        if m.asked not in ("opening", "keep", "visit") or m.booked or r.yes == r.no:
            return False
        asked_about_paying = (
            m.asked == "opening"
            and self.case.reason == "COD_NOT_READY"
            and "prepaid" in self.brand.actions
        )
        if r.yes and asked_about_paying:
            m.plan["prepaid"] = True
        elif r.yes or (asked_about_paying and r.only_no):
            self._offer_default()
        elif m.asked == "keep" or (m.asked, self.case.reason) == ("opening", "CUSTOMER_REFUSED"):
            m.plan = {"return": "refused"}
            if not r.only_no:  # "No, I did not" may well mean "I did not refuse it"
                m.plan["unsure"] = True
        else:
            return False
        return True

    def _offer_default(self) -> None:
        m = self.m
        if "visit" in m.plan or m.booked:
            return
        day = date.fromisoformat(m.day) if m.day else None
        best_day, best_slot = self.suggest(m.slot)
        m.plan["visit"] = {"date": (day or best_day).isoformat(), "slot": m.slot or best_slot}
        m.plan["offered"] = True
        m.day = m.slot = None

    async def _next_step(self) -> None:
        """Ask for whatever is still missing, or read the plan back."""
        m = self.m
        if "return" in m.plan:
            if "rto" not in self.brand.actions:
                return self.hand_off("rto_not_allowed")
            return self._ask_confirm()
        if m.address and "address" not in m.plan and not await self._complete_address():
            return
        if visit := m.plan.get("visit"):
            self._make_bookable(visit)
            if "visit" not in m.plan:
                return
        elif m.day:
            day = date.fromisoformat(m.day)
            slots_open = [
                s for s in ("evening", "afternoon", "morning") if not problem(day, s, self.now)
            ]
            if len(slots_open) < 2:  # nothing to choose from: a Sunday, too far ahead, or tonight
                slot = slots_open[0] if slots_open else self.suggest(None)[1]
                m.plan["visit"] = {"date": m.day, "slot": slot}
                m.plan["offered"] = True
                m.day = None
                self._make_bookable(m.plan["visit"])
                if "visit" not in m.plan:
                    return
            elif not m.plan:
                m.asked = "slot"
                return self.say("ask_slot", day=self._day(m.day))
        if "prepaid" not in m.plan and not m.plan:
            return self._ask_visit()
        self._ask_confirm()

    def _make_bookable(self, visit: dict) -> None:
        """Swap a day we cannot serve for the closest one we can, and say why."""
        day = date.fromisoformat(visit["date"])
        why = problem(day, visit["slot"], self.now)
        away = {date.fromisoformat(d) for d in self.m.ruled_out}
        if not why and day not in away:
            return
        days = open_days(visit["slot"], self.now)
        if set(days) <= away:  # "I am out till Tuesday", and Monday is the last day we have
            if why != "too_far" or not self.named_day or self.m.told_last_day:
                return self._no_day_fits(max(days), visit["slot"])
            # "Back after New Year, come on the 2nd" names a day, so we can offer our last one.
            self.m.told_last_day, self.m.ruled_out, away = True, [], set()
        if why:
            self.say(f"no_{why}", last=self._day(max(days)))
            self.m.said_no_sunday = day.weekday() == SUNDAY
        visit["date"] = nearest(day, visit["slot"], self.now, away).isoformat()
        self.m.plan["offered"] = True

    def _no_day_fits(self, last: date, slot: str) -> None:
        """Ask once if any earlier day would do, somebody else may be home. Then it is the desk's."""
        m = self.m
        self.say("no_too_far", last=self._day(last))
        if m.told_last_day:
            return self.hand_off("no_day_fits")
        m.told_last_day, m.ruled_out = True, []
        for part in ("visit", "offered"):
            m.plan.pop(part, None)
        m.declined = {"date": last.isoformat(), "slot": slot}
        self._ask_visit()

    async def _complete_address(self) -> bool:
        """Check the pincode first: it is wrong most often, and the TMS will reject it."""
        m, file = self.m, self.case.address
        given = m.address
        if pincode := given.get("pincode"):
            state = "invalid" if len(pincode) != 6 else await self.desk.check_pincode(pincode)
            if state in ("invalid", "not_served"):
                del given["pincode"]
                m.asked, m.refused_pincode = "pincode", state
                key = "bad_pincode" if state == "invalid" else "pincode_not_served"
                self.say(key, pincode=pincode)
                return False
            if state == "unknown" and m.unchecked_pincode != pincode:
                m.unchecked_pincode = pincode
                self.say("pincode_unchecked", pincode=pincode)
        house_missing = "house" in self.case.remark.lower()
        if "line1" not in given and (house_missing or not file.get("line1")):
            m.asked = "address"
            self.say("ask_house")
            return False
        # "Flat number is 203" from someone who just was not home needs no new pincode.
        small_change = is_piece(given.get("line1", "")) and self.case.reason != "ADDRESS_ISSUE"
        if "pincode" not in given and "line1" in given and not small_change:
            m.asked = "pincode"
            self.say("ask_pincode")
            return False
        line = given.get("line1") or file["line1"]
        known = given.get("landmark") is not None or file.get("landmark") or names_a_place(line)
        if not known and not small_change:
            m.asked = "landmark"
            self.say("ask_landmark")
            return False
        pincode = given.get("pincode") or file.get("pincode", "")
        if is_piece(line):
            moved = pincode[:3] != file.get("pincode", "")[:3]
            if not moved:  # just a flat number: keep the street we have
                line = merge_line(file.get("line1", ""), line)
            elif len(line.split(",")) < 2:  # a flat number in another city needs its own street
                m.asked = "address"
                self.say("ask_house")
                return False
        m.plan["address"] = {
            "line1": line,
            "landmark": given.get("landmark") or file.get("landmark") or "",
            "city": city_for(pincode, file.get("city", "")),
            "pincode": pincode,
        }
        return True

    def _side_answer(self, r: Reading) -> None:
        """Nothing we can act on. Answer briefly, then steer back to the delivery."""
        m = self.m
        if "what_address" in r.wants:
            place = " ".join(self.case.address.get(k, "") for k in ("city", "pincode"))
            self.say("address_on_file", place=place.strip())
        elif "about_order" in r.wants:
            self._introduce()
        elif "already_paid" in r.wants:
            self.say("payment_not_visible")
        elif "is_bot" in r.wants:
            self.say("is_bot")
        elif "not_text" in r.wants:
            self.say("only_text")
        elif "open_box" in r.wants:
            self.say("open_box")
        elif "charges" in r.wants:
            self.say("charges")
        elif "later" in r.wants:
            m.waiting = "pause"
            return self.say("take_your_time")
        elif "where" in r.wants and not m.booked:
            self.say("where")
        elif m.asked.startswith("confirm") and m.plan and (r.yes or r.question or r.usable):
            m.waiting = "" if r.half_yes else "doubt"
            self.say("just_check")
        elif r.note:
            self.say("note_added")
        elif "off_topic" in r.wants:
            self.say("off_topic")
        elif self.m.is_settled and "thanks" in r.wants:
            return self.say("welcome")
        elif not self._understood(r):
            m.waiting = "doubt"
            self.say("unclear")
        if m.asked == "opening" and (r.no or r.wants & {"off_topic", "about_order", "where"}):
            return self._ask_opening_again()
        if m.asked == "visit" and r.no and not m.booked:
            return self._ask_keep()
        self._ask_again()

    def _introduce(self) -> None:
        payment = "pay_online" if self.case.prepaid else "pay_cod"
        self.say("about_order", awb=self.case.awb, payment=self._text(payment))

    def _declined(self) -> None:
        """They said no to our summary."""
        m = self.m
        if "return" in m.plan:
            m.plan = {}
            self._offer_default()
            return self._ask_confirm() if m.plan else self._ask_visit()
        if "address" in m.plan:
            m.old_address = {k: v for k, v in m.plan.pop("address").items() if k != "city"}
            m.address = {}
            m.asked = "address"
            self.say("ask_change")
            return self.say("ask_address")
        if not m.plan.get("offered"):
            m.declined = m.plan.get("visit") or {}
        for part in ("visit", "prepaid", "offered"):
            m.plan.pop(part, None)
        if not m.booked:
            self.say("ask_change")
        self._ask_visit()

    def _after_return(self, r: Reading) -> None:
        """The parcel is going back, and the customer writes again."""
        if r.concession:
            self.say("no_promise_short")
        elif (r.wants & {"deliver", "prepaid"} or r.day or r.slot) and "refuse" not in r.wants:
            return self.hand_off("wants_it_after_return")
        self.say("welcome" if "thanks" in r.wants and not r.concession else "still_returned")

    # Acting

    async def _carry_out(self) -> None:
        """The customer said yes: write every part of the plan."""
        m, plan = self.m, self.m.plan
        parts: list[tuple[str, dict]] = []
        if "return" in plan:
            reason = {"not_ordered": "Customer did not order", "refused": "Customer refused"}
            parts = [("rto", {"reason": reason[plan["return"]]})]
        else:
            if "address" in plan:
                parts.append(("address", plan["address"]))
            if "prepaid" in plan:
                parts.append(("prepaid", {"mode": "prepaid"}))
            if "visit" in plan and not m.booked:
                parts.append(("reattempt", {**plan["visit"], "note": self._courier_note()}))
        # From here on the outbox knows what they agreed to, and the plan is empty again.
        m.plan, m.address, m.saving = {}, {}, True
        self._take_in(await self.desk.send(parts))
        if m.saving:
            self.say("saving")

    def _courier_note(self) -> str:
        clock = f"Customer asked for {self.m.clock}" if self.m.clock else ""
        note = "; ".join(part for part in (clock, self.m.note) if part)
        return note[:200] or "Slot confirmed by customer on chat"

    def _take_in(self, results: list[Written]) -> None:
        """Learn how our writes ended, tell the customer, and ask for what is still missing."""
        m = self.m
        if m.status == "opted_out":
            return
        m.saving = any(w.status == "pending" for w in results)
        refused = [w for w in results if w.status == "rejected"]
        if any(w.action == "prepaid" and w.status == "done" for w in results):
            self.case.prepaid = True  # before we say anything about cash
        for w in results:
            if w.status == "skipped":
                self._back_to_plan(w)
            elif w.status == "done":
                # Somebody at the desk explains a change the customer had taken back.
                self._landed(w, quietly=w.unwanted and m.status == "human")
        for w in refused:
            self._refused(w)
        if m.saving or refused:
            return
        if m.handoff_reason == "tms_down":  # the TMS is back, so nobody has to step in
            m.status, m.handoff_reason = "resolved" if m.is_settled else "open", None
        ours = any(w.status == "done" and not w.by_desk for w in results)
        if not ours or m.is_settled or m.status != "open":
            return
        if m.day:
            m.asked = "slot"
            return self.say("ask_slot", day=self._day(m.day))
        self._ask_visit()

    def _landed(self, w: Written, *, quietly: bool) -> None:
        m, body = self.m, w.body
        before = list(self.said)
        if w.action == "address":
            self.case.address = body
            m.outcome = m.outcome or "address"
            self.say("address_saved")
        elif w.action == "prepaid":
            m.outcome = m.outcome if m.is_settled else "prepaid"
            m.link_sent = True
            self.say("prepaid_done", link=w.shipment.get("payment_link", ""))
        elif w.action == "rto":
            if m.outcome == "rto":
                return  # they know
            m.booked = None
            self._settled("rto")
            self.say("return_done")
        elif w.action == "reattempt":
            visit = {"date": body["date"], "slot": body["slot"]}
            if m.booked == visit:
                return
            m.booked = visit
            self._settled("reattempt")
            self._say_visit("booked", m.booked)
            if not self.case.prepaid:
                self.say("keep_cash")
            if m.new_phone:
                self.hand_off("new_phone_number")
            elif m.note and m.note not in body.get("note", ""):
                self.hand_off("note_after_booking")  # it came while we were saving
            elif (m.note or m.clock) and not w.by_desk:
                self.say("note_added")
        if quietly:
            self.said = before
        elif w.code == LATE and w.action != "reattempt":  # we cannot undo this from the chat
            self.said = before
            self.hand_off("landed_late", key="landed_late")

    def _settled(self, outcome: str) -> None:
        m = self.m
        m.outcome, m.plan, m.turns, m.seen = outcome, {}, 0, []
        if m.status != "human":  # someone who asked for a person still gets one
            m.status = "resolved"

    def _back_to_plan(self, w: Written) -> None:
        plan, body = self.m.plan, w.body
        if w.action == "address":
            plan["address"] = body
        elif w.action == "prepaid":
            plan["prepaid"] = True
        elif w.action == "reattempt":
            plan["visit"] = {"date": body["date"], "slot": body["slot"]}
        elif w.action == "rto":
            plan["return"] = "not_ordered" if "order" in body["reason"] else "refused"

    def _refused(self, w: Written) -> None:
        """The TMS said no. Ask the customer if they can fix it, otherwise a person has to."""
        m, body = self.m, w.body
        reason = f"tms_said_{(w.code or 'no').lower()}"
        if m.status == "human":
            return  # a person has this chat, and the timeline shows them what happened
        if w.by_desk:
            m.status, m.handoff_reason = "human", reason
        elif w.code == "OPTED_OUT":
            m.status, m.plan, self.said = "opted_out", {}, []
        elif w.code in ("BAD_PINCODE", "NOT_SERVICEABLE"):
            m.address = {k: v for k, v in body.items() if k in ("line1", "landmark")}
            m.asked = "pincode"
            m.refused_pincode = "invalid" if w.code == "BAD_PINCODE" else "not_served"
            key = "bad_pincode" if w.code == "BAD_PINCODE" else "pincode_not_served"
            self.say(key, pincode=body["pincode"])
        elif w.code == "BAD_DATE":  # the slot went by between the offer and the yes
            visit = m.plan["visit"] = {"date": body["date"], "slot": body["slot"]}
            self._make_bookable(visit)
            if visit["date"] == body["date"]:  # fine by our clock, but the TMS disagrees
                tomorrow = self.now.date() + timedelta(days=1)
                visit["date"] = nearest(tomorrow, body["slot"], self.now).isoformat()
            m.plan["offered"] = True
            self._ask_confirm()
        elif w.code == "ALREADY_BOOKED" and w.shipment.get("next_attempt"):
            m.booked, m.plan = w.shipment["next_attempt"], {}
            m.status, m.handoff_reason = "human", "booked_elsewhere"
            self._say_visit("handoff_change", m.booked)
        else:
            self.hand_off(reason)

    # While the TMS is slow

    @staticmethod
    def _changes_something(r: Reading) -> bool:
        changes = {
            "refuse", "not_ordered", "changed_mind", "cash", "prepaid", "received", "bad_item",
            "wrong_address", "wrong_number",
        }  # fmt: skip
        when = r.day or r.slot or r.avoid_days or r.avoid_slots
        return bool(r.no or r.pause or r.address or when or r.wants & changes)

    def _still_saving(self, r: Reading) -> None:
        if r.note and r.note not in self.m.note:
            self.m.note = f"{self.m.note}; {r.note}".strip("; ")
        self.m.clock = r.clock or self.m.clock
        self.say("saving")

    async def _take_back(self) -> bool:
        """They changed their mind before the TMS confirmed. False if we cannot tell what landed."""
        m = self.m
        results = await self.desk.withdraw()
        m.saving = any(w.status == "pending" for w in results)
        for w in results:
            if w.status == "skipped":
                self._back_to_plan(w)
            elif w.status == "done":
                self._landed(w, quietly=w.withdrawn)
        if m.outcome == "rto":
            self.said = []  # the answer to this message says so
        if m.plan:
            m.asked = "confirm_return" if "return" in m.plan else "confirm"
        return not m.saving

    def hand_off(self, reason: str, key: str = "handoff") -> None:
        self.m.status, self.m.handoff_reason = "human", reason
        self.say(key)

    # Talking

    def say(self, key: str, **values) -> None:
        case = self.case
        values = {
            "brand": case.brand,
            "item": case.item or "parcel",
            "amount": f"{case.amount:,}",
            "name": case.name.split()[0] if case.name else "",
            **values,
        }
        text = replies.render(key, self.m.lang, **values)
        self.said.append(text[:1].upper() + text[1:])  # some start with a day: "Tomorrow (...)"

    def _message(self) -> str | None:
        text = " ".join(s for s in self.said if s).replace("  ", " ")
        self.said = []
        return (replies.without_emoji(text) if self.brand.tone == "formal" else text) or None

    def _text(self, key: str) -> str:
        return replies.render(key, self.m.lang)

    def _day(self, day: date | str) -> str:
        day = date.fromisoformat(day) if isinstance(day, str) else day
        return replies.day_name(day, self.now.date(), self.m.lang)

    def _say_visit(self, key: str, visit: dict) -> None:
        slot, day = replies.SLOT_NAMES[self.m.lang][visit["slot"]], self._day(visit["date"])
        if key in ("still_booked", "handoff_change"):  # these say what is booked, so say it once
            booked = replies.render("booked", self.m.lang, day=day, slot=slot)
            self.said = [line for line in self.said if line != booked]
        self.say(key, day=day, slot=slot)

    def _ask_opening(self) -> None:
        case, m = self.case, self.m
        remark = case.remark.lower()
        m.asked = "opening"
        if case.reason == "ADDRESS_ISSUE":
            m.asked = "address"
            gaps = {"pincode": "gap_pincode", "house": "gap_house", "landmark": "gap_landmark"}
            gap = next((key for word, key in gaps.items() if word in remark), None)
            self.say("open_address", gap=self._text(gap) if gap else "")
        elif case.reason == "COD_NOT_READY" and "prepaid" in self.brand.actions:
            self.say("open_cod")
        elif case.reason == "CUSTOMER_REFUSED":
            self.say("open_not_ordered" if "not order" in remark else "open_refused")
        elif case.reason == "FUTURE_DELIVERY_REQUESTED":
            self.say("open_future")
        else:
            self.say("open_not_reachable")

    def _ask_opening_again(self) -> None:
        if self.case.reason == "COD_NOT_READY" and self.case.prepaid:
            self._ask_visit()
        elif self.case.reason in ("ADDRESS_ISSUE", "COD_NOT_READY"):
            self._ask_opening()
        else:
            self._ask_keep()

    def _ask_keep(self) -> None:
        self.m.asked = "keep"
        self.say("ask_keep_or_return")

    def _ask_again(self) -> None:
        """Repeat whatever we are waiting for."""
        m = self.m
        if m.asked in ("confirm", "confirm_return") and m.plan:
            self._ask_confirm()
        elif m.asked in ("address", "landmark", "pincode"):
            self.say(f"ask_{m.asked}")
        elif m.asked == "slot" and m.day:
            self.say("ask_slot", day=self._day(m.day))
        elif m.asked in ("opening", "keep") and not m.booked:
            self._ask_opening_again()
        else:
            self._ask_visit()

    def _ask_visit(self) -> None:
        self.m.asked = "visit"
        if self.m.booked:  # never ask for a day once there is one
            return self._say_visit("still_booked", self.m.booked)
        days = replies.day_list(open_days("evening", self.now), self.m.lang)
        self.say("ask_visit", days=days)

    def _ask_confirm(self) -> None:
        m, plan = self.m, self.m.plan
        m.asked = "confirm_return" if "return" in plan else "confirm"
        offered = plan.get("offered")
        parts = [p for p in ("address", "visit", "prepaid") if p in plan]
        if "return" in plan:
            unordered = plan["return"] == "not_ordered"
            self.say("confirm_return_not_ordered" if unordered else "confirm_return")
        elif parts == ["visit"]:
            self._say_visit("offer_visit" if offered else "confirm_visit", plan["visit"])
        elif parts == ["address"]:
            self.say("confirm_address", address=_one_line(plan["address"]))
        elif parts == ["prepaid"]:
            self.say("confirm_prepaid")
        else:
            earlier, self.said = self.said, []
            for part in parts:
                if part == "visit":
                    self._say_visit("line_visit", plan["visit"])
                elif part == "address":
                    self.say("line_address", address=_one_line(plan["address"]))
                else:
                    self.say("line_prepaid")
            lines, self.said = "\n".join(self.said), earlier
            self.say("confirm_many", lines=lines)

    def _default_language(self) -> str:
        return "en" if "en" in self.brand.languages else self.brand.languages[0]


def _one_line(address: dict) -> str:
    parts = [address["line1"], address["landmark"], address["city"], address["pincode"]]
    return ", ".join(p for p in parts if p)
