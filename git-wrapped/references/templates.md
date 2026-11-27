# Plantillas y placeholders

Las plantillas de `templates/` se diseñan una vez y `render.py` solo sustituye tokens: no hay bucles ni condicionales en la plantilla. Lo repetitivo (heatmap, gráficos, tablas) lo generan funciones deterministas de `render.py` (`Frags` para HTML/SVG y `MdFrags` para Markdown) a partir de los datos.

| Token | Resultado | Escapado |
|---|---|---|
| `{{t.clave}}` | texto de interfaz de `templates/i18n.json[lang]` (o de `i18n.<lang>.json` junto a la config para otros idiomas; `format` no se usa en plantillas, solo para formatear cifras y fechas) | sí |
| `{{d.ruta}}` / `{{d.ruta\|formato}}` | valor del dataset formateado (formatos en `narrative.md`); `null` → `—` | sí |
| `{{n.title}}`, `{{n.tagline}}`, `{{n.intro}}`, `{{n.sections.<s>.headline/text}}` | texto de la narrativa con sus placeholders resueltos; vacío si falta la sección | sí |
| `{{meta.clave}}` | valores de presentación ya formateados (`hide.ai` también vale `"hidden"` si `show_ai` es `false`): `theme`, `lang`, `dir` (`ltr`/`rtl`, del `format` de los textos), `label`, `period_text`, `busiest_day`, `busiest_month`, `peak_hour`, `peak_weekday`, `top_repo`, `top_language`, `yoy_title`, `method_text`, `hide.{yoy,enrichment,ai,collab,contrib,commits_only}` (`"hidden"` o `""`; `contrib` se muestra con contribuciones de GitHub y `commits_only` sin ellas) | sí |
| `{{{icon.nombre}}}` | SVG de `templates/icons.json` | no |
| `{{{frag.nombre}}}` / `{{{frag.nombre:k=v,k2=v2}}}` | fragmento HTML/SVG con parámetros | no |
| `{{{md.nombre}}}` | fragmento Markdown (solo en `report.md`) | no |
| `{{> fichero}}` | incluye `templates/partials/fichero` | — |

Un token desconocido o una ruta inexistente detienen el render con error, para no publicar una plantilla rota sin darse cuenta.

**Fragmentos HTML:** `num(path, cls)` (cifra de un tile: lleva `--len` para que `primer.css` la encoja si no cabe, en lugar de desbordar), `avatar` (foto incrustada en base64 o, si no hay, identicon de 5×5 al estilo GitHub generado a partir del login o del nombre), `ai_tile(layout=stack|lab, alt=repos_active|files_touched)` (tile de IA, o el total `alt` si la IA está oculta), `heatmap(cell,gap,labels,radius,font)`, `heatmap_legend`, `months_chart(w,h)`, `hours_chart`, `weekday_chart`, `punchcard(w,h)`, `donut`, `ai_donut(size)`, `langbar(k)`, `lang_legend(k)`, `lang_table`, `platform_badges`, `repos_table(k)`, `files_table`, `moments`, `words(k)`, `conv_types`, `coauthors`, `shared_people`, `ai_tools`, `yoy_rows`, `enrichment` (sin GitHub si este tiene su propia sección), `stories`, `card_stories(kind)`. Con contribuciones de GitHub (vacíos si no las hay): `contrib_tiles(layout=stack|lab, k)` (total, commits, PRs, reviews, IA si se muestra, issues, días activos, racha), `contrib_bar`, `contrib_legend(counts=1|0)`, `pr_tiles`, `prs_chart(w,h)`, `review_states`, `pr_moments`, `contrib_repos`. `heatmap` y `calendar_facts` usan el calendario de GitHub si existe y el de commits si no.

**Fragmentos Markdown:** `avatar` (`<img>` con la URL de GitHub, si la hay), `ai_section` (vacío si la IA está oculta), `heatmap` (bloques `· ░ ▒ ▓ █`), `months_chart` y `hours_chart` (Mermaid `xychart-beta`), `weekday_table`, `lang_pie` y `ai_pie` (Mermaid `pie`), `lang_table`, `repos_table`, `files_table`, `moments`, `words`, `conv_types`, `people_co`, `people_shared`, `yoy_section`, `enrichment_section`, `stories`, `badges`, `summary_table`, `calendar_facts`, `contrib_breakdown`, `prs_section` (estos dos, vacíos sin GitHub).

## Diseño

- Tokens de color y tipografía Primer (los de github.com) en `partials/primer.css`, cada uno definido una vez con `light-dark()`. El tema se elige con `data-theme` en `<html>` (`dark`, `light` o `auto`, que sigue a `prefers-color-scheme`), que fija `color-scheme`. El heatmap usa la escala de verdes de GitHub (`--hm-0…4`).
- Estética GitHub, sin adornos: fondo liso (`--bg`), sin degradados, brillos ni sombras; cajas con borde de 1 px (escalado en las tarjetas) y radio de 6 px en el report; color solo en los datos (heatmap, lenguajes, cifras destacadas e iconos de las historias). El título sigue el patrón `owner / repo`: el año en negrita y «Wrapped» en gris.
- Solo fuentes del sistema y ningún recurso externo: los HTML son autocontenidos.
- Tarjetas de tamaño fijo: vertical 1080×1920, horizontal 1200×630, cuadrada 1080×1080. Los textos largos se recortan con `line-clamp`. Respeta los límites de longitud de `narrative.md`. Con contribuciones de GitHub las tres tarjetas ocultan la tagline (repetiría los tiles) y muestran seis tiles en dos filas de tres. `partials/fit.js` quita historias desde la última si el contenido invade el padding inferior, y siempre deja al menos una.
- Iconos de trazo de 16×16 dibujados para esta skill, al estilo Octicons. Las plataformas aparecen como badges de texto, sin logotipos de marca.
- `report.html` es responsive (máximo 1012 px; heatmap y tablas hacen scroll dentro de su caja en móvil) y trae un selector de tema que recuerda la elección en `localStorage`.
