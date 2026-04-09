#!/usr/bin/env python3
"""
youtube_download.py — Descargador robusto de videos con yt-dlp
Uso: python3 youtube_download.py <URL> [opciones]

Características:
  - Limpia nombres de archivo: elimina emojis, comillas, caracteres especiales
  - Reemplaza espacios con guiones bajos
  - Elimina el ID del video del nombre final
  - Evita sobreescribir archivos existentes
  - Muestra progreso en consola con colores
"""

import sys
import os
import re
import shutil
import argparse
import subprocess
import unicodedata

# ─────────────────────────────────────────────
#  VERIFICACIÓN DE DEPENDENCIAS
# ─────────────────────────────────────────────

def check_dependency(name: str) -> str:
    """Verifica que un ejecutable esté disponible en PATH."""
    path = shutil.which(name)
    if path is None:
        print(f"\n❌  '{name}' no está instalado o no está en PATH.")
        if name == "yt-dlp":
            print("    Instálalo con:  pip install yt-dlp")
        elif name == "ffmpeg":
            print("    Instálalo con:  sudo apt install ffmpeg  (Linux)")
            print("                   brew install ffmpeg       (macOS)")
            print("                   https://ffmpeg.org/download.html (Windows)")
        sys.exit(1)
    return path


# ─────────────────────────────────────────────
#  SANITIZACIÓN DE NOMBRES
# ─────────────────────────────────────────────

# Rango completo de emojis y símbolos Unicode
_EMOJI_PATTERN = re.compile(
    "["
    "\U0001F600-\U0001F64F"   # emoticons
    "\U0001F300-\U0001F5FF"   # símbolos y pictogramas
    "\U0001F680-\U0001F6FF"   # transporte y mapas
    "\U0001F700-\U0001F77F"   # alquimia
    "\U0001F780-\U0001F7FF"   # formas geométricas extendidas
    "\U0001F800-\U0001F8FF"   # flechas suplementarias
    "\U0001F900-\U0001F9FF"   # símbolos suplementarios
    "\U0001FA00-\U0001FA6F"   # símbolos de ajedrez
    "\U0001FA70-\U0001FAFF"   # símbolos adicionales
    "\U00002702-\U000027B0"   # dingbats
    "\U000024C2-\U0001F251"   # caracteres encerrados
    "\U0001F004"              # mahjong
    "\U0001F0CF"              # joker
    "\U00002500-\U00002BEF"   # símbolos varios
    "\U00002702-\U000027B0"
    "\U0000200D"              # zero-width joiner
    "\U0000FE0F"              # variation selector
    "]+",
    flags=re.UNICODE,
)

# ID de video al final del título: [xxxxxxx] o (xxxxxxx)
_VIDEO_ID_PATTERN = re.compile(r"[\[\(][a-zA-Z0-9_\-]{6,12}[\]\)]")


def sanitize_filename(name: str) -> str:
    """
    Transforma un título de video en un nombre de archivo limpio:

    Pasos:
      1. Normaliza caracteres Unicode compuestos (é → e + ´ → e)
      2. Elimina emojis
      3. Elimina comillas simples y dobles
      4. Elimina el ID de video al final (ej. [xhR1INy])
      5. Reemplaza espacios (y grupos de espacios) con _
      6. Elimina cualquier carácter que no sea a-z, A-Z, 0-9, _ o -
      7. Colapsa múltiples _ consecutivos en uno solo
      8. Elimina _ al inicio o al final
    """
    # 1. Normalización Unicode NFKD para descomponer caracteres acentuados
    name = unicodedata.normalize("NFKD", name)
    name = name.encode("ascii", "ignore").decode("ascii")

    # 2. Eliminar emojis (antes de la normalización ya quedan, pero por si acaso)
    name = _EMOJI_PATTERN.sub("", name)

    # 3. Eliminar comillas simples y dobles
    name = re.sub(r"[\"'`´]", "", name)

    # 4. Eliminar ID de video tipo [xhR1INy] o (abc123)
    name = _VIDEO_ID_PATTERN.sub("", name)

    # 5. Reemplazar espacios y guiones por _
    name = re.sub(r"[\s\-]+", "_", name)

    # 6. Eliminar caracteres que no sean alfanuméricos, _ o -
    name = re.sub(r"[^a-zA-Z0-9_]", "", name)

    # 7. Colapsar múltiples _ consecutivos
    name = re.sub(r"_+", "_", name)

    # 8. Limpiar bordes
    name = name.strip("_")

    return name


