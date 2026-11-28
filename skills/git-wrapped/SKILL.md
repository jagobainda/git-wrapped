---
name: git-wrapped
description: Genera un "Wrapped" anual (o de un rango de fechas) de la actividad de un desarrollador a partir de sus repositorios Git locales y, si lo autoriza, de los commits que GitHub le atribuye en repos no clonados, con estética GitHub. Produce tarjetas PNG para redes sociales (1080×1920, 1200×630, 1080×1080), un informe HTML autocontenido y un informe Markdown listo para README. Usar cuando se pida un "wrapped", resumen del año en código, estadísticas anuales de commits, "mi año en GitHub/GitLab" o tarjetas para compartir la actividad de programación, también en inglés u otro idioma ("GitHub wrapped", "git wrapped", "my year in code", "coding year in review", "yearly commit stats").
---

# git-wrapped

Calcula métricas de forma determinista con scripts de Python (sin dependencias) y rellena plantillas fijas. **Tu único trabajo creativo es escribir `narrative.json`.** Nunca generes HTML ni CSS a mano ni recalcules métricas: si falta algo, cambia los scripts o las plantillas.

## Reglas no negociables

- **Git solo en lectura.** Los scripts validan cada comando contra una lista blanca (`scripts/common.py`). Tú tampoco ejecutes en los repos del usuario comandos que escriban: nada de `commit`, `checkout`, `fetch`, `gc`, `config` sin `--get`, `safe.directory`…
- **Ni una cifra inventada.** Todo número de la narrativa se escribe como placeholder (`{totals.commits}`) y cada bloque lista sus `refs`. `render.py` lo valida.
- **Privacidad.** No publiques ni subas las salidas: son ficheros locales en `out/<periodo>/`. Con `privacy.anonymize_private`, de los repos no públicos solo llegan al dataset las cifras agregadas: ni su nombre, ni sus estadísticas por repo, ni sus commits, palabras o ficheros. No los busques en `raw/` para la narrativa.

## Flujo

Los scripts están en `scripts/` de esta skill. Ejecútalos desde la carpeta donde vive (o vivirá) `wrapped.config.json`.

0. **Comprobación inicial.** Antes de cualquier pregunta, ejecuta `python scripts/collect.py preflight` y sigue [references/setup.md](references/setup.md): sin Git no se puede seguir; si falta la consola de GitHub (o no tiene la sesión iniciada), avisa de lo que se pierde y ofrece instalarla y acompañar el inicio de sesión. Las de GitLab y Azure solo se ofrecen después, si aparecen repos de esas plataformas.
1. **Configuración.** Si existe `wrapped.config.json`, enséñaselo en una línea y pregunta si reutilizarlo (en ese caso salta al paso 2). Si no, haz las preguntas de [references/config.md](references/config.md) con `AskUserQuestion` (en tres rondas de hasta 4 preguntas; si no hay herramienta de preguntas, en texto y agrupadas):
   - Ronda 1: periodo, origen de los repos (todos los discos o una carpeta concreta), salidas (multiselección) e idioma (primero el idioma en que te escribe el usuario, luego inglés y luego otro idioma a elegir).
   - Entre rondas ejecuta `python scripts/collect.py candidates --all-disks --since <inicio>` o `candidates --scan <dir> [--scan <dir2>] --since <inicio>`, que devuelve repos encontrados, identidades candidatas y el estado de los CLIs. Si hay repos de GitLab o Azure DevOps y su consola no está lista, ofrécela aquí ([setup.md](references/setup.md#después-de-buscar-los-repos-gitlab-y-azure-devops)).
   - Ronda 2: identidad (multiselección con los candidatos y el `git config user.email`), enriquecimiento (solo si su CLI está autenticado), privacidad y exclusiones, y si mostrar la sección de IA (primera opción: no).
   - Ronda 3: tema (oscuro y claro, solo oscuro o solo claro).
   Escribe `wrapped.config.json` siguiendo el esquema de `references/config.md`. Si el idioma no es `es` ni `en`, escribe también `i18n.<lang>.json` con los textos de las plantillas traducidos (ver [Otros idiomas](references/config.md#otros-idiomas)).
2. **Extracción.** `python scripts/collect.py run --config wrapped.config.json` escribe `out/<periodo>/raw/` (salida cruda auditable y `commands.jsonl`). Con el enriquecimiento de GitHub activo añade además los commits que GitHub te atribuye en repos que no tienes clonados (o no actualizados), tu avatar, la foto de tus colaboradores y el total de contribuciones del perfil.
3. **Dataset.** `python scripts/build_dataset.py --config wrapped.config.json` genera `out/<periodo>/dataset.json` (esquema en [references/dataset-schema.md](references/dataset-schema.md)). Si existe el dataset del año anterior, añade la comparativa automáticamente. Si `warnings` incluye `looks automated: …` (repos donde casi todos los commits tienen el mismo mensaje, como `bump: 78`), pregunta al usuario si excluirlos; si dice que sí, añádelos a `exclude.repos` y repite los pasos 2 y 3.
4. **Narrativa.** Lee `dataset.json`, empezando por `insights`, que ordena lo que más se sale de lo normal. Opcionalmente, parte de `python scripts/render.py --config wrapped.config.json --skeleton`. Escribe `out/<periodo>/narrative.json` siguiendo [references/narrative.md](references/narrative.md): de 5 a 7 historias, con tono cercano y con humor, y todas las cifras como placeholders. Si `ai.enabled` es `false`, no menciones la IA en ningún bloque. Si `contributions.available` es `true`, el hilo conductor son las contribuciones totales (PRs, reviews e issues además de commits), no solo los commits.
5. **Validar.** `python scripts/render.py --config wrapped.config.json --check`. Corrige todos los errores y, salvo motivo, también los avisos.
6. **Render.** `python scripts/render.py --config wrapped.config.json`. Exporta PNG con Chrome, Edge o Chromium headless, o con Playwright si ya está instalado. Si no hay navegador, deja los HTML listos para capturar.
7. **Entrega.** Enseña las rutas generadas, abre o describe una tarjeta y resume en 3–4 líneas lo más llamativo, usando las cifras del dataset.

## Referencias

- [references/setup.md](references/setup.md): comprobación inicial e instalación guiada de `gh`, `glab` y `az`.
- [references/config.md](references/config.md): preguntas y esquema de `wrapped.config.json`.
- [references/git-queries.md](references/git-queries.md): por qué se consulta Git así (mediciones de la fase 0).
- [references/dataset-schema.md](references/dataset-schema.md): campos de `dataset.json` (`schema_version` 2.0.0).
- [references/narrative.md](references/narrative.md): formato y guía de estilo de `narrative.json`.
- [references/templates.md](references/templates.md): placeholders de las plantillas, para mantenerlas.
- `references/languages.json`, `references/ai-patterns.json`, `references/exclusions.json`, `references/stopwords.json`: tablas editables.
- Tests: `python -m unittest discover -s scripts/tests -v`. Usan solo repos sintéticos en una carpeta temporal.
