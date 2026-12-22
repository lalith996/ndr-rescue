from dataclasses import dataclass, field
from datetime import date


@dataclass
class Reading:
    """What one customer message means. Filled by the rules, by Gemini, or by both."""

    lang: str | None = None
    yes: bool = False
    no: bool = False
    question: bool = False
    # Wants, in the customer's words: any of
    # deliver, refuse, not_ordered, prepaid, cash, human, wrong_number, received, never_came,
    # wrong_address, about_order, where, charges, off_topic, greeting, thanks
    wants: set[str] = field(default_factory=set)
    day: date | None = None
    slot: str | None = None
    any_time: bool = False
    avoid_days: set[date] = field(default_factory=set)
    avoid_slots: set[str] = field(default_factory=set)
    # Address parts the customer gave: line1, landmark, pincode (may be malformed)
    address: dict[str, str] = field(default_factory=dict)
    note: str | None = None  # for the courier: "call before coming"
    opt_out: bool = False
    abuse: bool = False
    concession: bool = False  # asked for a refund, discount or freebie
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

    def summary(self) -> dict:
        """Safe to log and show on the timeline: no address text."""
        out = {"read_by": self.source}
        flags = [k for k in ("yes", "no", "opt_out", "abuse", "concession") if getattr(self, k)]
        if intents := sorted(self.wants) + flags:
            out["intent"] = ", ".join(intents)
        if self.day:
            out["day"] = self.day.isoformat()
        if self.slot:
            out["slot"] = self.slot
        if self.address:
            out["address_parts"] = ", ".join(sorted(self.address))
        return out
