-- =============================================================
-- 에너지: 대화하고 문제를 만들 때 쓰고, 새로 만든 문제를 모두 맞히면 돌려받는다
--
-- 실행 방법: Supabase 대시보드 → SQL Editor → New query → 이 파일 내용을 붙여넣고 Run.
-- 여러 번 실행해도 괜찮다. (이미 있는 칸과 에너지는 그대로 두고, 함수와 규칙만 다시 만든다)
-- 실행 전에도 앱은 동작한다. (에너지가 보이지 않고, 예전처럼 제한 없이 쓸 뿐)
-- 2026-12-13_rls.sql 을 먼저 실행해 두어야 한다.
--
-- 규칙 (숫자는 아래 energy_rule 한 곳에서만 바꾼다. 백엔드와 화면은 이 값을 받아서 쓴다)
--   처음 에너지      30
--   충전            20분에 1개씩, 30개까지
--   대화 한 번       -1   하쿠가 대답했을 때만. (오류, 학습과 상관없는 말에 대한 경고는 빼지 않는다)
--   문제 한 개       -3   시험지 화면에서 문제를 열 때. 채팅에서 미리 만들어 둔 문제도 [퀴즈 풀기] 로 열 때 뺀다.
--   새 문제 전부 정답  +3   새로 만든(아직 채점하지 않은) 문제를 모두 맞혔을 때만. 하나라도 틀리면 0.
--                       몇 문제든 합쳐서 3개다. 예전에 채점한 문제는 맞았든 틀렸든 보지 않는다.
--                       돌려받은 에너지로는 30개를 넘을 수 있다.
--
-- 누가 부르나
--   my_energy()            지금 에너지 보기          화면(energy.js), 백엔드(energy.py)
--   spend_chat_energy()    대화 한 번 값 내기        백엔드(energy.py)
--   open_quiz_item(id)     문제 한 개 값 내고 열기    화면(energy.js). 이미 낸 문제는 다시 빼지 않는다.
--   grade_quiz_items(...)  채점 결과 저장하고 돌려주기   화면(store.js 의 saveQuizGrades)
--
-- 사용자는 자기 users 행을 고칠 수 있으므로(RLS), 에너지 칸은 트리거로 따로 지킨다.
-- 브라우저에서 energy 를 직접 바꾸려고 해도 원래 값으로 되돌아간다. (대시보드에서는 바꿀 수 있다)
-- =============================================================

-- ─── 칸 ─────────────────────────────────────────────────────
-- energy     energy_at 때의 에너지. 그 뒤로 충전된 양은 읽을 때 계산한다. (energy_now)
--            그래서 대시보드에 보이는 값은 지금 에너지보다 적을 수 있다.
--            (2026-12-15_energy_refill_cron.sql 을 실행하면 예약 작업이 1분마다 칸을 맞춘다)
-- energy_at  충전 시간을 재기 시작한 시각.
alter table public.users
  add column if not exists energy integer not null default 30,
  add column if not exists energy_at timestamptz not null default now();

alter table public.users drop constraint if exists users_energy_check;
alter table public.users add constraint users_energy_check check (energy >= 0);

-- energy_paid      이 문제의 에너지를 냈는지. 내지 않은 문제는 시험지 화면에 보이지 않는다.
-- energy_settled   에너지를 돌려줄지 이미 정한 문제인지. 한 문제로 두 번 돌려받지 못하게 한다. (grade_quiz_items)
-- 에너지가 생기기 전에 만든 문제는 이미 낸 것으로 본다. (기본값 true 로 칸을 만든 뒤, 새 문제부터 false)
alter table public.quiz_items
  add column if not exists is_correct boolean,
  add column if not exists energy_paid boolean not null default true;
alter table public.quiz_items alter column energy_paid set default false;

-- 이 파일의 앞 버전이 만든 것을 치운다. (시험지 전체를 맞혀야 돌려주던 규칙. 다른 곳에서는 쓰지 않는다)
drop trigger if exists energy_1_guard on public.quiz_items;
drop trigger if exists energy_2_reward on public.quiz_items;
drop function if exists public.reward_quiz_energy();
alter table public.quiz_items drop column if exists energy_rewarded;

-- 칸을 처음 만들 때 한 번만: 이미 채점한 문제는 정해진 것으로 둔다.
do $$
begin
  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'quiz_items' and column_name = 'energy_settled'
  ) then
    alter table public.quiz_items add column energy_settled boolean not null default false;
    update public.quiz_items set energy_settled = true where is_correct is not null;
  end if;
end;
$$;

