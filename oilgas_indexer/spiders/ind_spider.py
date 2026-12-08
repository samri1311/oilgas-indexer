import scrapy
import requests
from scrapy.exceptions import IgnoreRequest
from scrapy.spidermiddlewares.httperror import HttpError
from scrapy_selenium import SeleniumRequest
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse
from bs4 import BeautifulSoup
import re
import os
import json
import heapq
import time
from datetime import datetime
import subprocess
import threading
import io
import random
import logging
from oilgas_indexer.utils.text_cleaner import clean_text
from oilgas_indexer.utils.crawler_brain import CrawlerBrain
from oilgas_indexer.pipelines import load_saved_urls
from oilgas_indexer.documents import DocumentCollector

OILGAS_KEYWORDS = [
    "oil", "gas", "petroleum", "refinery", "pipeline",
    "drilling", "upstream", "midstream", "downstream",
    "energy", "rig", "fuel", "petrochemical", "hydrogen",
    "exploration", "crude oil", "well", "central processing facility",
    "reservoir", "porosity", "fracking", "gasification", "barrels per day",
    "LPG", "oil retail sector", "offshore", "onshore", "refinery",
    "distillation unit", "cracking", "hydrocracking",
    "catalytic reforming", "desulfurization", "petrochemicals",
    "lubricants", "gasoline", "diesel", "jet fuel", "bitumen",
    "fuel retail", "distribution network", "marketing outlet",
    "refinery throughput", "Shell", "BP", "ExxonMobil",
    "Chevron", "TotalEnergies", "ONGC", "OIL India",
    "Reliance Industries", "Halliburton", "Schlumberger", "Baker Hughes", "gem", "genscape"
]

DENYLIST_DOMAINS = {
    "youtube.com", "x.com", "twitter.com", "facebook.com", "linkedin.com",
    "instagram.com", "tiktok.com", "reddit.com", "wikipedia.org",
    "osti.gov", "politico.com", "politicopro.com", "copyright.gov", "eenews.net",
    # share buttons: the article title in the address would otherwise look relevant
    "whatsapp.com", "wa.me", "t.me", "telegram.me"
}

def extract_domain(url):
    # extract domain safely.
    domain = urlparse(url).netloc.lower()
    domain = domain.replace("www.", "")
    return domain

# Common words that appear on many unrelated pages; they cannot make a page relevant on their own
WEAK_KEYWORDS = {"energy", "well", "shell", "gem"}

# Files the browser cannot render as a page
SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".zip", ".rar",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".mp3", ".mp4", ".exe",
)

MAX_PAGES_PER_DOMAIN = 350
MAX_CONSECUTIVE_FAILURES = 5
MAX_QUERY_VARIANTS = 3
# Query strings made only of these name different content, so they are not limited
PAGINATION_PARAMS = {"page", "p", "id", "articleid", "article_id"}

# Page titles used by anti-bot and access-denied screens
BLOCK_PAGE_TITLES = ("attention required! | cloudflare", "just a moment...", "access denied")

def is_block_page(title):
    return (title or "").strip().lower() in BLOCK_PAGE_TITLES

# Sign-in and account pages hold no content worth saving
ACCOUNT_SEGMENTS = {
    "login", "log-in", "logout", "signin", "sign-in", "signup", "sign-up",
    "my-account", "cart", "checkout", "forgot-password", "reset-password",
}

def is_account_page(url):
    for segment in urlparse(url).path.lower().split("/"):
        name = segment.split(".")[0]
        if name in ACCOUNT_SEGMENTS or name.endswith("-login"):
            return True
    return False

# Query parameters that only track where a click came from
TRACKING_PARAMS = {"campaignvalue", "gclid", "fbclid"}

def strip_tracking(url):
    parsed = urlparse(url)
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    kept = [(k, v) for k, v in pairs
            if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
    if len(kept) == len(pairs):
        return url
    return parsed._replace(query=urlencode(kept)).geturl()

def is_denied(url):
    """True if the URL's host is a denylisted domain or one of its subdomains."""
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in DENYLIST_DOMAINS)

