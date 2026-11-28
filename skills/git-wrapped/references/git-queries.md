# Consultas Git: investigación y decisión (fase 0)

Entorno de medida: Windows 11, Git 2.45.1, Python 3.13, 24 hilos lógicos, SSD.
Cada cifra es la mediana de 3 ejecuciones con caché caliente. Repos medidos:

| Repo | Commits | Pack | Perfil |
|---|---:|---:|---|
| `synthetic-20k` (fast-import, 40 autores, usuario ≈ 10 % con 1 identidad, 15 % con 3) | 20 000 | 22 MiB | grande, equipo |
| `real-L` | 1 857 | 29 MiB | fork de terceros, usuario 0 % |
| `real-M` | 758 | 17 MiB | equipo, usuario 4 % |
| `real-S` | 62 | 185 MiB | personal, usuario 98 %, muchos binarios |
| 55 repos locales del autor | 9 530 (4 899 únicos) | — | mezcla, con clones duplicados |

Los nombres reales se omiten: solo se registraron tiempos y tamaños.

## 1. Una pasada frente a varias llamadas

| Variante (historia completa) | 20k | real-L | real-M | real-S |
|---|---:|---:|---:|---:|
| A. Una pasada `log --numstat` con formato `%x1e/%x1f` | 4 376 ms | 2 832 ms | 795 ms | 879 ms |
| B. Cinco llamadas (`rev-list --count`, `log` meta, `log --numstat`, `shortlog`, `log` trailers) | 4 704 ms | 2 923 ms | 921 ms | 954 ms |
| I. Solo metadatos (sin numstat) | 217 ms | 36 ms | 37 ms | 20 ms |
| H. Metadatos de todos + numstat solo de commits del usuario | 859 ms | 59 ms | 151 ms | 904 ms |

- Una pasada gana a varias llamadas (entre un 3 y un 16 % más rápida), pero la diferencia es pequeña porque **`--numstat` es ~95 % del coste**: hay que leer y comparar blobs.
- Lo que de verdad cambia el tiempo es **no calcular numstat de commits ajenos**. Las métricas de colaboración (con quién compartes repo) necesitan los metadatos de todos los autores, pero ninguna métrica necesita las líneas de los demás.

### `--author` frente a filtrar en el parser

| numstat del usuario | 20k (3 identidades, 3 033 commits) | real-M (32) | real-S (61) |
|---|---:|---:|---:|
| `--author=<email>` (repetido por identidad) | 865 ms | 123 ms | 893 ms |
| `--no-walk=unsorted --stdin` con los hashes elegidos por el parser | 773 ms | 109 ms | 892 ms |

**Decisión: el parser decide la identidad y git recibe los hashes por `--stdin`.** Es igual o más rápido y además:
- evita las regex de `--author` (escapes, coincidencias parciales de nombre) y la duda de si `--author` respeta `.mailmap` según la versión de git;
- permite **no pedir dos veces el mismo commit** cuando aparece en varios clones o forks (ver §5);
- aplica exactamente el mismo filtro de periodo (fecha de autor) que luego usa `build_dataset.py`.

## 2. Opciones evaluadas

