-- =============================================================
-- 에너지 충전을 DB 표에도 보이게: 1분마다 그동안 충전된 만큼 users.energy 칸을 고쳐 쓴다
--
-- 실행 방법: Supabase 대시보드 → SQL Editor → New query → 이 파일 내용을 붙여넣고 Run.
-- 2026-12-14_energy.sql 을 먼저 실행해 두어야 한다. 여러 번 실행해도 괜찮다. (같은 이름의 예약 작업을 다시 만든다)
--
-- 왜: 에너지는 "마지막으로 바뀐 순간의 값(energy)과 그 시각(energy_at)" 만 저장하고, 충전된 양은 읽을 때 계산한다.
--     그래서 앱에는 바른 값이 보여도 Table Editor 의 energy 칸은 에너지를 쓰거나 돌려받을 때까지 그대로였다.
--     이 작업이 1분마다 충전된 만큼을 칸에 적어 둔다. 사용자의 에너지 양은 바뀌지 않는다. (보이는 자리만 맞춘다)
--     그래서 표의 숫자는 늦어도 1분 안에 앱의 숫자와 같아진다.
--
-- 확인: select jobname, schedule, active from cron.job;
--       select status, return_message, end_time from cron.job_run_details order by end_time desc limit 5;
-- 끄기: select cron.unschedule('energy-refill'); select cron.unschedule('energy-refill-cleanup');
-- =============================================================

-- 예약 작업 기능(pg_cron)을 켠다. (대시보드 → Database → Extensions 의 pg_cron 과 같다)
create extension if not exists pg_cron with schema pg_catalog;
grant usage on schema cron to postgres;

-- 충전된 만큼을 energy 칸에 적는다. 돌려주는 것: 고친 사용자 수.
-- 계산은 에너지를 쓸 때(2026-12-14_energy.sql 의 change_energy)와 똑같다. 충전된 개수만큼 시각을 앞으로 옮겨서,
-- 다음 1개까지 남은 시간(예: 15분째)은 그대로 이어진다.
-- 한 문장 안에서 행마다 지금 값으로 계산하므로, 같은 순간에 사용자가 에너지를 써도 그 결과 위에서 다시 계산된다.
create or replace function public.refill_energy_all()
returns integer language plpgsql set search_path = '' as $$
declare
  v_count integer;
begin
  update public.users
  set energy = public.energy_now(energy, energy_at),
      energy_at = case
        when public.energy_now(energy, energy_at) >= public.energy_rule('max') then now()
        else energy_at + make_interval(
          secs => (public.energy_now(energy, energy_at) - energy) * public.energy_rule('refill_seconds')
        )
      end
  where energy < public.energy_rule('max')
    and public.energy_now(energy, energy_at) > energy;
  get diagnostics v_count = row_count;
  return v_count;
end;
$$;

-- 사용자가 API 로 부르지 못하게 한다. (예약 작업은 관리자로 돌아서 상관없다)
revoke execute on function public.refill_energy_all from public, anon, authenticated;

-- 1분마다 실행한다. 같은 이름이 있으면 새 설정으로 바뀐다.
select cron.schedule('energy-refill', '* * * * *', 'select public.refill_energy_all()');

-- 실행 기록(cron.job_run_details)이 1분에 한 줄씩 쌓이므로, 이 작업의 하루 지난 기록은 매일 새벽 3시(UTC)에 지운다.
select cron.schedule(
  'energy-refill-cleanup',
  '0 3 * * *',
  $$delete from cron.job_run_details
    where jobid = (select jobid from cron.job where jobname = 'energy-refill')
      and end_time < now() - interval '1 day'$$
);
