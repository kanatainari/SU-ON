"""Report attachment coverage already present in the stored 67 notices. No network."""

import argparse
from collections import Counter
from datetime import date

from scripts.evaluate_information import evaluate


FOLLOWUP_FIELDS = (
    "apply_start", "apply_end", "requirements", "grade_requirement", "department_requirement",
    "capacity", "cost", "location", "application_url",
)


def evaluate_inventory(as_of):
    notices = list(evaluate(as_of))
    with_attachments = 0
    files = []
    for _, old, _, _, _ in notices:
        attachments = old.get("attachments")
        if isinstance(attachments, list) and attachments:
            with_attachments += 1
            files.extend(item if isinstance(item, dict) else {"url": item} for item in attachments)
    return notices, with_attachments, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    notices, covered, files = evaluate_inventory(args.as_of)
    formats = Counter(file.get("format") for file in files)
    statuses = Counter(file.get("status") for file in files)
    decisions = Counter(current for *_, current in notices)
    print(f"Stored notices: {len(notices)}; notices with attachments: {covered}; files: {len(files)}")
    print("Formats:", {kind: formats[kind] for kind in ("PDF", "HWP", "HWPX")})
    print("Stored parser results:", {key: statuses[key] for key in ("PARSED", "FAILED", "NO_TEXT", "OCR_REQUIRED")})
    print("Files marked for OCR:", sum(bool(file.get("ocr_required")) for file in files))
    print("Fields added in this read-only inventory:", dict.fromkeys(FOLLOWUP_FIELDS, 0))
    print("Collection decisions (unchanged):", dict(decisions))


if __name__ == "__main__":
    main()
