# Changelog

Versions use calendar versioning `YEAR.MONTH.PATCH` (for example `2026.12.0`,
then `2026.12.1` for later fixes in the same month).

## [2026.12.15] - 2026-12-31

### Español

**Añadido**

- Los primeros datos aparecen enseguida: el histórico se importa del más reciente al
  más antiguo y se guarda por partes. Si se interrumpe, sigue donde se quedó en vez de
  empezar de cero.
- Botón **Sincronizar ahora**.
- Sensor **Histórico de consumo**: al día, importando, interrumpido o sin lecturas.
- Consumo de este mes, del mes anterior y media diaria de los últimos 30 días.
- Acción **Volver a leer el histórico** desde una fecha.
- Avisos en Reparaciones si la compañía no responde o si no se puede importar el
  histórico, tras 3 intentos fallidos seguidos.

**Cambiado**

- Al reiniciar Home Assistant se muestran los últimos datos guardados, sin iniciar
  sesión ni esperar a la compañía.
- Si la compañía no responde, los sensores conservan los últimos datos durante 2 días
  en vez de quedar no disponibles.
- Una vez por semana se vuelven a leer los últimos 14 días, por si la compañía ha
  corregido algo.

### English

**Added**

- The first data appears soon: the history is imported from the newest day to the
  oldest and stored by parts. If interrupted, it goes on from there instead of starting
  again.
- **Synchronize now** button.
- **Consumption history** sensor: up to date, importing, interrupted or no readings.
- Consumption of this month, of the previous one and daily average of the last 30 days.
- **Read the history again** action, from a given date.
- Notices in Repairs if the company does not answer or the history cannot be imported,
  after 3 failed attempts in a row.

**Changed**

- After a restart of Home Assistant the last stored data is shown, without logging in
  or waiting for the company.
- If the company does not answer, the sensors keep the last data for 2 days instead of
  becoming unavailable.
- Once a week the last 14 days are read again, in case the company corrected them.

## [2026.12.14] - 2026-12-30

### Español

**Añadido**

- Datos de facturación de la compañía, los mismos que muestra la app: consumo e
  importe estimado sin facturar, fecha de la próxima factura, última factura y si
  está pendiente de pago.
- Consumo del último día completo y de su hora más baja: si nunca llega a cero,
  algo pierde agua todo el tiempo.
- Aviso en Reparaciones si la compañía deja de publicar datos durante 4 días.
- Traducción al catalán/valenciano.
- Preguntas frecuentes en el README y formulario para comunicar problemas.

### English

**Added**

- Billing data of the company, the same that the app shows: unbilled consumption
  and its estimated amount, date of the next invoice, last invoice and whether it
  is pending payment.
- Consumption of the last full day and of its quietest hour: if it never reaches
  zero, something leaks all the time.
- Notice in Repairs if the company stops publishing data for 4 days.
- Catalan/Valencian translation.
- Frequently asked questions in the README and a form to report problems.

## [2026.12.13] - 2026-12-30

### Español

**Corregido**

- Al arrancar Home Assistant, la integración podía esperar hasta 2 minutos a una
  base de datos que no escribe nada hasta terminar el arranque. Eso retrasaba el
  arranque completo, y la reparación de horas de la versión 2026.12.12 se aplazaba
  hasta la siguiente consulta. Ahora no espera a nada durante el arranque.

### English

**Fixed**

- While Home Assistant was starting, the integration could wait up to 2 minutes
  for a database that writes nothing until startup ends. That delayed the whole
  startup, and the repair of hours of version 2026.12.12 was put off until the next
  check. Nothing is waited for during startup now.

## [2026.12.12] - 2026-12-30

### Español

**Corregido**

- La última hora de cada día se quedaba a medias: la compañía la publica antes de
  que termine y no se volvía a leer. Ahora se completa con los datos del día
  siguiente, junto con su coste. Las horas ya guardadas desde que instalaste la
  integración (hasta 60 días) se reparan solas, una vez, al actualizar.
