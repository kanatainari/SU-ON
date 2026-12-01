"""Keep publisher structure as evidence, separate from the public API projection."""

import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .validator import valid_url


def structured_html(root):
    if root is None:
        return None
    copy = BeautifulSoup(str(root), "html.parser")
    for node in copy.select("script, style, iframe, form, object, embed, nav"):
        node.decompose()
    for node in copy.find_all(True):
        node.attrs = {key: value for key, value in node.attrs.items() if key in {
            "href", "src", "data-src", "data-original", "srcset", "alt", "title", "rowspan", "colspan", "scope", "class", "id",
        }}
    return str(copy)


def application_links(root, page_url):
    result = []
    for anchor in root.select("a[href]") if root else ():
        label = anchor.get_text(" ", strip=True) or anchor.get("title", "")
        if not re.search(r"신청|접수|지원서\s*제출|등록하기|Apply|Register", label, re.I):
            continue
        href = anchor["href"].strip()
        if not href or href.startswith("#") or anchor.has_attr("download"):
            continue
        try:
            url = urljoin(page_url, href)
            parsed = urlsplit(url)
        except ValueError:
            continue
        if valid_url(url) and not parsed.username and not parsed.password and url != page_url:
            if {"label": label, "url": url} not in result:
                result.append({"label": label, "url": url})
    return result


def career_publisher_fields(root):
    values = {}
    for key, selector in (("career_certification_field", "#CareerTitle"), ("basic_job_competency", "#ncsCode")):
        node = root.select_one(selector)
        if node is not None:
            values[key] = node.get_text(" ", strip=True)
    for key, selector in (("primary_competency", "#coreCareer .core-a"), ("secondary_competency", "#coreCareer .core-b")):
        node = root.select_one(selector)
        if node is None:
            continue
        parts = []
        for sibling in node.next_siblings:
            if getattr(sibling, "name", None) in {"br", "b"}:
                break
            parts.append(sibling.get_text(" ", strip=True))
        values[key] = " ".join(part for part in parts if part)
    return values
