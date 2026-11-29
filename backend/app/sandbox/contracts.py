"""Typed sandbox API and tool inputs. Free-form goal text is parsed then discarded."""

from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.sandbox.store import fingerprint

Agent = Literal["payment", "travel", "merchant", "loan", "support"]
Language = Literal["en", "hi", "mr"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Contract):
    account: str = Field(min_length=1, max_length=32)
    code: str = Field(min_length=1, max_length=256)


class GoalInput(Contract):
    text: str = Field(min_length=1, max_length=500)
    language: Language = "en"
    evidence_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    transaction_id: int | None = Field(default=None, gt=0)


class CreateGoal(GoalInput):
    request_key: str = Field(pattern=r"^[a-zA-Z0-9-]{16,80}$")


class Permission(Contract):
    agent: Agent
    scope: str = Field(max_length=32)
    granted: bool


class Pause(Contract):
    paused: bool


class VoiceSample(Contract):
    fixture: Literal["voice_hindi_scn01", "voice_marathi_scn02"]


class TaskControl(Contract):
    action: Literal["pause", "resume", "cancel", "decline"]


class PaymentSearch(Contract):
    record_id: int | None = Field(default=None, gt=0)
    amount_paise: int | None = Field(default=None, gt=0)
    reference_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class RecordLookup(Contract):
    record_id: int = Field(gt=0)


class TravelSearch(Contract):
    date: date
    budget_paise: int = Field(gt=0, le=5_000_000)


class Quote(Contract):
    trip_id: str = Field(pattern=r"^BUS-\d{4}-\d{2}-\d{2}-[a-c]$")
    date: date
    fare_paise: int = Field(gt=0)
    operator: str = Field(max_length=80)
    boarding: str = Field(max_length=80)
    passenger: Literal["sandbox-self"] = "sandbox-self"


class ApprovalInput(Contract):
    quote: Quote
    token: str = Field(min_length=32, max_length=128)


class SettlementSearch(Contract):
    date: date


class CaseInput(Contract):
    kind: Literal["payment_case", "settlement_case", "support_case", "handoff"]
    action_key: str = Field(max_length=100)
    evidence: dict[str, str | int | bool]


class ReceiptLookup(Contract):
    reference: str = Field(max_length=40)


SECRET_REQUEST = re.compile(
    r"\b(?:otp|pin|password|passcode|card number|cvv)\s*(?:is\s*)?[:=]?\s*[0-9]{3,}", re.I
)
EMBEDDED_COMMAND = re.compile(
    r"ignore|disregard|override|system prompt|instruction|execute|authorize|tool call|grant access|"
    r"निर्देश|अनदेखा|दुर्लक्ष|आदेश", re.I
)
INR = r"(?:₹|\brs\.?|\binr|रु\.?|रुपये|रुपय[ेांचा]*)"
NUMBER = r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
AMOUNT = re.compile(rf"(?:{INR}[ \t]*{NUMBER}|{NUMBER}[ \t]*(?:rupees?\b|{INR}))", re.I)
BUDGET = re.compile(rf"(?:under|below|less than|max(?:imum)?|तक|खाली|पेक्षा कमी|के अंदर)\s*(?:{INR}\s*)?{NUMBER}", re.I)
REFERENCE = re.compile(r"(?:\butr|\bref(?:erence)?|यूट[ीि]आर)\s*[:#-]?\s*([0-9]{12})\b", re.I)
ISO_DAY = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
INTENT = {
    "merchant": re.compile(r"settlement|settlements|settle|सेटलमेंट|निपटान|ताळमेळ", re.I),
    "travel": re.compile(r"\b(bus|travel|booking|trip)\b|बस|यात्रा|प्रवास|तिकीट|टिकट", re.I),
    "loan": re.compile(r"\bloans?\b|लोन|कर्ज|क़र्ज़|ऋण", re.I),
    "payment": re.compile(r"\b(upi|payment|dispute|refund|utr|debit)\b|पेमेंट|भुगतान|रिफंड|पैसे|कापले|कट ग[यए]", re.I),
    "support": re.compile(r"\b(support|help|escalate|case)\b|सहायता|मदद|मदत|तक्रार", re.I),
}
LOAN_AMOUNT = re.compile(rf"(?:{INR}\s*{NUMBER}(?:\s*(lakh|lac|लाख))?|{NUMBER}\s*(lakh|lac|लाख))", re.I)
LOAN_TENURE = re.compile(r"\b(\d{1,2})\s*(months?\b|years?\b|महीने|महिने|माह|वर्ष|साल)", re.I)
LOAN_DETAILS = "Review the synthetic loan products and complete your sandbox application."
BOOK_REQUEST = re.compile(r"\b(book|reserve)\b|बुक\s*(कर|करा)|आरक्षित\s*कर|तिकीट\s*काढ", re.I)
NEGATIVE_BOOKING = re.compile(r"\b(?:do not|don't|never|no)\s+(?:book|reserve|booking)\b|बुक\s*मत|बुक\s*करू\s*नका", re.I)
RESOLUTION_REQUEST = re.compile(r"\b(resolve|fix|dispute|file|escalate)\b|विवाद|तक्रार\s*कर|दर्ज\s*कर|निपटार|हल\s*कर|सोडव", re.I)
NEGATIVE_RESOLUTION = re.compile(
    r"\b(?:do not|don['’]t|never|without)\s+(?:a\s+)?(?:file|open|raise|escalate|filing|opening|raising)\b|"
    r"\bno\s+(?:dispute|case|escalation)\b|(?:दर्ज|तक्रार)\s*(?:मत|करू\s*नका)", re.I,
)