-- ─── 규칙과 계산 ────────────────────────────────────────────
create or replace function public.energy_rule(p_name text)
returns integer language sql immutable set search_path = '' as $$
  select case p_name
    when 'max' then 30               -- 충전되는 최대치. 처음 에너지를 바꾸려면 위의 users.energy 기본값도 같이 바꾼다.
    when 'refill_seconds' then 1200  -- 1개가 충전되는 시간(초). 1200 = 20분
    when 'chat_cost' then 1
    when 'quiz_cost' then 3
    when 'quiz_reward' then 3        -- 새 문제를 모두 맞혔을 때 돌려주는 양
  end;
$$;

-- p_at 때 p_energy 개였다면 지금은 몇 개인지. 이미 최대치 이상이면 더 충전되지 않는다.
create or replace function public.energy_now(p_energy integer, p_at timestamptz)
returns integer language sql stable set search_path = '' as $$
  select case
    when p_energy >= public.energy_rule('max') then p_energy
    else least(
      public.energy_rule('max'),
      p_energy + floor(greatest(0, extract(epoch from now() - p_at)) / public.energy_rule('refill_seconds'))::integer
    )
  end;
$$;

-- 에너지를 p_delta 만큼 바꾸고 바뀐 에너지를 돌려준다. 모자라면 아무것도 바꾸지 않고 null.
-- 행을 잠그고(for update) 바꾸므로 동시에 여러 번 불러도 0 아래로 내려가거나 덮어써지지 않는다.
-- 사용자는 직접 부를 수 없다. (맨 아래 권한)
create or replace function public.change_energy(p_user uuid, p_delta integer)
returns integer language plpgsql security definer set search_path = '' as $$
declare
  v_energy integer;
  v_at timestamptz;
  v_now integer;
begin
  select energy, energy_at into v_energy, v_at from public.users where id = p_user for update;
  if not found then
    -- 가입 트리거보다 먼저 생긴 계정은 users 행이 없다. (store.js 의 createSession 과 같은 이유)
    insert into public.users (id, email) select id, email from auth.users where id = p_user
      on conflict (id) do nothing;
    select energy, energy_at into v_energy, v_at from public.users where id = p_user for update;
    if not found then return null; end if;
  end if;

  v_now := public.energy_now(v_energy, v_at);
  if v_now + p_delta < 0 then return null; end if;

  if v_now >= public.energy_rule('max') then
    v_at := now();  -- 가득 차 있었으면 지금부터 충전 시간을 잰다.
  else
    -- 충전된 만큼만 시각을 앞으로 옮긴다. 남은 시간(예: 15분째)은 그대로 이어진다.
    v_at := v_at + make_interval(secs => (v_now - v_energy) * public.energy_rule('refill_seconds'));
  end if;

  update public.users set energy = v_now + p_delta, energy_at = v_at where id = p_user;
  return v_now + p_delta;
end;
$$;

-- ─── 화면과 백엔드가 부르는 함수 ───────────────────────────────
-- 돌려주는 것: {energy, max, refill_seconds, next_in, chat_cost, quiz_cost}   next_in = 다음 1개가 충전되기까지 남은 초. 가득 차 있으면 null.
create or replace function public.my_energy()
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_energy integer;
  v_at timestamptz;
  v_now integer;
  v_step integer := public.energy_rule('refill_seconds');
begin
  if auth.uid() is null then raise exception 'login required'; end if;

  select energy, energy_at into v_energy, v_at from public.users where id = auth.uid();
  if not found then
    v_energy := public.energy_rule('max');
    v_at := now();
  end if;
  v_now := public.energy_now(v_energy, v_at);

  return jsonb_build_object(
    'energy', v_now,
    'max', public.energy_rule('max'),
    'refill_seconds', v_step,
    'next_in', case when v_now < public.energy_rule('max')
      then ceil(v_step - mod(greatest(0, extract(epoch from now() - v_at)), v_step))::integer end,
    'chat_cost', public.energy_rule('chat_cost'),
    'quiz_cost', public.energy_rule('quiz_cost')
  );
end;
$$;

-- 대화 한 번 값을 낸다. 돌려주는 것: my_energy() 에 ok 를 더한 것. 모자라면 ok = false 이고 에너지는 그대로다.
create or replace function public.spend_chat_energy()
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_ok boolean;
begin
  if auth.uid() is null then raise exception 'login required'; end if;
  v_ok := public.change_energy(auth.uid(), -public.energy_rule('chat_cost')) is not null;
  return public.my_energy() || jsonb_build_object('ok', v_ok);
end;
$$;

-- 내 문제 하나의 값을 내고 연다. 이미 낸 문제면 에너지를 빼지 않고 ok = true. (새로고침해도 한 번만 뺀다)
-- 내지 않았는데 이미 채점한 문제(에너지 기능이 없는 예전 화면에서 푼 문제)는 빼지도, 돌려주지도 않고 연다.
create or replace function public.open_quiz_item(p_item_id public.quiz_items.id%type)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_paid boolean;
  v_graded boolean;
