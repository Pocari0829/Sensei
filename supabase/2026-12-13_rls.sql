-- =============================================================
-- 보안 규칙(RLS): 로그인한 사용자는 자기 데이터만 읽고 쓸 수 있다
--
-- 실행 방법: Supabase 대시보드 → SQL Editor → New query → 이 파일 내용을 붙여넣고 Run.
-- 여러 번 실행해도 괜찮다. (정책은 지우고 다시 만든다)
--
-- 왜: 2026-12-13 점검에서 RLS 가 꺼져 있어서
--   - 로그인하지 않아도(웹 페이지에 들어 있는 공개 키만으로) 모든 사용자의 이메일, 대화, 기록이 보였고
--   - 로그인한 사용자도 다른 사용자의 데이터를 읽을 수 있었다.
--   공개 키(SUPABASE_ANON_KEY)는 원래 누구나 볼 수 있는 값이라, 데이터는 RLS 로 지켜야 한다.
--
-- 앱이 하는 일과 맞춘 규칙 (frontend/src/scripts/store.js, user.js)
--   users              자기 행(id = 내 아이디)만 읽기 / 넣기 / 고치기
--   sessions           자기 세션(user_id = 내 아이디)만 읽기 / 넣기 / 고치기
--   gap_records        자기 기록만 읽기 / 넣기 / 고치기
--   answer_levels      자기 기록만 읽기 / 넣기
--   quiz_items         자기 세션에 달린 문제만 읽기 / 넣기 / 고치기
--   system_corrections 자기 세션에 달린 기록만 읽기 / 넣기
--   지우기(delete)는 앱이 쓰지 않으므로 아무도 못 한다. (세션 삭제는 ended_at 만 적는다)
--   로그인하지 않은 요청(anon)은 아무 테이블도 읽거나 쓸 수 없다.
--
-- 백엔드(app.py)는 DB 를 직접 쓰지 않고 로그인 확인만 하므로 영향이 없다.
-- 대시보드와 SQL Editor 는 관리자 권한이라 이 규칙과 상관없이 모든 데이터를 볼 수 있다.
-- =============================================================

-- 설문 칸. 2026-10-23_survey_and_grading.sql 이 실행되지 않아서 빠져 있었다.
-- 이 칸이 없으면 설문 답이 저장되지 않고 설문 화면을 건너뛴다. (user.js 의 getSurvey)
alter table public.users
  add column if not exists survey jsonb;

-- 개발할 때 만든 "누구나 무엇이든" 규칙(dev_allow_all)을 지운다.
-- 규칙은 하나라도 허락하면 통과(OR)라서, 이게 남아 있으면 아래 규칙이 아무 효과가 없다.
-- (2026-12-13 점검에서 모든 테이블에 이 규칙이 anon, authenticated 대상으로 걸려 있었다)
drop policy if exists "dev_allow_all" on public.users;
drop policy if exists "dev_allow_all" on public.sessions;
drop policy if exists "dev_allow_all" on public.gap_records;
drop policy if exists "dev_allow_all" on public.answer_levels;
drop policy if exists "dev_allow_all" on public.quiz_items;
drop policy if exists "dev_allow_all" on public.system_corrections;

-- ─── users ──────────────────────────────────────────────────
alter table public.users enable row level security;

drop policy if exists "users: 자기 행 읽기" on public.users;
create policy "users: 자기 행 읽기" on public.users
  for select to authenticated
  using (id = (select auth.uid()));

drop policy if exists "users: 자기 행 넣기" on public.users;
create policy "users: 자기 행 넣기" on public.users
  for insert to authenticated
  with check (id = (select auth.uid()));

drop policy if exists "users: 자기 행 고치기" on public.users;
create policy "users: 자기 행 고치기" on public.users
  for update to authenticated
  using (id = (select auth.uid()))
  with check (id = (select auth.uid()));

-- ─── sessions ───────────────────────────────────────────────
alter table public.sessions enable row level security;

drop policy if exists "sessions: 자기 세션 읽기" on public.sessions;
create policy "sessions: 자기 세션 읽기" on public.sessions
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists "sessions: 자기 세션 넣기" on public.sessions;
create policy "sessions: 자기 세션 넣기" on public.sessions
  for insert to authenticated
  with check (user_id = (select auth.uid()));

drop policy if exists "sessions: 자기 세션 고치기" on public.sessions;
create policy "sessions: 자기 세션 고치기" on public.sessions
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

-- ─── gap_records ────────────────────────────────────────────
alter table public.gap_records enable row level security;

drop policy if exists "gap_records: 자기 기록 읽기" on public.gap_records;
create policy "gap_records: 자기 기록 읽기" on public.gap_records
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists "gap_records: 자기 기록 넣기" on public.gap_records;
create policy "gap_records: 자기 기록 넣기" on public.gap_records
  for insert to authenticated
  with check (user_id = (select auth.uid()));

drop policy if exists "gap_records: 자기 기록 고치기" on public.gap_records;
create policy "gap_records: 자기 기록 고치기" on public.gap_records
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

-- ─── answer_levels ──────────────────────────────────────────
alter table public.answer_levels enable row level security;

drop policy if exists "answer_levels: 자기 기록 읽기" on public.answer_levels;
create policy "answer_levels: 자기 기록 읽기" on public.answer_levels
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists "answer_levels: 자기 기록 넣기" on public.answer_levels;
create policy "answer_levels: 자기 기록 넣기" on public.answer_levels
  for insert to authenticated
  with check (user_id = (select auth.uid()));

-- ─── quiz_items (user_id 가 없어서 세션 주인으로 확인한다) ───────
alter table public.quiz_items enable row level security;

drop policy if exists "quiz_items: 자기 세션 문제 읽기" on public.quiz_items;
create policy "quiz_items: 자기 세션 문제 읽기" on public.quiz_items
  for select to authenticated
  using (exists (
    select 1 from public.sessions s
    where s.id = quiz_items.session_id and s.user_id = (select auth.uid())
  ));

drop policy if exists "quiz_items: 자기 세션 문제 넣기" on public.quiz_items;
create policy "quiz_items: 자기 세션 문제 넣기" on public.quiz_items
  for insert to authenticated
  with check (exists (
    select 1 from public.sessions s
    where s.id = quiz_items.session_id and s.user_id = (select auth.uid())
  ));

drop policy if exists "quiz_items: 자기 세션 문제 고치기" on public.quiz_items;
create policy "quiz_items: 자기 세션 문제 고치기" on public.quiz_items
  for update to authenticated
  using (exists (
    select 1 from public.sessions s
    where s.id = quiz_items.session_id and s.user_id = (select auth.uid())
  ))
  with check (exists (
    select 1 from public.sessions s
    where s.id = quiz_items.session_id and s.user_id = (select auth.uid())
  ));

-- ─── system_corrections (user_id 가 없어서 세션 주인으로 확인한다) ─
alter table public.system_corrections enable row level security;

drop policy if exists "system_corrections: 자기 세션 기록 읽기" on public.system_corrections;
create policy "system_corrections: 자기 세션 기록 읽기" on public.system_corrections
  for select to authenticated
  using (exists (
    select 1 from public.sessions s
    where s.id = system_corrections.session_id and s.user_id = (select auth.uid())
  ));

drop policy if exists "system_corrections: 자기 세션 기록 넣기" on public.system_corrections;
create policy "system_corrections: 자기 세션 기록 넣기" on public.system_corrections
  for insert to authenticated
  with check (exists (
    select 1 from public.sessions s
    where s.id = system_corrections.session_id and s.user_id = (select auth.uid())
  ));
