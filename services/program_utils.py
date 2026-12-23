from urllib.parse import urlsplit


def parse_program_links(raw_links: str | None) -> list[tuple[str, str]]:
    parsed_links: list[tuple[str, str]] = []
    for line in (raw_links or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            label, url = (part.strip() for part in line.split("|", maxsplit=1))
        else:
            url = line
            label = f"Havola {len(parsed_links) + 1}"

        parsed_url = urlsplit(url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError(f"Invalid program URL: {url}")
        parsed_links.append((label or f"Havola {len(parsed_links) + 1}", url))
    return parsed_links
