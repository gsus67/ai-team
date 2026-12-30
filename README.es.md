# AI Team

[English](README.md)

Panel para la barra del escritorio que hace trabajar como un equipo a los agentes de IA que elijas. Configura las herramientas que ya usas y no añade ningún agente, orquestador ni motor de memoria propio.

- **Agentes:** Claude Code, Codex, Codex-2, Pi, Muse Code y Antigravity, con sus propias CLI, sesiones y permisos.
- **Equipo:** asigna modelo y esfuerzo a Planificar, Programar, Revisar y Tareas sencillas, con alternativas permitidas si un modelo no responde.
- **Calidad:** Superpowers como método de trabajo.
- **Memoria compartida:** ECC Memory Vault, local y de código abierto, con una memoria por proyecto.
- **Tokens y seguridad:** un catálogo de herramientas locales que los agentes usan antes de la inferencia.
- **Diseño:** tres skills de interfaz web, apagada por defecto y disponible en Claude, Codex y Pi (no en Muse ni Antigravity): `frontend-design` de `anthropics/skills` (Apache-2.0), Impeccable de `pbakaus/impeccable` (Apache-2.0) y las reglas de interfaz web de `vercel-labs/web-interface-guidelines` (MIT). Descarga versiones fijas solo al activarla (necesita `git` y red); desactivar retira la conexión y conserva los archivos. Al usarse, Impeccable descarga su propio motor desde sus publicaciones con suma comprobada, pregunta por la telemetría y busca actualizaciones. AI Team no conecta hooks, aunque Impeccable trae un comando que los instalaría si se lo pides; la instrucción de arranque pide no compartir datos de uso aunque Impeccable pregunte.
- **Mantenimiento:** actualizaciones, copias de la memoria, exportación y restauración desde el panel.

## Requisitos

Omarchy shell, Python 3 y mise. Al activar la memoria se reutiliza Node o se prepara con mise. El inicio de sesión OAuth de Nous necesita `secret-tool` y el llavero desbloqueado.

Las instalaciones y actualizaciones con mise de las CLI de agentes y de las utilidades auxiliares conservan tu `MISE_MINIMUM_RELEASE_AGE` (protección de la cadena de suministro). Si te bloquea una versión recién publicada, desactívalo de forma explícita solo para esa ejecución con `AI_TEAM_ALLOW_FRESH_RELEASES=1`; AI Team entonces pone `MISE_MINIMUM_RELEASE_AGE=0` únicamente en sus propias llamadas a mise.

## Instalación

```sh
omarchy plugin add https://github.com/gsus67/omarchy-ai-team.git --enable
```

Para actualizar, usa `omarchy plugin update gsus67.ai-team`. Después, el plugin reinicia el shell de Omarchy una vez para no quedarse con código viejo; tus ventanas siguen abiertas.

Para quitarlo, usa `omarchy plugin remove gsus67.ai-team`. Antes, desactiva cada objetivo en el panel para retirar lo que configuró.

### Swayshell

Genera la carpeta del módulo e instálalo con `swayshellctl`:

```sh
python3 tools/swayshell_module.py build --out /tmp/ai-team
swayshellctl module install /tmp/ai-team --enable --yes
```

## Instalación independiente (sin escritorio)

En Fedora, Debian, Ubuntu o WSL2 no necesitas Omarchy ni Swayshell: clona el repositorio y usa la CLI y la interfaz web local. Requiere Python 3.11+ (Node y mise solo al activar la memoria; mise también si quieres que AI Team instale las CLI de los agentes, si no instálalas con su método oficial, y para instalar o actualizar las utilidades del catálogo) y un navegador moderno para la interfaz web (Internet Explorer 11 no es compatible: la interfaz usa ES6).

```sh
git clone https://github.com/gsus67/omarchy-ai-team.git
cd omarchy-ai-team
bin/ai-team setup        # asistente por terminal, abajo
bin/ai-team web open     # interfaz web local, abajo
```