# ─────────────────────────────────────────────
#  CONSTRUCCIÓN DEL COMANDO yt-dlp
# ─────────────────────────────────────────────

def build_ytdlp_command(
    ytdlp_path: str,
    url: str,
    output_dir: str,
    quality: str,
    audio_only: bool,
    no_playlist: bool,
) -> list[str]:
    """Construye la lista de argumentos para yt-dlp."""

    # Plantilla de salida: guardamos en output_dir con título limpio
    output_template = os.path.join(output_dir, "%(title)s.%(ext)s")

    cmd = [
        ytdlp_path,

        # ── Limpieza de nombre ──────────────────────────────────────
        "--replace-in-metadata", "title",
        r"""[\"'`´\U0001F600-\U0001FAFFF\U00002702-\U000027B0]+""",
        "",

        "--replace-in-metadata", "title",
        r"[\s\-]+",
        "_",

        "--replace-in-metadata", "title",
        r"[^a-zA-Z0-9_]",
        "",

        "--replace-in-metadata", "title",
        r"_+",
        "_",

        # Seguridad extra: restrict-filenames limpia lo que quede
        "--restrict-filenames",

        # ── Salida ─────────────────────────────────────────────────
        "-o", output_template,

        # ── Comportamiento ─────────────────────────────────────────
        "--no-overwrites",          # no sobreescribir si ya existe
        "--continue",               # reanudar descargas parciales
        "--no-part",                # sin archivos .part
        "--embed-thumbnail",        # incrustar miniatura si es posible
        "--add-metadata",           # añadir metadatos al archivo

        # ── Progreso legible ───────────────────────────────────────
        "--newline",                # una línea por porcentaje
        "--progress",
    ]

    # ── Solo playlist o video individual ───────────────────────────
    if no_playlist:
        cmd += ["--no-playlist"]

    # ── Calidad de video ───────────────────────────────────────────
    if audio_only:
        cmd += [
            "--extract-audio",
            "--audio-format", "mp3",
            "--audio-quality", "0",   # mejor calidad
        ]
    else:
        if quality == "best":
            cmd += ["-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"]
        elif quality == "1080":
            cmd += ["-f", "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080]"]
        elif quality == "720":
            cmd += ["-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]"]
        elif quality == "480":
            cmd += ["-f", "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480]"]
        else:
            cmd += ["-f", "best"]

        # Fusionar streams en mp4
        cmd += ["--merge-output-format", "mp4"]

    cmd.append(url)
    return cmd


# ─────────────────────────────────────────────
#  EJECUCIÓN Y CAPTURA DE NOMBRE FINAL
# ─────────────────────────────────────────────

def run_download(cmd: list[str], output_dir: str) -> str | None:
    """
    Ejecuta yt-dlp y devuelve la ruta del archivo descargado.
    Captura la línea '[download] Destination:' para saber el nombre real.
    """
    print("\n🚀  Iniciando descarga...\n")
    print("Comando:", " ".join(cmd), "\n")
    print("─" * 60)

    downloaded_file = None

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        for line in process.stdout:
            line = line.rstrip()

            # Capturar el nombre del archivo de destino
            if "[download] Destination:" in line:
                downloaded_file = line.split("[download] Destination:")[-1].strip()

            # Capturar fusión de streams
            if "[Merger] Merging formats into" in line:
                downloaded_file = line.split("[Merger] Merging formats into")[-1].strip().strip('"')

            # Mostrar líneas relevantes con colores ANSI básicos
            if line.startswith("[download]") or line.startswith("[info]"):
                print(f"\033[36m{line}\033[0m")   # cyan
            elif line.startswith("[error]") or line.startswith("ERROR"):
                print(f"\033[31m{line}\033[0m")   # rojo
            elif line.startswith("[ffmpeg]") or line.startswith("[Merger]"):
                print(f"\033[33m{line}\033[0m")   # amarillo
            elif line.strip():
                print(line)

        process.wait()

        if process.returncode != 0:
            print(f"\n\033[31m❌  yt-dlp terminó con código de error {process.returncode}\033[0m")
            return None

    except KeyboardInterrupt:
        print("\n\033[33m⚠️  Descarga cancelada por el usuario.\033[0m")
        sys.exit(0)
    except Exception as e:
        print(f"\n\033[31m❌  Error inesperado al ejecutar yt-dlp: {e}\033[0m")
        return None

    return downloaded_file


# ─────────────────────────────────────────────
#  RENOMBRADO FINAL (doble seguridad)
# ─────────────────────────────────────────────

