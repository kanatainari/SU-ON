"""Conservative duplicate and update relationships between distinct notices."""

import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit


def normalized(value):
    return re.sub(r"[^\w]+", "", unicodedata.normalize("NFKC", value or "").casefold())


def canonical_link(value):
    if not value:
        return None
    parts = urlsplit(value)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, ""))


def attachment_hashes(row):
    return {item["sha256"] for item in row.get("attachments") or []
            if isinstance(item, dict) and isinstance(item.get("sha256"), str)}


def duplicate_candidates(row, others):
    title = normalized(row.get("title"))
    if not title:
        return []
    found = []
    for other in others:
        if other["notice_id"] == row["notice_id"] or normalized(other.get("title")) != title:
            continue
        dates = ("apply_start", "apply_end", "program_start", "program_end")
        if any(row.get(key) and other.get(key) and row[key] != other[key] for key in dates):
            continue
        signals = ["title"]
        for key in ("organizer", "department", "location", "target", "summary"):
            if normalized(row.get(key)) and normalized(row.get(key)) == normalized(other.get(key)):
                signals.append(key)
        for prefix in ("apply", "program"):
            if all(row.get(f"{prefix}_{bound}") and row[f"{prefix}_{bound}"] == other.get(f"{prefix}_{bound}")
                   for bound in ("start", "end")):
                signals.append(f"{prefix}_period")
        if row.get("application_url") and canonical_link(row["application_url"]) == canonical_link(other.get("application_url")):
            signals.append("application_url")
        if attachment_hashes(row) & attachment_hashes(other):
            signals.append("attachment_sha256")
        if len(signals) >= 3 and set(signals) & {"apply_period", "program_period", "application_url", "attachment_sha256"}:
            found.append({"notice_id": other["notice_id"], "signals": signals})
    return sorted(found, key=lambda item: item["notice_id"])


def update_candidate(row, others):
    classification = row["evidence"].get("classification") or {}
    if classification.get("decision") != "UPDATE":
        return None
    links = set(row["evidence"].get("original_notice_links", ()))
    title = re.sub(r"\s*[(\[]?(?:모집기간\s*연장|기간\s*연장|추가\s*모집|일정\s*변경|모집\s*취소|조기\s*마감|재공고)(?:\s*안내)?[)\]]?\s*$", "", row["title"])
    targets = [other for other in others if other["notice_id"] != row["notice_id"]
               and canonical_link(other.get("link")) in links
               and normalized(title) == normalized(other.get("title"))
               and row.get("organizer") and normalized(row["organizer"]) == normalized(other.get("organizer"))]
    result = {"source_notice_id": row["notice_id"], "change_types": classification.get("change_types", []),
              "status": "UNRESOLVED"}
    if len(targets) == 1:
        target = targets[0]
        fields = ("apply_start", "apply_end", "program_start", "program_end", "recruitment_status")
        result.update(status="REVIEW", target_notice_id=target["notice_id"], target_id=target["id"],
                      before={key: target.get(key) for key in fields},
                      proposed={key: row.get(key) for key in fields},
                      revisions=(row["evidence"].get("schedule") or {}).get("revisions", {}))
    return result


def original_links(root, page_url):
    from urllib.parse import urljoin
    from .validator import valid_url

    links = set()
    for tag in root.select("a[href]"):
        if not re.search(r"원\s*공고|기존\s*공지|최초\s*공고", tag.get_text(" ", strip=True)):
            continue
        try:
            link = urljoin(page_url, tag["href"])
        except ValueError:
            continue
        if valid_url(link):
            links.add(canonical_link(link))
    return sorted(links)
