<img src="custom_components/aguasgo/brand/icon.png" alt="" width="96" align="right">

# AguasGo (Global Omnium) para Home Assistant

[![Marketplace](https://img.shields.io/badge/Marketplace-disponible-41BDF5)](https://my.home-assistant.io/redirect/hacs_repository/?owner=carlos-48&repository=ha-aguasgo&category=integration)
[![Validate](https://github.com/carlos-48/ha-aguasgo/actions/workflows/validate.yml/badge.svg)](https://github.com/carlos-48/ha-aguasgo/actions/workflows/validate.yml)
[![CI](https://github.com/carlos-48/ha-aguasgo/actions/workflows/ci.yml/badge.svg)](https://github.com/carlos-48/ha-aguasgo/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue)](LICENSE)

Integración no oficial que lleva a Home Assistant el consumo de agua que tu
contador inteligente publica en la app y la **Oficina Virtual de Global Omnium**
(Emivasa – València ciudad, Aguas de Valencia, Egevasa, Aigües de Sagunt y el
resto de empresas del grupo). Usa la librería
[`aguasgo-py`](https://github.com/carlos-48/aguasgo-py).

> *English: unofficial Home Assistant integration for the Global Omnium water
> app and virtual office (Spain). It imports hourly water consumption into the Energy
> dashboard. The UI is translated to English, Spanish and Catalan/Valencian.*

No está afiliada a Global Omnium. Solo **lee** datos: nunca modifica nada de tu cuenta.

## Compañías compatibles

Funciona con las compañías del grupo **Global Omnium** cuyos clientes usan la
app *Global Omnium*. En la configuración solo tienes que elegir tu
**municipio** (hay 288). Con una cuenta real solo se ha probado **Emivasa**;
si usas otra, cuenta en una
[incidencia](https://github.com/carlos-48/ha-aguasgo/issues) cómo te ha ido.

| Compañía | Web | Zona |
| --- | --- | --- |
| **Emivasa** (Empresa Mixta Valenciana de Aguas) | [emivasa.es](https://www.emivasa.es) | València ciudad |
| **Aguas de Valencia** | [aguasdevalencia.es](https://www.aguasdevalencia.es) | Área metropolitana y Comunitat Valenciana |
| **Egevasa** (Empresa General Valenciana del Agua) | [egevasa.es](https://www.egevasa.es) | Municipios de la provincia de Valencia |
| **Aigües de Sagunt** | [aiguesdesagunt.es](https://www.aiguesdesagunt.es) | Sagunto / Sagunt |
| **Aguas de Chiva** | [aguasdechiva.es](https://www.aguasdechiva.es) | Chiva |
| **Aigües d'Altea** | [aguasdealtea.es](https://www.aguasdealtea.es) | Altea |
| **Aigües de Morella** | [aiguesdemorella.es](https://www.aiguesdemorella.es) | Morella |
| **Aigües de Tortosa** | [aiguesdetortosa.cat](https://www.aiguesdetortosa.cat) | Tortosa |
| **Aigües de Catalunya** | [aigües.cat](https://www.xn--aiges-mva.cat) | Catalunya |
| **Aigües Malgrat** | [aiguesmalgrat.cat](https://www.aiguesmalgrat.cat) | Malgrat de Mar |
| **Aigües d'Altafulla** | [aiguesaltafulla.cat](https://www.aiguesaltafulla.cat) | Altafulla |
| **Sastesa** | [sastesa.es](https://www.sastesa.es) | Monreal del Campo, Oliete y Villarquemado (Teruel) |
| **Aguas de Teruel** | [aguasdeteruel.es](https://www.aguasdeteruel.es) | Teruel y sus barrios |
| **Campillo de Altobuey** | [campillodealtobuey.globalomnium.com](https://campillodealtobuey.globalomnium.com) | Campillo de Altobuey (Cuenca) |
| **Global Omnium** | [globalomnium.com](https://www.globalomnium.com) | Otros municipios del grupo |
| **Global Omnium Inversiones** | [globalomniuminversiones.com](https://www.globalomniuminversiones.com) | Otros municipios del grupo |


*Palabras clave: contador de agua, consumo de agua, agua Valencia, Emivasa,
Aguas de Valencia, Egevasa, Global Omnium, Oficina Virtual, lectura del contador,
water meter, Spain.*

## Qué ofrece

- **Panel de Energía → Agua**: estadística horaria de consumo (litros) por
  contrato, con todo el **histórico disponible** importado en la primera
  instalación (en cuentas reales llega a varios años atrás), para comparar con
  años anteriores.
- **Lectura del contador** (m³) y **hora de la última lectura publicada**.
- **Último día completo**: su consumo y el de su hora más baja. Si esa hora nunca
  baja de cero, algo pierde agua todo el tiempo.
- **Consumo de este mes**, **del mes anterior** y **media diaria** de los últimos 30
  días.
- **Botón Sincronizar ahora** y sensor **Histórico de consumo**, que indica si la
  importación está al día, en curso o interrumpida, y desde qué fecha hay datos.
- **[Facturas](#facturas)**: consumo e importe aún sin facturar, fecha de la
  próxima factura, importe de la última y si está pendiente de pago.
- **Coste del agua** opcional para el panel de Energía: precio fijo por m³ o
  importe real de tus facturas, con todo el histórico.
- **[Avisos configurables](#avisos-de-fuga-y-consumo-alto)** de posible fuga,
  caudal alto continuado y consumo alto en 24 horas, 7 días o 30 días, comparado
  con lo habitual **en tu casa**.
- **Aviso de consumo nocturno de la compañía**: sensor binario con el aviso que
  publica Global Omnium. Es independiente de los anteriores.
- **Un solo código por e-mail, al instalarla**: después usa la misma conexión que
  la **app oficial**, que se renueva sola. Reautenticación y cambios desde la
  interfaz, sin borrar la integración. Diagnósticos sin datos personales.

<!-- ha-marketplace:exclude-start -->
## Instalación

[![Abrir en tu Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=carlos-48&repository=ha-aguasgo&category=integration)

### Marketplace (Home Assistant 2026.11 o posterior, recomendado)

1. Ve a **Ajustes → Marketplace** y busca **AguasGo**, o pulsa el botón de arriba.
2. Instala **AguasGo (Global Omnium)**. Se abre directamente su configuración.

### HACS (Home Assistant 2026.10)

1. Abre **HACS** y busca **AguasGo**, o pulsa el botón de arriba.
2. Instala **AguasGo (Global Omnium)** y reinicia Home Assistant.

### Si no aparece en el buscador

Añade el repositorio a mano:

- **Marketplace**: **Añadir desde enlace** y escribe `carlos-48/ha-aguasgo` (tipo
  **Integración**).
- **HACS**: menú ⋮ → **Repositorios personalizados** y añade
  `https://github.com/carlos-48/ha-aguasgo` con categoría **Integración**.

### Manual

Copia `custom_components/aguasgo` en la carpeta `custom_components` de tu
configuración y reinicia.
<!-- ha-marketplace:exclude-end -->

## Configuración

1. **Ajustes → Dispositivos y servicios → Añadir integración → AguasGo**.
2. Elige tu **municipio** y escribe el **e-mail** y la **contraseña** con los
   que entras en la app o en la Oficina Virtual.
3. Escribe el **código de 6 dígitos** que te llega por e-mail. Se usa una sola
   vez, para leer de la Oficina Virtual lo que la app no da: la **lectura del
   contador**, el **número de contrato**, las **facturas antiguas** y el
   **histórico** de consumo.

Si no quieres usar el código, marca **Continuar sin el código**: el consumo
funciona igual, pero sin lectura del contador ni número de contrato (se usa un
identificador interno, por ejemplo `S1A2B3C4D5E`) y con menos facturas antiguas.
Puedes hacerlo más tarde en **⋮ → Reconfigurar**, sin perder el historial.

La primera importación del histórico se hace en segundo plano y puede tardar
varios minutos, o cerca de una hora si no se usa el código de la web. Empieza por
los días más recientes y guarda lo que va encontrando, así que **los primeros datos
aparecen enseguida**. Si se interrumpe o reinicias Home Assistant, sigue donde se
quedó. El sensor **Histórico de consumo** muestra cómo va.

A la app y a la web les faltan horas distintas del histórico. La integración
combina las dos para rellenar los huecos. A veces el servidor tarda en entregar
días antiguos, así que el histórico puede seguir completándose solo durante uno o
dos días. Las horas que no tiene ninguna de las dos quedan sin datos.

## Panel de Energía (consumo de agua)

La integración no crea un sensor de consumo para el panel: importa el consumo
**hora a hora** como una *estadística externa*, con su hora real de consumo y
todo el histórico disponible. Para añadirla:

1. Ve a **Ajustes → Paneles → Energía** (o abre el panel **Energía** y pulsa
   el menú ⋮ → **Configuración de energía**).
2. En **Consumo de agua**, pulsa **Añadir fuente de agua**.
3. En *Consumo de agua* elige **Consumo de agua &lt;contrato&gt;** (por ejemplo
   *Consumo de agua 01234567/001*). El nombre sigue el idioma de Home Assistant:
   *Water consumption …* en inglés, *Consum d'aigua …* en catalán.
4. Coste: si has activado el coste en la integración (ver
   [Coste del agua](#coste-del-agua)), elige la opción de **estadística que
   registra los costes totales** y selecciona **Coste del agua &lt;contrato&gt;**.
   Si no, deja **No hacer seguimiento de costes**. No uses las opciones de
   precio fijo o entidad de precio del panel: Home Assistant no las admite con
   esta estadística.
5. Guarda. Los datos aparecen en el panel en cuanto termina la importación; usa
   las vistas por día, semana, mes o año y el comparador con el periodo anterior
   para comparar con años anteriores.

Notas:

- No elijas el sensor **Lectura del contador** como fuente: solo cambia cuando
  la compañía publica datos y repartiría ese consumo en una sola hora. La
  estadística externa coloca cada litro en su hora.
- Las horas más recientes aparecen con el retraso con que las publica la
  compañía (normalmente unas horas): es normal que el día de hoy salga
  incompleto.
- La estadística está en litros; el panel la muestra en la unidad de tu sistema
  (m³ con el sistema métrico).
- Si antes usabas otra fuente para el agua (sensores propios, `utility_meter`,
  plantillas…), quítala del panel para no contar el consumo dos veces.

## Coste del agua

Por defecto la integración no calcula costes. Para activarlo ve a **Ajustes →
Dispositivos y servicios → AguasGo → Configurar → Coste del agua** y elige el
**cálculo del coste**. La integración crea una estadística **Coste del agua &lt;contrato&gt;**
(en euros, hora a hora y con todo el histórico) que se elige como coste de la
fuente de agua en el panel de Energía (paso 4 de arriba). Al cambiar la opción
se recalcula todo el histórico automáticamente.

### Qué opción elegir

| | Sin coste | Precio fijo por m³ | Importe real de las facturas |
| --- | --- | --- | --- |
| Qué muestra | Solo consumo | Litros × tu precio | Lo que realmente pagas |
| Cuotas fijas e impuestos | — | Solo si los incluyes en el precio | Incluidos |
| Coste de una hora sin consumo | — | 0 € | 0 € (las cuotas se reparten entre las horas con consumo) |
| Total de cada periodo de facturación | — | Aproximado | Igual que la factura |
| Datos que consulta | — | Ninguno | Facturas y lecturas facturadas (una vez al día) |
| Lo aún no facturado | — | — | Estimado y corregido al llegar la factura |

- **Sin coste**: si solo te interesa el consumo.
- **Precio fijo por m³**: si quieres ver cuánto cuesta cada litro que gastas
  (por ejemplo para ver qué ahorras reduciendo el consumo). Usa el **precio
  variable** de tu factura: los importes por m³ de agua, alcantarillado y canon,
  con IVA. El coste mensual o anual que verás **no** será el de la factura,
  porque faltan las cuotas fijas (de servicio, contador, etc.).
- **Importe real de las facturas**: si quieres que el panel muestre **lo que
  pagas de verdad**. Cada factura (con cuotas fijas e impuestos) se reparte
  entre las horas de su periodo de facturación en proporción al agua usada en
  cada hora, de modo que cada periodo suma exactamente su factura. Como en muchas facturas la
  mayor parte son cuotas fijas, el coste por litro que se ve es alto (p. ej.
  4–6 €/m³) aunque el precio del agua sea bajo; no lo uses para valorar ahorros
  por litro.

### Detalles del modo facturas

- **Periodo de facturación**: cada compañía o municipio factura con su
  periodicidad (mensual, bimestral, trimestral…). La integración no la supone:
  cada periodo va de una **lectura facturada** a la siguiente, así que
  sirve para cualquier periodicidad, e incluso si cambia con el tiempo.
- **Qué factura corresponde a cada periodo**: si el concepto de la factura
  indica el periodo (por ejemplo *2026 6º Bimestre* o *2027 1º Trimestre*), se
  usa ese dato. Si no se reconoce, se asigna por fechas a la última lectura
  facturada anterior a la factura (como mucho 60 días antes). Las facturas del
  mismo periodo (rectificativas) se suman. La de alta se ignora.
- Si alguna factura no se puede asignar, el registro de Home Assistant lo
  avisa y esas horas se estiman. Los **diagnósticos** de la integración
  muestran cuántos periodos se han encontrado, su duración típica en días y
  cómo se ha asignado cada factura; adjúntalos si abres una incidencia.
- Las horas de un periodo **aún sin factura** (el actual, o anteriores a la
  primera factura disponible) se **estiman** con el campo *Precio por m³* si lo
  rellenas, o, si lo dejas vacío, con el precio medio (importe / m³ facturados)
  de la factura más cercana en el tiempo. Cuando llega la factura, el coste de
  ese periodo se **recalcula** solo con el importe real.
- Verificado con una cuenta real de Emivasa (facturación bimestral): los 29
  periodos con factura coinciden al céntimo. Otras periodicidades están
  cubiertas por las pruebas automáticas, pero no se han probado con cuentas
  reales.
- Las facturas se consultan una vez al día en la app, que solo ofrece las de los
  **últimos ~3 años**. Las anteriores se leen de la Oficina Virtual al usar el
  código y se guardan en tu Home Assistant (fechas, periodos e importes).
- Si la compañía no responde al pedir las facturas, el consumo se sigue
  actualizando y el coste se completa en la siguiente consulta.

### Si cambias o desactivas el coste

- Al cambiar de modo o de precio, el coste de **todo** el histórico se
  recalcula con la opción nueva.
- Al pasar a *Sin coste*, la estadística de coste deja de actualizarse pero no
  se borra; quítala del panel de Energía y, si quieres, bórrala en
  **Herramientas para desarrolladores → Estadísticas**.

## Facturas

Estos datos los calcula **la compañía** y son los mismos que ves en la app:

| Entidad | Qué muestra |
| --- | --- |
| **Consumo sin facturar** | m³ del periodo que aún no tiene factura, con sus fechas |
| **Importe estimado sin facturar** | estimación de la compañía, con cuotas fijas e impuestos |
| **Próxima factura** | fecha prevista |
| **Última factura** | importe, fecha, concepto y estado |
| **Factura pendiente de pago** | se activa si la app permite pagar alguna factura |

- Cuando la compañía lee el contador, el periodo deja de crecer, pero sigue
  apareciendo hasta que llega su factura. Los días siguientes se verán después.
- El importe estimado puede no coincidir con el coste del panel de Energía, que
  reparte el precio de tus facturas anteriores entre las horas.
- Si tu compañía no ofrece alguno de estos datos, su sensor aparece como
  *desconocido*. El resto funciona igual.

## Avisos de fuga y consumo alto

La integración analiza el consumo por horas y crea un sensor binario por aviso.
Todos vienen activados y se pueden **desactivar o ajustar** en **Ajustes →
Dispositivos y servicios → AguasGo → Configurar**:

| Aviso | Se activa cuando… (valores de fábrica) | Qué puedes cambiar |
| --- | --- | --- |
| **Posible fuga** | hay 24 horas seguidas con consumo, de día o de noche | horas seguidas y litros por hora mínimos |
| **Caudal alto continuado** | se gastan 100 L/h o más durante 3 horas seguidas | horas seguidas y litros por hora mínimos |
| **Consumo alto en 24 horas** | supera en un 100 % (y 500 L) lo habitual de 28 días | porcentaje, litros y días de referencia |
| **Consumo alto en 7 días** | supera en un 50 % (y 300 L) lo habitual de 8 semanas | porcentaje, litros y semanas de referencia |
| **Consumo alto en 30 días** | supera en un 40 % (y 1.000 L) lo habitual de 12 periodos | porcentaje, litros y periodos de referencia |

- **Lo habitual** es la mediana de los periodos anteriores de la misma duración,
  así que unas vacaciones o una fuga pasada apenas la alteran. También puedes
  poner un **límite fijo en litros**, con o sin porcentaje.
- Tres sensores muestran en todo momento **cuánto te desvías de lo habitual (%)**
  en las últimas 24 horas, 7 días y 30 días.
- Si en tu casa siempre hay algún consumo (riego por goteo, varias viviendas…),
  sube los litros por hora mínimos de **Posible fuga**.
- A veces la compañía pierde lecturas y reparte el consumo en muchas horas
  idénticas. Esas horas no cuentan para detectar fugas.
- Los avisos de fuga y de caudal siguen activos hasta 24 horas después del
  episodio, porque la compañía publica las horas por lotes.

**Importante:** los datos llegan con horas de retraso. Estos avisos sirven para
descubrir fugas y excesos, **no para evitar una inundación**. Una cisterna que
pierde a ratos deja horas a cero y solo se notará en los avisos de consumo alto.

### Recibir el aviso en el móvil

La integración incluye un **blueprint**: una plantilla que crea la automatización
por ti. No hace falta reiniciar Home Assistant ni escribir código.

**1. Importa el blueprint** (solo la primera vez). Pulsa el botón y después
**Importar blueprint**:

[![Importar blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcarlos-48%2Fha-aguasgo%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Faguasgo%2Favisos_agua.yaml)

Si el botón no funciona, ve a **Ajustes → Automatizaciones y escenas →
Blueprints → Importar blueprint** y pega esta dirección:

```text
https://github.com/carlos-48/ha-aguasgo/blob/main/blueprints/automation/aguasgo/avisos_agua.yaml
```

**2. Crea la automatización.** En la lista de blueprints, pulsa **AguasGo - Avisos
de fuga y consumo de agua**.

**3. Elige los avisos** que quieres recibir. Puedes seleccionar varios.

**4. Elige la acción.** De fábrica crea una notificación dentro de Home Assistant.
Para recibirla en el móvil necesitas la app Home Assistant Companion:

1. Borra la acción que viene puesta y pulsa **Añadir acción**.
2. Busca **notificación** y elige la de tu móvil (*mobile_app_…*).
3. Escribe `{{ message }}` en el mensaje y `{{ title }}` en el título. El
   blueprint los sustituye por el texto del aviso, por ejemplo: *El agua no ha
   dejado de correr durante 26 horas, desde el 18/07 a las 23:00, con 30 L/h como
   mínimo.*

Puedes añadir más acciones: otro móvil, Telegram, un altavoz, una luz…

**5. Guarda** y ponle un nombre.

Conviene crear **dos automatizaciones** con el mismo blueprint: una para *Posible
fuga* y *Caudal alto continuado*, con prioridad alta, y otra para los avisos de
consumo alto. Este es un ejemplo de la primera (menú ⋮ → **Editar en YAML**;
cambia los nombres de los sensores y del móvil por los tuyos):

```yaml
alias: Aviso de fuga de agua
use_blueprint:
  path: carlos-48/avisos_agua.yaml
  input:
    sensors:
      - binary_sensor.posible_fuga
      - binary_sensor.caudal_alto_continuado
    actions:
      - action: notify.mobile_app_mi_movil
        data:
          title: "{{ title }}"
          message: "{{ message }}"
          data:
            channel: Fugas de agua
            importance: high
            priority: high
            ttl: 0
```

Notas:

- Recibes **un aviso cuando el sensor se activa**. No se repite mientras siga
  activo.
- El botón **Ejecutar** no sirve para probarla: el texto sale del sensor que la
  activa. Para probarla, ve a **Herramientas** (antes *Herramientas para
  desarrolladores*) **→ Estados**, elige el sensor, pon el estado `on` y pulsa **Establecer estado**. El sensor recupera su
  valor real en la siguiente consulta, o al momento si recargas la integración
  (**AguasGo → ⋮ → Recargar**).
- Los **límites** no están en la automatización, sino en **AguasGo → Configurar**.
- Si se publica una versión nueva del blueprint, usa **⋮ → Volver a importar
  blueprint**.

## Cómo funciona y limitaciones

### Conexión y reautenticación

- **Día a día se usa la API de la app oficial** con tu e-mail y contraseña.
  Cuando el acceso caduca (cada ~20 minutos) la integración vuelve a iniciar
  sesión sola, también tras un reinicio o un apagado de Home Assistant.
- **La Oficina Virtual solo se usa justo después de escribir un código.** Al
  terminar de importar el histórico, la integración cierra esa sesión. Si
  caduca antes, sigue con la app: nunca se te pide un código por eso.
- Solo si la app **rechaza el inicio de sesión** (cambiaste la contraseña,
  caducó…) Home Assistant muestra una notificación de **reautenticación**. Se
  inicia sesión en las dos: contraseña y un código nuevo. Así se recupera todo lo
  que falte, tanto si han pasado unas horas como varios años.
- Puedes usar a la vez la app o la Oficina Virtual: no cierran la conexión de
  Home Assistant.

### Lectura del contador

Se lee una vez de la Oficina Virtual, con el código, y después se mantiene
sumando el consumo que publica la app. Si te cambian el contador, usa
**⋮ → Reconfigurar** para volver a leerla. La app redondea cada hora, así que la
lectura puede quedarse algo corta con el tiempo (en una cuenta real, unos 0,5 L
al día); **Reconfigurar** también la ajusta. Sin el código, el sensor aparece como
*desconocido*.

### Datos

- Lo normal es ver datos con unas horas de retraso; la estadística se completa
  sola.
- **Las consultas se adaptan a tu compañía.** Los datos suelen publicarse una vez
  al día, a una hora parecida. Los primeros días la integración consulta cada 2
  horas; cuando ya conoce esa hora, pregunta un poco antes y cada 30 minutos, y
  para hasta el día siguiente en cuanto llegan. Si se retrasan, sigue
  preguntando, y si la compañía cambia de hora, se ajusta sola.
- **La última hora publicada suele estar incompleta**, porque los datos salen
  antes de que termine. Se corrige con los del día siguiente, junto con su coste,
  y los avisos no la tienen en cuenta.
- **Si tu contador no envía lecturas por horas**, verás un aviso en
  **Ajustes → Reparaciones**. La integración lo comprueba una vez al día y empieza
  sola si aparecen.
- **Si la compañía deja de publicar datos** durante 4 días, también verás un aviso
  en **Reparaciones**, que desaparece solo cuando vuelven.
- **Si la compañía no responde**, los sensores conservan los últimos datos durante 2
  días. La integración sigue intentándolo, cada vez más espaciado (hasta 4 horas), y
  te avisa en **Reparaciones** tras 3 intentos fallidos seguidos.
- **Al reiniciar Home Assistant** se muestran los datos guardados, sin esperar a la
  compañía. La siguiente consulta se hace cuando toca.
- **Una vez por semana se vuelven a leer los últimos 14 días**, por si la compañía ha
  corregido algo.
- Si tu cuenta tiene varios contratos, la integración usa el que tengas
  **seleccionado en la app** (la API de la app trabaja con uno a la vez).
- Varias cuentas: añade la integración una vez por cuenta.

## Preguntas frecuentes

**¿Por qué no veo el consumo de hoy?**
La compañía publica los datos una vez al día, normalmente por la mañana, y llegan
hasta esa hora. El resto del día aparece al día siguiente.

**¿Sirve para cortar el agua si hay una fuga?**
No. Los datos llegan con hasta un día de retraso. Para eso hace falta un sensor de
inundación o un caudalímetro propio.

**¿Cada cuánto consulta? ¿Puedo pedir los datos ahora?**
Aprende a qué hora publica tu compañía y pregunta entonces. Para forzar una
consulta, pulsa **Sincronizar ahora**, pero no habrá nada nuevo hasta que la compañía
publique.

**Falta algún día o hay algo mal en el histórico. ¿Puedo volver a leerlo?**
Sí. En **Herramientas → Acciones**, elige **AguasGo: Volver a leer el histórico**, tu
cuenta y el primer día (como mucho, de hace un año). Añade las horas que falten y
corrige las que hayan cambiado, también en el coste. No borra nada. Las diferencias
de 1 litro se ignoran, porque son redondeos.

**Mi contador no aparece por horas en la app. ¿Funcionará?**
No hay consumo por horas que mostrar, así que solo tendrás los datos de facturas.

**Tengo varios contratos en la misma cuenta.**
Se usa el que tengas **seleccionado en la app**. La app solo da los datos de ese, y
cambiarlo modificaría tu cuenta, algo que la integración nunca hace. Si cada
contrato está en una cuenta distinta, añade la integración una vez por cuenta.

**¿Por qué el coste cambia cuando llega la factura?**
Hasta entonces es una estimación. Al llegar, se recalcula con el importe real.

**¿Por qué el consumo no coincide exactamente con la factura?**
La factura usa m³ enteros y la app redondea cada hora a litros.

**¿Me pedirá códigos cada poco tiempo?**
No. Solo si la app rechaza tu contraseña o si eliges **Reconfigurar**.

**He cambiado de contador.**
Usa **⋮ → Reconfigurar** para volver a leer su índice. El histórico se conserva.

**¿Funciona con mi compañía?**
Todas las de la [lista](#compañías-compatibles) usan el mismo sistema, pero solo se
ha probado con una cuenta real de Emivasa. Si usas otra, cuéntalo en una
[incidencia](https://github.com/carlos-48/ha-aguasgo/issues), vaya bien o mal.

## Diagnóstico

Si algo falla, descarga los diagnósticos desde la tarjeta de la integración
(no incluyen e-mail, contraseña, dirección ni número de contrato) y abre una
[incidencia](https://github.com/carlos-48/ha-aguasgo/issues/new/choose).

Para más detalle en el registro:

```yaml
logger:
  logs:
    custom_components.aguasgo: debug
    aguasgo: debug
```

## Desinstalación

Elimina la integración desde **Dispositivos y servicios**; los datos guardados
(credenciales y facturas) se borran. Las estadísticas importadas se conservan en el historial; puedes
borrarlas desde **Herramientas para desarrolladores → Estadísticas**.

## Licencia

[MIT](LICENSE)
