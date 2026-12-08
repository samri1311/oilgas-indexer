"""Find links to new oil & gas sites in saved HTML pages.

The crawler stores cleaned text only, so put the .html files to scan in crawled_pages/.
"""
import os
import sys
from urllib.parse import urlparse

from bs4 import BeautifulSoup

# Windows redirects use a code page without emoji; do not crash on them
sys.stdout.reconfigure(errors="replace")

from seed_files import KNOWN_DOMAINS_FILE, add_domains, add_lines, domain_of, has_keyword, read_lines

NEW_EXTERNAL_SEEDS = "new_external_seeds.txt"
CRAWLED_PAGES_DIR = "crawled_pages"  # folder of .html files to scan

OILGAS_KEYWORDS = [
    "oil", "gas", "petroleum", "refinery", "pipeline", "energy",
    "rig", "hydrogen", "fuel", "offshore", "onshore", "LNG"
]

def extract_external_links():
    if not os.path.isdir(CRAWLED_PAGES_DIR):
        print(f"Nothing to scan: put saved .html pages in {CRAWLED_PAGES_DIR}/ first.")
        return

    known = {domain_of(line) for line in read_lines(KNOWN_DOMAINS_FILE)}
    new_links = set()

    for name in os.listdir(CRAWLED_PAGES_DIR):
        if not name.endswith(".html"):
            continue
        with open(os.path.join(CRAWLED_PAGES_DIR, name), "r", encoding="utf-8", errors="replace") as f:
            soup = BeautifulSoup(f.read(), "html.parser")
        for tag in soup.find_all("a", href=True):
            url = tag["href"]
            if urlparse(url).scheme not in ("http", "https") or domain_of(url) in known:
                continue
            # split the address into words, so "oil-and-gas" matches
            words = "".join(c if c.isalpha() else " " for c in url)
            if has_keyword(words, OILGAS_KEYWORDS):
                new_links.add(url)

    new_domains = add_domains(new_links)
    add_lines(NEW_EXTERNAL_SEEDS, new_links)
    print(f"✅ Found {new_domains} new domains and {len(new_links)} new URLs.")


if __name__ == "__main__":
    extract_external_links()