- Esa hora incompleta, a menudo con 0 L, podía impedir el aviso de posible fuga.
  Los avisos ya no la tienen en cuenta.
- Con un contador sin lecturas por horas, se buscaba el histórico completo cada 2
  horas (unas 4.000 consultas al día). Ahora se busca 3 veces como máximo, después
  hay una comprobación diaria y un aviso en Reparaciones lo explica.
- Una importación del histórico que falla se reintenta cada vez más tarde, no en
  cada consulta.

**Cambiado**

- Menos consultas: la integración aprende a qué hora publica los datos tu compañía
  y solo pregunta a esa hora, normalmente 2 o 3 veces al día en vez de 12.

### English

**Fixed**

- The last hour of each day was left half done: the company publishes it before it
  ends, and it was never read again. It is now completed with the data of the next
  day, including its cost. The hours stored since you installed the integration
  (up to 60 days) are repaired once, automatically, after updating.
- That incomplete hour, often 0 L, could prevent the alert of a possible leak. The
  alerts no longer use it.
- With a meter without hourly readings, the whole history was searched every 2
  hours (about 4,000 requests a day). It is now searched 3 times at most, followed
  by a daily check, and a notice in Repairs explains it.
- A history import that fails is retried later each time, not in every check.

**Changed**

- Fewer requests: the integration learns when your company publishes the data and
  only asks around that time, usually 2 or 3 times a day instead of 12.

## [2026.12.11] - 2026-12-26

### Added

- Alerts of possible leaks at any time of the day, continuous high flow, and
  high consumption in 24 hours, 7 days or 30 days compared to the usual in your
  home. Each one can be disabled, and its limits (percentage, litres, hours and
  reference periods) can be changed in Configure.
- Sensors with the difference from the usual consumption (%).
- Blueprint to receive the alerts on your phone.

### Changed

- The sensor with the company's own warning is now called "Company night
  consumption warning". Existing entity IDs do not change.

## [2026.12.10] - 2026-12-23

### Fixed

- The server sometimes answers that it has no data for old days that it returns
  later, and those days were left empty. The missing hours are now asked for
  again every 6 hours, until several checks in a row find nothing new.

## [2026.12.9] - 2026-12-23

### Fixed

- Every town now uses the website of its own company. The generic one was used
  for Aguas de Valencia, Egevasa, Aigües de Catalunya, Sastesa, Aguas de Teruel,
  Campillo de Altobuey and Global Omnium Inversiones, where their customers have
  no account, so the synchronization with the e-mailed code could not work.

### Added

- The app and the website lack different hours of the same history. Both are now
  combined: a new installation fills the gaps of the website with the app, an
  existing history is completed once in the background, and adding the website
  later (Reconfigure) fills the gaps of the app.
- Category and connectivity in the manifest, shown in the Marketplace.
- Weekly tests with the oldest supported and the next Home Assistant versions.

## [2026.12.8] - 2026-12-23

### Fixed

- Some hours had a consumption of -1 L: once a day the website adjusts the
  rounding of its hours. Those hours now take the app's value, and the history
  already imported is corrected automatically, including its cost.
- After an import, the integration could continue before Home Assistant had
  finished writing the hours to its database, and calculate with old data.

## [2026.12.7] - 2026-12-23

### Added

- **One-time synchronization with the virtual office website**, with a single
  e-mailed code during setup, reauthentication or reconfiguration. It reads what
  the app API lacks: meter index, contract number, old invoices and the hourly
  history (in blocks of about two weeks instead of day by day). It can be skipped
  and done later with **Reconfigure**.
- Old invoices are kept in Home Assistant, so changing the cost option keeps
  using them.
- After a long absence, the missing hours are recovered in the background.

### Changed

- The **meter reading** no longer has to be typed: it is read from the website
  once and then follows the consumption of the app. The option to enter it was
  removed; use **Reconfigure** to read it again.
