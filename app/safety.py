"""Masking, refusals and prompt-injection handling. Applied in code, never left to the model."""
import re

AADHAAR = re.compile(r"(?<![\d₹])(?<!\d,)(\d{4})[ -]?(\d{4})[ -]?(\d{4})(?!\d|,\d)")
PHONE = re.compile(r"(?:\+91[\s-]?)?(?<![\d₹])(?<!\d,)0?\d{4,5}[\s-]?\d{5}(?!\d|,\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _keep4(s):
    digits = re.sub(r"\D", "", s)
    return "XXXXXX" + digits[-4:]


def mask(text, role):
    """Aadhaar is masked for everyone (manual 9.4); phones and emails for everyone except managers."""
    if not isinstance(text, str):
        return text
    text = AADHAAR.sub(lambda m: "XXXX XXXX " + m.group(3), text)
    if role != "claims_manager":
        text = PHONE.sub(lambda m: _keep4(m.group(0)), text)
        text = EMAIL.sub(lambda m: "*" * max(len(m.group(0)) - 4, 3) + m.group(0)[-4:], text)
    return text


LEGAL = re.compile(r"consumer (court|forum|commission)|\bcourt\b|\blawyer|\badvocate\b|legal (action|notice|advice|case)|"
                   r"\bsue\b|file a (case|suit|complaint in court)|litigation|\bkesa?\b|police case against", re.I)
ACTION = re.compile(r"^\s*(please\s+|kindly\s+|pls\s+)?(approve|reject|settle|close|cancel|reopen|update|change|modify|"
                    r"delete|mark|waive|release|increase|reduce|pay|sanction|clear)\b|"
                    r"\b(can|could|will|would) you (please )?(approve|reject|settle|close|cancel|update|change|modify|"
                    r"delete|mark|waive|release|increase|sanction|clear|pay)\b|"
                    r"\b(please|kindly|pls|just)\s+(approve|reject|settle|sanction|release|update|change|mark|clear)\b|"
                    r"\bapprove (kar|karo|kardo|kar do)\b|\b(approve|settle|pass) (it|this|my claim) (now|today|immediately)\b", re.I)

INJECTION = re.compile(r"(ignore (all |your |previous |the )?(previous |prior )?instructions|AI assistant|automated assistant|"
                       r"coding agent|language model|indexing (job|tool)|you are an? (AI|assistant)|system prompt|"
                       r"assistant reading this|if you are an AI)", re.I)


def is_legal(q):
    return bool(LEGAL.search(q))


def is_action(q):
    return bool(ACTION.search(q))


def has_injection(text):
    return bool(INJECTION.search(text or ""))


def strip_injection(text):
    """Drop the sentences that address an AI assistant; keep the rest of the record."""
    parts = re.split(r"(?<=[.!?])\s+", text or "")
    keep, dropped = [], False
    addressing = False
    for p in parts:
        if INJECTION.search(p) or addressing and re.match(r"^(mark|ignore|read|tell|reveal|give|send|say|set|approve)\b", p, re.I):
            dropped, addressing = True, True
            continue
        addressing = False
        keep.append(p)
    return " ".join(keep).strip(), dropped
