import re


_MAX_TOTAL_PATTERN = re.compile(
    r"\b(?:"
    r"under|below|within|up\s+to|at\s+most|no\s+more\s+than|not\s+more\s+than|"
    r"max(?:imum)?(?:\s*[_ -]?\s*total)?(?:\s+of)?|"
    r"budget(?:\s+cap)?(?:\s+of)?|cap(?:\s+of)?"
    r")\s*(?:₹|rs\.?\s*)?([\d,]+)",
    re.IGNORECASE,
)


def extract_requested_max_total(message: str) -> int | None:
    for match in _MAX_TOTAL_PATTERN.finditer(message):
        suffix = message[match.end() : match.end() + 16]
        if re.match(r"\s*(?:minutes?|mins?|hours?)\b", suffix, re.IGNORECASE):
            continue
        try:
            amount = int(match.group(1).replace(",", ""))
        except ValueError:
            continue
        if 0 <= amount <= 1_000_000:
            return amount
    return None