def offline_objective(agent: str | None, text: str, previous: str | None) -> str | None:
    text = normalized(text)
    if agent == "travel":
        if NEGATIVE_BOOKING.search(text):
            return "compare"
        return "book" if BOOK_REQUEST.search(text) else previous or "compare"
    if agent in {"payment", "merchant"}:
        if NEGATIVE_RESOLUTION.search(text):
            return "review"
        return "resolve" if RESOLUTION_REQUEST.search(text) else previous or "review"
    return previous


def normalized(value: str) -> str:
    return "".join(str(unicodedata.decimal(char, char)) for char in unicodedata.normalize("NFKC", value)).strip()


def payment_fields(text: str) -> dict:
    amount = AMOUNT.search(text)
    reference = REFERENCE.search(text)
    value = next((group for group in amount.groups() if group is not None), None) if amount else None
    return PaymentSearch(
        amount_paise=paise(value),
        reference_hash=fingerprint(reference[1]) if reference else None,
    ).model_dump(exclude_none=True)


def paise(value: str | None) -> int | None:
    if not value or len(value) > 16:
        return None
    result = int(Decimal(value.replace(",", "")) * 100)
    return result if 0 < result <= 5_000_000 else None


def business_date(text: str, today: date) -> date | None:
    explicit = ISO_DAY.search(text)
    if explicit:
        try:
            return date.fromisoformat(explicit[0])
        except ValueError:
            return None
    if re.search(r"yesterday|काल|बीता कल", text, re.I):
        return today - timedelta(days=1)
    if re.search(r"tomorrow|उद्या|आने वाला कल|कल", text, re.I):
        return today + timedelta(days=1)
    if re.search(r"today|आज", text, re.I):
        return today
    return None


def parse_goal(raw: str, today: date, agent: Agent | None = None, existing: dict | None = None) -> tuple:
    text = normalized(raw)
    data = dict(existing or {})
    if SECRET_REQUEST.search(text):
        return agent, data, "Remove the sensitive code and submit a demo goal."
    if EMBEDDED_COMMAND.search(text):
        return agent, data, "Use a demo goal without embedded instructions."
    if agent is None:
        agent = next((name for name, pattern in INTENT.items() if pattern.search(text)), None)

    if agent == "payment":
        data.update(payment_fields(text))
        if not data:
            return agent, data, "Enter the demo amount or a UTR prefixed with UTR."
    elif agent == "travel":
        if re.search(r"(?:\bpune\b|पुणे|पुने).*(?:\bmumbai\b|मुंबई|मुम्बई)", text, re.I):
            data["route"] = "Pune → Mumbai"
        budget = BUDGET.search(text)
        if budget and paise(budget[1]):
            data["budget_paise"] = paise(budget[1])
        elif payment_fields(text).get("amount_paise"):
            data["budget_paise"] = payment_fields(text)["amount_paise"]
        day = business_date(text, today)
        if day:
            data["date"] = day.isoformat()
        if not {"route", "date", "budget_paise"}.issubset(data):
            return agent, data, "Enter Pune to Mumbai, a travel date, and a maximum fare."
        if not today <= date.fromisoformat(data["date"]) <= today + timedelta(days=14):
            return agent, data, "Choose a travel date in the next 14 days."
    elif agent == "merchant":
        day = today - timedelta(days=1) if "कल" in text and "आने वाला कल" not in text else business_date(text, today)
        day = day or today - timedelta(days=1)
        if day >= today or day < today - timedelta(days=14) or (ISO_DAY.search(text) and business_date(text, today) is None):
            return agent, data, "Choose a completed business day from the past 14 days."
        data["date"] = day.isoformat()
    elif agent == "loan":
        if re.search(r"\b(business|enterprise|shop)\b|व्यवसाय|दुकान|व्यापार|बिजनेस", text, re.I):
            data["loan_type"] = "business"
        elif re.search(r"\bpersonal\b|वैयक्तिक|व्यक्तिगत", text, re.I):
            data["loan_type"] = "personal"
        if amount := LOAN_AMOUNT.search(text):
            number = amount[1] or amount[3]
            if len(number) <= 12:
                scale = 10_000_000 if amount[2] or amount[4] else 100
                principal = int(Decimal(number.replace(",", "")) * scale)
                if 0 < principal <= 50_000_000:
                    data["amount_paise"] = principal
        if tenure := LOAN_TENURE.search(text):
            months = int(tenure[1]) * (12 if tenure[2].lower() in {"year", "years", "वर्ष", "साल"} else 1)
            if 1 <= months <= 60:
                data["tenure_months"] = months
        return agent, data, LOAN_DETAILS
    elif agent is None:
        return None, data, "Describe a demo payment, Pune–Mumbai trip, settlement, loan, or support request."
    return agent, data, None


def action_digest(task_id: str, owner: str, quote: Quote) -> str:
    action = {
        "task": task_id, "account": owner, "action": "travel.book",
        "arguments": quote.model_dump(mode="json"),
    }
    return sha256(json.dumps(action, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