| Opción | Coste medido | Decisión |
|---|---|---|
| `--no-merges` | 0 % (20k: −3 %, real-L: 0 %) | **No se usa.** Los merges salen en la pasada 1 (`%P` con más de un padre) y se cuentan aparte. Sin `-m`/`--cc`, git no genera numstat de merges, así que no duplican líneas. |
| `--use-mailmap` (`%aN/%aE`) | 0 % (±1 %) | **Se usa.** Unifica identidades sin coste. También se guardan `%an/%ae` crudos para poder casar con cualquiera de los dos. |
| `--no-renames` frente a `-M` | `-M`: entre 0 y +11 % (real-M 795→883, real-S 879→949) | **`-M` en la pasada 2.** Sin detección, renombrar un fichero de 1 000 líneas cuenta +1000/−1000. Como la pasada 2 solo procesa commits del usuario, el coste extra es mínimo. El parser resuelve `dir/{old => new}/f`. |
| `--since` en git frente a filtrar después | 20k: 4 376 → 637 ms (×6,9); real-L: 2 832 → 298 ms (×9,5) | **Se usa `--since` = inicio − 2 días** (margen de zonas horarias) y el filtro exacto por fecha de autor se hace en el parser. **No se usa `--until`**: filtra por fecha de commit y perdería commits de diciembre rebaseados en enero. Recortar por arriba no ahorra recorrido, porque el recorrido empieza en las puntas. |
| Cuerpo del mensaje (`%B`) | +0–1 % de tiempo, +10–15 % de tamaño | **Se incluye.** Hace falta para firmas de IA que no van en trailers (`🤖 Generated with Claude Code`). |
| Trailers `%(trailers:unfold,separator=%x1d)` | incluido en A | **Se usa** (todos los trailers, no solo `Co-authored-by`), porque los patrones de IA miran varias claves. |
| `--all` frente a `--branches --remotes --tags` | 0 % | **`--branches --remotes --tags` (+ `HEAD` si existe).** `--all` incluye `refs/stash` y `refs/notes`, que serían commits falsos del usuario. |
| commit-graph existente | numstat 4 367 → 4 318 ms (−1 %), metadatos 219 → 218 ms, `rev-list --count` 68 → 16 ms | **Se aprovecha si existe** (git lo usa por defecto) y **nunca se escribe**. No compensa sugerirlo: el cuello de botella es el diff de blobs, no el recorrido. Medido solo en el repo sintético, porque escribir un commit-graph en repos reales está prohibido. |
| `core.bigFileThreshold` | 0 % | No se usa. |
| Excluir binarios y carpetas generadas por pathspec `:(exclude,glob,icase)` | real-S: 925 → 577 ms (−38 %) | **Se usa en la pasada 2.** Los binarios no aportan líneas (`-\t-`), pero git descomprime el blob para detectarlo. Las exclusiones del usuario se aplican también en el parser, así que el resultado es el mismo con o sin pathspec. |

## 3. Comandos finales

Opciones globales en todas las llamadas:
`git -C <repo> -c core.quotepath=false -c log.showSignature=false -c color.ui=never --no-pager`
y entorno `GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 GIT_PAGER=cat LANG=C`, con stdin cerrado (salvo en la pasada 2).

**Pasada 1, metadatos de todos los autores (una por repo):**
```
git log --branches --remotes --tags [HEAD] --since=<inicio-2d> --use-mailmap --date=iso-strict \
  --pretty=format:%x1e%H%x1f%P%x1f%aN%x1f%aE%x1f%an%x1f%ae%x1f%aI%x1f%cI%x1f%(trailers:unfold,separator=%x1d)%x1f%B
```
Registro = `\x1e` … ; campos = `\x1f`; trailers = `\x1d`. `%B` va al final porque es el único campo multilínea.

**Pasada 2, numstat solo de commits propios no-merge, ya deduplicados:**
```
git log --no-walk=unsorted --stdin -M --numstat --no-textconv --no-ext-diff --format=%x1e%H \
  -- . ':(exclude,glob,icase)**/node_modules/**' ':(exclude,glob,icase)**/*.png' …
```
Los hashes se escriben por stdin desde un hilo aparte para evitar el bloqueo entre stdin y stdout.

**Descubrimiento e identidad:**
`rev-parse --path-format=absolute --show-toplevel --git-common-dir` (deduplica worktrees),
`config --get remote.origin.url` / `config --get-regexp ^remote\..*\.url$` (plataforma),
`config --get user.email`, `shortlog -sne --branches --remotes --tags --since=…` (candidatos).

## 4. Streaming y memoria

`subprocess.Popen` con lectura por bloques de 64 KiB: cada bloque se escribe tal cual en `out/<año>/raw/<repo>.meta.log`, que queda auditable, y a la vez se trocea por `\x1e` para identificar los hashes del usuario. Nunca se carga en memoria la salida completa de un repo. `build_dataset.py` vuelve a leer los `.log` en streaming y solo guarda en memoria los commits del usuario y contadores agregados del resto.

## 5. Deduplicación entre ramas, clones y forks

