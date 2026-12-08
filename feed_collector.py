import requests
import feedparser
import sys

# Windows redirects use a code page without emoji; do not crash on them
sys.stdout.reconfigure(errors="replace")

from seed_files import KNOWN_DOMAINS_FILE, add_domains, add_lines, domain_of, has_keyword, read_lines

OILGAS_KEYWORDS = [
    "oil", "gas", "petroleum", "refinery", "pipeline",
    "drilling", "energy", "offshore", "onshore",
    "hydrogen", "fuel", "petrochemical", "crude", "rig", "LPG",
    "upstream","midstream","downstream","exploration","production",
    "LNG","desulphurization","refinery throughput","distribution network",
    "hydrogen","carbon trading","oil futures","Shell",
    "BP",
    "ExxonMobil",
    "Chevron",
    "TotalEnergies",
    "ONGC",
    "OIL India",
    "Reliance Industries",
    "Halliburton",
    "Schlumberger",
    "Baker Hughes",
]

EXTERNAL_SEEDS_FILE = "external_seeds.txt"
FEED_PATHS = ["/rss", "/feed", "/feeds", "/news/feed"]
TIMEOUT = 10

GOOGLE_NEWS_FEEDS = [
    "https://news.google.com/rss/search?q=oil+gas+energy",
    "https://news.google.com/rss/search?q=petroleum+refinery",
    "https://news.google.com/rss/search?q=offshore+drilling",
    "https://news.google.com/rss/search?q=hydrogen+energy",
]

SITE_FEEDS = [
    "https://www.ogj.com/rss",
    "https://oilprice.com/rss/main.xml",
    "https://www.rigzone.com/rss/news/",
    "https://energyvoice.com/feed/",
    "https://www.offshore-technology.com/feed/",
    "https://www.hartenergy.com/rss",
]


def fetch_feed(url):
    """Return the feed's entries, or an empty list if there is no feed at this address."""
    try:
        response = requests.get(url, timeout=TIMEOUT)
    except requests.RequestException:
        return []
    if response.status_code != 200:
        return []
    return feedparser.parse(response.content).entries


def relevant(entries):
    return [e for e in entries if e.get("link") and has_keyword(e.get("title", ""), OILGAS_KEYWORDS)]


def collect_feeds():
    seed_urls = set()
    publishers = set()
    domains = sorted({domain_of(line) for line in read_lines(KNOWN_DOMAINS_FILE)} - {""})

    print(f"🔍 Checking feeds from {len(domains)} known domains...")
    for domain in domains:
        for path in FEED_PATHS:
            entries = fetch_feed(f"https://{domain}{path}")
            if entries:  # found this site's feed
                seed_urls.update(e.link for e in relevant(entries))
                break

    print("📰 Fetching industry news feeds...")
    for url in SITE_FEEDS:
        for entry in relevant(fetch_feed(url)):
            seed_urls.add(entry.link)
            publishers.add(entry.link)

    # Google News article links are closed to crawlers by its robots.txt,
    # so only note which publishers are writing about the industry
    print("📰 Fetching keyword-based Google News feeds...")
    for url in GOOGLE_NEWS_FEEDS:
        for entry in relevant(fetch_feed(url)):
            publisher = entry.get("source", {}).get("href")
            if publisher:
                publishers.add(publisher)

    new_urls = add_lines(EXTERNAL_SEEDS_FILE, seed_urls)
    new_domains = add_domains(publishers)
    print(f"✅ Added {new_urls} new article URLs and {new_domains} new domains.")


if __name__ == "__main__":
    collect_feeds()
