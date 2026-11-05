# `dataset.json`: schema 2.0.0

Lo genera `build_dataset.py` a partir de `raw/`. Es determinista: con el mismo `raw/` y la misma config sale idéntico byte a byte (no lleva marcas de tiempo ni rutas absolutas). Los porcentajes se redondean a 1 decimal y los empates se deshacen por fecha y luego por nombre o hash.

**Versionado (semver):** un campo nuevo sube el *minor*; renombrar o cambiar el significado de un campo sube el *major*. `render.py` y la comparativa año contra año leen `schema_version`.

## Definiciones comunes

- **Commit del usuario:** su autor (con mailmap o crudo) casa con `identity.emails` (más los `identity_extra_emails` que GitHub vincula a la cuenta, sin distinguir mayúsculas) o con `identity.names`.
- **Commits remotos:** con el enriquecimiento de GitHub, los commits de la rama por defecto que GitHub atribuye al usuario y que ningún checkout local tiene se leen por API y entran como un checkout más (`raw/gh-*.log`). Su hora local se calcula con la zona horaria del equipo, porque la API no da el desplazamiento del commit.
- **Periodo:** fecha **local** del autor (`%aI`, con el offset de cada commit) dentro de `[start, end]`. Las horas y los días de la semana usan también la hora local del commit.
- **commits:** commits del usuario que no son merge. Los merges (más de un padre) se cuentan solo en `totals.merges`.
- **Deduplicación:** cada hash cuenta una vez. Se asigna al primer checkout en orden (proyecto, ruta). Los clones del mismo remoto forman un único proyecto.
- **Líneas:** `--numstat -M` después de las exclusiones de rutas. Los binarios suman 0. Todos los commits cuentan, por grandes que sean.
- **churn** = añadidas + borradas.
- **Repos privados** (`privacy.anonymize_private`, con `visibility` distinta de `public`): cuentan en los totales, el calendario, los horarios, los mensajes en porcentaje, la IA y la colaboración en número, pero nada propio de ellos entra en el dataset. `repos.top`, `languages`, `highlights`, `files.top`, `messages.top_words`, `messages.shortest/longest` y `collaboration.shared_repo_people[].repos` se calculan solo con repos públicos.

## Campos

