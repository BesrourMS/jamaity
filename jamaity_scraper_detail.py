from scrapling.fetchers import StealthyFetcher
from scrapling import Selector
from datetime import date, timedelta
import json
import re


# ─── Expiry date resolver ──────────────────────────────────────────────────────

# Matches: "Expire dans 3 jours", "Expire dans 1 mois", "Expire dans 2 semaines", etc.
# Also tolerates extra whitespace / non-breaking spaces scrapling may return
_EXPIRE_RE = re.compile(
    r"expir[^\s]*\s+dans\s+(\d+)\s*(jour|jours|semaine|semaines|mois|an|ans)",
    re.IGNORECASE,
)

def _clean_badge(badge: str) -> str:
    """Normalise badge text: collapse all whitespace variants to a single space."""
    return re.sub(r"[\s\xa0\u202f]+", " ", (badge or "")).strip()

def expiry_date(badge: str) -> date | None:
    """
    Convert a relative badge like 'Expire dans 3 jours' into an absolute date.
    Returns None if the badge cannot be parsed.
    """
    m = _EXPIRE_RE.search(_clean_badge(badge))
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    today = date.today()
    if "jour" in unit:    return today + timedelta(days=n)
    if "semaine" in unit: return today + timedelta(weeks=n)
    if "mois" in unit:    return today + timedelta(days=n * 30)
    if "an" in unit:      return today + timedelta(days=n * 365)
    return None

BASE_URL = "https://jamaity.org"

FETCH_OPTS = dict(
    block_webrtc=True,
    hide_canvas=True,
    wait=5,
    network_idle=True,
    retries=2,
)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def is_expired(card_html: str) -> bool:
    """Return True if the card contains any expiry badge that is NOT 'Expire dans …'."""
    sel = Selector(card_html)
    badge = _clean_badge(sel.xpath('.//*[contains(@class,"label-danger")]/text()').get("")).lower()
    # Active:  "Expire dans X jours / X mois"
    # Expired: "Expiré" or empty badge
    if not badge:
        return True
    return "expire dans" not in badge


def parse_card(card_html: str) -> dict:
    """Extract listing-level fields from an opportunity card."""
    sel = Selector(card_html)

    title = sel.xpath('.//div[contains(@class,"panel-body")]//a/text()').get("").strip()
    url   = sel.xpath('.//div[contains(@class,"panel-body")]//a/@href').get("").strip()
    image = sel.xpath('.//a[contains(@class,"thumb")]//img/@src').get("").strip()
    opp_type = sel.xpath('.//*[contains(@class,"opportunity-type")]/text()').get("").strip()
    badge    = _clean_badge(sel.xpath('.//*[contains(@class,"label-danger")]/text()').get(""))
    launcher = sel.xpath('.//span[contains(@class,"text-muted")]//a/text()').get("").strip()

    exp_date = expiry_date(badge)

    return {
        "title":       title,
        "url":         url,
        "image":       image,
        "type":        opp_type,
        "expires":     badge,
        "expiry_date": exp_date.isoformat() if exp_date else None,  # "YYYY-MM-DD"
        "launched_by": launcher,
    }


def parse_detail(page_html: str) -> dict:
    """Extract rich detail fields from an individual opportunity page."""
    sel = Selector(page_html)

    def texts(xpath) -> str:
        return " ".join(t.strip() for t in sel.xpath(xpath).getall() if t.strip())

    # Description — id="details"
    description = texts('//*[@id="details"]//text()')

    # Deadline — /html/body/div[3]/div[1]/div/div[2]/div[2]/div[2]/div[1]/p
    deadline = texts('//body/div[3]/div[1]/div/div[2]/div[2]/div[2]/div[1]/p//text()')

    # Eligibility — id="eligibility"
    eligibility = texts('//*[@id="eligibility"]//text()')

    # How to apply — id="howtoapply"
    howtoapply = texts('//*[@id="howtoapply"]//text()')

    # Categories — /html/body/div[3]/div[1]/div/div[2]/div[2]/div[1]/div[2]/span
    categories = [
        t.strip()
        for t in sel.xpath('//body/div[3]/div[1]/div/div[2]/div[2]/div[1]/div[2]/span//text()').getall()
        if t.strip()
    ]

    # Organiser — /html/body/div[3]/div[1]/div/div[2]/div[2]/div[1]/div[2]/h4/a
    organiser = texts('//body/div[3]/div[1]/div/div[2]/div[2]/div[1]/div[2]/h4/a//text()')

    return {
        "description": description[:2000] if description else None,
        "deadline":    deadline or None,
        "eligibility": eligibility or None,
        "howtoapply":  howtoapply or None,
        "categories":  categories or None,
        "organiser":   organiser or None,
    }


# ─── Pagination helpers ────────────────────────────────────────────────────────

def get_next_page_url(page) -> str | None:
    """Return URL of the next pagination page, or None if last page."""
    # ul.pagination > li.active + li > a
    next_link = page.xpath(
        '//ul[contains(@class,"pagination")]//li[contains(@class,"active")]'
        '/following-sibling::li[1]/a/@href'
    ).get()
    return next_link or None


# ─── Main ──────────────────────────────────────────────────────────────────────

def scrape_opportunities():
    opportunities = []
    current_url = f"{BASE_URL}/forsa/"
    page_num = 1
    stop = False

    while current_url and not stop:
        print(f"[page {page_num}] Fetching {current_url} …")

        try:
            page = StealthyFetcher.fetch(current_url, real_chrome=True, **FETCH_OPTS)
        except Exception as e:
            print(f"  ✗ Failed to fetch page {page_num}: {e}")
            break

        # Cards container: /html/body/div[4]/div[3]
        cards = page.xpath('//div[contains(@class,"opportunity-card")]/..')

        if not cards:
            print("  ✗ No cards found — stopping.")
            break

        print(f"  Found {len(cards)} cards")

        for card in cards:
            card_html = card.get()
            if not card_html:
                continue

            if is_expired(card_html):
                print("  ⏹ Expired opportunity encountered — stopping pagination.")
                stop = True
                break  # stop processing this page too

            info = parse_card(card_html)

            # Visit detail page
            detail_data = {}
            if info["url"]:
                try:
                    detail_page = StealthyFetcher.fetch(info["url"], **FETCH_OPTS)
                    detail_data = parse_detail(detail_page.html_content)
                except Exception as e:
                    detail_data = {"error": str(e)}

            opportunities.append({**info, **detail_data})
            print(f"  ✓ {info['title'][:70]}")

        if not stop:
            next_url = get_next_page_url(page)
            if next_url:
                current_url = next_url
                page_num += 1
            else:
                print("  No next page — done.")
                break

    return opportunities


if __name__ == "__main__":
    results = scrape_opportunities()

    # Sort by expiry_date ascending (soonest deadline first); no-date entries go last
    results.sort(key=lambda o: o.get("expiry_date") or "9999-99-99")

    output_path = "jamaity_opportunities.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print(f"\n✅ Scraped {len(results)} active opportunities → {output_path}")
    if results:
        print(f"   Sorted: {results[0]['expiry_date']} → {results[-1]['expiry_date']}")
    print(json.dumps(results[:2], indent=2, ensure_ascii=False))  # preview first 2
