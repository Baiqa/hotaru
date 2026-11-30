-- Отношение 'updates' между фактами группы: тот же факт, более позднее сообщение с
-- обновлёнными данными (было 5 погибших — стало 6). До этого такие пары записывались
-- как 'contradicts' и давали ложное «источники расходятся» (план gruppirovka-faktov).
-- bucket='disputed' по-прежнему считается только по 'contradicts'.
alter table claim_group_members drop constraint claim_group_members_relation_check;
alter table claim_group_members
  add constraint claim_group_members_relation_check
  check (relation in ('confirms', 'contradicts', 'updates'));
