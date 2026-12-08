"""Small helpers shared by the seed discovery scripts."""
import os
import re
from urllib.parse import urlparse

KNOWN_DOMAINS_FILE = "known_domains.txt"


def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def add_lines(path, new_lines):
    """Add lines to a file without losing what is already there. Returns how many were new."""
    existing = set(read_lines(path))
    combined = existing | {line.strip() for line in new_lines if line.strip()}
    with open(path, "w", encoding="utf-8") as f:
        for line in sorted(combined):
            f.write(line + "\n")
    return len(combined) - len(existing)


def domain_of(address):
    """'https://www.Example.com/a', 'www.example.com' and 'example.com' all give 'example.com'."""
    if "://" not in address:
        address = "https://" + address
    host = (urlparse(address).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def add_domains(addresses):
    known = {domain_of(line) for line in read_lines(KNOWN_DOMAINS_FILE)}
    new = {domain_of(address) for address in addresses} - known - {""}
    return add_lines(KNOWN_DOMAINS_FILE, new)


def has_keyword(text, keywords):
    """Whole-word, case-insensitive match, so 'rig' does not match 'right'."""
    pattern = "|".join(re.escape(keyword.lower()) for keyword in keywords)
    return re.search(rf"\b(?:{pattern})\b", text.lower()) is not None