Opcional: enlaza `bin/ai-team` en un directorio de tu `PATH`. Sin Omarchy ni Swayshell no hay panel ni «abrir terminal»; la CLI, la memoria, las copias y la interfaz web siguen funcionando. Excepción: en WSL2, **Abrir** en la interfaz web sí abre una terminal de Windows mediante `cmd.exe`/`wsl.exe` (**no verificado** en Windows real). `make check-core` ejecuta el validador (se omite sin `omarchy`) y los tests, sin lint QML ni smoke Wayland.

## Configuración por terminal (sin panel)

En Linux sin barra compatible, puedes configurar AI Team desde la terminal sin añadir ningún otro agente ni servicio:

```sh
python3 backend/harness.py setup
```

En una terminal interactiva, pulsar Enter conserva el valor actual; antes de escribir, el asistente muestra los comandos exactos de `backend/harness.py` y pide confirmación. En modo no interactivo, pasa flags con `--dry-run` para simular o `--yes` para aplicar (añade `--json` para salida estructurada):

```sh
python3 backend/harness.py setup --agents claude,codex --default claude \
  --goals superpowers,memory,team,local-tools,design --usage-guard 90 --dry-run
```

Flags disponibles: `--agents`, `--default`, `--goals`, `--team recommended|keep`, `--role papel=agente:modelo[:esfuerzo]`, `--github-flow on|off`, `--second-coder on|off`, `--usage-guard 90|off`, `--language system|es|en`, `--launcher-menu on|off` (solo con panel detectado), `--dry-run`, `--json` y `--yes`.

El asistente solo informa de CLI o perfiles ausentes; no instala CLI ni crea cuentas. Inicia sesión con cada CLI o con `python3 backend/harness.py authenticate-profile <id>`, y ajusta copias o contexto avanzado con `memory-configure` y `context-set`. Los cambios se cargan en sesiones nuevas.

## Interfaz web local (opcional)

```sh
bin/ai-team web start     # imprime la dirección local y un código de acceso de un solo uso
bin/ai-team web status
bin/ai-team web open      # además abre el navegador predeterminado
bin/ai-team web stop      # revoca todas las sesiones; no queda ningún proceso
```

Apagada por defecto y sin servicio residente: `start` lanza un único proceso que escucha solo en `127.0.0.1`, en un puerto libre, y se cierra tras 30 minutos sin uso (o si el código caduca sin usarse). El código se muestra una vez en la terminal y viaja por la entrada estándar del proceso hijo, nunca por argv, URL ni registros; sirve una vez, admite 5 intentos y dura 10 minutos. La sesión es aleatoria, vive en memoria, va en una cookie `HttpOnly; SameSite=Strict` y cada POST con sesión lleva un token CSRF (`/api/login` aún no tiene sesión y exige Host, Origin y el código de un solo uso). Host y Origin se comprueban contra una lista exacta, no hay CORS y la página lleva una CSP estricta (sin código en línea, sin CDN, sin telemetría). Es un cliente fino de `harness.py`: cada cambio lo escriben los mismos subcomandos que usan la CLI y el panel, así que los tres muestran el mismo estado. Muestra la sesión de cada agente y puede iniciar la de Codex con su flujo de dispositivo (apruebas en tu propio navegador; a la página solo llegan el enlace y el código de un uso, en memoria y para la sesión que lo pidió); en los demás agentes muestra el comando que ejecutar en tu terminal. La única terminal que abre es la de **Abrir** en un agente instalado y seleccionado; no acepta rutas libres ni cambia el destino de las copias; restaurar exige el token de la vista previa y una confirmación explícita. Sin sudo ni cambios de cortafuegos.

## Windows (WSL2)

La forma más fácil de usar `ai-team web` en Windows es WSL2 más el lanzador [`windows/ai-team-web.cmd`](windows/ai-team-web.cmd): **haz doble clic** y hace el resto. No hay Python nativo de Windows: el backend necesita Linux (`fcntl`). Internet Explorer 11 no es compatible (la interfaz usa ES6).

### Instalar desde cero

