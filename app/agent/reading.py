from dataclasses import dataclass, field
from datetime import date


@dataclass
class Reading:
    """What one customer message means. Filled by the rules, by Gemini, or by both."""

    lang: str | None = None
    yes: bool = False
    no: bool = False
    only_no: bool = False  # a no and nothing else
    only_ok: bool = False  # "ok", "theek hai, thanks": may just mean "I heard you"
    says_yes: bool = False  # has a "yes" or a "book it" in it, not just "sure" or "great"
    nods: bool = False  # "haan theek hai": the yes comes with an "ok" and without an order
    question: bool = False
    # Wants, in the customer's words: any of
    # deliver, refuse, not_ordered, prepaid, cash, human, wrong_number, received, never_came,
    # wrong_address, right_address, about_order, where, charges, rider_number,
    # bad_item, not_refused, changed_mind, to_sender, open_box, already_paid, later, off_topic, greeting, thanks, is_bot, reschedule,
    # payment_trouble, new_phone, what_time, what_address, not_text
    wants: set[str] = field(default_factory=set)
    day: date | None = None
    day_after: bool = False  # nobody named it: "away till Thursday" makes it Friday
    slot: str | None = None
    any_time: bool = False
    avoid_days: set[date] = field(default_factory=set)
    avoid_slots: set[str] = field(default_factory=set)
    # Address parts the customer gave: line1, landmark, pincode (may be malformed)
    address: dict[str, str] = field(default_factory=dict)
    swap: tuple[str, str] | None = None  # "flat 19 not 9": ("9", "19")
    clock: str | None = None  # "after 7 pm", in their words
    closed: str | None = None  # "after 9 pm", nobody delivers then: the slot closest to it
    condition: str | None = None  # call | other: "call first or don't come", "only if ..."
    hedged: bool = False  # a refusal with more in it: an "if", a story, or only Gemini heard it
    vague: bool = False  # more words in it than we know. An "ok" to our answer proves little
    pause: bool = False  # "don't book it yet"
    hold: bool = False  # starts with a "wait" or "one second"
    note: str | None = None  # for the courier: "call before coming"
    opt_out: bool = False
    maybe_stop: bool = False  # mentions stopping, but also wants something from us
    abuse: bool = False
    concession: bool = False  # asked for a refund, discount or freebie
    # Only a clear message may confirm a write: every word in it is either part of the answer or
    # harmless. Doubt is a question, a condition, a "not" or a price next to the answer.
    clear: bool = False
    half_yes: bool = False  # a yes next to words we do not know
    doubt: bool = False
    sure: bool = True  # False: ask Gemini for a second opinion
    source: str = "rules"

    @property
    def usable(self) -> bool:
        return bool(
            self.day
            or self.slot
            or self.any_time
            or self.address
            or self.wants & {"deliver", "prepaid", "cash", "refuse", "not_ordered"}
        )

    @classmethod
    def known(cls, meaning: dict, clear: bool = True) -> "Reading":
        """Not words but a key on a call, or a voice note. There is nothing to interpret."""
        day, no = meaning.get("day"), meaning.get("no", False)
        return cls(
            yes=meaning.get("yes", False),
            no=no,
            only_no=no,
            wants=set(meaning.get("wants", ())),
            day=date.fromisoformat(day) if day else None,
            slot=meaning.get("slot"),
            opt_out=meaning.get("opt_out", False),
            clear=clear,
            says_yes=clear,
            source=meaning["by"],
        )

    def summary(self) -> dict:
        """Safe to log and show on the timeline: no address text."""
        out = {"read_by": self.source}
        flags = [
            k
            for k in ("yes", "no", "opt_out", "maybe_stop", "abuse", "concession")
            if getattr(self, k)
        ]
        if intents := sorted(self.wants) + flags:
            out["intent"] = ", ".join(intents)
        if self.day:
            out["day"] = self.day.isoformat()
        if self.slot:
            out["slot"] = self.slot
        if self.address:
            out["address_parts"] = ", ".join(sorted(self.address))
        return out
