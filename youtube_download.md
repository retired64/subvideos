El script está listo. Aquí un resumen de cómo usarlo:

## Uso básico

```bash
# Descarga en la mejor calidad
python3 youtube_download.py https://youtu.be/xyz

# Calidad específica
python3 youtube_download.py https://youtu.be/xyz -q 720

# Solo audio (MP3)
python3 youtube_download.py https://youtu.be/xyz --audio-only

# Guardar en carpeta específica
python3 youtube_download.py https://youtu.be/xyz -o ~/Videos

# Ver el comando sin descargar (debug)
python3 youtube_download.py https://youtu.be/xyz --dry-run
```

## Lo que hace el script

El proceso de limpieza tiene **doble seguridad**:

1. **yt-dlp limpia el título** antes de guardarlo usando `--replace-in-metadata` en cadena: elimina emojis → reemplaza espacios con `_` → elimina caracteres raros → colapsa `__` → `--restrict-filenames` como red de seguridad final.

2. **Python renombra el archivo** después de descargado con `sanitize_filename()`, que hace exactamente lo mismo pero en Python puro — por si yt-dlp dejó pasar algo.

## Transformaciones de ejemplo
```
🛑 DON'T do this! [abc123].mp4  →  DONT_do_this.mp4
"Hello world" & más 🎉.mp4     →  Hello_world_ms.mp4
My video [xhR1INy].mp4         →  My_video.mp4
```

## Requisitos
```bash
pip install yt-dlp
sudo apt install ffmpeg   # Linux
brew install ffmpeg        # macOS
```
