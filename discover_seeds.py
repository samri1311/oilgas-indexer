# discover_seeds.py
from SPARQLWrapper import SPARQLWrapper, JSON
import re
import time
import sys

# Windows redirects use a code page without emoji; do not crash on them
sys.stdout.reconfigure(errors="replace")

from seed_files import add_lines

# Public query services ask scripts to identify themselves
USER_AGENT = "seed-discovery-script/1.0"

WIKIDATA_ENDPOINT = "https://query.wikidata.org/sparql"
DBPEDIA_ENDPOINT = "https://dbpedia.org/sparql"

# --- Wikidata Query ---
WIKIDATA_QUERY = """
SELECT DISTINCT ?company ?companyLabel ?website WHERE {
  ?company wdt:P452 wd:Q862571;   # petroleum industry
           wdt:P856 ?website.     # official website
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
"""

# --- DBpedia Query ---
DBPEDIA_QUERY = """
SELECT DISTINCT ?company ?website WHERE {
  ?company dbo:industry dbr:Petroleum_industry;
           foaf:homepage ?website.
}
"""

def fetch_sparql_results(endpoint, query):
    sparql = SPARQLWrapper(endpoint, agent=USER_AGENT)
    sparql.setQuery(query)
    sparql.setReturnFormat(JSON)
    sparql.setTimeout(60)
    try:
        results = sparql.query().convert()
        return results["results"]["bindings"]
    except Exception as e:
        print(f"[!] Error querying {endpoint}: {e}")
        return []

def extract_websites(results):
    urls = set()
    for r in results:
        if "website" in r:
            url = r["website"]["value"].strip()
            if re.match(r"https?://", url):
                urls.add(url)
    return urls

def main():
    print("🔍 Discovering oil & gas websites from Wikidata...")
    wikidata_results = fetch_sparql_results(WIKIDATA_ENDPOINT, WIKIDATA_QUERY)
    wikidata_urls = extract_websites(wikidata_results)
    print(f"✅ Found {len(wikidata_urls)} from Wikidata")

    time.sleep(2)  # polite delay

    print("🌐 Discovering oil & gas websites from DBpedia...")
    dbpedia_results = fetch_sparql_results(DBPEDIA_ENDPOINT, DBPEDIA_QUERY)
    dbpedia_urls = extract_websites(dbpedia_results)
    print(f"✅ Found {len(dbpedia_urls)} from DBpedia")

    # --- Merge and clean ---
    all_urls = sorted(set(wikidata_urls | dbpedia_urls))
    print(f"🧩 Total unique sites discovered: {len(all_urls)}")

    # --- Add to the seed file, keeping what is already there ---
    added = add_lines("external_seeds.txt", all_urls)
    print(f"💾 Added {added} new addresses to external_seeds.txt")

if __name__ == "__main__":
    main()