| Ruta | Tipo | Significado |
|---|---|---|
| `schema_version`, `generator` | str, obj | versión del esquema y del generador |
| `period.{start,end,label,days,time_basis}` | | periodo analizado |
| `profile.{display_name,initials,identities}` | | nombre para las tarjetas |
| `profile.{login,avatar_file,avatar_url}` | str \| null | login de GitHub; foto en `raw/<avatar_file>` (las tarjetas la incrustan); `avatar_url` solo si viene de una URL |
| `sources.checkouts_scanned` / `repos_scanned` | int | carpetas Git locales / proyectos únicos (locales y remotos) |
| `sources.remote_commits`, `remote_only_repos` | int | commits del usuario leídos de GitHub por no estar en local / proyectos que solo existen en GitHub |
| `sources.duplicate_user_commits_skipped` | int | commits propios vistos en más de un checkout |
| `sources.platforms[]` | `{id,label,repos,active}` | plataformas detectadas por el remoto (`github`, `gitlab`, `bitbucket`, `azure`, `gitea`, `codeberg`, `other`, `local`) |
| `sources.exclusion_patterns` | int | patrones de exclusión aplicados |
| `totals.commits`, `merges` | int | |
| `totals.lines_added/deleted/net/changed` | int | |
| `totals.files_touched` | int | pares (proyecto, ruta) únicos |
| `totals.repos_active`, `active_days` | int | |
| `totals.avg_commits_per_active_day` | float | |
| `calendar.days[]` | `{date,count,level}` | un elemento por día del periodo; `level` 0–4 = `ceil(4*count/max)` |
| `calendar.max_day_count` | int | |
| `calendar.longest_streak` | `{days,start,end}` | días consecutivos con commits |
| `calendar.longest_break` | `{days,after,before}` | mayor hueco entre dos días activos |
| `calendar.busiest_day` | `{date,count,weekday}` | `weekday` 0 = lunes |
| `calendar.busiest_month` | `{month,commits}` | `month` = `AAAA-MM` |
| `calendar.months[]` | `{month,commits,active_days,lines_added,lines_deleted}` | |
| `calendar.active_days`, `active_days_pct` | int, float | días activos y su porcentaje sobre los días del periodo |
| `time.by_hour[24]`, `by_weekday[7]`, `punchcard[7][24]` | int[] | lunes primero |
| `time.night_commits/pct` | | 00:00–05:59 |
| `time.early_commits/pct` | | 06:00–08:59 |
| `time.weekend_commits/pct` | | sábado y domingo |
| `time.peak_hour(_commits)`, `peak_weekday(_commits)` | int | en empate gana el menor |
| `time.utc_offsets[]` | `{offset,commits}` | zonas horarias usadas |
| `repos.count`, `repos.top[]` | | `count` = todos los proyectos activos; `top` = los mostrables, por commits |
| `repos.private_hidden` | int | repos activos que no salen en `repos.top` por privados (0 si no se anonimiza) |
| `repos.top[].{id,name,full_name,platform,visibility,commits,lines_added,lines_deleted,active_days,first_commit,last_commit,top_language,ai_commits,share_pct}` | | `share_pct` sobre todos los commits |
| `languages.count`, `languages.top[]` | | solo programming+markup, ordenados por churn; sin repos privados si se anonimiza |
| `languages.top[].{name,type,color,lines_added,lines_deleted,churn,files,commits,share_pct}` | | |
| `languages.other_types[]` | | data/prose/other (JSON, YAML, Markdown…) |
| `files.top[]` (10) | `{repo,repo_id,path,commits,churn}` | sin repos privados si se anonimiza |
| `highlights.first_commit/last_commit` | commit-ref | por instante UTC |
| `highlights.biggest_commit` | commit-ref + `churn` | |
| `highlights.biggest_cleanup` | commit-ref + `net` | más líneas borradas |
| *commit-ref* | `{hash(8),repo,repo_id,date,time,weekday,subject,lines_added,lines_deleted,files}` | |
| `messages.top_words[]` (15) | `{word,count}` | sin stopwords ni prefijo convencional; sin repos privados si se anonimiza |
| `messages.fix_commits/pct` | | asunto con fix/hotfix/arregl…/corrig… |
| `messages.conventional_commits/pct`, `conventional_types[]` | | `tipo(scope)!: …` con tipos estándar |
| `messages.shortest/longest` | `{subject,length,hash,date}` \| null | sin repos privados si se anonimiza |
| `messages.avg_subject_length`, `with_body` | | |
| `collaboration.coauthors[]` | `{name,commits,login,avatar_file,avatar_url}` | trailers `Co-authored-by` de tus commits (sin IA ni bots) |
| `collaboration.coauthor_count`, `commits_with_coauthors` | int | el segundo incluye co-autores IA |
| `collaboration.coauthored_by_you` | int | commits ajenos que te citan como co-autor |
| `collaboration.shared_repo_people[]` | `{name,shared_repos,their_commits,repos[],login,avatar_file,avatar_url}` | personas activas en tus repos durante el periodo (sin bots); los emails que GitHub atribuye al mismo login cuentan como una persona (también en `coauthors`) |
| `…[].login`, `avatar_file`, `avatar_url` | str \| null | cuenta de GitHub y foto (`raw/<avatar_file>`) de la persona, si se pudo resolver con el enriquecimiento de GitHub; si no, `null` y se dibuja un identicon |
| `collaboration.people_count`, `solo_repos` | int | |
| `ai.enabled` | bool | `show_ai` de la config; si es `false`, las plantillas ocultan la IA y la narrativa no puede citarla |
| `ai.assisted_commits/pct`, `assisted_lines/assisted_lines_pct` | | commits que casan con `ai-patterns.json` |
| `ai.by_tool[]` | `{id,label,commits}` | |
| `ai.by_month[]`, `ai.first_assisted` | | |
| `enrichment` | null \| `{github|gitlab|azure: {available,prs_opened,prs_merged,reviews,issues_opened,avg_hours_to_merge,median_hours_to_merge,restricted_contributions?,commit_contributions?,contributions_total?}}` | `contributions_total` = total del calendario del perfil de GitHub (commits, PRs, reviews, issues, repos creados y contribuciones privadas) |
| `yoy` | null \| `{previous_label,previous_schema,deltas{commits,lines_added,lines_deleted,active_days,repos_active,longest_streak,night_pct,weekend_pct,ai_assisted_pct,conventional_pct: {previous,current,delta,pct}},top_language{previous,current}}` | |
| `contributions.available` | bool | `true` solo con el enriquecimiento de GitHub; si es `false`, no hay más campos y el wrapped gira en torno a los commits |
| `contributions.total` | int | total del calendario del perfil de GitHub en el periodo |
| `contributions.breakdown[]` | `{id,count,share_pct}` | `id` ∈ commits, prs, reviews, issues, repos, private (lo que el calendario cuenta sin desglose); suma `total`, sin las partes a cero |
| `contributions.non_commit`, `non_commit_pct` | int, float | PRs + reviews + issues, y su peso sobre el total |
| `contributions.calendar` | como `calendar` (sin `months`) \| null | días con contribuciones de GitHub; incluye `active_days`; `level` es el `contributionLevel` de GitHub (cuartiles), o la regla lineal si el raw no lo trae |
| `contributions.prs` | `{opened,merged,merge_rate_pct,avg_hours_to_merge,median_hours_to_merge,by_month[{month,opened,merged}],fastest,slowest}` | `fastest`/`slowest`: `{repo,number,title,hours,date}` de PRs mergeadas, solo de repos públicos |
| `contributions.reviews` | `{total,per_pr,by_state[{state,count}],approved,changes_requested}` | `state` en minúsculas (`approved`, `changes_requested`, `commented`…) |
| `contributions.issues` | `{opened,closed}` | |
| `contributions.repos` | `{count,private_hidden,top[{name,prs,merged,reviews}]}` | `top` solo con repos públicos |
| `insights[]` | `{id,ref,value,baseline,score}` | ver abajo |
| `warnings[]` | str | repos omitidos, errores de git y `looks automated: …` (repo con ≥ 20 commits tuyos y ≥ 90 % con el mismo asunto al enmascarar los dígitos) |

