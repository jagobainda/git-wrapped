# Comprobación inicial e instalación de `gh`, `glab` y `az`

Antes de la primera pregunta ejecuta `python scripts/collect.py preflight`. No escanea nada y tarda menos de un segundo. Devuelve `os`, `git.installed`, `cli.<github|gitlab|azure>.{installed,authenticated}`, `cli.azure.devops_extension` y los gestores de paquetes disponibles.

## Antes de la primera pregunta: Git y GitHub

1. **Sin Git** (`git.installed = false`): para. Git es la base de todo. Ofrece instalarlo (tabla de abajo) y vuelve a ejecutar `preflight`.
2. **GitHub CLI lista** (`cli.github` con `installed` y `authenticated`): sigue sin decir nada.
3. **Falta `gh`, o está instalada sin sesión iniciada:** avisa antes de la primera pregunta:

   > No tienes instalada (o con la sesión iniciada) la consola de GitHub (`gh`). Puedo seguir solo con Git, pero:
   > - No sabré qué repos son públicos y cuáles privados, así que trataré todos como privados: contarán en los totales, pero no saldrán sus nombres, commits, mensajes ni ficheros (salvo los que me digas a mano).
   > - Faltarán commits: los de repos que no tienes clonados, los hechos desde la web o por automatizaciones que no has traído con `pull`, y en general todo lo que no esté en tus clones.
   > - No habrá PRs, reviews ni issues, ni tu foto de perfil, ni el total de contribuciones de tu perfil de GitHub.
   >
   > ¿Quieres que te ayude a instalarla y a iniciar sesión?

   Pregunta con `AskUserQuestion`: "Instalar la de GitHub (recomendado si usas GitHub)" · "Seguir solo con Git".

No menciones aquí GitLab ni Azure: todavía no sabes si el usuario tiene repos allí.

## Después de buscar los repos: GitLab y Azure DevOps

`collect.py candidates` devuelve también `cli.<plataforma>.repos`, el número de repos encontrados de cada plataforma. Solo si `cli.gitlab.repos` o `cli.azure.repos` es mayor que 0 y su consola no está lista (`installed` y `authenticated`; en Azure, además `devops_extension`), avisa antes de la ronda 2, adaptando el texto a lo que falte:

> Tienes N repos en GitLab (o Azure DevOps). Sus commits ya salen de tus clones; con la consola de GitLab (`glab`) o la de Azure (`az`) añadiría además tus merge requests o PRs, las reviews y, en GitLab, las issues.

Pregunta con `AskUserQuestion` ofreciendo solo lo que falte: "Instalar la de GitLab" · "Instalar la de Azure" · "Seguir sin ellas". Si no hay repos de esas plataformas, no digas nada.

## Acompañamiento

La respuesta del usuario es su permiso para instalar. Ejecuta tú la instalación y deja el inicio de sesión al usuario: es interactivo y abre el navegador.

| | Windows | macOS | Linux |
|---|---|---|---|
| Git | `winget install --id Git.Git -e --source winget` | `xcode-select --install` o `brew install git` | `sudo apt install git` / `sudo dnf install git` |
| GitHub CLI | `winget install --id GitHub.cli -e --source winget` (o `scoop install gh`) | `brew install gh` | instrucciones oficiales: https://github.com/cli/cli/blob/trunk/docs/install_linux.md |
| GitLab CLI | `winget install --id GLab.GLab -e --source winget` (o `scoop install glab`) | `brew install glab` | instrucciones oficiales: https://gitlab.com/gitlab-org/cli#installation |
| Azure CLI | `winget install --id Microsoft.AzureCLI -e --source winget` | `brew install azure-cli` | instrucciones oficiales: https://learn.microsoft.com/cli/azure/install-azure-cli-linux |

Usa el gestor que aparezca en `package_managers`. Si no hay ninguno, da el enlace oficial y espera a que el usuario confirme que lo ha instalado. `winget` puede pedir permisos de administrador en una ventana aparte: avisa antes.

Después:
1. **Inicio de sesión (lo hace el usuario):** pídele que ejecute `gh auth login --web -h github.com -p https`, `glab auth login` o `az login`, en una terminal aparte o en este chat con `!` delante. `gh` y `az` abren el navegador, y `gh` enseña antes un código de un solo uso que hay que pegar en la web. `glab` pregunta la instancia (`gitlab.com` u otra propia) y si entrar por navegador o con un token. Los permisos por defecto bastan: solo se hacen lecturas.
2. **Solo Azure:** `az extension add --name azure-devops` (esto sí puedes ejecutarlo tú), porque `az repos` vive en esa extensión.
3. Vuelve a ejecutar `preflight` (o `candidates`, si ya se buscaron los repos) para confirmarlo. En Windows, una terminal abierta antes de la instalación no ve el programa nuevo; los scripts lo buscan también en su ruta de instalación por defecto, pero si el usuario va a escribir el comando a mano, puede que tenga que abrir una terminal nueva.

Si algo falla o el usuario prefiere no instalar, sigue sin esa consola: la skill funciona igual, con las limitaciones del aviso.
