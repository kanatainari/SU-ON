"""Known notices whose historical Luna requests lack a confirmed billing result."""

import os


BILLING_REVIEW_HOLD = "UNCONFIRMED_LEGACY_BILLING"
HELD_NOTICES = {
    "1592539592": "suwon_667_88542",
    "2039465463": "suwon_667_88490",
    "562547434": "dsml_852_36",
}


def held_program_id(record, previous=None):
    """Match catalog IDs or stable source notice IDs before planning analysis."""
    released = {item.strip() for item in os.environ.get("SUON_AI_RELEASE_HOLDS", "").split(",")}
    identifiers = {str(row.get(key)) for row in (record, previous or {}) for key in ("id", "notice_id")}
    return next((program_id for program_id, notice_id in HELD_NOTICES.items()
                 if program_id not in released and identifiers.intersection((program_id, notice_id))), None)