def final_rename(filepath: str) -> str:
    """
    Aplica sanitize_filename() sobre el nombre real del archivo descargado.
    Esto cubre casos donde yt-dlp no pudo limpiar el título completamente.
    """
    if not filepath or not os.path.exists(filepath):
        return filepath

    directory = os.path.dirname(filepath)
    basename = os.path.basename(filepath)
    name, ext = os.path.splitext(basename)

    clean_name = sanitize_filename(name)

    if not clean_name:
        clean_name = "video_descargado"

    new_basename = f"{clean_name}{ext}"
    new_filepath = os.path.join(directory, new_basename)

    if new_filepath == filepath:
        return filepath  # ya estaba limpio

    # Evitar sobreescribir si el destino ya existe
    counter = 1
    base_clean = clean_name
    while os.path.exists(new_filepath):
        clean_name = f"{base_clean}_{counter}"
        new_basename = f"{clean_name}{ext}"
        new_filepath = os.path.join(directory, new_basename)
        counter += 1

    os.rename(filepath, new_filepath)
    return new_filepath


# ─────────────────────────────────────────────
#  ARGUMENTOS DE LÍNEA DE COMANDOS
# ─────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="youtube_download.py",
        description="Descarga videos con yt-dlp y limpia los nombres de archivo automáticamente.",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
Ejemplos:
  python3 youtube_download.py https://youtu.be/xyz
  python3 youtube_download.py https://youtu.be/xyz -q 720
  python3 youtube_download.py https://youtu.be/xyz --audio-only
  python3 youtube_download.py https://youtu.be/xyz -o ~/Videos
  python3 youtube_download.py https://youtu.be/xyz --no-playlist
        """,
    )

    parser.add_argument(
        "url",
        help="URL del video o playlist a descargar.",
    )
    parser.add_argument(
        "-o", "--output-dir",
        default=".",
        metavar="DIRECTORIO",
        help="Directorio de destino (default: directorio actual).",
    )
    parser.add_argument(
        "-q", "--quality",
        choices=["best", "1080", "720", "480"],
        default="best",
        help="Calidad del video (default: best).",
    )
    parser.add_argument(
        "--audio-only",
        action="store_true",
        help="Descargar solo audio en formato MP3.",
    )
    parser.add_argument(
        "--no-playlist",
        action="store_true",
        help="Descargar solo el video individual, ignorar la playlist.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Mostrar el comando que se ejecutaría sin descargar.",
    )

    return parser.parse_args()


# ─────────────────────────────────────────────
#  PUNTO DE ENTRADA
# ─────────────────────────────────────────────

def main() -> None:
    args = parse_args()

    # ── Verificar dependencias ─────────────────────────────────────
    ytdlp_path = check_dependency("yt-dlp")
    check_dependency("ffmpeg")

    # ── Preparar directorio de salida ──────────────────────────────
    output_dir = os.path.expanduser(args.output_dir)
    os.makedirs(output_dir, exist_ok=True)

    print(f"\033[32m✔  yt-dlp encontrado:\033[0m {ytdlp_path}")
    print(f"\033[32m✔  Directorio de salida:\033[0m {os.path.abspath(output_dir)}")
    print(f"\033[32m✔  URL:\033[0m {args.url}")
    print(f"\033[32m✔  Calidad:\033[0m {'audio MP3' if args.audio_only else args.quality}")

    # ── Construir comando ──────────────────────────────────────────
    cmd = build_ytdlp_command(
        ytdlp_path=ytdlp_path,
        url=args.url,
        output_dir=output_dir,
        quality=args.quality,
        audio_only=args.audio_only,
        no_playlist=args.no_playlist,
    )

    # ── Modo dry-run ───────────────────────────────────────────────
    if args.dry_run:
        print("\n🔍  Modo dry-run — comando que se ejecutaría:\n")
        print(" \\\n  ".join(cmd))
        sys.exit(0)

    # ── Ejecutar descarga ──────────────────────────────────────────
    downloaded_file = run_download(cmd, output_dir)

    # ── Renombrado final de seguridad ──────────────────────────────
    if downloaded_file:
        final_path = final_rename(downloaded_file)
        print("\n" + "─" * 60)
        print(f"\033[32m✅  Descarga completada:\033[0m")
        print(f"    {os.path.abspath(final_path)}")
    else:
        print("\n\033[33m⚠️  No se pudo confirmar el archivo descargado.")
        print(f"   Revisa el directorio: {os.path.abspath(output_dir)}\033[0m")
        sys.exit(1)


if __name__ == "__main__":
    main()
