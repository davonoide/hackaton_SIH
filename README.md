# Bachenator · Detección automática de baches desde patrullas

**Demo en vivo:** https://bachenator.onrender.com

**Código:** https://github.com/davonoide/hackaton_SIH

Bachenator detecta, mide y georreferencia baches usando las cámaras de las
patrullas de tránsito (YOLO de segmentación + corrección de perspectiva + GPS) y
los reporta en un mapa priorizado para la dependencia que los repara.

En la demo en vivo verás el tablero de la dependencia con 16 baches detectados
por tres patrullas simuladas en Paseo de la Reforma (CDMX): mapa, lista por
prioridad, foto y vista desde arriba de cada bache, cambio de estado
(pendiente / en proceso / reparado), reporte imprimible (`/reporte/1`),
exportación a CSV (`/api/baches.csv`) y la API documentada (`/docs`). En la pestaña
**Estadísticas** (`/#estadisticas`) hay gráficas por día, semana o mes para el
periodo que elijas (detectados por severidad, detectados contra reparados, baches
sin reparar, reportes por patrulla) y un mapa de calor de las zonas más afectadas,
con un historial simulado de 5 meses en varias alcaldías. Si la página
tarda en abrir, espera un minuto: el hospedaje gratuito se duerme cuando no hay
visitas.

Las patrullas de tránsito recorren la ciudad todos los días. Con una cámara, un
GPS y una Jetson Nano, cada unidad detecta los baches del camino, **mide su
tamaño real** corrigiendo la perspectiva, los **georreferencia** y manda un
reporte a la dependencia que los repara, sin que nadie tenga que levantar una
queja.

```
 PATRULLA (Jetson Nano)                                    SERVIDOR
 ┌────────┐  ┌──────────┐  ┌──────────────┐  ┌─────────┐    ┌───────────────┐  ┌──────────┐
 │Cámara  │─▶│ YOLO-seg │─▶│ Homografía   │─▶│ GPS +   │───▶│ Deduplicación │─▶│ Tablero  │
 │+ GPS   │  │ + tracker│  │ (vista desde │  │ rumbo → │    │ + prioridad   │  │ mapa,    │
 └────────┘  └──────────┘  │ arriba, m²)  │  │ lat/lon │    └───────────────┘  │ reportes │
                           └──────────────┘  └─────────┘                       └──────────┘
```

## Contenido

| Ruta | Qué es |
|---|---|
| `calibrar.py` | Calibración táctil: tocas las 4 esquinas de un rectángulo marcado en el piso |
| `patrulla.py` | Programa de la unidad: detecta, mide, georreferencia y reporta |
| `sih/geometria.py` | Homografía imagen → piso, medición de área y vista cenital |
| `sih/gps.py` | Lectura NMEA por puerto serie, logs CSV, interpolación y rumbo |
| `sih/detector.py` | YOLO-seg + ByteTrack (y un detector simulado para pruebas) |
| `sih/agregador.py` | Junta las vistas de un mismo bache en un solo reporte |
| `sih/reporte.py` | Evidencia (foto + vista cenital) y envío con cola sin conexión |
| `servidor/` | API (FastAPI + SQLite), tablero con mapa y reporte imprimible |
| `herramientas/` | Simulador, evaluación de error, conversión de GPX, entrenamiento |
| `jetson/` | Dockerfile, script de arranque y autoinicio para la Jetson Nano |

---

## 1. Prueba rápida en laptop (sin Jetson, sin modelo)

El simulador genera un recorrido con baches de **tamaño conocido**, así puedes
probar todo el sistema y medir el error antes de tener el hardware.

```bash
conda env create -f environment.yml    # o: pip install -r requirements.txt
conda activate sih

# Genera video, log de GPS, calibración y la "verdad" en sim/
python3 herramientas/simular_recorrido.py --carpeta sim

# Procesa el recorrido con el detector simulado
python3 patrulla.py --config sim/patrulla_sim.yaml --detector simulado \
    --sin-pantalla --sin-servidor --salida-video sim/anotado.mp4

# Compara contra la verdad
python3 herramientas/evaluar.py --carpeta sim
```

Resultado con la semilla por omisión (8 baches, GPS con ~1.5 m de error):

```
Detectados: 8 de 8   (reportes sin pareja / falsos positivos: 0)
Error de área:  mediana 7.2%, máximo 17.2%
Error de largo: mediana 2.4%, máximo 5.7%
Error de posición: mediana 1.1 m, máximo 2.4 m
```

