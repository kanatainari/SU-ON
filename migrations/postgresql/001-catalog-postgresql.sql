-- SU-ON PostgreSQL catalog extension. Does not copy data or modify existing tables.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(40812, 20261201);

CREATE TABLE IF NOT EXISTS public.canvas_programs (
  program_id integer PRIMARY KEY REFERENCES public.programs(id),
  course_id text NOT NULL UNIQUE CHECK (course_id ~ '^[0-9a-f]{24}$'),
  provider jsonb, topic_classification jsonb, course_type text, course_classification jsonb,
  language text, certificate smallint CHECK (certificate IN (0,1)),
  enrolled_count integer CHECK (enrolled_count >= 0),
  application_counts jsonb CHECK (jsonb_typeof(application_counts) = 'object'),
  enrollment_limit integer CHECK (enrollment_limit >= 0),
  unlimited smallint CHECK (unlimited IN (0,1)), description_html text
);

CREATE TABLE IF NOT EXISTS public.career_programs (
  program_id integer PRIMARY KEY REFERENCES public.programs(id),
  primary_competency text, secondary_competency text, career_certification_field text,
  basic_job_competency text, selection_method text, completion_requirements text, cautions text
);

CREATE TABLE IF NOT EXISTS public.career_courses (
  program_id integer NOT NULL REFERENCES public.career_programs(program_id),
  ordinal integer NOT NULL CHECK (ordinal > 0), title text,
  application_start date, application_end date, education_start date, education_end date,
  education_time text, total_education_hours double precision CHECK (total_education_hours >= 0),
  applied_count integer CHECK (applied_count >= 0), capacity integer CHECK (capacity >= 0),
  application_available smallint CHECK (application_available IN (0,1)),
  location text, delivery_mode text, content text, source_excerpt text,
  date_conflicts jsonb CHECK (jsonb_typeof(date_conflicts) = 'object'),
  PRIMARY KEY (program_id, ordinal),
  CHECK (application_start <= application_end),
  CHECK (education_start <= education_end)
);

CREATE TABLE IF NOT EXISTS public.notice_programs (
  program_id integer PRIMARY KEY REFERENCES public.programs(id),
  notice_id text NOT NULL UNIQUE, program_type text, excluded_audience text,
  selection_method text, delivery_mode text, materials text, cautions text, additional_details jsonb
);

CREATE TABLE IF NOT EXISTS public.program_evidence (
  program_id integer NOT NULL REFERENCES public.programs(id),
  field text NOT NULL,
  status text NOT NULL CHECK (status IN ('CONFIRMED','SOURCE_ABSENT','NOT_APPLICABLE','REDUNDANT',
    'COLLECTION_FAILURE','ANALYSIS_FAILURE','VALIDATION_FAILURE','CONFLICT','UNDETERMINED')),
  source_ref text, explanation text, PRIMARY KEY (program_id, field)
);

CREATE TABLE IF NOT EXISTS public.program_source_captures (
  program_id integer PRIMARY KEY REFERENCES public.programs(id),
  captured_at timestamptz NOT NULL,
  publisher_values jsonb NOT NULL CHECK (jsonb_typeof(publisher_values) = 'object'),
  extraction_evidence jsonb NOT NULL CHECK (jsonb_typeof(extraction_evidence) = 'object')
);

CREATE TABLE IF NOT EXISTS public.keywords (
  id integer PRIMARY KEY, name text NOT NULL UNIQUE CHECK (length(btrim(name)) > 0)
);
CREATE TABLE IF NOT EXISTS public.program_keywords (
  program_id integer NOT NULL REFERENCES public.programs(id),
  keyword_id integer NOT NULL REFERENCES public.keywords(id),
  PRIMARY KEY (program_id, keyword_id)
);
CREATE INDEX IF NOT EXISTS program_keywords_keyword_id_idx ON public.program_keywords(keyword_id);

CREATE OR REPLACE VIEW public.program_schedules WITH (security_invoker=true) AS
SELECT p.id AS program_id, j.ordinal-1 AS ordinal, j.v->>'kind' AS kind,
  j.v->>'start' AS starts_on, j.v->>'end' AS ends_on, j.v->>'start_time' AS starts_at,
  j.v->>'end_time' AS ends_at, j.v->>'source' AS source, j.v->>'raw' AS source_excerpt,
  j.v->>'session' AS session, j.v->>'review_reasons' AS review_reasons
FROM public.programs p CROSS JOIN LATERAL
jsonb_array_elements(CASE WHEN jsonb_typeof(p.schedule_details)='array' THEN p.schedule_details ELSE '[]'::jsonb END)
WITH ORDINALITY AS j(v,ordinal)
WHERE jsonb_typeof(j.v)='object';

CREATE OR REPLACE VIEW public.program_benefits WITH (security_invoker=true) AS
SELECT p.id AS program_id, j.ordinal-1 AS ordinal, j.v->>'text' AS benefit, j.v->>'label' AS label,
  coalesce(j.v->>'condition', j.v->>'eligibility') AS eligibility
