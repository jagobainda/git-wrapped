# Configuración interactiva y `wrapped.config.json`

## Preguntas (AskUserQuestion)

`AskUserQuestion` admite hasta 4 preguntas por llamada y de 2 a 4 opciones por pregunta; el usuario siempre puede responder "Other" con texto libre. Pon la opción recomendada en primer lugar.

**Ronda 1**

| Pregunta | Opciones | Campo |
|---|---|---|
| Periodo | Año actual (recomendado) · Año anterior · Rango personalizado (Other: `AAAA-MM-DD..AAAA-MM-DD`) | `period` |
| Origen de los repos | Carpetas sugeridas (`~/Documents`, `~/source/repos`, `~/projects`, la carpeta actual) · Other: rutas o repos explícitos | `sources.scan`, `sources.repos` |
| Salidas (multiselección) | Tarjeta vertical · Tarjeta horizontal · Informe HTML · Informe Markdown (la cuadrada se añade si se elige alguna tarjeta, salvo que diga lo contrario) | `outputs` |
| Tema e idioma | Oscuro y claro, español (recomendado) · Solo oscuro, español · Oscuro y claro, inglés · Solo claro, inglés | `theme`, `lang` |

Ejecuta entonces `collect.py candidates` y comprueba que se encontraron repos. Si no hay ninguno, pregunta por otra carpeta o más profundidad (por defecto 3).

**Ronda 2**

| Pregunta | Opciones | Campo |
|---|---|---|
| ¿Cuáles de estas identidades eres tú? (multiselección) | Hasta 4 candidatos de `identity_candidates`, empezando por el de `git config user.email` · Other: más emails o nombres separados por comas | `identity.emails`, `identity.names` |
| Enriquecimiento con la plataforma | Sí, con `gh`/`glab`/`az` (solo si `cli.<plataforma>.authenticated`) · No (recomendado si no hay CLI) | `enrich.enabled`, `enrich.platforms` |
| Privacidad en tarjetas | Anonimizar repos privados ("Proyecto secreto #N", recomendado) · Mostrar todos los nombres | `privacy.anonymize_private` |
| Exclusiones | Valores por defecto (lockfiles, dependencias, build, minificados, binarios; commits de más de 5000 líneas) · Añadir repos, rutas o patrones (Other) | `exclude.*` |

Pasa a `identity.names` solo los nombres que el usuario confirme. Un nombre común casa con commits ajenos, así que es mejor usar emails.

## Esquema

```jsonc
{
  "config_version": 1,
  "period": {"start": "2026-01-01", "end": "2026-12-31", "label": "2026"},  // label = nombre de la carpeta de salida
  "identity": {"emails": ["yo@example.com", "123+yo@users.noreply.github.com"], "names": []},
  "sources": {"scan": ["C:/Users/yo/Documents/Proyectos"], "depth": 3, "repos": []},
  "enrich": {"enabled": false, "platforms": ["github", "gitlab", "azure"]},
  "outputs": ["card-vertical", "card-horizontal", "card-square", "report-html", "report-md"],
  "theme": "both",            // dark | light | both
  "lang": "es",               // es | en
  "privacy": {
    "anonymize_private": true,     // tarjetas: los repos no públicos pasan a "Proyecto secreto #N"
    "anonymize_in_reports": false, // también en report.html y report.md
    "public_repos": []             // "owner/name" o nombre: se tratan como públicos sin necesidad de API
  },
  "exclude": {
    "repos": [],                    // globs contra nombre, slug, ruta o URL del remoto
    "paths": null,                  // null = references/exclusions.json; una lista lo sustituye
    "extra_paths": [],              // se añade a los de por defecto
    "atypical_commit_lines": 5000,  // por encima, el commit sale de los totales de líneas y se lista aparte
    "atypical_commit_files": 500
  },
  "ai_patterns_extra": [],          // misma forma que una herramienta de references/ai-patterns.json
  "display_name": null,             // por defecto, el nombre más usado en tus commits
  "workers": null,                  // por defecto, min(8, CPUs)
  "output_dir": "out"
}
```

Visibilidad de cada repo: `public` si sale de la API (enriquecimiento) o de `public_repos`; `private` si no tiene remoto; `unknown` en el resto de casos. Para anonimizar, `unknown` se trata como privado.