El área sale un poco por debajo porque el detector simulado (un umbral de
color) pierde el borde difuminado del bache. La geometría por sí sola es exacta
en el simulador (ver `tests/test_geometria.py`). Con un modelo real el error
depende de qué tan bien segmente.

## 1b. Demo visual (video + detección en vivo + mapa)

`demo.py` levanta el servidor, abre el tablero en el navegador y reproduce el
video con la detección dibujada encima. Cada bache que termina de pasar aparece
en el mapa (el tablero se actualiza cada 5 s).

**Con el simulador (no necesita modelo):**

```bash
python demo.py --simulador --limpiar --pasadas 2
```

**Flotilla de 3 patrullas (3 videos al mismo tiempo):**

```bash
python demo.py --flota --limpiar
```

Se abren tres ventanas, una por patrulla, y las tres reportan al mismo tablero:

| Patrulla | Tramo | Qué demuestra |
|---|---|---|
| PT-01 | Reforma, del Ángel hacia Colón | Recorrido normal (30 km/h) |
| PT-02 | Reforma, de Colón hacia el Caballito | Otra calle, otros baches (35 km/h) |
| PT-03 | Mismo tramo que PT-01 | Otra velocidad, otra posición en el carril y otro error de GPS: el tablero junta sus reportes con los de PT-01 |

Al final el tablero muestra 16 baches, 8 de ellos confirmados por dos patrullas.
La primera vez tarda ~1 min en generar los videos (se guardan en `sim_flota/`).

El recorrido simulado va sobre Paseo de la Reforma (CDMX), saliendo del Ángel.
Con `--pasadas 2` pasan dos patrullas con distinto error de GPS: el tablero no
duplica los baches, les suma una confirmación y sube su prioridad.

**Con un video de baches real:**

```bash
# 1. Modelo preentrenado (una sola vez)
python herramientas/descargar_modelo.py

# 2. Calibración aproximada: se abre un cuadro del video y tocas la altura del horizonte
python herramientas/calibracion_aproximada.py --video baches.mp4 --altura 1.3

# 3. Demo: el GPS se simula sobre Paseo de la Reforma (CDMX)
python demo.py --video baches.mp4 --limpiar
```

Para que el GPS simulado recorra otra calle, pasa una ruta con puntos sacados de
Google Maps (clic derecho sobre la calle → copiar coordenadas), en orden:

```bash
python demo.py --video baches.mp4 --ruta "19.4270,-99.1677;19.4300,-99.1620;19.4331,-99.1548" --velocidad 25
```

El GPS simulado también se puede generar aparte con
`herramientas/simular_gps.py --video baches.mp4 --salida gps.csv`.

**Qué video usar.** Lo ideal es uno grabado de frente desde el parabrisas (tipo
dashcam), con la cámara fija:
* El mejor: grábalo tú con el celular en un soporte y una app de GPS (sección 5).
  Así el GPS es real y puedes calibrar con un rectángulo en el piso.
* Bancos de video gratuitos como Coverr tienen tomas de baches. Muchas no son
  desde un auto, y algunas son generadas con IA; elige tomas reales hacia adelante.
* Videos de dashcam en YouTube sirven para pruebas internas; no los redistribuyas.

**Calibración aproximada.** Sin un rectángulo medido, las medidas dependen sobre
todo de la **altura de la cámara**. En el simulador, equivocarse 14 px en el
horizonte casi no cambió el área (+1 %), pero poner 1.5 m en lugar de 1.3 m la
infló ~25 %. Usa la imagen `config/calibracion_verificacion.jpg`: las líneas
verdes marcan un carril de 3.5 m; si quedan más anchas que el carril del video,
sube `--altura`, y si quedan más angostas, bájala.

## 2. Servidor y tablero

```bash
uvicorn servidor.app:app --host 0.0.0.0 --port 8000
```

* `http://localhost:8000/` es el tablero: mapa, lista ordenada por prioridad,
  botones para marcar *en proceso* / *reparado*, y exportación a CSV.
* `http://localhost:8000/reporte/<id>` es el reporte imprimible (se guarda como PDF).
* `http://localhost:8000/docs` es la documentación de la API.

Para llenarlo con el simulador, deja el servidor corriendo y procesa el recorrido
sin `--sin-servidor`. Si lo corres dos veces verás que el sistema no duplica los
baches: suma **confirmaciones**.

