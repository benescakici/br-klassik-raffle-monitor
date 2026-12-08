
import os
import json
import re
import hashlib
import requests

from bs4 import BeautifulSoup

# BR-KLASSIK raffle page
SOURCE_URL = (
    "https://www.br-klassik.de/aktuell/"
    "konzert-karten-gewinnen-aktion-100.html"
)

# Notification settings
NTFY_TOPIC = os.environ.get("NTFY_TOPIC")

# Local history, stored in the GitHub repository
SEEN_FILE = "seen.json"


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return None

    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as file:
            return set(json.load(file))
    except (json.JSONDecodeError, OSError):
        raise RuntimeError("Could not read seen.json safely")


def save_seen(items):
    with open(SEEN_FILE, "w", encoding="utf-8") as file:
        json.dump(sorted(items), file, indent=2)


def get_raffles():
    print("Checking BR-KLASSIK...")

    response = requests.get(
        SOURCE_URL,
        headers={
            "User-Agent": "BR-Klassik-Raffle-Monitor/1.0"
        },
        timeout=30
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    headings = soup.select("h2, h3, h4")
    raffles = {}

    for heading in headings:
        title = heading.get_text(" ", strip=True)

        if not title or len(title) < 8:
            continue

        # Ignore generic page headings
        if title.lower() in (
            "mitmachen und gewinnen",
            "machen sie mit!",
            "konzerttermine",
        ):
            continue

        # Find the smallest surrounding section that
        # contains a raffle announcement.
        section = None

        for parent in heading.parents:
            if parent.name in ("body", "html"):
                break

            text = parent.get_text(" ", strip=True)

            if re.search(
                r"verlosung am|gewinnspiel|"
                r"verlosen|zu gewinnen|kartenverlosung",
                text,
                re.IGNORECASE
            ):
                if len(text) < 5000:
                    section = parent
                    break

        if section is None:
            continue

        description = section.get_text(" ", strip=True)

        # Create a stable identifier for this announcement
        identifier = hashlib.sha256(
            (title + description).encode("utf-8")
        ).hexdigest()

        raffles[identifier] = {
            "title": title,
            "description": description[:900],
            "url": SOURCE_URL,
        }

    if not raffles:
        raise RuntimeError(
            "No raffle sections detected. "
            "The website structure may have changed."
        )

    print(f"Found {len(raffles)} raffle announcement(s).")

    return raffles


def notify(raffle):
    if not NTFY_TOPIC:
        raise RuntimeError("NTFY_TOPIC secret is missing")

    message = (
        raffle["title"]
        + "\n\n"
        + raffle["description"]
        + "\n\nOpen the raffle page:\n"
        + raffle["url"]
    )

    response = requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": "New BR-KLASSIK raffle!",
            "Priority": "high",
            "Tags": "tada,musical_note",
            "Click": raffle["url"],
        },
        timeout=30
    )

    response.raise_for_status()
    print("Notification sent successfully.")


def main():
    raffles = get_raffles()
    previous = load_seen()

    current = set(raffles.keys())

    # First run: establish a baseline without sending
    # notifications for announcements already online.
    if previous is None:
        save_seen(current)
        print("Initial scan completed. Existing raffles saved.")
        return

    new_ids = current - previous

    if not new_ids:
        print("No new raffles found.")
    else:
        for identifier in sorted(new_ids):
            raffle = raffles[identifier]

            print("New raffle:", raffle["title"])
            notify(raffle)

    save_seen(previous | current)


if __name__ == "__main__":
    main()