## `insights`: qué historias destacan

Es una lista **heurística y determinista** para ayudar a elegir historias. Con `ai.enabled = false` no incluye `ai_assisted` ni `yoy_ai_assisted_pct`. `score = valor / baseline`: por encima de 1 destaca, y la lista va ordenada de mayor a menor. Las baselines representan a un desarrollador típico:

| id | ref | baseline |
|---|---|---|
| night_owl | time.night_pct | 10 % |
| early_bird | time.early_pct | 15 % |
| weekend_warrior | time.weekend_pct | 15 % |
| streak | calendar.longest_streak.days | 7 días |
| consistency | calendar.active_days_pct | 40 % |
| ai_assisted | ai.assisted_pct | 20 % |
| polyglot | languages.count | 4 |
| conventional | messages.conventional_pct | 50 % |
| fixer | messages.fix_pct | 25 % |
| focus | repos.top[0].share_pct | 60 % |
| explorer | totals.repos_active | 5 |
| big_commit | highlights.biggest_commit.churn | 1000 líneas |
| social / team_player | collaboration.coauthor_count / people_count | 2 / 5 |
| long_break | calendar.longest_break.days | 21 días |
| marathon_day | calendar.busiest_day.count | 3 × media por día activo |
| cleaner | borradas/añadidas | 60 % |
| beyond_commits | contributions.non_commit_pct | 30 % |
| pr_author | contributions.prs.opened | 40 PRs |
| reviewer | contributions.reviews.per_pr | 1 review por PR |
| yoy_* | yoy.deltas.*.pct (valor absoluto) | 25 % |
