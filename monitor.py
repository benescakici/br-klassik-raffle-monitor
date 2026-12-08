
import os
import json
import re
import hashlib
import requests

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


def notify(raffle):
    if not NTFY_TOPIC:
        raise RuntimeError("NTFY_TOPIC secret is missing")

    message = (
        raffle["title"]
        + "\n\n"
        + raffle["description"]
        + "\n\nOpen BR-KLASSIK:\n"
        + raffle["url"]
    )

    response = requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": "New BR-KLASSIK raffle!",
            "Priority": "high",
            "Tags": "tada,musical_note",
            "Click": raffle["url"]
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