**Cómo se unen las detecciones:** un reporte a menos de 8 m (`SIH_RADIO_M`) de un
bache abierto se suma a ese bache. La posición y las medidas se promedian entre
pasadas. Si el bache ya está *reparado* y lo vuelven a ver, se abre uno nuevo.

**Prioridad** = severidad (1-3) × (1 + 0.5·log₂ confirmaciones) × (1 + días abierto / 7).

## 2b. Publicar la aplicación gratis (URL pública)

El servidor y el tablero se pueden hospedar gratis en **Render**, directo desde
este repositorio de GitHub y sin tarjeta:

1. Entra a https://render.com e inicia sesión con tu cuenta de GitHub.
2. **New → Blueprint** y elige este repositorio. Render lee `render.yaml` y crea
   el servicio `bachenator` en el plan gratuito.
3. Espera a que termine el despliegue (unos minutos). La URL queda como
   `https://bachenator.onrender.com` (o parecida; Render la muestra arriba).

Qué hay que saber del plan gratuito:
* Se duerme tras 15 min sin visitas y tarda ~1 min en despertar. Ábrela un par
  de minutos antes de presentar.
* El disco se borra al reiniciar. Con `SIH_DEMO=1` (ya configurado) el servidor
  vuelve a cargar los 16 baches de la demo cada vez que arranca.
* Para recibir reportes nuevos se pide una contraseña (`SIH_TOKEN`). Render la
  genera sola: está en el servicio, pestaña **Environment**.

Para que las 3 patrullas simuladas reporten **en vivo** a la URL pública:

```bash
python demo.py --flota --servidor https://bachenator.onrender.com --token <SIH_TOKEN>
```

Sin dinero ni cuenta extra también puedes exponer tu laptop mientras presentas
con un túnel de Cloudflare: corre `python demo.py --flota` y, en otra terminal,
`cloudflared tunnel --url http://localhost:8000`. Te da una URL
`https://...trycloudflare.com` que funciona mientras la laptop esté prendida.

## 3. Calibración (una vez por unidad, o si se mueve la cámara)

```
                ┌───────── 2 m ─────────┐
                │                       │
                │                       │  4 m
                │                       │
                └───────────────────────┘
                          ▲
                          │ distancia (p. ej. 3 m)
                          │
                   [ cámara / cofre ]
```

1. Con la patrulla estacionada en piso plano, marca con cinta un rectángulo de
   **2 m × 4 m** centrado frente a la unidad (puedes usar otras medidas con
   `--ancho` y `--largo`).
2. Mide la **distancia** desde el punto del piso justo debajo de la cámara hasta
   el borde cercano del rectángulo.
3. Corre `python3 calibrar.py --distancia 3.0` (en la Jetson: `./jetson/correr.sh python3 calibrar.py --distancia 3.0`).
4. Toca las 4 esquinas en cualquier orden. Arrástralas para afinarlas; aparece
   una lupa para hacerlo con precisión.
5. Revisa que la **rejilla de 1 m** quede sobre el piso y siga las líneas del
   carril, y con **Cenital** que el rectángulo se vea recto.
6. Toca **Guardar** (queda en `config/calibracion.json`).

Consejos: entre más grande el rectángulo, más precisa la calibración. La cámara
debe ir fija (no en una ventosa que se mueva) y el cofre no debe tapar la zona de
medición. Para probar en laptop: `python3 calibrar.py --distancia 3 --imagen sim/calibracion_piso.jpg --ventana`.

## 4. Jetson Nano

### Hardware sugerido

| Pieza | Notas |
|---|---|
| Jetson Nano 4 GB + microSD 64 GB | JetPack 4.6 |
| Cámara USB 1080p | La más sencilla dentro de Docker. CSI (IMX219) también funciona con `fuente: csi` |
| GPS USB u-blox (VK-162 / NEO-M8N) | Aparece como `/dev/ttyACM0`. Un NEO-6M con adaptador USB-serie sale como `/dev/ttyUSB0` |
| Pantalla touch HDMI + USB de 7" | Para calibrar y ver la detección en vivo |
| Convertidor DC-DC 12 V → 5 V 4 A | Alimentación desde el vehículo (conector barril, jumper J48 puesto) |
| Soporte rígido para la cámara | Si la cámara se mueve hay que recalibrar |

### Por qué Docker

