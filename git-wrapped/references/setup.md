# Comprobación inicial e instalación de `gh` / `az`

Antes de la primera pregunta ejecuta `python scripts/collect.py preflight`. No escanea nada y tarda menos de un segundo. Devuelve `os`, `git.installed`, `cli.<github|azure|gitlab>.{installed,authenticated}`, `cli.azure.devops_extension` y los gestores de paquetes disponibles.

## Qué hacer según el resultado

1. **Sin Git** (`git.installed = false`): para. Git es la base de todo. Ofrece instalarlo (tabla de abajo) y vuelve a ejecutar `preflight`.
2. **GitHub CLI y Azure CLI listos** (`installed` y `authenticated`): sigue sin decir nada.
3. **Falta alguna, o está instalada sin sesión iniciada:** avisa antes de la primera pregunta, con este texto adaptado a lo que falte:

   > No tienes instalada (o con la sesión iniciada) la consola de GitHub (`gh`) ni la de Azure (`az`). Puedo seguir solo con Git, pero:
   > - No sabré qué repos son públicos y cuáles privados, así que trataré todos como privados: contarán en los totales, pero no saldrán sus nombres, commits, mensajes ni ficheros (salvo los que me digas a mano).
   > - Faltarán commits: los de repos que no tienes clonados, los hechos desde la web o por automatizaciones que no has traído con `pull`, y en general todo lo que no esté en tus clones.
   > - No habrá PRs, reviews ni issues, ni tu foto de perfil, ni el total de contribuciones de tu perfil de GitHub.
   >
   > ¿Quieres que te ayude a instalarla y a iniciar sesión?

   Pregunta con `AskUserQuestion` ofreciendo solo lo que falte: "Instalar la de GitHub (recomendado si usas GitHub)" · "Instalar la de Azure (solo si usas Azure DevOps)" · "Instalar las dos" · "Seguir solo con Git". Aclara que con `az` solo llegan PRs y reviews de Azure DevOps; los commits de Azure salen siempre de tus clones locales.

## Acompañamiento

La respuesta del usuario es su permiso para instalar. Ejecuta tú la instalación y deja el inicio de sesión al usuario: es interactivo y abre el navegador.

| | Windows | macOS | Linux |
|---|---|---|---|
| Git | `winget install --id Git.Git -e --source winget` | `xcode-select --install` o `brew install git` | `sudo apt install git` / `sudo dnf install git` |
| GitHub CLI | `winget install --id GitHub.cli -e --source winget` (o `scoop install gh`) | `brew install gh` | instrucciones oficiales: https://github.com/cli/cli/blob/trunk/docs/install_linux.md |
| Azure CLI | `winget install --id Microsoft.AzureCLI -e --source winget` | `brew install azure-cli` | instrucciones oficiales: https://learn.microsoft.com/cli/azure/install-azure-cli-linux |

Usa el gestor que aparezca en `package_managers`. Si no hay ninguno, da el enlace oficial y espera a que el usuario confirme que lo ha instalado. `winget` puede pedir permisos de administrador en una ventana aparte: avisa antes.

Después:
1. **Inicio de sesión (lo hace el usuario):** pídele que ejecute `gh auth login --web -h github.com -p https` o `az login`, en una terminal aparte o en este chat con `!` delante. Los dos abren el navegador; `gh` enseña antes un código de un solo uso que hay que pegar en la web. Los permisos por defecto de `gh` bastan: solo se hacen lecturas.
2. **Solo Azure:** `az extension add --name azure-devops` (esto sí puedes ejecutarlo tú), porque `az repos` vive en esa extensión.
3. Vuelve a ejecutar `preflight` para confirmarlo. En Windows, una terminal abierta antes de la instalación no ve el programa nuevo; los scripts lo buscan también en su ruta de instalación por defecto, pero si el usuario va a escribir el comando a mano, puede que tenga que abrir una terminal nueva.

Si algo falla o el usuario prefiere no instalar, sigue solo con Git: la skill funciona igual, con las limitaciones del aviso.
