from scrapling.fetchers import StealthyFetcher
from scrapling import Selector
import json
import re


def parse_financial_info(html: str) -> dict:
    """Extract key/value pairs from the #section-FI HTML block."""
    if not html:
        return {}

    sel = Selector(html)
    result = {}

    # Map CSS class suffixes → clean field names
    CLASS_MAP = {
        "rc-line":           "numero_rc",
        "tribunal-line":     "tribunal",
        "address-line":      "adresse",
        "tva-line":          "ice",
        "ice-line":          "identifiant_fiscal",
        "sigle-line":        "sigle",
        "capital-line":      "capital",
        "activity-line":     "activite",
        "creation-line":     "age",
        "legal-form-line":   "forme_juridique",
        "dirigeant-line":    "dirigeant_principal",
        "legal-status-line": "statut_juridique",
        "chiffre-affaire-line": "chiffre_affaires",
    }

    for css_class, field in CLASS_MAP.items():
        # Match both <span> and <div> info-line elements
        node = sel.xpath(f'.//*[contains(@class,"{css_class}")]')
        if not node:
            continue

        label = node.xpath('.//strong/text()').get("").strip()
        # Grab all visible text inside <p>, skip blurry/locked placeholders
        p_node = node.xpath('.//p')
        raw_texts = p_node.xpath('.//text()').getall()

        # Filter out placeholder noise
        value_parts = [
            t.strip() for t in raw_texts
            if t.strip() and t.strip() not in (":", " : ")
            and "confidentiel" not in t.lower()
            and "XX" not in t
        ]
        value = " ".join(value_parts).strip(" :").strip()

        # Mark locked fields clearly
        is_locked = bool(p_node.xpath('.//*[contains(@class,"blurry-link-placeholder")]'))
        if is_locked and not value:
            value = "🔒 Confidentiel"

        if label or value:
            result[field] = {
                "label": label,
                "value": value if value else "Indisponible",
            }

    return result

BASE_URL = "https://www.bt-africa.com"

FETCH_OPTS = dict(
    block_webrtc=True,
    hide_canvas=True,
    #wait=5,           # seconds (not milliseconds)
    network_idle=True,
    retries=2,
)

page = StealthyFetcher.fetch(
    f"{BASE_URL}/fr/resultats-recherche?qui=002207080000014&pays=129,215",
    real_chrome=True,
    **FETCH_OPTS,
)

rows = page.xpath('//div[contains(@class,"data-row")]')
companies = []

for row in rows:
    name    = row.xpath('.//div[contains(@class,"cell-name")]//a/text()').get()
    url     = row.xpath('.//div[contains(@class,"cell-name")]//a/@href').get()
    address = row.xpath('.//div[contains(@class,"cell-address")]//p/text()').get()
    country = row.xpath('.//div[contains(@class,"cell-location")]//span/text()').get()

    full_url = BASE_URL + url if url else None
    fi_section = None

    if full_url:
        try:
            detail_page = StealthyFetcher.fetch(full_url, **FETCH_OPTS)
            fi_node = detail_page.xpath('//*[@id="section-FI"]')
            fi_section = parse_financial_info(fi_node.get())
        except Exception as e:
            fi_section = f"Error fetching detail page: {e}"

    companies.append({
        "name": name,
        "url": full_url,
        "address": address,
        "country": country,
        "financial_info": fi_section,
    })

print(json.dumps(companies, indent=2, ensure_ascii=False))