def bing_background_discovery(keywords, known_domains_file="known_domains.txt", interval=600):
    """
    Background thread that periodically discovers new oil & gas websites from Bing.
    interval: seconds between discovery rounds (default = 10 min)
    """

    headers= {
        "User-Agent": random.choice([
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0)",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        ])    

    }  
    logging.getLogger(__name__).info("🛰️  Bing discovery thread started in background...")

    while True:
        try:
            # -- Load known domains to avoid duplicates --
            known = set()
            if os.path.exists(known_domains_file):
                with open(known_domains_file, "r", encoding="utf-8") as f:
                    known = {line.strip().lower() for line in f if line.strip()}

            new_domains = set()
            session = requests.Session()

            for kw in keywords:
                for page in range(0, 2):  # first 2 pages
                    offset = page*10
                    q = f"https://www.bing.com/search?q={kw}+oil+gas+energy&first={offset}"
                    r = session.get(q, headers=headers, timeout=10)  
                    soup = BeautifulSoup(r.text, "html.parser")

                    for a in soup.select("li.b_algo h2 a"):
                        href = a.get("href")
                        if not href or "bing.com" in href:
                            continue

                        domain = extract_domain(href)
                        if (
                            domain
                            and domain not in known
                            and re.search(r"\.(com|org|net|in|ae|sa|uk|co|io|info|energy|biz|gov|int|me|us|ca|au|de|fr|ng|ru)$",domain)
                            and not any(bad in domain for bad in ["facebook", "linkedin", "twitter", "youtube", "wikipedia"])
                            ):
                            new_domains.add(domain)
                    time.sleep(random.uniform(1,3))
            
            if new_domains:
                with open(known_domains_file, "a",encoding="utf-8") as f:
                    for d in sorted(new_domains):
                        f.write(d +"\n")
                logging.getLogger(__name__).info(f"✅ Background added {len(new_domains)} new domains from Bing.")
            else:
                logging.getLogger(__name__).info("ℹ️  No new Bing domains this cycle.") 

        except Exception as e:
            logging.getLogger(__name__).info(f"[Bing background error] {e}")  
        # sleep before next cycle
        time.sleep(interval)                                              


def run_discovery_scripts():
    """Run seed and feed discovery scripts in the background."""
    try:
        subprocess.run(["python", "discover_seeds.py"], check=False)
        subprocess.run(["python", "feed_collector.py"], check=False)
        subprocess.run(["python", "index_search.py"], check=False)
    except Exception as e:
        logging.getLogger(__name__).info(f"⚠️ Discovery scripts failed: {e}")

class OilGasSpider(scrapy.Spider):
    name = "oilgas_indexer"
    allowed_domains = []  # allow all domains
    start_urls = [
        "https://www.ogj.com/",
        "https://www.rigzone.com/",
        "https://www.offshore-technology.com",
        "https://www.worldoil.com",
        "https://www.energyvoice.com",
        "https://www.upstreamonline.com",
        "https://www.hartenergy.com",
        "https://www.oilandgastechnology.net",

        "https://www.shell.com",
        "https://corporate.exxonmobil.com",
        "https://www.bp.com",
        "https://www.chevron.com",
        "https://www.totalenergies.com",
        "https://www.equinor.com",
        "https://www.aramco.com",
        "https://www.slb.com",
        "https://www.bakerhughes.com",
        "https://gem.wiki/",
        "https://www.saudiaramco.com/",

        "https://www.iocl.com",
        "https://www.ongcindia.com",
        "https://www.oil-india.com",
        "https://www.relianceindustries.com",
        "https://www.gailonline.com",
        "https://www.hpcl.in",
        "https://www.bpcl.in",

        "https://www.iea.org",
        "https://www.opec.org",
        "https://www.dghindia.gov.in",
        "https://data.gov.in",
        "https://www.eia.gov/",

        "https://www.subsea7.com",
        "https://www.saipem.com",
        "https://www.technipenergies.com",
        "https://www.dnv.com",
        "https://www.api.org",
        "https://www.spe.org",
        "https://www.ipieca.org",
        "https://www.offshore-europe.co.uk",
        "https://www.energyconnects.com",


        "https://en.wikipedia.org/wiki/Petroleum_industry",
        "https://www.opec.org/",
        "https://www.bp.com/",
        "https://gem.wiki/",
        "https://www.saudiaramco.com/",
        "https://www.exxonmobil.com/",
        
        "https://www.ft.com/oil-gas",
        "https://rss.feedspot.com/oil_and_gas_rss_feeds/",
        "https://worldoil.com/",
        "https://globalenergymonitor.org/projects/global-oil-gas-extraction-tracker/",
        

    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.headers = {
            "User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
                         "AppleWebKit/537.36 (KHTML, like Gecko)"
                         "Chrome/120.0.0.0 Safari/537.36"
        }
        self.pending = []
        self.visited = set()
        self.url_graph = {}
        self.domain_data_size = {}
        self.discovered_domains = set()
        # Hand-picked seed sites are trusted as relevant
        self.seed_domains = {extract_domain(u) for u in self.start_urls if not is_denied(u)}
        self.relevant_domains = set(self.seed_domains)
        self.queued = set()            # URLs already requested in this run
        self.domain_queued_count = {}
        self.query_variants = {}

        self.discovered_buffer = set()
        self.last_merge_time = time.time()

        self.domain_page_count= {}

        self.domain_failures={}
        self.load_blacklist()  # Scrapy does not call open_spider() on spiders
        self.finished = set()          # requested URLs that got a response
        self.saved = load_saved_urls()  # saved by this or an earlier run
        self.backup_loaded = False
        # Ministry documents: -a documents=only (nothing else) or -a documents=no (leave out)
        self.documents_mode = str(kwargs.get("documents", "yes")).lower()
        self.documents = DocumentCollector(self.logger)
        self.skip_domains = set()
        self.stalled_domains = set()
        self.last_new_domain_time = time.time()

        self.brain = CrawlerBrain()
        self.logger.info("🧠 CrawlerBrain initialized with dynamic tuning.")

        # -- File paths ---
        self.known_domains_file = "known_domains.txt"
        self.external_seeds_file = "external_seeds.txt"

        # --- Load existing known data (if available) ---
        self.known_domains = set()
        if os.path.exists(self.known_domains_file):
            with open(self.known_domains_file,"r", encoding="utf-8") as f:
                self.known_domains = {line.strip() for line in f if line.strip()}

        self.logger.info(f"Loaded {len(self.known_domains)} known domains from file.")
        # ---Bing-based discovery (optional at startup) ---
        #try:
         #   from threading import Thread
           

           # Start Bing discovery as background thread
          #  discovery_thread = Thread(
            #    target=bing_background_discovery, 
             #   args=(OILGAS_KEYWORDS, self.known_domains_file, 3600),
              #  daemon=True

           # )
            #discovery_thread.start()
            #self.logger.info("🛰️ Background Bing discovery thread launched.")
        #except Exception as e:
         #   self.logger.warning(f"⚠️ Could not start Bing discovery thread: {e}") 

    
    def load_blacklist(self):
        """Load the persistent blacklist of bad domains."""
        self.blacklist = set()
        if os.path.exists("blacklist.json"):
            try: 
                with open("blacklist.json", "r", encoding="utf-8") as f:
                    self.blacklist = set(json.load(f))
                self.logger.info(f"🕳️ Loaded {len(self.blacklist)} blacklisted domains from disk.")
                
            except Exception as e:
                self.logger.warning(f"⚠️ Could not load blacklist: {e}")

        self.logger.info("✅ Blacklist system initialized.")                     

    def detect_stall(self, current_domain):
        """True if this domain should be skipped."""
        return (current_domain in self.blacklist
                or current_domain in self.skip_domains
                or current_domain in self.stalled_domains)

    def record_failure(self, domain):
        """Skip a domain for the rest of this run after repeated failures in a row."""
        self.domain_failures[domain] = self.domain_failures.get(domain, 0) + 1
        if (self.domain_failures[domain] >= MAX_CONSECUTIVE_FAILURES
                and domain not in self.stalled_domains):
            self.stalled_domains.add(domain)
            self.logger.warning(f"⚠️ {domain} failed {self.domain_failures[domain]} times in a row → skipping for this run.")


    def next_priority(self, domain):
        """Each further URL from a site ranks lower, so sites take turns."""
        count = self.domain_queued_count.get(domain, 0)
        self.domain_queued_count[domain] = count + 1
        return -count

    def is_wanted_link(self, link, link_text, internal):
        """True if this link points somewhere worth crawling."""
        parsed = urlparse(link)
        domain = parsed.netloc.replace("www.", "")
        if not domain or is_denied(link):
            return False
        if parsed.path.lower().endswith(SKIP_EXTENSIONS) or is_account_page(link):
            return False
        if domain in self.relevant_domains:
            return True
        if internal:  # an irrelevant site's own pages are not followed
            return False
        # judge an outside link by its own address and link text
        words = re.sub(r"[^a-z]+", " ", link.lower())
        return self.is_relevant(link, f"{words} {link_text}")

    def queue_link(self, link):
        """Return a request for the link, or None if a repeat or a per-site limit rules it out."""
        parsed = urlparse(link)
        domain = parsed.netloc.replace("www.", "")
        key = link.rstrip("/")
        if (key in self.visited or key in self.queued or key in self.saved
                or self.detect_stall(domain)):
            return None
        if self.domain_queued_count.get(domain, 0) >= MAX_PAGES_PER_DOMAIN:
            return None
        # Limit filter/sort variations of one page (?fl=Houston, ?fl=Doha, ...)
        names = {name.lower() for name, _ in parse_qsl(parsed.query, keep_blank_values=True)}
        if names - PAGINATION_PARAMS:
            variants = self.query_variants.setdefault(
                (domain, parsed.path.rstrip("/"), frozenset(names)), set())
            if key not in variants and len(variants) >= MAX_QUERY_VARIANTS:
                return None
            variants.add(key)
        heapq.heappush(self.pending, (0, link))
        self.queued.add(key)
        return SeleniumRequest(url=link, callback=self.parse,
                               errback=self.handle_error, dont_filter=True,
                               priority=self.next_priority(domain))

    def load_new_external_seeds(self):
        new_seeds = []
        if os.path.exists("known_domains.txt"):
            with open("known_domains.txt", "r", encoding="utf-8") as f:
                domains = [line.strip() for line in f if line.strip()]

            for d in domains:
                if not d.startswith("http"):
                    d = f"https://{d}"
                new_seeds.append(d)

        if not new_seeds and hasattr(self, "start_urls"):
            new_seeds = list(self.start_urls)

        self.logger.info(f"[AUTO-EXPAND] Loaded {len(new_seeds)} new seed URLs from known domains.")
        return new_seeds

    def merge_discoveries(self):
        """Merge newly discovered domains and URLs from previous runs."""
        discovered_domains_file = "discovered_domains.txt"
        new_external_seeds_file = "new_external_seeds.txt"
        known_domains_file = "known_domains.txt"
        external_seeds_file = "external_seeds.txt"

        updated_domains = set()
        updated_seeds = set()

        # --- Load existing known domains ---
        if os.path.exists(discovered_domains_file):
            with open(discovered_domains_file, "r", encoding="utf-8") as f:
                new_domains = [line.strip() for line in f if line.strip()]
                updated_domains.update(new_domains)
            os.remove(discovered_domains_file)
            self.logger.info(f"Merged {len(new_domains)} new discovered domains.")

        if os.path.exists(known_domains_file):
            with open(known_domains_file, "r", encoding="utf-8") as f:
                updated_domains.update([line.strip() for line in f if line.strip()])

        if os.path.exists(external_seeds_file):
            with open(external_seeds_file, "r", encoding="utf-8") as f:
                updated_seeds.update(line.strip() for line in f if line.strip()) 

        if os.path.exists(new_external_seeds_file):
            with open(new_external_seeds_file, "r", encoding="utf-8") as f:
                new_seeds = [line.strip() for line in f if line.strip()]
                updated_seeds.update(new_seeds)
            os.remove(new_external_seeds_file)
            self.logger.info(f"Merged {len(new_seeds)} new external seed URLs.") 

        # --- Write back---                      

        with open(known_domains_file, "w", encoding="utf-8") as f:
            for d in sorted(updated_domains):
                f.write(d + "\n")


        with open(external_seeds_file, "w", encoding="utf-8") as f:
            for s in sorted(updated_seeds):
                f.write(s + "\n")

        self.logger.info(f"✅ Merge complete: {len(updated_domains)} domains and {len(updated_seeds)} seed URLs.")

    def start_requests(self):
        """
    Step 0: Resume from backup if exists.    
    Step 1: Load start URLs from known_domains.txt + start_urls
    Step 2: Merge them into a unified list
    Step 3: Begin crawling — auto-expands without external scripts
    """ 
        self.logger.info("🚀 start_requests() triggered — preparing URLs...")

        if self.documents_mode == "only":
            yield from self.documents.start_requests()
            return

        for file in ["known_domains.txt", "external_seeds.txt"]:
            if os.path.exists(file):
                with open(file, "r", encoding="utf-8") as f:
                    lines = sorted(set(line.strip() for line in f if line.strip()))
                with open(file, "w", encoding="utf-8") as f:
                    for line in lines:
                        f.write(line +"\n")

        backup_urls = []
        if os.path.exists("pending_backup.txt"):
            with open("pending_backup.txt","r", encoding="utf-8") as f:
                backup_urls = sorted(set(line.strip() for line in f if line.strip()))
            self.logger.info(f"Resumed {len(backup_urls)} pending URLs from backup.")
        self.pending = [(0, url) for url in backup_urls]
        self.backup_loaded = True

        self.merge_discoveries()
        seed_urls, domain_urls = [], []

        # --- Load known domains ---
        if os.path.exists("known_domains.txt"):
            with open("known_domains.txt", "r", encoding="utf-8") as f:
                domain_list = [line.strip() for line in f if line.strip()]
                domain_urls = [f"https://{d}" if not d.startswith("http") else d for d in domain_list]
            self.logger.info(f"Loaded {len(domain_urls)} domains from known_domains.txt")
        else:
            self.logger.warning("known_domains.txt not found — creating new one.")
            open("known_domains.txt", "w", encoding="utf-8").close()
        

        # --- Load external seeds ---
        if os.path.exists("external_seeds.txt"):
            with open("external_seeds.txt", "r", encoding="utf-8") as f:
                seed_urls = [line.strip() for line in f if line.strip()]
            self.logger.info(f"Loaded {len(seed_urls)} URLs from external_seeds.txt")

            open("external_seeds.txt", "w").close()  # clear after load
        else:
            self.logger.warning("external_seeds.txt not found — using default seeds.")

        

        # --- Merge all sources ---
        all_start_urls = list(set(self.start_urls + seed_urls + domain_urls))
        self.logger.info(f"Starting crawl with {len(all_start_urls)} total start URLs.")


        # --- Auto-expand if empty ---
        if not all_start_urls:
            self.logger.warning("# --- Auto-expand if empty ---")
            fallback_seeds = ["https://www.shell.com",
                              "https://www.bp.com",
                              "https://www.saudiaramco.com",
                              "https://www.exxonmobil.com",
                              "https://www.chevron.com",
                              "https://www.totalenergies.com",
                              "https://www.opec.org",
                              "https://www.relianceindustries.com"]
            all_start_urls.extend(fallback_seeds)
            self.logger.info(f"[FALLBACK] added {len(fallback_seeds)} fallback oil and gas sites.") 

        self.logger.info(f"🌍 Starting crawl with {len(all_start_urls)} total start URLs.")    

        # Resumed URLs go first, then the seeds. All stay in `pending` until they get
        # a response, so an interrupted run does not lose them.
        to_request = []
        # Skip what is already saved. The built-in seed sites are the exception: they are
        # visited again to find new links, and their text is not saved twice.
        backup_urls = [url for url in backup_urls if url.rstrip("/") not in self.saved]
        all_start_urls = [url for url in all_start_urls
                          if url in self.start_urls or url.rstrip("/") not in self.saved]
        for url in backup_urls + all_start_urls:
            key = url.rstrip("/")
            if key not in self.queued:
                self.queued.add(key)
                to_request.append(url)
        self.pending = [(0, url) for url in to_request]

        for url in to_request:
            yield SeleniumRequest(
                url = url,
                callback = self.parse,
                errback = self.handle_error,
                wait_time = 15,
                dont_filter = True,
                priority = self.next_priority(extract_domain(url)),
                )
        if self.documents_mode != "no":
            yield from self.documents.start_requests()
        self.logger.info("✅ All SeleniumRequests yielded to Scrapy — waiting for scheduler...")                  
        
               
    def is_relevant(self, url, snippet=""):
        """
        Determines if a URL/snippet is contextually related to oil & gas.
        Uses layered logic: keyword match + co-occurrence + density + URL hints.
        """
        text = f"{url} {snippet}".lower()

        # --- Quick denylist filter ---
        if is_denied(url):
            return False

        # --- Tokenize to avoid partial word matches ---
        tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9\-]{1,}\b", text)
        total_tokens = len(tokens) or 1

        
        score=0
        matched_keywords = set()

        # --- 1️⃣ Exact keyword and multi-word match (whole words only) ---
        for kw in OILGAS_KEYWORDS:
            kw_low = kw.lower()
            if kw_low in matched_keywords:
                continue
            # Allow multi-word keyword handling like "crude oil"
            if " " in kw_low:
                if re.search(rf"\b{re.escape(kw_low)}\b", text):
                    score += 3
                    matched_keywords.add(kw_low)
            elif kw_low in tokens:
                score += 1 if kw_low in WEAK_KEYWORDS else 2
                matched_keywords.add(kw_low)

        # --- 3️⃣ Context pair boosts ---
        context_pairs = [("drilling", "rig"), ("offshore", "platform"), ("refinery", "output"),
                         ("exploration", "well"), ("pipeline", "transport"), ("production", "capacity"),
                         ("barrels", "day"), ("upstream", "operations"), ("midstream", "logistics"),
                         ("downstream", "retail"),]
        token_set = set(tokens)
        for a, b in context_pairs:
            if a in token_set and b in token_set:
                score+=3

        # --- 4️⃣ URL / domain hints ---
        url_hint = False
        if re.search(r"/(oil|gas|refinery|pipeline|energy|upstream|downstream)/", url):
            score+=4
            url_hint = True
        if  any(kw in url for kw in ["oilgas", "rigzone", "ogj", "petroleum"]):
            score+=2
            url_hint = True

        if not url_hint and not (matched_keywords - WEAK_KEYWORDS):
            return False

        # --- 5️⃣ Density check (filter generic mentions) ---
    

        # --- 6️⃣ Final confidence threshold ---      


        # --- Bonus for any specific sector word ---
        if matched_keywords - WEAK_KEYWORDS:
            score+=1

        # --- 6️⃣ Final confidence threshold + density ---
        density= score/total_tokens
        if density <0.005 and score<4:
            return False

        try:
            with open("known_domains.txt","r", encoding="utf-8") as f:
                domain_count = len(f.readlines())
        except FileNotFoundError:
            domain_count = 0  
        threshold = 3 if domain_count >30 else 2
        if density <0.002 and score < 3:
            return False
        return score>=threshold          



    
    def parse(self, response):

        url = response.url.split("#")[0].rstrip("/")
        current_domain = urlparse(response.url).netloc.replace("www.","")

        # Record the URL as requested too, since a redirect changes response.url
        request = getattr(response, "request", None)
        self.finished.add((request.url if request else response.url).rstrip("/"))

        if self.detect_stall(current_domain):
            self.logger.warning(f"⏩ Skipping stalled domain early: {current_domain}")
            return


        if url in self.visited:
            self.logger.debug(f"[SKIP] Already visited: {url}")
            return 

        if current_domain in self.blacklist:
            self.logger.warning(f"🚫 Skipping blacklisted domain: {current_domain}")
            return  

        if response.status in [408, 500, 503]:
            self.record_failure(current_domain)
            return

        if is_account_page(response.url):
            self.logger.info(f"[SKIP] Sign-in or account page: {url}")
            return

        if is_block_page(response.xpath("//title/text()").get()):
            self.logger.warning(f"🚧 Blocked by the site, not saving: {url}")
            self.record_failure(current_domain)
            return

        if response.url.endswith(".xml") or "sitemap" in response.url.lower():
            self.logger.info(f"🗺️ Sitemap detected at {response.url} — delegating to handle_sitemap()")
            yield from self.handle_sitemap(response)
            return    

        self.logger.info(f"🕸️  Parsing response from {response.url}")

        if response.url.endswith(".xml") or "sitemap" in response.url:
            self.logger.info(f"🗺️ Detected sitemap XML: {response.url}")
            yield from self.handle_sitemap(response)
            return
        start_time = time.time()
        MAX_DEPTH = 6
        #url = response.url.split("#")[0].rstrip("/")
        current_depth = response.meta.get("depth", 0)

        # --- Adaptive depth from CrawlerBrain ---
        #self.brain.run_metrics["depth_limit"] 


        self.domain_failures[current_domain] = 0
        self.domain_page_count[current_domain]= self.domain_page_count.get(current_domain, 0)+1

        if self.domain_page_count[current_domain] > MAX_PAGES_PER_DOMAIN:
            self.logger.info(f"🛑 Capped at {MAX_PAGES_PER_DOMAIN} pages for {current_domain}")
            self.stalled_domains.add(current_domain)
            return

        # --- Respect adaptive depth limit ---
        if current_depth > MAX_DEPTH:
            self.logger.info(f"[SKIP] Depth limit reached for {url}")
            return

        self.visited.add(url)
        page_text = clean_text(response.text) # clean snippet preview

        if not page_text:
            if not hasattr(self, "empty_retry"):
                self.empty_retry = set()
            if url not in self.empty_retry:
                self.empty_retry.add(url)    
                self.logger.warning(f"⚠️ Empty page text for {url} — retrying once")
                yield SeleniumRequest(url=url, callback=self.parse, dont_filter=True)

            else:
                self.logger.debug(f"🧹 Skipping {url} permanently after empty retry.")    
            return
        # Hand-picked sites are trusted; any other page must qualify on its own text
        is_rel = (current_domain in self.seed_domains
                  or self.is_relevant(url, page_text[:3000].lower()))
        if is_rel:
            self.relevant_domains.add(current_domain)
        title = response.xpath("//title/text()").get() or ""      

        # --- Record metrics for brain learning ---
        latency= time.time() - start_time
        self.brain.record_latency(latency)
        self.brain.record_page(is_rel)
        self.brain.update_domain_reputation(current_domain, is_rel)

        # --- Discover new external domains ---
        links = []
        link_texts = {}
        for anchor in response.xpath("//a[@href]"):
            href = anchor.attrib["href"].strip()
            absolute = strip_tracking(urljoin(response.url, href).split("#")[0])
            if urlparse(absolute).scheme in ("http", "https"):
                links.append(absolute)
                text = " ".join(anchor.xpath(".//text()").getall())
                link_texts[absolute] = f"{link_texts.get(absolute, '')} {text}".strip()
        links = list(dict.fromkeys(links))

        # --- Track data volume ---
        timestamp = datetime.utcnow().isoformat() + "Z"
        page_bytes = len(response.body or b"")
        page_kb = round(page_bytes / 1024, 2)
        domain = urlparse(url).netloc.replace("www.", "")

        self.domain_data_size[current_domain] = self.domain_data_size.get(current_domain, 0) + page_kb
        total_kb = self.domain_data_size[domain]

        # The page is written to the corpus by the item pipeline
        if is_rel and url not in self.saved:
            yield {
                "url": url,
                "requested_url": response.request.url if response.request else url,
                "title": title,
                "page_content": page_text,
                "links": links,
                "timestamp": timestamp,
                "page_size_kb": page_kb,
                "total_site_data_kb": total_kb,
                "domain": current_domain,
            }

        # Collect the requests and hand them over together. Yielded one by one, a big
        # page's links trickle in between slow browser loads and other sites crowd it out.
        follow = []
        for link in links:
            base_domain = urlparse(link).netloc.replace("www.","")
            internal = base_domain == current_domain
            if not self.is_wanted_link(link, link_texts[link], internal):
                continue

            # --- Add to discovered domains and buffer before merge ---
            if not internal and base_domain not in self.discovered_domains:
                self.discovered_domains.add(base_domain)
                self.discovered_buffer.add((base_domain, link))   

                # Periodically merge discoveries every 3–5 minutes
                now = time.time()
                if now - self.last_merge_time>180:
                    with open("known_domains.txt", "a", encoding="utf-8") as f:
                        for d, _ in self.discovered_buffer:
                            f.write(d + "\n")
                    with open("discovered_domains.txt", "a", encoding="utf-8") as f:
                        for d, _ in self.discovered_buffer:
                            f.write(d + "\n")
                    with open("external_seeds.txt", "a", encoding="utf-8") as f:
                        for _, l in self.discovered_buffer:
                            f.write(l + "\n")        

                    self.logger.info(f"[AUTO-MERGE] Wrote {len(self.discovered_buffer)} new discoveries to disk.")
                    self.discovered_buffer.clear()
                    self.last_merge_time = now                    

            request = self.queue_link(link)
            if request:
                follow.append(request)

        yield from follow

        self.brain.tune(self.logger)
        if self.brain.run_metrics["pages"] %10==0:
            self.brain.save_stats() 
    def handle_sitemap(self, response):
        """Queue the <loc> URLs of a sitemap, under the same limits as links on a page."""
        try:
            soup = BeautifulSoup(response.text, "xml")
            loc_tags = soup.find_all("loc")
            if not loc_tags:
                self.logger.warning(f"⚠️ No <loc> tags found in sitemap: {response.url}")
                return
            sitemap_domain = urlparse(response.url).netloc.replace("www.", "")
            follow = []
            for loc in loc_tags:
                link = strip_tracking(loc.text.strip().split("#")[0])
                if urlparse(link).scheme not in ("http", "https"):
                    continue
                internal = urlparse(link).netloc.replace("www.", "") == sitemap_domain
                if self.is_wanted_link(link, "", internal):
                    request = self.queue_link(link)
                    if request:
                        follow.append(request)
            self.logger.info(f"🗺️ Queued {len(follow)} of {len(loc_tags)} URLs from sitemap: {response.url}")
            yield from follow
        except Exception as e:
             self.logger.error(f"❌ Failed to process sitemap {response.url}: {e}")

    def handle_error(self, failure):
        # "Handle failed or timed-out SeleniumRequests gracefully"
        try:
            url = failure.request.url
        except Exception:
            url= "Unknown URL"

        # A page ruled out by robots.txt is not the site failing
        # (HttpError also subclasses IgnoreRequest, but it is a real failure)
        if failure.check(IgnoreRequest) and not failure.check(HttpError):
            self.logger.info(f"🤖 Not requested (robots.txt or ignored): {url}")
        else:
            self.logger.warning(f"⚠️ Request failed or timed out: {url}")
            self.record_failure(urlparse(url).netloc.replace("www.", ""))
        self.logger.debug(repr(failure))  # detailed traceback for debugging

        #   --- Remove from pending queue (to avoid infinite loop) ---
        if hasattr(self, "pending"):
            # Scrapy adds a trailing slash to bare domains, so compare without it
            self.pending = [(p,u) for p,u in self.pending if u.rstrip("/") != url.rstrip("/")]

            self.logger.info(f"Removed {url} from pending queue after failure.") 


    def close(self, reason):
        """When spider finishes, save newly discovered domains and pending URLs."""

        if self.discovered_domains:
            output_file = "discovered_domains.txt"
            with open(output_file, "a", encoding="utf-8") as f:
                for d in sorted(self.discovered_domains):
                    f.write("https://" + d + "\n")
            self.logger.info(f"✅ Saved {len(self.discovered_domains)} new candidate domains to {output_file}")
        else:
            self.logger.info("No new domains discovered.")

        # --- Save pending URLs (resume support) ---
        try:
            done = self.finished | self.visited | self.saved
            unfinished = list(dict.fromkeys(
                url for _, url in self.pending if url.rstrip("/") not in done))
            if unfinished:
                with open("pending_backup.txt", "w", encoding="utf-8") as f:
                    for url in unfinished:
                        f.write(url+"\n")
                self.logger.info(f"💾 Saved {len(unfinished)} pending URLs before shutdown.")
            elif self.backup_loaded and os.path.exists("pending_backup.txt"):
                os.remove("pending_backup.txt")  # nothing left to resume
        except Exception as e:
            self.logger.warning(f"⚠️ Could not save pending URLs: {e}")

        try:
            self.brain.save_stats()
        except Exception as e:
            self.logger.warning(f"⚠️ Could not save domain stats: {e}")

        try:
            with open("blacklist.json", "w", encoding="utf-8") as f:
                json.dump(list(self.blacklist), f, indent=2)
            self.logger.info(f"💾 Saved {len(self.blacklist)} blacklisted domains to disk.")
        except Exception as e:
            self.logger.warning(f"⚠️ Could not save blacklist: {e}")  

        try:
            if self.relevant_domains:
                with open("relevant_domains.txt", "w", encoding="utf-8") as f:
                    for d in sorted(self.relevant_domains):
                        f.write("https://"+ d + "\n")
                self.logger.info(f"💾 Saved {len(self.relevant_domains)} relevant domains to relevant_domains.txt")
        except Exception as e:
            self.logger.warning(f"⚠️ Could not save relevant domains: {e}")                                           

       