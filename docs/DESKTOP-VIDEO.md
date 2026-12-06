# Desktop video

The Desktop tab uses Selkies Pixelflux to encode the screen as H.264. It keeps one encoder open at a time and caps capture at 24 frames per second. VNC carries keyboard and pointer input. The tab returns to VNC for the picture if the encoder or browser decoder is unavailable.

Install the pinned wheel in the daemon's data folder. This wheel targets Python 3.12 on x86-64 Ubuntu. The encoder also uses the system X11 libraries and Python Xlib.

```sh
runtime="${PLATFORM_VAR:-$PWD/var}/desktop-video"
wheel=pixelflux-2.2.3-cp312-cp312-manylinux_2_28_x86_64.whl
mkdir -p "$runtime"
curl --fail --location "https://github.com/selkies-project/pixelflux/releases/download/2.2.3/$wheel" \
  --output "$runtime/$wheel"
printf '%s  %s\n' '855e8f80801eff646b6363ef64c2896a7302663ce5bcf5b7115c618e40a72bbf' "$runtime/$wheel" \
  | sha256sum --check &&
  python3 -m pip install --no-deps --no-index --target "$runtime/python" "$runtime/$wheel"
```

Open Desktop in the console. Look for `desktop: H.264 opened` in the daemon log. The input socket uses `stream=input` and video uses `stream=h264`. Both use the existing console access check. [Pixelflux 2.2.3 release](https://github.com/selkies-project/pixelflux/releases/tag/2.2.3)