- **Entre ramas del mismo repo:** `git log` ya emite cada commit una vez aunque sea alcanzable desde varias refs.
- **Entre clones, forks y worktrees:** medido en los 55 repos locales, la suma da 9 530 commits pero solo hay 4 899 hashes únicos (**un 49 % de duplicados**). Hay tres capas de deduplicación:
  1. los worktrees se colapsan por `--git-common-dir` antes de lanzar ningún `log`;
  2. los repos se ordenan de forma determinista (por slug y luego por ruta) y cada hash del usuario se **asigna al primer repo que lo contiene**. La pasada 2 solo pide a cada repo los hashes que le tocaron, así que nunca se calcula numstat dos veces;
  3. `build_dataset.py` aplica la misma regla al leer los metadatos, de modo que commits, días, horas, etc. se cuentan una sola vez. Los commits ajenos también se deduplican por hash en las métricas de colaboración.

## 6. Paralelización

Pool de **hilos** (no procesos): el trabajo pesado lo hace el proceso `git` y el hilo de Python solo lee la tubería, lo que libera el GIL.

| Workers | 55 repos (`--since` 2025, numstat de todos) |
|---:|---:|
| 1 | 10 947 ms |
| 4 | 3 189 ms |
| 8 | 1 991 ms |
| 16 | 1 754 ms |

**Por defecto se usan `min(8, cpu_count)` workers.** A partir de 8 la mejora es marginal (−12 %) y satura el disco en equipos modestos. Se puede cambiar con `workers` en la configuración. Las dos pasadas se paralelizan por separado, porque la pasada 2 depende de la asignación global de hashes.

## 7. Enriquecimiento opcional (solo lectura)

Solo se ejecuta si el usuario lo activa **y** el CLI está autenticado (`gh auth status`, `glab auth status`, `az account show`). Solo se permiten consultas: `gh api graphql` (se rechaza cualquier texto con `mutation`) y GETs.

### GitHub: `gh api graphql`

Una sola query por página (validada: **coste 1 punto** de 5 000/h, ~0,7 s):
```graphql
query($login:String!,$from:DateTime!,$to:DateTime!,$prCursor:String,$rvCursor:String,$isCursor:String){
  rateLimit{cost remaining}
  user(login:$login){ contributionsCollection(from:$from,to:$to){
    totalCommitContributions totalPullRequestContributions totalPullRequestReviewContributions
    totalIssueContributions totalRepositoryContributions restrictedContributionsCount
    contributionCalendar{totalContributions weeks{contributionDays{date contributionCount contributionLevel}}}
    pullRequestContributions(first:100,after:$prCursor){pageInfo{hasNextPage endCursor}
      nodes{pullRequest{number title createdAt mergedAt state repository{nameWithOwner isPrivate}}}}
    pullRequestReviewContributions(first:100,after:$rvCursor){pageInfo{hasNextPage endCursor}
      nodes{occurredAt pullRequestReview{state} repository{nameWithOwner isPrivate}}}
    issueContributions(first:100,after:$isCursor){pageInfo{hasNextPage endCursor}
      nodes{issue{createdAt closedAt state repository{nameWithOwner isPrivate}}}}
}}}
```
- `contributionCalendar` da el total del perfil y las contribuciones de cada día: es el mapa de actividad de las tarjetas cuando hay GitHub.
- `contributionsCollection` admite **un año como máximo** entre `from` y `to`. Para rangos más largos se trocea.
- Paginación: las tres conexiones avanzan con su propio cursor. Cuando una se agota, su cursor deja de cambiar y la query se repite hasta que las tres tienen `hasNextPage=false`. Cada página cuesta 1 punto.
- La visibilidad de los repos (`isPrivate`) se consulta en una sola query con alias (`r0: repository(owner:…,name:…){isPrivate}`), en lotes de 50.
- Tiempo hasta merge = `mergedAt − createdAt` de las PRs mergeadas. Se guardan la media y la mediana.

### GitHub: fotos de los colaboradores

Para los co-autores y las personas que comparten repos contigo (los 40 con más commits en el periodo, sin bots), en una query con alias:
- Email `[<id>+]<login>@users.noreply.github.com`: `user(login:…){login avatarUrl(size:64)}`.
- Cualquier otro email, si la persona tiene un commit en un repo de GitHub: `repository(…){object(oid:…){...on Commit{authors(first:10){nodes{email user{login avatarUrl(size:64)}}}}}}`. `authors` aplica la misma atribución que GitHub e incluye los co-autores, así que para un co-autor basta con tu propio commit.