FROM public.programs p CROSS JOIN LATERAL
jsonb_array_elements(CASE WHEN jsonb_typeof(p.benefits)='array' THEN p.benefits ELSE '[]'::jsonb END)
WITH ORDINALITY AS j(v,ordinal)
WHERE jsonb_typeof(j.v)='object';

CREATE OR REPLACE VIEW public.program_assets WITH (security_invoker=true) AS
SELECT id AS program_id, 'cover'::text AS kind, 0::bigint AS ordinal, poster_url AS url,
  NULL::text AS inline_image, NULL::text AS filename, NULL::text AS sha256, NULL::text AS status
FROM public.programs WHERE poster_url IS NOT NULL AND poster_url <> ''
UNION ALL
SELECT p.id, 'poster', j.ordinal-1, j.v->>'url', j.v->>'inline_poster', NULL, j.v->>'hash', j.v->>'status'
FROM public.programs p CROSS JOIN LATERAL
jsonb_array_elements(CASE WHEN jsonb_typeof(p.evidence#>'{ocr,images}')='array' THEN p.evidence#>'{ocr,images}' ELSE '[]'::jsonb END)
WITH ORDINALITY AS j(v,ordinal)
WHERE jsonb_typeof(j.v)='object' AND (j.v->>'url' IS NOT NULL OR j.v->>'inline_poster' IS NOT NULL)
  AND (p.poster_url IS NULL OR j.v->>'url' IS DISTINCT FROM p.poster_url)
UNION ALL
SELECT p.id, 'attachment', j.ordinal-1, j.v->>'url', NULL, j.v->>'filename', j.v->>'sha256', j.v->>'status'
FROM public.programs p CROSS JOIN LATERAL
jsonb_array_elements(CASE WHEN jsonb_typeof(p.attachments)='array' THEN p.attachments ELSE '[]'::jsonb END)
WITH ORDINALITY AS j(v,ordinal)
WHERE jsonb_typeof(j.v)='object';

CREATE OR REPLACE VIEW public.program_source_state WITH (security_invoker=true) AS
SELECT id AS program_id, site, CASE WHEN site='DS&ML 센터 공지사항' THEN 0 ELSE 1 END AS is_active FROM public.programs;

CREATE OR REPLACE VIEW public.canvas_program_details WITH (security_invoker=true) AS
SELECT x.*, p.organizer AS operator,
  p.evidence#>>'{canvas,application_range,recruit_start_date}' AS source_application_start,
  p.evidence#>>'{canvas,application_range,recruit_end_date}' AS source_application_end,
  p.evidence#>>'{canvas,learning_range,start_at}' AS source_learning_start,
  p.evidence#>>'{canvas,learning_range,end_at}' AS source_learning_end,
  p.target, p.requirements, p.application_method, p.contact
FROM public.canvas_programs x JOIN public.programs p ON p.id=x.program_id;

CREATE OR REPLACE VIEW public.career_program_details WITH (security_invoker=true) AS
SELECT x.*, p.department, p.apply_start, p.apply_end, p.apply_start_time, p.apply_end_time,
  p.grade_requirement, p.target, p.requirements, p.benefits, p.contact
FROM public.career_programs x JOIN public.programs p ON p.id=x.program_id;

CREATE OR REPLACE VIEW public.notice_program_details WITH (security_invoker=true) AS
SELECT x.*, p.created_date, p.department, p.organizer, p.apply_start, p.apply_end, p.program_start, p.program_end,
  s.submission_deadline, p.target, p.requirements, p.capacity, p.team_requirement,
  s.announcement_date, p.application_method, p.application_url, p.location, p.contact
FROM public.notice_programs x JOIN public.programs p ON p.id=x.program_id
LEFT JOIN LATERAL (
  SELECT CASE WHEN count(DISTINCT ends_on) FILTER (WHERE kind='document')=1
              THEN min(ends_on) FILTER (WHERE kind='document') END AS submission_deadline,
         CASE WHEN count(DISTINCT starts_on) FILTER (WHERE kind='result')=1
              THEN min(starts_on) FILTER (WHERE kind='result') END AS announcement_date
  FROM public.program_schedules WHERE program_id=p.id AND kind IN ('document','result')
) s ON true;

DO $suon$
DECLARE
  tables text[] := ARRAY['canvas_programs','career_programs','career_courses','notice_programs',
    'program_evidence','program_source_captures','keywords','program_keywords'];
  views text[] := ARRAY['program_schedules','program_benefits','program_assets','program_source_state',
    'canvas_program_details','career_program_details','notice_program_details'];
  relation_name text;
  role_name text;
BEGIN
  FOREACH relation_name IN ARRAY tables LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', relation_name);
  END LOOP;
  FOREACH relation_name IN ARRAY tables || views LOOP
    EXECUTE format('REVOKE ALL PRIVILEGES ON public.%I FROM PUBLIC',relation_name);
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
        EXECUTE format('REVOKE ALL PRIVILEGES ON public.%I FROM %I',relation_name,role_name);
      END IF;
    END LOOP;
  END LOOP;
END $suon$;
COMMIT;
