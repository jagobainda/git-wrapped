# `narrative.json`: el único texto creativo

Lo escribe el agente después de leer `dataset.json`, y lo consumen las plantillas. **Cada afirmación sale de un campo del dataset**: los números se escriben como placeholders y cada bloque declara sus `refs`. `render.py --check` rechaza las refs o placeholders que no existen o son `null` y avisa de dígitos literales.

## Formato

```jsonc
{
  "schema_version": "1.0.0",
  "lang": "es",                                    // igual que la config; todo el texto va en ese idioma
  "dataset_sha256": "…",                           // opcional: render avisa si el dataset cambió después
  "title":   {"text": "…", "refs": ["…"]},         // h1 del informe, ≤ 60 caracteres ya renderizado
  "tagline": {"text": "…", "refs": ["…"]},         // tarjetas sin contribuciones de GitHub (con ellas no se muestra), ≤ 110 caracteres (2 líneas)
  "intro":   {"text": "…", "refs": ["…"]},         // párrafo del informe, ≤ 320 caracteres
  "stories": [                                     // de 5 a 7, en orden de importancia
    {"id": "night_owl", "icon": "moon",
     "headline": "…",                             // ≤ 60 caracteres
     "text": "…",                                 // 1–2 frases, ≤ 160 caracteres para que quepa en tarjeta
     "stat": {"ref": "time.night_pct", "label": "nocturnos", "format": "pct"},  // cifra grande; format opcional
     "refs": ["time.night_pct", "time.night_commits"]}
  ],
  "sections": {                                    // todas opcionales; si falta, la sección no lleva texto
    "calendar|time|repos|languages|highlights|messages|collaboration|ai|yoy|enrichment|prs":
      {"headline": "…", "text": "…", "refs": ["…"]}
  },
  "cards": {"stories": ["night_owl", "ai_assisted", "streak"]}   // vertical 3, cuadrada 2, horizontal 0
}
```

### Placeholders

`{ruta}` o `{ruta|formato}`, con la misma sintaxis de ruta que `refs`: `totals.commits`, `repos.top[0].name`, `yoy.deltas.commits.pct`.

| formato | ejemplo es | ejemplo en |
|---|---|---|
| (auto) | entero `1.234`, `*_pct` → `23,1 %` | `1,234`, `23.1%` |
| `int`, `num1`, `pct` | `1.234`, `5,2`, `5,2 %` | |
| `signed`, `signed_pct` | `+11`, `−3,5 %` | |
| `date`, `date_short` | `3 de marzo`, `3 mar` | `March 3`, `Mar 3` |
| `month` (`AAAA-MM`), `weekday` (0–6), `hour` (0–23), `hours` | `marzo`, `martes`, `10:00`, `5,2 h` | `March`, `Tuesday`, `10 AM`, `5.2 h` |
| `raw` | valor tal cual | |

Los nombres de repo se escriben **siempre** con placeholder (`{repos.top[0].name}`), nunca a mano: así las tarjetas los anonimizan cuando hace falta.

Iconos disponibles (`icon`): commit, flame, calendar, clock, moon, sun, repo, code, people, sparkle, trophy, trash, file, merge, pr, eye, issue, star, rocket, coffee, bug, zap, chart, branch, message, lock, globe, hash, pulse, server.

## Cómo elegir las historias

0. Si `contributions.available` es `true`, el wrapped gira en torno a las **contribuciones totales**: las tarjetas abren con `contributions.total` y su reparto, y el informe tiene una sección propia de PRs y reviews (`sections.prs`). El título, la tagline y la intro deben partir de `contributions.total` y de lo que no son commits (`contributions.non_commit_pct`, `contributions.prs.opened`, `contributions.reviews.total`), y al menos una historia debe tratar de PRs o reviews (`pr_author`, `reviewer`, `beyond_commits`, `contributions.prs.fastest`). Si es `false`, no uses refs `contributions.*`: el wrapped es de commits.

1. Empieza por `insights` (ordenado por `score`). Lo que pasa de 1 destaca frente a un desarrollador típico, y los `yoy_*` destacan frente a tu año anterior. Prioriza lo inusual sobre lo obvio. Que hayas hecho commits no es una historia; que el 40 % fuera de madrugada, sí.
2. Varía los temas: como mucho una historia de horario, una de volumen y una de IA. Completa con momentos concretos (`highlights`), mensajes (`messages.shortest`, palabras favoritas), colaboración o la comparativa año contra año.
3. Si `ai.enabled` es `false`, la IA no existe para la narrativa: ni historias, ni placeholders, ni refs `ai.*` (`check` lo rechaza).
4. No elijas historias con valores nulos o cero (`check` lo impide) ni insights con `score` < 0,5, salvo para un contraste con gracia ("cero commits en fin de semana: tus sábados son sagrados").
5. En `cards.stories` pon las 3 más visuales: deben entenderse sin contexto.

## Tono

Cercano, con humor amable y sin burla. Frases cortas y comparaciones concretas sacadas de los propios datos (por ejemplo, "más commits en marzo que en todo el segundo semestre", solo si los meses lo confirman). No inventes contexto: ni equipos, ni motivos, ni empresas. Tutea en español, usa "you" en inglés y, en otros idiomas, el trato informal habitual entre desarrolladores. Emojis no: los iconos ya los ponen las plantillas.