1. Descarga el [ZIP del repositorio](https://github.com/gsus67/omarchy-ai-team/archive/refs/heads/main.zip), extráelo y quédate con `windows\ai-team-web.cmd`.
2. Haz doble clic (si Windows avisa de que es un archivo descargado, tienes que permitirlo). Si falta WSL, pregunta si instalar WSL con Ubuntu 24.04: responde `S` y acepta el aviso de administrador de Windows. Reinicia Windows si lo pide, abre Ubuntu una vez y crea tu usuario de Linux (no root).
3. Vuelve a hacer doble clic.

Este recorrido desde cero **no está verificado** todavía.

Requisitos (una sola vez):

1. Windows 10 versión 2004 (build 19041) o posterior, o Windows 11, con WSL2 y una distro. En PowerShell **como administrador**: `wsl --install` (Ubuntu por defecto), reinicia Windows, abre Ubuntu una vez y crea tu usuario de Linux. El lanzador se ofrece a ejecutar `wsl --install -d Ubuntu-24.04`, solo si respondes `S` (Windows pide entonces permiso de administrador). El usuario predeterminado de la distro no debe ser root: si lo es, el lanzador avisa y termina con el código 3 sin instalar nada (configura un usuario normal, por ejemplo con una línea `default=` bajo `[user]` en `/etc/wsl.conf`, y luego `wsl --shutdown`).
2. `python3` 3.11 o posterior y `curl` dentro de la distro. Ubuntu 24.04 trae Python 3.12; Ubuntu 22.04 trae 3.10 y no basta, y `apt install python3` no lo arregla (compruébalo con `python3 --version`): usa Ubuntu 24.04 (el lanzador ofrece `wsl --install -d Ubuntu-24.04` y lo ejecuta si respondes `S`; después ponla como predeterminada con `wsl --set-default Ubuntu-24.04` o pásala como argumento) o instala tú Python 3.11+. Si falta `curl`, el lanzador muestra el comando exacto `sudo apt ...`: ejecútalo tú en Ubuntu; el lanzador nunca ejecuta `sudo`.
3. Microsoft Edge (incluido en Windows 10/11) o Google Chrome.

Obtén `ai-team-web.cmd` con **Code → Download ZIP** en la página de GitHub del repositorio (no la vista «raw» ni copiando y pegando su texto: debe conservar sus saltos de línea CRLF, que `.gitattributes` pide para `*.cmd`; que el ZIP de GitHub los conserve **no está verificado**), extráelo, pon `windows\ai-team-web.cmd` en cualquier carpeta o en el Escritorio y haz doble clic. El lanzador:

- comprueba que existen `wsl.exe` y una distro; si no, explica qué hacer y, salvo con `stop` o si falta `wsl.exe`, ofrece instalar WSL con Ubuntu 24.04;
- en cada inicio, si `~/.local/share/ai-team` es una instalación del tarball (sin carpeta `.git` y que no sea un enlace), la actualiza desde `main` antes de arrancar el servidor; si falla la descarga o la sustitución (por ejemplo, sin conexión), avisa y sigue con la versión instalada;
- si `ai-team` no está en el `PATH` dentro de WSL, lo instala sin root: descarga con `curl` el tarball de la rama `main` de este repositorio (sin git, así que el repositorio debe ser público; esperas máximas de 15 s para conectar y 300 s en total; sin checksum, solo TLS) a una carpeta temporal y lo mueve a `~/.local/share/ai-team`, y un enlace simbólico `~/.local/bin/ai-team`;
- arranca el servidor con `ai-team web start`, no con `web open` (que usaría el navegador predeterminado de Windows, posiblemente Internet Explorer 11). Si ya había un servidor en marcha, lo reinicia, porque el código de un solo uso solo se muestra al arrancar;
- abre la interfaz como **ventana de aplicación**: `msedge.exe --app=<dirección>`, o `chrome.exe --app=<dirección>` si falta Edge (se busca en `Program Files`, `Program Files (x86)` y `%LOCALAPPDATA%\Google\Chrome\Application`), o el navegador predeterminado como último recurso (avisando de que Internet Explorer 11 no funciona). Siempre usa su propio perfil de navegador, una carpeta por navegador (`--user-data-dir=%LOCALAPPDATA%\ai-team-web\msedge` o `...\chrome`, creada en el primer uso), así la ventana se abre aunque Edge ya esté en marcha y no se usan tu perfil ni tus cookies;
- muestra el código de un solo uso en la consola y lo **copia al portapapeles** (`clip.exe`, ejecutado desde WSL para que el código no aparezca en ninguna línea de comandos de Windows): pégalo (Ctrl+V) en la página de acceso; si la copia falla lo indica y lo escribes tú. El código funciona una vez, tiene 5 intentos y dura 10 minutos; nunca va en la URL, en un archivo ni en un registro. Se queda en el portapapeles hasta que algo lo sobrescriba (solo vale para un inicio de sesión y 10 minutos, pero no lo pegues en otro sitio). Si nadie inicia sesión en 10 minutos (el código caduca) el servidor se cierra solo: vuelve a ejecutar el lanzador;
- se queda abierto y ofrece parar el servidor (pulsa Intro). Si solo cierras la consola, el servidor sigue en marcha y se cierra solo tras 30 minutos sin uso. Páralo después con `ai-team-web.cmd stop`.

Pasa el nombre de una distro como argumento (`ai-team-web.cmd Ubuntu-24.04`, `ai-team-web.cmd stop Ubuntu-24.04`) o ninguno para la distro predeterminada. Nunca se eleva solo, nunca usa `sudo` y no edita el Firewall de Windows ni `.wslconfig`. El único paso que el lanzador pide como administrador es `wsl --install -d Ubuntu-24.04` cuando WSL no responde, tras responder `S` y mediante el aviso de Windows; si el otro (el mismo comando, ofrecido por un Python antiguo) falla por permisos, ejecútalo tú en PowerShell como administrador. Si aceptas la UAC con credenciales de otro administrador, Ubuntu puede quedar registrado en esa otra cuenta. Aparte de lo que instale ese comando, lo único que crea es la instalación en WSL (si falta, o su actualización) y las carpetas de perfil del navegador indicadas.

Una instalación del tarball **se actualiza sola** al abrir el lanzador (tus datos y ajustes están en otro sitio; lo que edites dentro de `~/.local/share/ai-team` se sobrescribe). Un clon git o un enlace no se tocan: actualízalos tú. El propio lanzador (`.cmd`) no se actualiza así: descárgalo de nuevo. Esta actualización automática **no está verificada** en Windows real.

Alternativa manual, sin el lanzador: dentro de la distro, en tu home de Linux (no bajo `/mnt/c`), clona como en [Instalación independiente](#instalación-independiente-sin-escritorio), enlaza `bin/ai-team` en `~/.local/bin` (`mkdir -p ~/.local/bin && ln -s "$PWD/omarchy-ai-team/bin/ai-team" ~/.local/bin/ai-team`), ejecuta `ai-team web open`, abre la dirección en un navegador moderno, introduce el código y termina con `ai-team web stop`.

La interfaz web escucha solo en `127.0.0.1` (Windows alcanza el loopback de WSL mediante el reenvío de localhost). WSL2 puede apagar la distro por inactividad (`instanceIdleTimeout`, unos 15 s); el lanzador mantiene abierta su sesión `wsl.exe` mientras la consola espera, lo que pretende mantener viva la distro (no verificado). Si la interfaz web deja de responder, vuelve a ejecutar el lanzador.

**Verificado** en una VM con Windows 10 LTSC 2021 (build 19044), WSL2 y Ubuntu 22.04 con Python 3.11 enlazado: el lanzador instala `ai-team` desde el tarball, arranca el servidor, extrae la dirección y el código, copia el código al portapapeles (`clip.exe`), abre la ventana `msedge --app`, inicia sesión y la interfaz funciona; con Python anterior a 3.11 muestra su mensaje de error y se detiene. En Linux, los fragmentos de bash del lanzador (sintaxis, `shellcheck` y `start`/`stop` con un `ai-team` simulado). Un atajo anterior que solo ejecutaba `ai-team web open` mostró su dirección y su código, y 90 s después de cerrarlo el servidor seguía respondiendo.

**No verificado:** `stop`, el argumento de distro, Chrome (incluida la ruta por usuario en `%LOCALAPPDATA%`), Windows 11, Windows 10 que no sea LTSC, `wsl --install` desde cero, Ubuntu 24.04, la guía desde cero y las dos ofertas de instalación (`choice`, el aviso de administrador, la de Python), una distro cuyo usuario predeterminado sea root (el nuevo rechazo), los avisos por falta de `curl`/WSL, el recurso a Internet Explorer, si `--no-first-run` tiene algún efecto en Edge, si el servidor sobrevive a cerrar la consola durante periodos largos, Firefox y el uso completo de todas las funciones. Los cambios posteriores a la prueba en la VM (rechazo de root, tiempos máximos de `curl`, una carpeta de perfil por navegador, la ruta de Chrome por usuario) solo se comprobaron en Linux (sintaxis y `shellcheck` de los fragmentos; el archivo es ASCII con CRLF). `status` informa siempre `verified: false` en WSL2. Solo detecta e informa, nunca cambia nada: kernel WSL o `WSL_DISTRO_NAME`/`WSL_INTEROP`, systemd activo (`/run/systemd/system`), D-Bus de sesión, llavero (`secret-tool`/`gnome-keyring`), navegador (`wslview`, luego `cmd.exe`, luego `xdg-open`) y datos bajo `/mnt/c`.

- La interfaz web ya puede abrir la IA: **Abrir**, en un agente instalado y seleccionado, inicia una terminal de Windows (deben estar `cmd.exe` y `wsl.exe`) con ese agente en la misma distro. Se abre en la carpeta del servidor web; si está en una unidad de Windows (`/mnt/<letra>`), en tu `$HOME`. En la terminal abierta solo se restauran la carpeta y el `PATH` del servidor, más las variables de perfil que AI Team fija; no las rutas XDG, los proxies ni el resto del entorno. Solo se probó con `cmd.exe`/`wsl.exe` simulados: **no verificado** en Windows real.
- `ai-team web open` abre el navegador de Windows con `wslview` o `cmd.exe` si existen; si no, o si el lanzador falla, imprime la dirección.
- Las copias programadas necesitan systemd (`systemd=true` en `/etc/wsl.conf`); el inicio de sesión de Nous necesita D-Bus y un llavero.

## Plataformas

| Plataforma | Interfaz | Estado |
| --- | --- | --- |
| Fedora + SwayShell | Panel QML nativo (principal) + CLI + web | No verificado aquí |
| Arch + Omarchy | Panel QML nativo + CLI + web | Compatible |
| Fedora / Debian / Ubuntu | Web + CLI | `make check-core` en CI (se omite mientras el repositorio sea privado; aún no consta ejecución en verde) |
| Windows 10/11 + WSL2 | Web + CLI | Windows 10 LTSC 2021 (VM) + Ubuntu 22.04: instalación con el lanzador `.cmd`, inicio de sesión e interfaz desde Edge verificados; Windows 11, Chrome, Ubuntu 24.04 y `stop` no verificados |

## Límites

- Sin orquestador, enrutador ni memoria propia: los agentes conservan sus permisos, modelos y sesiones.
- La web es solo local (`127.0.0.1`), apagada por defecto y se cierra tras 30 minutos sin uso; no acepta rutas libres, solo abre una terminal para ejecutar el agente que elijas y no inicia sesión de cuentas salvo el flujo de dispositivo de Codex.
- Pi no tiene sandbox de sistema ni aprobación por herramienta; AI Team no los simula.
- El CI cubre solo el núcleo; qmllint y el smoke Wayland se ejecutan en local.
- Los cambios se aplican a sesiones nuevas, nunca a las abiertas. Ver [SECURITY.md](SECURITY.md).

## Uso

1. Pulsa el icono de la barra y elige tus agentes. Si hace falta, completa cada sesión en **Ajustes**.
2. Activa los objetivos que quieras. En **Ajustes → Equipo** puedes ajustar los modelos.
3. Abre tu agente desde el panel y habla con naturalidad: "vamos a trabajar en el proyecto X". Carga la memoria de ese proyecto, y varios proyectos en una misma sesión se mantienen separados.

**Antigravity (`agy`)** usa `--mode plan` para Revisar, Tareas sencillas y Planificar, y `--mode accept-edits` para Programar sin sandbox del sistema. En modo plan, `agy` guarda artefactos en su carpeta interna. El panel lee la cuota de la cuenta Google AI Pro con `agy usage`. Inicia sesión desde **Ajustes**.

**Preparar un agente de un paso:** en **Ajustes**, abre el agente y pulsa **Preparar y usar como predeterminado**. En una instalación nueva activa todos los objetivos; si ya tienes preferencias, las conserva. Solo toca ese perfil y nunca cambia tu sesión, tu modelo ni los pagos. Codex-2 debe existir antes: no se crea otra cuenta.

**Reparación al abrir:** cada vez que abres el panel se comprueba lo que marcaste y se repara lo que falte, una sola vez. No instala nada, no consulta proveedores y no toca los perfiles sin marcar. Si falta una dependencia o hay un conflicto, lo dice el agente en **Ajustes** y puedes reintentarlo. Que un agente esté **Listo** significa que su CLI cargó la configuración; no comprueba tu sesión ni que el modelo responda. Para eso está **Comprobar con IA**.

**Equipo nuevo o restaurado:** restaura la copia en **Memoria compartida** antes de elegir agentes; revisar el archivo prepara ECC si hace falta y restaurar no conecta ningún agente. Si tus proyectos cambiaron de carpeta, indica la nueva de cada uno antes de confirmar; sin eso, sus memorias siguen ligadas a la ruta original. `compartido` no depende de ninguna carpeta. Después marca tus agentes.

**Solo Pi:** con Pi y Nous como única CLI, los modelos gratuitos cubren todos los papeles, con Programar y Revisar en modelos distintos si hay más de uno. Activa antes Nous en la página de Pi. **Esos modelos no tienen sandbox ni aprobación por herramienta: pueden cambiar archivos o ejecutar comandos sin preguntar.** Pedir a Revisar que solo lea es una instrucción, no un aislamiento. Trabaja en un worktree y comprueba el diff. Se usan en el orden del catálogo: no hay datos que permitan clasificarlos por calidad.

Las normas comunes van en un proyecto llamado `compartido`. Desde otra carpeta solo se pueden nombrar los repos que estén directamente en `~/Work`.

**Guardar y parar:** al llegar al 90 % del consumo de Claude o Codex, de 5 horas o semanal, se ordena a las sesiones parar y dejar un relevo detallado en la memoria del proyecto. Cambia el límite o desactívalo en **Ajustes → Equipo**. Codex pide aprobarlo una vez con `/hooks`.

**Programar 2:** opcional y apagado por defecto en **Ajustes → Equipo**, añade un segundo programador en paralelo con un worktree Git por escritor y relevo al 95 % de cuota. Ese relevo al 95 % (5 h) o 98 % (semanal) es para los programadores, mientras que el aviso de **Guardar y parar** al 90 % es para la sesión que dirige. El relevo no es automático: lo aplica la sesión que dirige (el Jefe) al ver el aviso, y el plugin no ejecuta nada. La cuota de «Antigravity» es la de `agy usage`, la del propio agy, no la de la app de Gemini, que es otro contador.

Pi con Nous solo ofrece modelos gratuitos. Grok con xAI es de pago y requiere tu consentimiento explícito. Solo los errores de la cuenta pausan Nous para todas las sesiones. Nous no publica un cliente OAuth para terceros, así que ese inicio de sesión usa el de Hermes y podría dejar de funcionar; las API keys de `/login nous` las guarda Pi en texto plano.

## Contexto por lanzamiento

Las aperturas del panel y las recetas de Equipo usan la sección `context` del JSON del plugin (`$XDG_CONFIG_HOME/omarchy-ai-team/settings.json`, por defecto `~/.config/omarchy-ai-team/settings.json`). Se aplica solo a procesos nuevos; nunca escribe ajustes globales de las CLI ni cambia modelo, permisos o sandbox. Las sesiones abiertas conservan su configuración.

```json
{
  "context": {
    "enabled": true,
    "apply": "launch",
    "compact_at_tokens": 150000,
    "compact_floor_tokens": 70000,
    "roles": {"jefe": {"compact_at_tokens": 100000}},
    "dump_state_before": true,
    "chief_brief": "memory_index",
    "worker_report_max_tokens": 800,
    "worker_report_on": ["milestone", "blocked"]
  }
}
```

Todos los números son recomendaciones ajustables. Cada papel (`jefe`, `plan`, `code`, `review`, `simple`) puede ajustar umbral, piso y presupuesto del informe. Una ejecución puede pasar `--context-override '{"compact_at_tokens":180000,"reason":"terminar una frontera de depuración"}'`; la excepción motivada prevalece sobre papel, ajustes y defaults, sin guardarse. `apply=launch` y la separación de configuración global son fijos. Claude admite umbrales nativos de 100000 a 1000000. `enabled=false` conserva argumentos, entorno y salida nativos, incluida la ausencia de filtro de informes; también se admite como excepción motivada. Autenticación queda fuera de la política.

Cada instancia recibe UUID y cwd fijo: los worktrees conservan la identidad de proyecto que ya resuelve ECC. El agente entrega por stdin un JSON explícito con listas `plan`, `decisions`, `files`, `errors`, `pending` y booleanos opcionales `safe_boundary`, `debug` al comando de checkpoint mostrado en sus instrucciones (`python3 backend/context_state.py checkpoint`, o `python3 backend/harness.py context-checkpoint`). ECC guarda el relevo y lo relee para verificarlo; no se extrae estado de conversaciones ni herramientas. El evento PreCompact guarda un puntero al checkpoint de esa instancia. Ausente, inválido, ya usado o fallo de ECC quedan como incompleto/fallo explícito; no se fabrica un resumen ni se garantiza un veto de compactación. `dump_state_before=false` omite ese hook y su garantía de retención. El Jefe recibe un índice ECC de títulos acotados e identificadores del proyecto y `compartido`, sin cuerpos ni extractos, con metadatos tratados como datos no confiables y estado pendiente si falla. Sin proyecto no se consulta otro por defecto.

Claude recibe hooks y prompt por proceso. Los interruptores heredados `DISABLE_AUTO_COMPACT`/`DISABLE_COMPACT` activos detienen la apertura con un error; hay que resolverlos o desactivar la política explícitamente. Codex recibe overrides y hooks SessionStart/PreCompact por proceso, conservando instrucciones de desarrollador existentes y revisión nativa de confianza: hasta aprobar los hooks, instrucciones e índice están pendientes. Una UUID nueva puede requerir nueva aprobación. La configuración global nativa y sus controles pueden impedir la compactación: un parser válido no acredita el valor efectivo en sesión.

Las recetas `python3 backend/context_run.py --agent codex-2 --role review --cwd '<dir>' -- codex exec -s read-only -m '<modelo>' '<encargo>'` usan el mismo resolver y aceptan `--settings` y `--context-override`. No eligen tareas ni modelos. Con política activa consumen salida estructurada nativa y descartan eventos de herramientas y stderr; solo devuelven JSON con `status`, `references`, `tests`, `error`, `pending`. El presupuesto de transporte usa aproximadamente cuatro bytes UTF-8 por token, con un sobre mínimo de 256 bytes: no es un contador de tokens. Los informes extensos se guardan y verifican en ECC y se devuelven por referencia; un rechazo no reenvía su contenido. Los errores fatales estructurados se conservan acotados o por referencia; si la CLI solo escribió stderr, se informa del código de salida y de que stderr fue descartado. No hay copia local de transcripciones.

El piso, las fases seguras, debug, operaciones irreversibles y la regla de que el Jefe solo delegue son cooperativos donde no hay guarda nativa. Los obreros reportan por hito o bloqueo, sin logs crudos. Se permiten excepciones justificadas al umbral; no se promete máximo duro ni detección determinista de fases/tokens. Pi usa una extensión por proceso para compactar según el umbral y comprobar el precompact de ECC, sin cambiar ajustes de Pi. Los tests sintéticos y probes de parser no demuestran confianza de hooks, compactación real ni ventanas efectivas.

### Ajustes de ahorro

Objetivo: menos tokens de entrada acumulados por tarea aceptada, incluidos los leídos de caché. Un prefijo estable puede mejorar el aprovechamiento de caché; por sí solo no reduce lo que se relee. Todas las claves viven en `context`, admiten los mismos overrides por papel y excepciones motivadas, y se aplican en sesiones nuevas.

| Clave | Valor / rango | Tipo |
|---|---|---|
| `task_plan_with_pointers` | `true` | Cooperativo: el encargo lleva objetivo, referencias `archivo:línea`, aceptación y lista «no releer»; se relee si cambian los archivos, aparece un fallo o la evidencia es insuficiente |
| `fresh_worker_per_subtask` | `true` | Receta nativa (`codex exec --ephemeral`, `claude -p --no-session-persistence`; se rechazan `resume`/`fork` y, en Claude, `--resume`/`--continue`/`-c`, mientras `-c clave=valor` de Codex sigue siendo válido); abrir un obrero por subtarea es cooperativo |
| `bounded_reads` / `read_window_lines` | `true` / `120` (1–2000) | Cooperativo: leer por ventanas, no archivos enteros |
| `stable_prompt_prefix` | `true` | El texto del plugin deja la UUID y el comando de checkpoint al final; Claude añade `--system-prompt-snapshot on`; Codex no tiene un control equivalente |
| `measure_task_tokens` | `true` | Contadores nativos de los eventos que el wrapper ya procesa; instantáneas numéricas privadas en `$XDG_STATE_HOME/omarchy-ai-team/context-usage/<uuid>/` |
| `clear_between_tasks_below_floor` | `true` | Cooperativo: sugiere `/clear` tras guardar el relevo; nunca se envía solo |
| `group_related_subtasks` | `true` | Cooperativo: Jefe/Planificar piden agrupar subtareas relacionadas (mismos archivos) en UN obrero y abrir otro solo al cambiar de fase; un obrero nuevo por paso subió ~40 % los tokens nuevos en el A/B piloto |
| `explore_with_simple_role` | `true` | Cooperativo: exploración, lectura y búsquedas van al papel Tareas sencillas, que devuelve solo punteros `archivo:línea`, sin contenido |
| `handoff_on_pause` | `true` | Cooperativo: al terminar un bloque o quedar esperándote, la sesión guarda un relevo estructurado con el checkpoint ECC existente (guardado y releído) |
| `suggest_resume_after_idle` / `idle_cache_ttl_minutes` | `true` / `55` (1–1440) | Hook nativo `UserPromptSubmit` por instancia (misma confianza que los demás hooks); guarda solo la hora del último turno en `$XDG_STATE_HOME/omarchy-ai-team/context-usage/<uuid>/` (0600). Pasado el tiempo inactivo añade UNA línea de contexto sobre la caché fría; recomienda `/clear` + brief solo si existe un relevo ECC guardado, releído e idéntico, y si no, dice que no lo hay y que no conviene limpiar. Nunca bloquea ni limpia; el hook nativo no informa tokens, así que los marca como desconocidos |

Se editan en **Ajustes → Contexto** o con `python3 backend/harness.py context-set <clave> <json> [--role <papel>]` y `context-reset [--role <papel>]` (los enteros de 64 bits viajan como texto decimal). Solo cambia el `settings.json` del plugin; no se toca ningún perfil. Tokens por tarea: `python3 tools/session_usage.py --task-tokens --before before.json --after after.json` (en Codex `input_tokens` ya incluye los cacheados; en Claude se suman entrada nueva, lectura y creación de caché). El coste aparece solo si la CLI lo entrega. El benchmark sintético `python3 tools/context_benchmark.py` es aritmética sobre fixtures inventados y **no** acredita ahorro real; el protocolo A/B real está en `docs/RENDIMIENTO.md` (local).

La CLI que abre el botón principal **Abrir predeterminado** se elige en la fila **Jefe** de **Ajustes → Equipo**; la preferencia guardada no cambia.

## Desarrollo

```sh
make check
```

Ejecuta el validador del plugin, los tests, qmllint y la prueba visual en Wayland, con perfiles temporales y sin inferencia. Las reglas para trabajar en este repo están en [AGENTS.md](AGENTS.md).

## Licencia

[MIT](LICENSE)