Las fotos se descargan solo de `avatars.githubusercontent.com` a `raw/avatars/<login>.<ext>`; el mapa email → `{login, avatar_url, avatar_file}` queda en `raw/people.json`. Quien no se resuelve se queda con su identicon.

### GitHub: commits que faltan en local

Medido en un caso real: 634 commits en los repos locales frente a 1 383 contribuciones en el perfil. La diferencia no está en Git: son repos que no estaban clonados (privados incluidos), commits hechos en la web o por automatizaciones y no traídos con `pull`, y contribuciones que no son commits (PRs, reviews, issues). `contributionsCollection` no sirve para recuperarlos: los commits de repos privados salen como `restrictedContributionsCount`, sin desglose, incluso con el token del propio usuario.

Lo que sí funciona, siempre en lectura:
1. `viewer{id login name avatarUrl}` y la lista de repos legibles (`viewer.repositories` con las tres afiliaciones, ordenados por `PUSHED_AT`, y `repositoriesContributedTo`), parando en el primero con `pushedAt` anterior al periodo.
2. `repository{defaultBranchRef{target{...on Commit{history(since,until,author:{id})}}}}`, 25 repos por query con alias y 100 commits por página. `author:{id}` usa la misma atribución que GitHub (cualquier email verificado de la cuenta). Coste: 1 punto por query.
3. Solo para los hashes que ningún checkout local tiene (y que no son merges): `gh api repos/<o>/<r>/commits/<sha> --paginate` (GET), que da cada fichero con sus líneas. Así se aplican las mismas exclusiones y la misma detección de lenguajes.

Se escribe todo en `raw/gh-<owner>-<repo>.meta.log` / `.numstat.log` con el formato de `git log`, como un checkout más cuya ruta (`~github/…`) se ordena después de cualquier ruta local: si el repo está clonado, el clon local conserva la prioridad. Limitaciones: solo la rama por defecto (lo mismo que cuenta GitHub), sin detección de renombrados y con la zona horaria del equipo, porque la API devuelve las fechas en UTC. En el caso medido: 44 repos listados, 556 commits añadidos y unas 520 llamadas en total (≈ 75 s con 8 workers).

### GitLab: `glab api` (REST, GET)
```
glab api user
glab api "merge_requests?scope=created_by_me&state=all&created_after=…&created_before=…&per_page=100" --paginate
glab api "merge_requests?reviewer_username=<u>&state=all&updated_after=…&per_page=100" --paginate
glab api "issues?scope=created_by_me&created_after=…&created_before=…&per_page=100" --paginate
```
Límite en gitlab.com: unas 2 000 peticiones/min autenticado. `--paginate` sigue las cabeceras `Link`. No había un CLI instalado en el entorno de medida, así que **no se ha validado en vivo**.

### Azure DevOps: `az repos`
```
az account show
az repos pr list --org https://dev.azure.com/<org> --project <p> --creator <me> --status all --top 1000 -o json
az repos pr list --org … --project … --reviewer <me> --status all --top 1000 -o json
```
Organización y proyecto se sacan de las URLs de remoto `dev.azure.com/<org>/<project>/_git/<repo>`. Paginación con `--skip`. Límite basado en TSTU (unos 200 por usuario cada 5 min). **No validado en vivo.**

## 8. Errores conocidos y cómo se tratan

- `detected dubious ownership`: el repo se omite con aviso. **Nunca** se añade `safe.directory`, porque eso escribe configuración.
- Repos vacíos o `HEAD` sin nacer: antes se comprueba `rev-parse -q --verify HEAD`.
- `shortlog` sin revisiones lee de stdin: por eso stdin siempre se cierra (`DEVNULL`).
- Relojes desajustados: `--since` corta el recorrido con un margen de 5 commits (heurística interna de git). Commits con fecha de commit muy anterior a su fecha de autor podrían perderse. Es raro y está documentado.
