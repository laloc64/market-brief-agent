# Guía de uso

*[English version](USAGE.md)*

market-brief escribe un resumen diario de tasas de funding y open interest de BTC, ETH y SOL, comprueba cada cifra y puede enviártelo por Telegram, Slack o correo. No necesitas editar ningún archivo.

1. [Instalación](#instalación)
2. [Configuración](#configuración)
3. [Probar los canales](#probar-los-canales)
4. [Revisar todo con doctor](#revisar-todo-con-doctor)
5. [Escribir y enviar un reporte](#escribir-y-enviar-un-reporte)
6. [Programarlo cada día](#programarlo-cada-día)
7. [Solución de problemas](#solución-de-problemas)

Todos los comandos se explican con `--help`. El programa y los reportes están en inglés.

## Instalación

Necesitas Python 3.11 o más nuevo y Git. El reporte sale de la base de datos de [funding-scanner](https://github.com/laloc64/funding-scanner), así que instala los dos en carpetas vecinas:

```bash
git clone https://github.com/laloc64/funding-scanner.git
git clone https://github.com/laloc64/market-brief-agent.git
cd market-brief-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ../funding-scanner
pip install -e .
```

Toma al menos una lectura y después [programa funding-scanner](https://github.com/laloc64/funding-scanner#running-on-a-schedule) para que lea cada hora, porque el reporte compara la última lectura con las 24 horas anteriores:

```bash
funding-scanner --db ../funding-scanner/funding.db scan
```

En una terminal nueva, ejecuta otra vez `source .venv/bin/activate` antes de usar `market-brief`, o llámalo por su ruta: `.venv/bin/market-brief`.

## Configuración

```bash
market-brief setup
```

Pregunta cada ajuste. Pulsa Enter para aceptar el valor entre corchetes, o Ctrl+C para salir sin guardar. Los secretos no se ven mientras los escribes o los pegas.

| Pregunta | Qué responder |
| --- | --- |
| Base de datos | La ruta de `funding.db`. Solo se lee, nunca se modifica |
| Clave de la API de Claude | Créala en la [consola de Claude](https://platform.claude.com/docs/en/get-api-key). Sin ella puedes usar `run --offline` |
| Modelo de Claude | Enter deja el valor por defecto |
| Telegram | Ver abajo |
| Slack | Ver abajo |
| Correo | Ver abajo |

Todos los canales son opcionales y puedes usar varios. Ejecuta `setup` otra vez para cambiar algo. Si respondes `n` a un canal, se borran sus ajustes guardados.

**Telegram.** Crea un bot con [@BotFather](https://t.me/BotFather) y copia su token. Envía cualquier mensaje a tu bot, abre `https://api.telegram.org/bot<TOKEN>/getUpdates` en una ventana privada del navegador y copia el número de `"chat":{"id":...}`.

**Slack.** Crea un [incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks) para el canal que quieras y copia su URL. Debe empezar con `https://hooks.slack.com/`; cualquier otro dominio se rechaza.

**Correo.** Necesitas el servidor SMTP de tu proveedor, su puerto (587 o 465), tu usuario y una contraseña. Muchos servicios no aceptan tu contraseña normal: crea una contraseña de aplicación. En Gmail, el servidor es `smtp.gmail.com`, el usuario es tu dirección completa y las [contraseñas de aplicación](https://support.google.com/accounts/answer/185833) requieren la verificación en dos pasos. La conexión siempre va cifrada.

### Dónde se guardan los ajustes

En `~/.config/market-brief/config.toml`, o en `market-brief/config.toml` dentro de `XDG_CONFIG_HOME` si usas esa variable. El archivo guarda tus secretos en texto plano y solo tu usuario puede leerlo (permisos 600, en una carpeta con 700). No lo compartas ni lo subas a un repositorio.

Las variables de entorno ganan al archivo; el README tiene [sus nombres](../README.md#configuration). Recuérdalo si un cambio hecho con `setup` parece no tener efecto.

## Probar los canales

```bash
market-brief test
```

Envía un mensaje corto a cada canal configurado. No llama a Claude, así que es gratis.

```text
✓ Telegram: test message sent
✗ Slack: the webhook does not work any more: create another one in Slack
```

## Revisar todo con doctor

```bash
market-brief doctor
```

Revisa los ajustes y sus permisos, la base de datos y su cadena de hashes, la clave de la API y los canales, sin usar la red ni cambiar nada:

```text
✓ Configuration: /home/me/.config/market-brief/config.toml
✓ Permissions: only you can read the file
⚠ Database: /home/me/funding-scanner/funding.db, 4275 readings, the last one 3.20 hours ago
    To fix it: check that funding-scanner is still running: it should read every hour
✓ Hash chain: intact
✓ Claude API key: sk-...WXYZ, from config.toml (not tried: that would use the API)
✓ Model: claude-sonnet-5-6, from config.toml
✓ Telegram: settings complete, from config.toml (`market-brief test` sends a message)

1 warning found.
```

`✗` es un problema y hace que el comando salga con 1. `⚠` es una advertencia: la última lectura tiene más de 2 horas. A partir de 24 horas pasa a ser un problema.

## Escribir y enviar un reporte

```bash
market-brief run --offline     # gratis, con una plantilla
market-brief run               # escrito por Claude, unos $0.04
market-brief run --send        # y enviado a todos los canales configurados
```

El reporte se guarda como `reports/AAAA-MM-DD.md`, con la fecha UTC, en la carpeta donde estés. Con `--send`:

- Un reporte verificado se envía a todos los canales. Si un canal falla, los demás lo reciben igual.
- Telegram no puede mostrar tablas, así que ahí cada fila es una línea, como `BTC · Binance: -0.07% (24h avg 4.80%, range -0.07% to 9.21%)`. Las cifras son las mismas y el archivo guardado no cambia.
- Un reporte con una cifra que no está en los datos nunca se envía. Se guarda como `AAAA-MM-DD.unverified.md` y los canales reciben un aviso corto.
- Si no hay reporte, por ejemplo porque la API no respondió, los canales reciben un aviso corto con el motivo.

## Programarlo cada día

En Linux con systemd:

```bash
market-brief schedule --time 08:10    # hora local, 24 horas
market-brief schedule --status        # próxima ejecución y resultado de la última
market-brief schedule --off           # quitarlo
```

- **Elige unos minutos después de la hora en punto.** funding-scanner lee a la hora en punto, así que a las 08:10 ya está la lectura de las 08:00.
- **Guarda antes todos los ajustes con `setup`.** El timer no ve las variables de tu terminal.
- **Los reportes se guardan en la carpeta donde ejecutas el comando.** Ejecútalo otra vez si mueves el proyecto o su `.venv`.
- **Si el equipo estaba apagado a esa hora,** el reporte se escribe cuando vuelva a estar encendido.
- **Para que corra sin sesión abierta,** y tras un reinicio antes de que entres, activa una vez linger: `loginctl enable-linger`. El comando te avisa si hace falta.

Para ver qué pasó en las últimas ejecuciones:

```bash
journalctl --user -u market-brief.service --since "2 days ago"
```

Sin systemd, usa cron. Ejecuta `crontab -e` y agrega esta línea, con tu propia ruta:

```cron
10 8 * * * cd ~/market-brief-agent && .venv/bin/market-brief run --send
```

## Solución de problemas

Empieza por `market-brief doctor`, que dice cómo arreglar la mayoría de los problemas.

| Mensaje o síntoma | Qué hacer |
| --- | --- |
| `there is no Claude API key` | Ejecuta `market-brief setup`, o usa `run --offline` |
| `the Claude API rejected the API key` | La clave se borró o se copió mal. Crea otra y ejecuta `setup` de nuevo |
| `the Claude API refused the request: check your credits…` | Agrega créditos o sube tu límite de gasto en la consola de Claude |
| `cannot open … for reading` | La ruta de la base de datos es incorrecta. Ejecuta `setup` de nuevo |
| `is not a funding-scanner database` | Elegiste otro archivo. El correcto suele llamarse `funding.db` |
| La última lectura es vieja | funding-scanner se detuvo. Ejecuta su comando `scan` y revisa su programación |
| `Hash chain: broken at row …` | Los datos guardados se cambiaron o se dañaron. No confíes en reportes hechos con ese archivo; restaura una copia o empieza una base nueva |
| `Permissions: other users…` | Ejecuta el comando `chmod` que muestra `doctor` |
| `config.toml is not valid TOML` | Corrige esa línea, o borra el archivo y ejecuta `setup` de nuevo |
| Telegram: `check the chat id` o `cannot write to this chat` | Envía primero un mensaje a tu bot, o agrégalo al grupo. Los ids de grupo son números negativos |
| Slack: `there is no such webhook` | La URL está incompleta. Cópiala otra vez desde Slack |
| Correo: `refused the user or the password` | Usa una contraseña de aplicación en lugar de la normal |
| Correo: `could not be encrypted` o `could not connect` | Prueba el otro puerto: 587 o 465 |
| Recibiste "failed verification" | Claude escribió una cifra que no está en los datos. Abre el archivo `.unverified.md`, o ejecuta otra vez `market-brief run --send` |
| Hoy no llegó nada | Ejecuta `market-brief schedule --status` y mira el registro como se explica arriba. Sin internet tampoco puede salir el aviso |
| Un cambio en `setup` no tiene efecto | Está ganando una variable de entorno. `doctor` muestra de dónde sale cada valor |

Para ver los detalles técnicos de un error, agrega `--debug` a `run`, `test` o `doctor`. Muestra la traza completa solo en tu terminal, con los secretos ocultos. Léela antes de compartirla, porque puede incluir rutas de tu equipo.
