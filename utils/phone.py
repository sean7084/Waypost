"""Phone normalisation shared by the binder, the directories and the merge command."""
import re


def normalise_phone(raw) -> str:
    digits = re.sub(r'\D', '', str(raw or ''))
    if digits.startswith('0086') and len(digits) > 13:
        digits = digits[4:]
    elif digits.startswith('86') and len(digits) > 11:
        digits = digits[2:]
    return digits if len(digits) >= 7 else ''
