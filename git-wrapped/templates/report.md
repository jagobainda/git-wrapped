<div align="center">

# {{d.period.label}} {{t.wrapped}} · {{d.profile.display_name}}

**{{n.title}}**

{{meta.period_text}} · {{{md.badges}}}

</div>

> {{n.intro}}

| 🟢 {{t.commits}} | ➕ {{t.lines_added}} | ➖ {{t.lines_deleted}} | 📁 {{t.repos_active}} | 📅 {{t.active_days}} | 🔥 {{t.longest_streak}} |
|:-:|:-:|:-:|:-:|:-:|:-:|
| **{{d.totals.commits}}** | **+{{d.totals.lines_added}}** | **−{{d.totals.lines_deleted}}** | **{{d.totals.repos_active}}** | **{{d.totals.active_days}}** | **{{d.calendar.longest_streak.days}} {{t.days}}** |

## ✨ {{t.stories_title}}

{{{md.stories}}}

## 📅 {{t.contributions}}

**{{n.sections.calendar.headline}}** {{n.sections.calendar.text}}

{{{md.heatmap}}}

| {{t.busiest_day}} | {{t.busiest_month}} | {{t.longest_streak}} | {{t.longest_break}} |
|---|---|---|---|
| {{meta.busiest_day}} ({{d.calendar.busiest_day.count}}) | {{meta.busiest_month}} ({{d.calendar.busiest_month.commits}}) | {{d.calendar.longest_streak.days}} {{t.days}} | {{d.calendar.longest_break.days}} {{t.days}} |

{{{md.months_chart}}}

## ⏰ {{t.time_title}}

**{{n.sections.time.headline}}** {{n.sections.time.text}}

🌙 {{t.night}}: **{{d.time.night_pct}}** · 🛋️ {{t.weekend}}: **{{d.time.weekend_pct}}** · ☀️ {{t.early}}: **{{d.time.early_pct}}** · ⏱️ {{t.peak_hour}}: **{{meta.peak_hour}}** · 📆 {{t.peak_weekday}}: **{{meta.peak_weekday}}**

<details>
<summary>{{t.by_hour}} · {{t.by_weekday}}</summary>

{{{md.hours_chart}}}

{{{md.weekday_table}}}

</details>

## 📦 {{t.repos_title}}

**{{n.sections.repos.headline}}** {{n.sections.repos.text}}

{{{md.repos_table}}}

## 💻 {{t.languages_title}}

**{{n.sections.languages.headline}}** {{n.sections.languages.text}}

{{{md.lang_pie}}}

<details>
<summary>{{t.languages_title}} · {{t.files_title}}</summary>

{{{md.lang_table}}}

{{{md.files_table}}}

</details>

## 🏆 {{t.highlights_title}}

**{{n.sections.highlights.headline}}** {{n.sections.highlights.text}}

{{{md.moments}}}

## 💬 {{t.messages_title}}

**{{n.sections.messages.headline}}** {{n.sections.messages.text}}

- {{t.top_words}}: {{{md.words}}}
- {{t.conventional}}: **{{d.messages.conventional_pct}}** · {{{md.conv_types}}}
- {{t.fix_commits}}: **{{d.messages.fix_commits}}** ({{d.messages.fix_pct}})
- {{t.shortest}}: `{{d.messages.shortest.subject}}` · {{t.longest}}: _{{d.messages.longest.subject}}_

## 👥 {{t.collab_title}}

**{{n.sections.collaboration.headline}}** {{n.sections.collaboration.text}}

<details>
<summary>{{t.coauthors}} · {{t.shared_repos}}</summary>

**{{t.coauthors}}**

{{{md.people_co}}}

**{{t.shared_repos}}**

{{{md.people_shared}}}

{{t.coauthored_by_you}}: **{{d.collaboration.coauthored_by_you}}** · {{t.solo_repos}}: **{{d.collaboration.solo_repos}}**

</details>

## 🤖 {{t.ai_title}}

**{{n.sections.ai.headline}}** {{n.sections.ai.text}}

**{{d.ai.assisted_pct}}** {{t.commits}} {{t.ai_assisted}} · **{{d.ai.assisted_lines_pct}}** {{t.ai_lines}}

{{{md.ai_pie}}}

{{{md.yoy_section}}}

{{{md.enrichment_section}}}

<details>
<summary>⚡ {{t.atypical_title}}</summary>

{{{md.atypical}}}

</details>

---

<sub>{{t.methodology}}: {{meta.method_text}} · {{d.sources.repos_scanned}} {{t.repos_scanned}} · schema {{d.schema_version}} · {{t.generated_by}}</sub>
