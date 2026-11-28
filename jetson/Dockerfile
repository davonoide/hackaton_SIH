# Imagen para la Jetson Nano (JetPack 4.x).
# La Nano original se queda en JetPack 4 con Python 3.6, y Ultralytics pide
# Python 3.8+, así que se usa el contenedor oficial de Ultralytics para JetPack 4.
#
#   sudo docker build -t sih-patrulla jetson/
FROM ultralytics/ultralytics:latest-jetson-jetpack4

RUN pip install --no-cache-dir pyserial pyyaml

WORKDIR /sih
