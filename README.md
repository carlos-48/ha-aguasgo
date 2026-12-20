<img src="custom_components/aguasgo/brand/icon.png" alt="" width="96" align="right">

# AguasGo (Global Omnium) para Home Assistant

[![Marketplace](https://img.shields.io/badge/Marketplace-repositorio%20personalizado-41BDF5)](https://my.home-assistant.io/redirect/hacs_repository/?owner=carlos-48&repository=ha-aguasgo&category=integration)
[![Validate](https://github.com/carlos-48/ha-aguasgo/actions/workflows/validate.yml/badge.svg)](https://github.com/carlos-48/ha-aguasgo/actions/workflows/validate.yml)
[![CI](https://github.com/carlos-48/ha-aguasgo/actions/workflows/ci.yml/badge.svg)](https://github.com/carlos-48/ha-aguasgo/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue)](LICENSE)

Integración no oficial que lleva a Home Assistant el consumo de agua que tu
contador inteligente publica en la **Oficina Virtual de Global Omnium**
(Emivasa – València ciudad, Aguas de Valencia, Egevasa, Aigües de Sagunt y el
resto de empresas del grupo). Usa la librería
[`aguasgo-py`](https://github.com/carlos-48/aguasgo-py).

> *English: unofficial Home Assistant integration for the Global Omnium water
> virtual office (Spain). It imports hourly water consumption into the Energy
> dashboard. The UI is translated to English and Spanish.*

No está afiliada a Global Omnium. Solo **lee** datos: nunca modifica nada de tu cuenta.

## Compañías compatibles

Funciona con las webs del grupo **Global Omnium** que comparten la misma
Oficina Virtual. Todas tienen el mismo acceso en dos pasos (comprobado); con una
cuenta real solo se ha probado Emivasa. Elige en la configuración la web en la
que entras normalmente:

| Compañía | Web | Zona |
| --- | --- | --- |
| **Emivasa** (Empresa Mixta Valenciana de Aguas) | [emivasa.es](https://www.emivasa.es) | València ciudad |
| **Aguas de Valencia** | [aguasdevalencia.es](https://www.aguasdevalencia.es) | Área metropolitana y Comunitat Valenciana |
| **Egevasa** (Empresa General Valenciana del Agua) | [egevasa.es](https://www.egevasa.es) | Municipios de la provincia de Valencia |
| **Aigües de Sagunt** | [aiguesdesagunt.es](https://www.aiguesdesagunt.es) | Sagunto / Sagunt |
| **Aguas de Chiva** | [aguasdechiva.es](https://www.aguasdechiva.es) | Chiva |
| **Aigües d'Altea** | [aguasdealtea.es](https://www.aguasdealtea.es) | Altea |
| **Aigües d'Ondara** | [aiguesondara.globalomnium.com](https://aiguesondara.globalomnium.com) | Ondara |
| **Aigües de Morella** | [aiguesdemorella.es](https://www.aiguesdemorella.es) | Morella |
| **Aigües de Tortosa** | [aiguesdetortosa.cat](https://www.aiguesdetortosa.cat) | Tortosa |
| **Aigües de Catalunya** | [aigües.cat](https://www.xn--aiges-mva.cat) | Catalunya |
| **Aigües Malgrat** | [aiguesmalgrat.cat](https://www.aiguesmalgrat.cat) | Malgrat de Mar |
| **Aigües d'Altafulla** | [aiguesaltafulla.cat](https://www.aiguesaltafulla.cat) | Altafulla |
| **Sastesa** | [sastesa.es](https://www.sastesa.es) | — |
| **Global Omnium** | [globalomnium.com](https://www.globalomnium.com) | Clientes del grupo |
| **Global Omnium Inversiones** | [globalomniuminversiones.com](https://www.globalomniuminversiones.com) | — |

Si tu compañía usa la misma Oficina Virtual (`/VirtualOffice/Login`) y no está
en la lista, abre una [incidencia](https://github.com/carlos-48/ha-aguasgo/issues).

*Palabras clave: contador de agua, consumo de agua, agua Valencia, Emivasa,
Aguas de Valencia, Egevasa, Global Omnium, Oficina Virtual, lectura del contador,
water meter, Spain.*

## Qué ofrece

- **Panel de Energía → Agua**: estadística horaria de consumo (litros) por
  contrato, con todo el **histórico disponible** importado en la primera
  instalación (en cuentas reales llega a varios años atrás), para comparar con
  años anteriores.
- **Lectura del contador** (m³) y **hora de la última lectura publicada**.
- **Coste del agua** opcional para el panel de Energía: precio fijo por m³ o
  importe real de tus facturas, con todo el histórico.
- **Consumo nocturno continuo**: sensor binario que se activa cuando la web avisa
  de consumo continuo por la noche (posible fuga).
- Login en dos pasos (contraseña + código por e-mail), reautenticación y cambio
  de contraseña desde la interfaz, diagnósticos sin datos personales.

<!-- ha-marketplace:exclude-start -->
## Instalación

[![Abrir en tu Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=carlos-48&repository=ha-aguasgo&category=integration)

### Marketplace (Home Assistant 2026.11 o posterior, recomendado)

1. Pulsa el botón de arriba, o ve a **Ajustes → Marketplace → Añadir desde
   enlace** y escribe `carlos-48/ha-aguasgo` (tipo **Integración**).
2. Instala **AguasGo (Global Omnium)** y reinicia Home Assistant.

### HACS (Home Assistant 2026.10)

1. HACS → menú ⋮ → **Repositorios personalizados** → añade
   `https://github.com/carlos-48/ha-aguasgo` con categoría **Integración**.
2. Instala **AguasGo (Global Omnium)** y reinicia Home Assistant.

### Manual

Copia `custom_components/aguasgo` en la carpeta `custom_components` de tu
configuración y reinicia.
<!-- ha-marketplace:exclude-end -->

## Configuración

1. **Ajustes → Dispositivos y servicios → Añadir integración → AguasGo**.
2. Elige la **web de tu compañía** (en València ciudad es **Emivasa**), tu e-mail
   y tu contraseña de la Oficina Virtual. Las cuentas son de una sola web.
3. Introduce el **código de 6 dígitos** que te llega por e-mail.

La primera importación del histórico se hace en segundo plano y puede tardar
unos minutos (unos 5 minutos para 5 años de datos horarios).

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
  la web publica (una vez al día) y repartiría el consumo de todo el día en una
  hora. La estadística externa coloca cada litro en su hora.
- Las horas más recientes aparecen con el retraso de la Oficina Virtual (hasta
  ~24 h): es normal que el día de hoy salga vacío o incompleto.
- La estadística está en litros; el panel la muestra en la unidad de tu sistema
  (m³ con el sistema métrico).
- Si antes usabas otra fuente para el agua (sensores propios, `utility_meter`,
  plantillas…), quítala del panel para no contar el consumo dos veces.

## Coste del agua

Por defecto la integración no calcula costes. Para activarlo ve a **Ajustes →
Dispositivos y servicios → AguasGo → Configurar** y elige el **cálculo del
coste**. La integración crea una estadística **Coste del agua &lt;contrato&gt;**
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
| Datos que lee de la web | — | Ninguno | Facturas y lecturas facturadas (una vez al día) |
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
  cada periodo va de una **lectura facturada** de la web a la siguiente, así que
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
- Las facturas se consultan una vez al día (los últimos 6 años que ofrece la
  web); el consumo horario anterior a las facturas disponibles se estima.
- Si la web no responde al pedir las facturas, el consumo se sigue
  actualizando y el coste se completa en la siguiente consulta.

### Si cambias o desactivas el coste

- Al cambiar de modo o de precio, el coste de **todo** el histórico se
  recalcula con la opción nueva.
- Al pasar a *Sin coste*, la estadística de coste deja de actualizarse pero no
  se borra; quítala del panel de Energía y, si quieres, bórrala en
  **Herramientas para desarrolladores → Estadísticas**.

## Cómo funciona y limitaciones

### Sesión, apagados y reautenticación

- La Oficina Virtual cierra la sesión tras **10–20 minutos sin actividad** y pide
  un **código por e-mail en cada inicio de sesión**. La integración hace una
  consulta ligera cada 5 minutos para mantener la sesión abierta (comprobado:
  sigue viva horas después) y la guarda para reanudarla tras un reinicio.
- **Si Home Assistant está apagado, reiniciándose o sin conexión a Internet
  durante más de ~10 minutos, la sesión se pierde** y hará falta volver a
  iniciar sesión con un código nuevo. Un reinicio normal (1–3 minutos) no
  afecta.
- La web también puede cerrar una sesión activa por su cuenta (observado: una
  sesión cayó a las ~6 h mientras otra seguía viva a las 9,6 h), así que de vez
  en cuando habrá que volver a iniciar sesión aunque Home Assistant no se apague.
  El registro indica cuánto duró cada sesión (*"The website ended the session
  after … h"*) y los diagnósticos muestran la edad de la sesión actual y la
  duración de la última.
- Cuando eso ocurre (o si cambias la contraseña, caduca o la web exige aceptar
  nuevas condiciones) Home Assistant muestra una notificación de
  **reautenticación** en *Ajustes*: pulsa **Reconfigurar** y **Enviar**, y
  escribe el código que recibirás por e-mail. La contraseña solo se pide si la
  web rechaza la guardada (para cambiarla tú, usa *Reconfigurar* en el menú de
  la integración). No se pierde ningún dato: al volver, la estadística recupera
  automáticamente las horas pendientes.
- Puedes tener a la vez la sesión de Home Assistant y la tuya en la web o la
  app: entrar en la Oficina Virtual no cierra la de Home Assistant.

### Datos

- La web publica las lecturas **una vez al día a hora variable**: lo normal es
  ver datos con hasta ~24 h de retraso. La estadística se completa sola.
- Los datos de consumo se consultan como mucho una vez por hora.
- Varias cuentas: añade la integración una vez por cuenta. Las cuentas con
  varios contratos están soportadas, pero no se han podido probar con una cuenta
  real.

## Diagnóstico

Si algo falla, descarga los diagnósticos desde la tarjeta de la integración
(no incluyen e-mail, contraseña, dirección ni número de contrato) y abre una
[incidencia](https://github.com/carlos-48/ha-aguasgo/issues).

Para más detalle en el registro:

```yaml
logger:
  logs:
    custom_components.aguasgo: debug
    aguasgo: debug
```

## Desinstalación

Elimina la integración desde **Dispositivos y servicios**; la sesión guardada
se borra. Las estadísticas importadas se conservan en el historial; puedes
borrarlas desde **Herramientas para desarrolladores → Estadísticas**.

## Licencia

[MIT](LICENSE)