begin
  if auth.uid() is null then raise exception 'login required'; end if;

  select q.energy_paid, q.is_correct is not null into v_paid, v_graded
    from public.quiz_items q join public.sessions s on s.id = q.session_id
    where q.id = p_item_id and s.user_id = auth.uid()
    for update of q;
  if not found then raise exception 'quiz item not found'; end if;

  if not v_paid and v_graded then
    update public.quiz_items set energy_paid = true, energy_settled = true where id = p_item_id;
  elsif not v_paid then
    if public.change_energy(auth.uid(), -public.energy_rule('quiz_cost')) is null then
      return public.my_energy() || jsonb_build_object('ok', false);
    end if;
    update public.quiz_items set energy_paid = true where id = p_item_id;
  end if;
  return public.my_energy() || jsonb_build_object('ok', true);
end;
$$;

-- 채점 결과를 한 번에 저장하고, 새 문제를 모두 맞혔으면 에너지를 돌려준다.
--   p_results = [{"id": 문제 id, "answer": 쓴 답, "correct": true | false}, ...]   화면이 아직 채점하지 않은 문제를 모두 보낸다.
--   돌려주는 것: my_energy() 에 rewarded(이번에 돌려받았는지) 를 더한 것.
-- 새 문제 = 에너지를 냈고 아직 채점하지 않은 문제. 예전에 채점한 문제를 다시 보내면 무시한다.
create or replace function public.grade_quiz_items(p_session_id public.sessions.id%type, p_results jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_all_correct boolean;
  v_rewarded boolean := false;
begin
  if auth.uid() is null then raise exception 'login required'; end if;

  -- 세션을 잠가서, 같은 시험지를 두 탭에서 동시에 채점해도 한 번씩 차례로 처리한다.
  perform 1 from public.sessions where id = p_session_id and user_id = auth.uid() for update;
  if not found then raise exception 'session not found'; end if;

  with graded as (
    update public.quiz_items q set user_answer = r.answer, is_correct = r.correct, energy_settled = true
      from jsonb_to_recordset(p_results) as r(id text, answer text, correct boolean)
      where q.id::text = r.id and q.session_id = p_session_id
        and q.energy_paid and q.is_correct is null and not q.energy_settled
      returning q.is_correct
  )
  select bool_and(is_correct is true) into v_all_correct from graded;  -- 채점한 새 문제가 없으면 null

  if v_all_correct then
    v_rewarded := public.change_energy(auth.uid(), public.energy_rule('quiz_reward')) is not null;
  end if;
  return public.my_energy() || jsonb_build_object('rewarded', v_rewarded);
end;
$$;

-- ─── 지키기: 브라우저에서 에너지 칸을 직접 바꾸지 못하게 ─────────────
-- 브라우저의 요청은 anon / authenticated 로 들어온다. 위의 함수(security definer)와 대시보드는 관리자라서 통과한다.
create or replace function public.guard_users_energy()
returns trigger language plpgsql set search_path = '' as $$
begin
  if current_user in ('anon', 'authenticated') then
    if tg_op = 'INSERT' then
      new.energy := public.energy_rule('max');
      new.energy_at := now();
    else
      new.energy := old.energy;
      new.energy_at := old.energy_at;
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists guard_energy on public.users;
create trigger guard_energy before insert or update on public.users
  for each row execute function public.guard_users_energy();

create or replace function public.guard_quiz_energy()
returns trigger language plpgsql set search_path = '' as $$
begin
  if current_user in ('anon', 'authenticated') then
    if tg_op = 'INSERT' then
      new.energy_paid := false;
      new.energy_settled := false;
    else
      new.energy_paid := old.energy_paid;
      new.energy_settled := old.energy_settled;
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists guard_energy on public.quiz_items;
create trigger guard_energy before insert or update on public.quiz_items
  for each row execute function public.guard_quiz_energy();

-- ─── 권한 ──────────────────────────────────────────────────
-- 함수는 만들면 누구나 부를 수 있는 것이 기본이라서, 모두 막고 필요한 것만 로그인한 사용자에게 연다.
-- change_energy 를 열어 두면 사용자가 자기 에너지를 마음대로 올릴 수 있다.
revoke execute on function public.change_energy from public, anon, authenticated;
revoke execute on function public.my_energy from public, anon;
revoke execute on function public.spend_chat_energy from public, anon;
revoke execute on function public.open_quiz_item from public, anon;
revoke execute on function public.grade_quiz_items from public, anon;
grant execute on function public.my_energy to authenticated;
grant execute on function public.spend_chat_energy to authenticated;
grant execute on function public.open_quiz_item to authenticated;
grant execute on function public.grade_quiz_items to authenticated;

-- 새 함수를 API 가 바로 알아보게 한다.
notify pgrst, 'reload schema';
