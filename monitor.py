
import os
import json
import re
import hashlib
import requests
import time

from bs4 import BeautifulSoup

SOURCE_URL = (
    "https://www.br-klassik.de/aktuell/"
    "konzert-karten-gewinnen-aktion-100.html"
)

NTFY_TOPIC = os.environ.get("NTFY_TOPIC")
SEEN_FILE = "seen.json"


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return None

    with open(SEEN_FILE, "r", encoding="utf-8") as file:
        return set(json.load(file))


def save_seen(items):
    with open(SEEN_FILE, "w", encoding="utf-8") as file:
        json.dump(sorted(items), file, indent=2, ensure_ascii=False)


def get_raffles():
    print("Checking BR-KLASSIK...")

    response = requests.get(
        SOURCE_URL,
        headers={"User-Agent": "BR-Klassik-Raffle-Monitor/1.0"},
        timeout=30
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    headings = soup.find_all(["h2", "h3", "h4"])

    raffles = {}

    for heading in headings:
        title = heading.get_text(" ", strip=True)

        if not title or len(title) < 10:
            continue

        parts = []

        # Read the content following this heading,
        # stopping at the next heading.
        for element in heading.next_elements:

            if getattr(element, "name", None) in (
                "h2", "h3", "h4"
            ):
                break

            if isinstance(element, str):
                text = element.strip()
                if text:
                    parts.append(text)

        description = " ".join(parts)

        # Only accept actual raffle announcements.
        if not re.search(
            r"\bVerlosung\s+am\b",
            description,
            re.IGNORECASE
        ):
            continue

        # Use the title as a stable identifier.
        normalized_title = " ".join(title.lower().split())

        identifier = hashlib.sha256(
            normalized_title.encode("utf-8")
        ).hexdigest()

        raffles[identifier] = {
            "title": title,
            "description": description[:900],
            "url": SOURCE_URL
        }

    if not raffles:
        raise RuntimeError(
            "No raffles detected. Check the website structure "
            "before updating the raffle history."
        )

    print(f"Found {len(raffles)} actual raffle(s):")

    for raffle in raffles.values():
        print("-", raffle["title"])

    return raffles


LOCATION_CACHE_FILE = "location_cache.json"
_last_geocode_request = 0.0


def load_location_cache():
    if not os.path.exists(LOCATION_CACHE_FILE):
        save_location_cache({})
        return {}

    with open(LOCATION_CACHE_FILE, "r", encoding="utf-8") as file:
        return json.load(file)


def save_location_cache(cache):
    with open(LOCATION_CACHE_FILE, "w", encoding="utf-8") as file:
        json.dump(cache, file, indent=2, ensure_ascii=False)


def get_location_candidates(title):
    # Remove the date at the end, e.g. "am 13. Dezember".
    date_match = re.search(
        r"\s+am\s+\d{1,2}\.\s+[A-Za-zÄÖÜäöüß-]+"
        r"(?:\s+\d{4})?\s*$",
        title,
        re.IGNORECASE
    )

    prefix = title[:date_match.start()].strip() if date_match else title

    candidates = []

    # First try the text following the last location preposition.
    markers = list(re.finditer(r"\b(?:im|in|am)\s+", prefix, re.IGNORECASE))

    if markers:
        marker = markers[-1]
        candidate = prefix[marker.end():].strip(" ,.-")

        if candidate:
            candidates.append(candidate)

    # Fallback: try the last words before the date.
    words = prefix.split()

    for count in range(min(4, len(words)), 0, -1):
        candidate = " ".join(words[-count:]).strip(" ,.-")

        if candidate and candidate not in candidates:
            candidates.append(candidate)

    return candidates[:5]


def find_bavarian_location(title):
    global _last_geocode_request

    cache = load_location_cache()

    for candidate in get_location_candidates(title):
        key = candidate.lower()

        # Reuse a previous successful or unsuccessful lookup.
        if key in cache:
            result = cache[key]

            if result:
                print("Location found in cache:", result["name"])
                return result

            continue

        # Public Nominatim: maximum 4 requests per minute
        # for recurring scripts.
        wait = 15.1 - (time.monotonic() - _last_geocode_request)

        if _last_geocode_request and wait > 0:
            time.sleep(wait)

        print("Checking location:", candidate)

        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": f"{candidate}, Bayern, Deutschland",
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 5,
                "countrycodes": "de"
            },
            headers={
                "User-Agent": "BR-KLASSIK-Raffle-Monitor/1.0"
            },
            timeout=30
        )

        _last_geocode_request = time.monotonic()
        response.raise_for_status()

        results = response.json()
        match = None

        for place in results:
            address = place.get("address", {})
            state = address.get("state", "").lower()

            if state in ("bayern", "freistaat bayern", "bavaria"):
                match = {
                    "name": place.get("name") or candidate,
                    "display_name": place.get("display_name", candidate),
                    "lat": place["lat"],
                    "lon": place["lon"]
                }
                break

        # Save even unsuccessful searches to avoid repeating them.
        cache[key] = match
        save_location_cache(cache)

        if match:
            print("Verified Bavarian location:", match["name"])
            return match

    print("No verified Bavarian location found:", title)
    return None


def notify(raffle):
    if not NTFY_TOPIC:
        raise RuntimeError("NTFY_TOPIC secret is missing")

    location = find_bavarian_location(raffle["title"])

    if location:
        venue = location["name"]
        map_url = (
            "https://www.openstreetmap.org/"
            f"?mlat={location['lat']}&mlon={location['lon']}"
            f"#map=16/{location['lat']}/{location['lon']}"
        )

        location_text = (
            f"{venue} — verified in Bavaria\n"
            f"Map: {map_url}"
        )
    else:
        venue = "Location not verified in Bavaria"
        location_text = venue

    message = (
        location_text
        + "\n\n"
        + raffle["title"]
        + "\n\n"
        + raffle["description"]
        + "\n\nOpen BR-KLASSIK:\n"
        + raffle["url"]
        + "\n\nMap data: © OpenStreetMap contributors"
        + "\nhttps://www.openstreetmap.org/copyright"
    )

    response = requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": venue,
            "Priority": "high",
            "Tags": "tada,musical_note",
            "Click": map_url if location else raffle["url"]
        },
        timeout=30
    )

    response.raise_for_status()
    print("Notification sent:", raffle["title"])


def main():
    raffles = get_raffles()
    previous = load_seen()
    current = set(raffles.keys())

    # First run: save existing raffles without notifications.
    if previous is None:
        save_seen(current)
        print("Initial baseline saved.")
        return

    new_ids = current - previous

    if not new_ids:
        print("No new raffles.")
    else:
        for identifier in sorted(new_ids):
            notify(raffles[identifier])

    save_seen(previous | current)


if __name__ == "__main__":
    main()
