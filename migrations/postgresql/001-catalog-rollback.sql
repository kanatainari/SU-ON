-- Run before data synchronization, or after a separate approved archive and data rollback.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(40812, 20261201);
DO $suon$
DECLARE
  name text;
  has_rows boolean;
BEGIN
  FOREACH name IN ARRAY ARRAY['canvas_programs','career_programs','career_courses','notice_programs',
      'program_evidence','program_source_captures','keywords','program_keywords'] LOOP
    IF to_regclass(format('public.%I',name)) IS NOT NULL THEN
      EXECUTE format('LOCK TABLE public.%I IN ACCESS EXCLUSIVE MODE',name);
      EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I)',name) INTO has_rows;
      IF has_rows THEN
        RAISE EXCEPTION 'Rollback refused: public.% contains catalog data',name;
      END IF;
    END IF;
  END LOOP;
END $suon$;
DROP VIEW IF EXISTS public.notice_program_details, public.career_program_details, public.canvas_program_details,
  public.program_source_state, public.program_assets, public.program_benefits, public.program_schedules;
DROP TABLE IF EXISTS public.program_keywords, public.program_evidence, public.program_source_captures,
  public.career_courses, public.notice_programs, public.career_programs, public.canvas_programs, public.keywords;
COMMIT;
