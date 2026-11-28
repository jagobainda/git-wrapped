# Configuración interactiva y `wrapped.config.json`

## Preguntas (AskUserQuestion)

`AskUserQuestion` admite hasta 4 preguntas por llamada y de 2 a 4 opciones por pregunta; el usuario siempre puede responder "Other" con texto libre. Pon la opción recomendada en primer lugar.

**Ronda 1**

| Pregunta | Opciones | Campo |
|---|---|---|
| Periodo | Año actual (recomendado) · Año anterior · Rango personalizado (Other: `AAAA-MM-DD..AAAA-MM-DD`) | `period` |
| Origen de los repos | Todos los discos del ordenador (puede llevar un buen rato) · Una carpeta concreta (pega la ruta en Other; admite varias separadas por `;`) | `sources.all_disks`, `sources.scan` |
| Salidas (multiselección) | Tarjeta vertical · Tarjeta horizontal · Informe HTML · Informe Markdown (la cuadrada se añade si se elige alguna tarjeta, salvo que diga lo contrario) | `outputs` |
| Idioma | El idioma en que te escribe el usuario, con su nombre en ese idioma (recomendado) · Inglés · Otro idioma (escríbelo en Other) | `lang` |

Si el usuario ya escribe en inglés, la pregunta de idioma tiene solo dos opciones: inglés (recomendado) y "Otro idioma". Si elige "Otro idioma" sin escribirlo, pídeselo en texto. Guarda en `lang` el código del idioma (`es`, `en`, `fr`, `pt-BR`…) y, si no es `es` ni `en`, prepara la traducción antes de renderizar (ver [Otros idiomas](#otros-idiomas)).

Si elige "Una carpeta concreta" sin escribir la ruta, pídesela en texto. Ejecuta entonces `collect.py candidates` (con `--all-disks` o con `--scan`) y comprueba que se encontraron repos. Si no hay ninguno, pregunta por otra carpeta o más profundidad (por defecto 3).

Todos los discos: recorre los discos locales (fijos y extraíbles; en Windows no entra en unidades de red), sin límite de profundidad. Se salta las carpetas del sistema (`Windows`, `Program Files`, `/usr`, `/System`…), las de dependencias y cachés (`node_modules`, `AppData`, `.cargo`, `scoop`…) y, una vez encontrado un repo, no busca otros dentro de él. Medido en un portátil con SSD: 5,6 s y 66 repos, frente a 47 solo en `~/Documents`. En discos grandes o lentos puede tardar varios minutos.

**Ronda 2**

| Pregunta | Opciones | Campo |
|---|---|---|
| ¿Cuáles de estas identidades eres tú? (multiselección) | Hasta 4 candidatos de `identity_candidates`, empezando por el de `git config user.email` · Other: más emails o nombres separados por comas | `identity.emails`, `identity.names` |
| Enriquecimiento con la plataforma | Sí, con `gh`/`glab`/`az` (recomendado si `cli.<plataforma>.authenticated`) · No | `enrich.enabled`, `enrich.platforms` |
| Privacidad y exclusiones | Ocultar repos privados (solo suman en los totales) y exclusiones por defecto (recomendado) · Mostrar también los privados y exclusiones por defecto · Other: repos, rutas o patrones que excluir | `privacy.anonymize_private`, `exclude.*` |
| ¿Mostrar la sección de código asistido por IA? | No · Sí (en este orden y sin marcar ninguna como recomendada) | `show_ai` |

Al explicar el enriquecimiento con GitHub, di que además de PRs, reviews e issues trae los commits que GitHub te atribuye en repos que no tienes clonados o actualizados (solo la rama por defecto, que es lo que cuenta GitHub), tu foto de perfil y el total de contribuciones del perfil. Las exclusiones por defecto son lockfiles, dependencias, build, minificados y binarios.

Pasa a `identity.names` solo los nombres que el usuario confirme. Un nombre común casa con commits ajenos, así que es mejor usar emails.

**Ronda 3**

| Pregunta | Opciones | Campo |
|---|---|---|
| Tema | Oscuro y claro (recomendado) · Solo oscuro · Solo claro | `theme` |

## Otros idiomas

`templates/i18n.json` trae los textos fijos de las plantillas en `es` y `en`. Para cualquier otro `lang`, `render.py` lee `i18n.<lang>.json` junto a `wrapped.config.json` (por ejemplo `i18n.fr.json`). Si no existe, escríbelo tú antes del paso de validación traduciendo `templates/i18n.json["en"]`:

- Las mismas claves y las listas con la misma longitud (`weekday_short`, `weekday_names`, `month_short`, `month_names`).
- Los huecos `{prev}`, `{n}` y `{patterns}` se quedan tal cual.
- `format` sigue las convenciones del idioma: `thousands` y `decimal` son los separadores; `percent` lleva `{n}`; `date` lleva `{d}` y `{month}`; `date_short` lleva `{d}` y `{mon}`; `week_start` es `monday` o `sunday` (primer día de la semana en calendarios y gráficas); `clock` es `24h` o `12h` (`10:00` o `10 AM`); `dir` es `ltr` o `rtl` (`rtl` para árabe, hebreo, persa o urdu: el texto va de derecha a izquierda y las gráficas siguen de izquierda a derecha). En francés, por ejemplo: `" "`, `","`, `"{n} %"`, `"{d} {month}"`, `"{d} {mon}"`, `"monday"`, `"24h"`, `"ltr"`.
- Si ya existe de otro año, reutilízalo.

`render.py` rechaza la traducción si le falta o le sobra alguna clave, si una lista tiene otra longitud, si se ha perdido algún hueco o si `week_start`, `clock` o `dir` tienen otro valor. La narrativa se escribe en ese mismo idioma.

## Esquema

```jsonc
{
  "config_version": 1,
  "period": {"start": "2026-01-01", "end": "2026-12-31", "label": "2026"},  // label = nombre de la carpeta de salida
  "identity": {"emails": ["yo@example.com", "123+yo@users.noreply.github.com"], "names": []},
  "sources": {"all_disks": false,   // true = todos los discos locales (ignora depth; se suma a scan/repos)
              "scan": ["C:/Users/yo/Documents/Proyectos"], "depth": 3, "repos": []},
  "enrich": {"enabled": false, "platforms": ["github", "gitlab", "azure"],
             "remote_commits": true},  // GitHub: añade los commits atribuidos en repos que faltan en local
  "outputs": ["card-vertical", "card-horizontal", "card-square", "report-html", "report-md"],
  "theme": "both",            // dark | light | both
  "lang": "es",               // es | en | cualquier otro código con su i18n.<lang>.json
  "privacy": {
    "anonymize_private": true,     // los repos no públicos solo cuentan en los totales; nada propio de ellos sale
    "public_repos": []             // "owner/name" o nombre: se tratan como públicos sin necesidad de API
  },
  "exclude": {
    "repos": [],                    // globs contra nombre, slug, ruta o URL del remoto
    "paths": null,                  // null = references/exclusions.json; una lista lo sustituye
    "extra_paths": []               // se añade a los de por defecto
  },
  "ai_patterns_extra": [],          // misma forma que una herramienta de references/ai-patterns.json
  "show_ai": false,                 // sección y tile de código asistido por IA (y sus historias)
  "display_name": null,             // por defecto, el nombre más usado en tus commits
  "avatar": null,                   // null = foto de GitHub si el enriquecimiento con GitHub está activo;
                                    // ruta o URL https de una imagen (png/jpg/gif/webp, ≤ 2 MiB); false = iniciales
  "workers": null,                  // por defecto, min(8, CPUs)
  "output_dir": "out"
}
```

Los emails que GitHub vincula a tu cuenta (los alias `noreply` y los autores de los commits que te atribuye) se añaden a la identidad automáticamente y se listan en `raw/manifest.json` (`identity_extra_emails`).

Visibilidad de cada repo: `public` si sale de la API (enriquecimiento) o de `public_repos`; `private` si no tiene remoto; `unknown` en el resto de casos. Para anonimizar, `unknown` se trata como privado.

Con `anonymize_private` los repos privados siguen contando en las cifras agregadas (commits, líneas, calendario, horarios, % de fixes o convencionales), pero no aparece nada propio de ellos: ni su nombre, ni sus cifras por repo (en `repos.top` solo hay repos públicos; `repos.private_hidden` dice cuántos se ocultan), ni su código en `languages` (lenguajes y porcentajes salen solo de repos públicos), ni sus commits en `highlights` (primer y último commit, el más grande y la mayor limpieza salen de repos públicos), ni sus palabras en `messages.top_words`, ni sus commits en `messages.shortest/longest`, ni sus ficheros en `files.top`, ni su nombre en `collaboration.shared_repo_people[].repos`.
