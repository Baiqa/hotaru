-- Полный материал о событии (формат full_story, план stranica-sobytiya-redizain, фаза A).
-- Модель читает статьи, поэтому предложение опирается не на claim, а на дословную цитату статьи:
-- render_quotes — аналог render_claims для этого формата.
-- renders.body у full_story — JSON: {"sections":[{"heading","sentences":["..."]}],"background":["..."]}.
-- sentence_index — сквозной номер предложения по всем разделам, с нуля.
alter table renders drop constraint renders_format_check;
alter table renders add constraint renders_format_check
  check (format in ('summary_30s', 'full_breakdown', 'full_story'));
alter table renders add column title text;
alter table renders add column lead text;
alter table renders add constraint renders_full_story_has_title
  check (format <> 'full_story' or (title is not null and lead is not null));

create table render_quotes (
  render_id uuid not null references renders(id) on delete cascade,
  sentence_index int not null,
  quote_index int not null,
  article_id uuid not null references articles(id) on delete cascade,
  quote text not null,
  primary key (render_id, sentence_index, quote_index)
);
create index render_quotes_article_id_idx on render_quotes (article_id);

-- when_text — время пункта по-русски, только если оно есть в цитате; иначе null.
create table render_timeline (
  render_id uuid not null references renders(id) on delete cascade,
  position int not null,
  article_id uuid not null references articles(id) on delete cascade,
  text text not null,
  when_text text,
  quote text not null,
  primary key (render_id, position)
);
create index render_timeline_article_id_idx on render_timeline (article_id);

alter table render_quotes enable row level security;
alter table render_timeline enable row level security;

create policy "render_quotes are publicly readable"
  on render_quotes for select to anon, authenticated using (true);
create policy "render_timeline are publicly readable"
  on render_timeline for select to anon, authenticated using (true);

grant select on render_quotes, render_timeline to anon, authenticated;

-- Самопроверка: права только на чтение.
do $$
declare bad text;
begin
  select string_agg(t || ':' || r || ':' || p, ', ') into bad
  from unnest(array['public.render_quotes', 'public.render_timeline']) t
  cross join unnest(array['anon', 'authenticated']) r
  cross join unnest(array['INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER','MAINTAIN']) p
  where has_table_privilege(r, t, p);
  if bad is not null then raise exception 'лишние гранты: %', bad; end if;
  if not has_column_privilege('anon', 'public.renders', 'title', 'select')
     or not has_table_privilege('anon', 'public.render_quotes', 'select') then
    raise exception 'анон не может читать новый формат';
  end if;
end $$;
