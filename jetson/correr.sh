#!/usr/bin/env bash
# Abre el contenedor de la patrulla con acceso a GPU, cámara, GPS y pantalla.
#
#   ./jetson/correr.sh                         # shell dentro del contenedor
#   ./jetson/correr.sh python3 patrulla.py     # corre directo la patrulla
#   ./jetson/correr.sh python3 calibrar.py --distancia 3.0
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
IMAGEN="${SIH_IMAGEN:-sih-patrulla}"

# Permite que el contenedor dibuje en la pantalla touch.
export DISPLAY="${DISPLAY:-:0}"
xhost +local:root >/dev/null 2>&1 || true

# Solo se pasan los dispositivos que existen (cámaras y GPS).
DISPOSITIVOS=()
for d in /dev/video* /dev/ttyACM* /dev/ttyUSB* /dev/ttyTHS*; do
  [ -e "$d" ] && DISPOSITIVOS+=(--device "$d")
done

# Cámara CSI: el socket de Argus tiene que estar montado.
EXTRA=()
[ -e /tmp/argus_socket ] && EXTRA+=(-v /tmp/argus_socket:/tmp/argus_socket)

TTY=()
[ -t 0 ] && TTY=(-it)

exec sudo docker run "${TTY[@]}" --rm --ipc=host --runtime nvidia --network host \
  -e DISPLAY="$DISPLAY" -v /tmp/.X11-unix:/tmp/.X11-unix \
  "${DISPOSITIVOS[@]}" "${EXTRA[@]}" \
  -v "$REPO":/sih -w /sih \
  "$IMAGEN" "${@:-bash}"
