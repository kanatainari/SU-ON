CREATE UNIQUE INDEX IF NOT EXISTS programs_catalog_id ON programs(id);
CREATE TABLE IF NOT EXISTS canvas_programs (
  program_id INTEGER PRIMARY KEY REFERENCES programs(id),
  course_id TEXT NOT NULL UNIQUE,
  provider TEXT, topic_classification TEXT, course_type TEXT, course_classification TEXT,
  language TEXT, certificate INTEGER CHECK (certificate IN (0,1)),
  enrolled_count INTEGER, application_counts TEXT CHECK (json_valid(application_counts)),
  enrollment_limit INTEGER, unlimited INTEGER CHECK (unlimited IN (0,1)),
  description_html TEXT
);
CREATE TABLE IF NOT EXISTS career_programs (
  program_id INTEGER PRIMARY KEY REFERENCES programs(id),
  primary_competency TEXT, secondary_competency TEXT, career_certification_field TEXT,
  basic_job_competency TEXT, selection_method TEXT, completion_requirements TEXT, cautions TEXT
);
CREATE TABLE IF NOT EXISTS career_courses (
  program_id INTEGER NOT NULL REFERENCES career_programs(program_id),
  ordinal INTEGER NOT NULL CHECK (ordinal > 0),
  title TEXT, application_start TEXT, application_end TEXT, education_start TEXT, education_end TEXT,
  education_time TEXT, total_education_hours REAL, applied_count INTEGER, capacity INTEGER,
  application_available INTEGER CHECK (application_available IN (0,1)),
  location TEXT, delivery_mode TEXT, content TEXT, source_excerpt TEXT,
  PRIMARY KEY (program_id,ordinal)
);
CREATE TABLE IF NOT EXISTS notice_programs (
  program_id INTEGER PRIMARY KEY REFERENCES programs(id),
  notice_id TEXT NOT NULL UNIQUE, program_type TEXT, excluded_audience TEXT,
  selection_method TEXT, delivery_mode TEXT, materials TEXT, cautions TEXT,
  additional_details TEXT CHECK (json_valid(additional_details))
);
CREATE TABLE IF NOT EXISTS keywords (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0)
);
CREATE TABLE IF NOT EXISTS program_keywords (
  program_id INTEGER NOT NULL REFERENCES programs(id),
  keyword_id INTEGER NOT NULL REFERENCES keywords(id),
  PRIMARY KEY (program_id,keyword_id)
);
CREATE TABLE IF NOT EXISTS program_evidence (
  program_id INTEGER NOT NULL REFERENCES programs(id),
  field TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('CONFIRMED','SOURCE_ABSENT','NOT_APPLICABLE','REDUNDANT',
    'COLLECTION_FAILURE','ANALYSIS_FAILURE','VALIDATION_FAILURE','CONFLICT','UNDETERMINED')),
  source_ref TEXT, explanation TEXT,
  PRIMARY KEY (program_id,field)
);

-- Keep the compatibility columns as the sole stored copy of these public
-- arrays. These SQL relations offer typed access to the same items.
CREATE VIEW IF NOT EXISTS program_schedules AS
SELECT p.id AS program_id, j.key AS ordinal,
  j.value ->> '$.kind' AS kind, j.value ->> '$.start' AS starts_on,
  j.value ->> '$.end' AS ends_on, j.value ->> '$.start_time' AS starts_at,
  j.value ->> '$.end_time' AS ends_at, j.value ->> '$.source' AS source,
  j.value ->> '$.raw' AS source_excerpt, j.value ->> '$.session' AS session, j.value ->> '$.review_reasons' AS review_reasons
FROM programs p, json_each(p.schedule_details) j WHERE j.type = 'object';

CREATE VIEW IF NOT EXISTS program_benefits AS
SELECT p.id AS program_id, j.key AS ordinal,
  j.value ->> '$.text' AS benefit, j.value ->> '$.label' AS label,
  coalesce(j.value ->> '$.condition', j.value ->> '$.eligibility') AS eligibility
FROM programs p, json_each(p.benefits) j WHERE j.type = 'object';

CREATE VIEW IF NOT EXISTS program_assets AS
SELECT id AS program_id, 'cover' AS kind, 0 AS ordinal, poster_url AS url,
  NULL AS inline_image, NULL AS filename, NULL AS sha256, NULL AS status
FROM programs WHERE poster_url IS NOT NULL AND poster_url <> ''
UNION ALL
SELECT p.id, 'poster', j.key, j.value ->> '$.url', j.value ->> '$.inline_poster', NULL,
  j.value ->> '$.hash', j.value ->> '$.status'
FROM programs p, json_each(p.evidence,'$.ocr.images') j
WHERE j.type = 'object' AND (j.value ->> '$.url' IS NOT NULL OR j.value ->> '$.inline_poster' IS NOT NULL)
  AND (p.poster_url IS NULL OR (j.value ->> '$.url') IS NOT p.poster_url)
UNION ALL
SELECT p.id, 'attachment', j.key, j.value ->> '$.url', NULL, j.value ->> '$.filename',
  j.value ->> '$.sha256', j.value ->> '$.status'
FROM programs p, json_each(p.attachments) j WHERE j.type = 'object';

CREATE VIEW IF NOT EXISTS program_source_state AS
SELECT id AS program_id, site, CASE site WHEN 'DS&ML 센터 공지사항' THEN 0 ELSE 1 END AS is_active
FROM programs;

CREATE VIEW IF NOT EXISTS canvas_program_details AS
SELECT x.*, p.organizer AS operator,
  json_extract(p.evidence, '$.canvas.application_range.recruit_start_date') AS source_application_start,
  json_extract(p.evidence, '$.canvas.application_range.recruit_end_date') AS source_application_end,
  json_extract(p.evidence, '$.canvas.learning_range.start_at') AS source_learning_start,
  json_extract(p.evidence, '$.canvas.learning_range.end_at') AS source_learning_end,
  p.target, p.requirements, p.application_method, p.contact
FROM canvas_programs x JOIN programs p ON p.id = x.program_id;

CREATE VIEW IF NOT EXISTS career_program_details AS
SELECT x.*, p.department, p.apply_start, p.apply_end, p.apply_start_time, p.apply_end_time,
  p.grade_requirement, p.target, p.requirements, p.benefits, p.contact
FROM career_programs x JOIN programs p ON p.id = x.program_id;

CREATE VIEW IF NOT EXISTS notice_program_details AS
SELECT x.*, p.created_date, p.department, p.organizer, p.apply_start, p.apply_end,
  p.program_start, p.program_end,
  CASE WHEN count(DISTINCT submission.ends_on) = 1 THEN min(submission.ends_on) END AS submission_deadline,
  p.target, p.requirements, p.capacity, p.team_requirement,
  CASE WHEN count(DISTINCT result.starts_on) = 1 THEN min(result.starts_on) END AS announcement_date,
  p.application_method, p.application_url, p.location, p.contact
FROM notice_programs x JOIN programs p ON p.id = x.program_id
LEFT JOIN program_schedules submission ON submission.program_id = p.id AND submission.kind = 'document'
LEFT JOIN program_schedules result ON result.program_id = p.id AND result.kind = 'result'
GROUP BY p.id;
