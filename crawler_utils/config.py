"""Field rules for the current public.programs contract."""

REQUIRED_FIELDS = ("notice_id", "title", "site", "link")
DATE_FIELDS = ("created_date", "apply_start", "apply_end", "program_start", "program_end")
TIME_FIELDS = ("apply_start_time", "apply_end_time")
TIMESTAMP_FIELDS = ("first_crawled_at", "last_crawled_at", "verified_at", "updated_at")
LIST_FIELDS = ("categories", "extraction_method", "review_reasons")
JSON_FIELDS = (
    "schedule_details", "requirements", "preferred_qualifications", "benefits", "attachments",
)
URL_FIELDS = ("link", "poster_url", "application_url")
STATUS_VALUES = {
    "recruitment_status": frozenset(
        ("UNKNOWN", "UPCOMING", "OPEN", "ALWAYS_OPEN", "FIRST_COME", "CLOSED", "CANCELLED")
    ),
    "activity_status": frozenset(("UNKNOWN", "UPCOMING", "ONGOING", "COMPLETED", "CANCELLED")),
    "verification_status": frozenset(("PENDING",)),
}
MAX_ID = 2**31 - 1

CATEGORY_LABELS = {
    "COMPETITION": "공모전 및 경진대회",
    "HACKATHON": "해커톤",
    "TRAINING": "국내외 연수",
    "GLOBAL_EXCHANGE": "교환학생 및 해외 탐방",
    "CAREER_EDUCATION": "직무교육 및 실무교육",
    "CERTIFICATION": "자격증 취득 프로그램",
    "INTERNSHIP": "인턴십 및 현장실습",
    "MENTORING": "멘토링",
    "STUDENT_ACTIVITY": "학생 동아리 및 서포터즈",
    "VOLUNTEERING": "봉사활동",
    "STARTUP": "창업 지원 프로그램",
    "SEMINAR": "취업 특강 및 세미나",
    "SCHOLARSHIP": "장학금 및 활동비 지원",
}

# Public attachment origins used by the crawler adapters. No wildcard subdomains.
ATTACHMENT_HOSTS = frozenset({"www.suwon.ac.kr", "suwon.ac.kr", "dsml.suwon.ac.kr", "career.suwon.ac.kr", "canvas.suwon.ac.kr"})
ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024
ATTACHMENT_MAX_FILES = 5
ATTACHMENT_MAX_PAGES = 40
ATTACHMENT_MAX_TEXT = 150_000
ATTACHMENT_PARSE_TIMEOUT = 20
ATTACHMENT_DOWNLOAD_TIMEOUT = 30
ATTACHMENT_CACHE_TTL = 300
ATTACHMENT_CACHE_BYTES = 8 * 1024 * 1024

# OCR is explicitly enabled for crawls with SUON_OCR=1.
OCR_MAX_BYTES = 20 * 1024 * 1024
OCR_MAX_IMAGES = 5
OCR_MAX_PIXELS = 20_000_000
OCR_TIMEOUT = 60
OCR_MAX_PDF_PAGES = 10
OCR_CONCURRENCY = 1
OCR_CACHE_BYTES = 8 * 1024 * 1024
OCR_MIN_NUMERIC_CONFIDENCE = 72

# BAZE is opt-in. Limits apply to a shared local ledger.
AI_MODEL = "gpt-6-luna"
AI_DEFAULT_CREDITS = 2500
AI_MONTHLY_LIMIT = 2000
AI_RESERVE = 500
AI_REQUESTS_PER_MINUTE = 30
AI_INPUT_BYTES = 6000
AI_EXCERPT_CHARS = 640
AI_CACHE_BYTES = 4 * 1024 * 1024