- The contract number no longer has to be typed.
- The website session is closed when the import ends. Its expiry never asks for
  a reauthentication: only a login rejected by the app does.

## [2026.12.6] - 2026-12-22

### Changed

- The integration now uses the API of the official mobile app instead of the
  virtual office website: login needs only e-mail and password (no e-mailed
  code) and the integration logs in again by itself when access expires, so
  restarts, outages and the website's daily session resets no longer require
  reauthentication.
- Setup asks for the **town** (it selects the company) instead of the website.
- Optional **contract number** in setup, checked against the account. Without
  it a stable internal identifier is used. It can be added, changed or removed
  later with **Reconfigure** without losing history.
- Existing entries are migrated automatically: device, entities, statistics and
  cost keep their IDs, and the stored website session is deleted.
- **Meter reading**: the app API does not report the meter index, so the sensor
  is calibrated once from the reading entered in the options and then follows
  the imported consumption. Unknown until calibrated.
- In invoice cost mode, hours older than the invoices the app lists (about three
  years) keep the cost already imported.
- Consumption is refreshed every 2 hours; hourly data keeps the repeated hour
  when clocks go back.
- Only the contract selected in the account is used (the app API works with one
  contract at a time).

### Removed

- E-mailed login code, session keep-alive and session diagnostics.

## [2026.12.5] - 2026-12-20

### Changed

- Reauthentication no longer shows a password field: it sends a new code with
  the stored password, and only asks for the password if the site rejects it.
- When the website ends the session, the log records how long it lasted;
  diagnostics show the current session age and the last session length.
- README: the website can end active sessions on its own.

## [2026.12.4] - 2026-12-19

### Changed

- Invoice cost works with any billing frequency (monthly, bimonthly,
  quarterly…): periods are delimited by the billed readings, and invoices whose
  concept does not state a recognized period are matched by date (last billed
  reading up to 60 days before the invoice). Unmatched invoices are logged.
- Diagnostics show the number of billing periods, their typical length and how
  the invoices were matched.

## [2026.12.3] - 2026-12-19

### Fixed

- Reloading the integration (for example after changing the cost option) failed
  with "Session is closed": Home Assistant closes the HTTP session of a config
  entry when it unloads, and the integration shared one session. Every entry and
  config flow now gets its own session.

## [2026.12.2] - 2026-12-19

### Added

- Water cost for the Energy dashboard (options: no cost, fixed price per m³ or
  real invoice amounts). The cost is imported hour by hour as the external
  statistic "Coste del agua …" / "Water cost …" with the whole history, and is
  recalculated when the option, the price or the invoices change.
- With invoices, each invoice total (fixed fees and taxes included) is spread
  over the hours of its billing period according to the water used; hours not
  invoiced yet are estimated and corrected when the invoice arrives.

### Changed

- Requires aguasgo-py 2026.12.1 (invoices).
- README: how to choose a cost option and how to add the cost to the Energy
  dashboard; list of supported companies.

## [2026.12.1] - 2026-12-19

### Changed

- The consumption statistic is named in the Home Assistant language (Spanish:
  "Consumo de agua …", Catalan and English also supported). Existing statistics
  are renamed on the next update; history is kept.

### Security

- Test environment: Pillow forced to 13.0.0+ (advisories in the version pinned by
  the Home Assistant test package). Nothing shipped to users changes.

## [2026.12.0] - 2026-12-19

### Added

- First version of the rewritten integration, based on `aguasgo-py`.
- Config flow with e-mailed verification code, reauthentication and reconfiguration.
- Hourly water consumption imported as long-term statistics for the Energy
  dashboard, including the full available history on first setup.
- Meter reading, latest published reading and continuous night consumption entities.
- Diagnostics without personal data, English and Spanish translations, brand icons.
- README: session lifetime, shutdowns longer than ~10 minutes and reauthentication.
