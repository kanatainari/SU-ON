"""Source-specific interpretation rules for evidence-grounded extraction."""

SOURCE_GUIDANCE = {
    "수원대 통합공지": (
        "Distinguish contests, events, and applications. Preserve table headers and separate "
        "application, submission, event and activity dates. Publisher and contact do not establish organizer. "
        "Read body, original poster and attachments independently, using OCR as secondary evidence. "
        "Separate multi-stage event schedules from independently bookable courses. Distinguish a live "
        "application link from a general program or event page."
    ),
    "취창업지원처": (
        "Compare the portal application and education fields with body and poster. Separate session ranges, "
        "eligibility, course content, participation benefits and mileage. Keep each course's dates, venue, "
        "format and capacity with that course. Attach each credit, mileage or payment condition to its benefit."
    ),
    "DS&ML 센터 공지사항": (
        "Read the board body, poster, attachments and labelled external application links. "
        "Prioritize activities, actual requirements, delivery mode and benefits. Check poster-only dates."
    ),
    "Canvas 비교과 과정": (
        "Start from the public course JSON and description HTML. Keep enrollment, LMS learning and "
        "assignment or contest submission deadlines separate. Member login is not participant eligibility. "
        "Use stored structured values instead of re-extracting them, including explicit unlimited capacity "
        "or no certificate. Use description, poster and attachments for audience, actual operator, activities, "
        "application procedure and cautions. Online delivery needs explicit evidence."
    ),
}