La Nano original solo soporta JetPack 4 (Ubuntu 18.04, Python 3.6), y Ultralytics
necesita Python 3.8 o más. Ultralytics publica un contenedor para JetPack 4 que
resuelve eso. Todo el código de la patrulla es compatible con Python 3.8.
(Con una **Jetson Orin Nano** y JetPack 6 se instala directo con pip, sin Docker.)

```bash
git clone https://github.com/davonoide/hackaton_SIH.git && cd hackaton_SIH
sudo docker build -t bachenator jetson/
./jetson/correr.sh python3 calibrar.py --distancia 3.0
./jetson/correr.sh python3 patrulla.py
```

Edita `config/patrulla.yaml`: puerto del GPS, URL del servidor, ruta del modelo.

### Acelerar con TensorRT (en la propia Jetson)

Los modelos TensorRT se compilan para el equipo donde van a correr, así que la
exportación se hace en la Nano (tarda varios minutos):

```bash
./jetson/correr.sh yolo export model=modelos/baches-seg.pt format=engine half=True imgsz=640
# luego en config/patrulla.yaml:  modelo: modelos/baches-seg.engine
```

Si va lento, baja `tamano_imagen` a 480 o 416, o usa `cada_n_cuadros: 2`.

### Arranque automático

Copia `jetson/bachenator.desktop` a `~/.config/autostart/`; la patrulla
arranca al iniciar sesión y deja el log en `~/bachenator.log`.

## 5. Probar con un video de celular

1. Graba con el celular fijo en el parabrisas mientras una app de GPS (p. ej.
   *GPS Logger*) guarda un GPX.
2. Calibra con una foto tomada desde la **misma posición**: `python3 calibrar.py --imagen foto.jpg --distancia 3`.
3. Convierte el GPX: `python3 herramientas/gpx_a_csv.py --gpx ruta.gpx --inicio-video <hora ISO> --salida ruta.csv`
   (la hora de inicio sale de `ffprobe -show_entries format_tags=creation_time video.mp4`).
4. `python3 patrulla.py --video video.mp4 --gps-csv ruta.csv --modelo modelos/baches-seg.pt`

Para la demo con el jurado vale mucho medir 3 o 4 baches reales con cinta
métrica, ponerlos en un CSV (`id,lat,lon,area_m2,largo_m,ancho_m`) y correr
`herramientas/evaluar.py --verdad medidos.csv --reportes datos/reportes.jsonl`.

## 6. Entrenar el modelo

Se necesita un modelo de **segmentación** (máscara del bache), no solo cajas,
para poder medir el área. En Roboflow Universe hay varios datasets públicos de
*pothole segmentation*; descárgalos en formato YOLO segmentation y entrena
(en Colab con GPU tarda poco):

```bash
python3 herramientas/entrenar.py --datos datasets/baches/data.yaml --modelo yolo11n-seg.pt
```

Recomendación fuerte: agrega fotos de calles locales y etiqueta **topes,
coladeras y parches** como clases aparte. Son los falsos positivos más comunes;
la patrulla solo reporta las clases listadas en `clases_bache`.

## 7. Precisión y limitaciones

* **Piso plano.** La homografía supone que el pavimento es un plano. Por eso solo
  se mide entre 3 y 12 m (`zona_min_m`, `zona_max_m`) y las medidas finales son
  la mediana de las 5 vistas más cercanas.
* **Cabeceo del vehículo.** Al frenar o en topes cambia el ángulo de la cámara;
  el uso de la mediana de varias vistas amortigua ese ruido. Una mejora natural
  es agregar una IMU (MPU-6050) para corregir el ángulo cuadro por cuadro.
* **Profundidad.** Con una sola cámara no se mide la profundidad de forma
  confiable; la severidad se basa en área y largo.
* **GPS.** Un GPS de celular o u-blox tiene unos metros de error. La posición
  final es la mediana de todas las vistas del bache, y el servidor promedia entre
  pasadas.
* **Privacidad.** Solo se guarda un recorte del pavimento alrededor del bache y
  su vista cenital, no el cuadro completo (sin caras ni placas).

## 8. Pruebas

```bash
python3 -m pytest -q
```

## Ideas siguientes

* Marcar como "posiblemente reparado" cuando varias patrullas pasan por el punto y ya no lo detectan.
* IMU para corregir el cabeceo y detectar el golpe del bache (severidad por profundidad).
* Integración con el sistema de órdenes de trabajo de la dependencia (la API ya da CSV y GeoJSON).
