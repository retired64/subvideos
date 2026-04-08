#!/usr/bin/env python3
"""
Generador de subtítulos en español — con resiliencia de red completa
Uso: python subtitulos.py <video.mp4> <idioma-origen>
Ejemplo: python subtitulos.py video.mp4 ru
Idiomas comunes: en, ru, fr, de, ja, zh, pt, it, ko

Diseñado para funcionar en conexiones lentas (54 kbps–300 KB/s) e inestables.
Características de red:
  • Reintentos automáticos con backoff exponencial + jitter
  • Chunking adaptativo del audio para conexiones lentas
  • Checkpoint/resume: si se cae a mitad, continúa donde quedó
  • Timeout dinámico basado en tamaño del archivo
  • Detección de red antes de cada operación crítica
  • Circuit breaker para no saturar una conexión ya caída
"""

import subprocess
import sys
import os
import re
import json
import time
import math
import random
import socket
import hashlib
import functools
import threading
from typing import Optional, Callable, Any, TypeVar
from groq import Groq

# ============================================================================
# CONFIGURACIÓN GLOBAL DE RED
# ============================================================================

# Velocidad mínima esperada en bytes/segundo (54 kbps = 6,750 B/s)
VELOCIDAD_MINIMA_BPS = 6_750

# Timeouts base (se escalan por tamaño de archivo)
TIMEOUT_BASE_TRANSCRIPCION = 120   # segundos base para archivos pequeños
TIMEOUT_BASE_TRADUCCION    = 45    # segundos por lote de traducción
TIMEOUT_PING               = 5     # para verificar conectividad

# Política de reintentos
MAX_REINTENTOS             = 6     # intentos máximos por operación
BACKOFF_BASE               = 2.0   # base del backoff exponencial
BACKOFF_MAX                = 120   # espera máxima entre reintentos (2 min)
JITTER_FACTOR              = 0.3   # ±30% de variación aleatoria

# Circuit breaker
UMBRAL_FALLOS_CIRCUIT      = 4     # fallos consecutivos para abrir el circuito
TIEMPO_RESET_CIRCUIT       = 60    # segundos antes de intentar de nuevo

# Chunking de audio para uploads lentos
CHUNK_MAX_MB               = 8     # tamaño máximo por chunk en MB

# Directorio de checkpoints
DIR_CHECKPOINTS            = ".subtitulos_cache"

# ============================================================================
# DECORADORES DE RESILIENCIA
# ============================================================================

F = TypeVar('F', bound=Callable[..., Any])


def con_reintentos(
    max_intentos: int = MAX_REINTENTOS,
    backoff_base: float = BACKOFF_BASE,
    backoff_max: float = BACKOFF_MAX,
    jitter: float = JITTER_FACTOR,
    excepciones_fatales: tuple = (KeyboardInterrupt, SystemExit),
    etiqueta: str = ""
) -> Callable[[F], F]:
    """
    Decorador de reintentos con backoff exponencial + jitter aleatorio.

    Fórmula de espera:
        t = min(backoff_base ** intento, backoff_max) * (1 ± jitter)

    El jitter evita que múltiples procesos simultáneos saturen el servidor
    exactamente al mismo tiempo (thundering herd problem).

    Excepciones fatales (KeyboardInterrupt, SystemExit) no se reintentan.
    """
    def decorador(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            nombre      = etiqueta or func.__name__
            ultimo_error = None

            for intento in range(1, max_intentos + 1):
                try:
                    return func(*args, **kwargs)

                except excepciones_fatales:
                    raise

                except Exception as e:
                    ultimo_error = e
                    es_ultimo    = intento == max_intentos

                    if es_ultimo:
                        print(f"\n❌ [{nombre}] Falló tras {max_intentos} intentos.")
                        print(f"   Último error: {type(e).__name__}: {e}")
                        raise

                    # Backoff exponencial con jitter aleatorio
                    espera_base = min(backoff_base ** intento, backoff_max)
                    variacion   = espera_base * jitter * random.uniform(-1, 1)
                    espera      = max(1.0, espera_base + variacion)

                    print(f"\n  ⚠️  [{nombre}] Intento {intento}/{max_intentos} falló.")
                    print(f"     Error: {type(e).__name__}: {e}")
                    print(f"     ⏳ Reintentando en {espera:.1f}s...")
                    time.sleep(espera)

        return wrapper  # type: ignore
    return decorador


class CircuitBreaker:
    """
    Patrón Circuit Breaker para servicios de red.

    Estados:
      CERRADO     → operación normal
      ABIERTO     → demasiados fallos, rechaza llamadas inmediatamente
      SEMIABIERTO → período de prueba tras el timeout de reset

    Evita martillar una API/servidor que ya está caído o una red saturada,
    ahorrando tiempo y preservando quota de la API.
    """

    CERRADO     = "CERRADO"
    ABIERTO     = "ABIERTO"
    SEMIABIERTO = "SEMIABIERTO"

    def __init__(
        self,
        umbral_fallos: int = UMBRAL_FALLOS_CIRCUIT,
        tiempo_reset: float = TIEMPO_RESET_CIRCUIT,
        nombre: str = "CircuitBreaker"
    ):
        self.nombre        = nombre
        self.umbral_fallos = umbral_fallos
        self.tiempo_reset  = tiempo_reset
        self._estado       = self.CERRADO
        self._fallos       = 0
        self._ultimo_fallo = 0.0
        self._lock         = threading.Lock()

    @property
    def estado(self) -> str:
        with self._lock:
            if self._estado == self.ABIERTO:
                if time.time() - self._ultimo_fallo >= self.tiempo_reset:
                    self._estado = self.SEMIABIERTO
                    print(f"  🔄 [{self.nombre}] Circuit breaker → SEMIABIERTO (probando...)")
            return self._estado

    def registrar_exito(self):
        with self._lock:
            self._fallos = 0
            if self._estado != self.CERRADO:
                print(f"  ✅ [{self.nombre}] Circuit breaker → CERRADO (recuperado)")
            self._estado = self.CERRADO

    def registrar_fallo(self):
        with self._lock:
            self._fallos      += 1
            self._ultimo_fallo = time.time()
            if self._fallos >= self.umbral_fallos:
                if self._estado != self.ABIERTO:
                    print(f"\n  🔴 [{self.nombre}] Circuit breaker → ABIERTO")
                    print(f"     ({self._fallos} fallos — esperando {self.tiempo_reset}s)")
                self._estado = self.ABIERTO

    def puede_llamar(self) -> bool:
        estado = self.estado
        if estado in (self.CERRADO, self.SEMIABIERTO):
            return True
        restante = self.tiempo_reset - (time.time() - self._ultimo_fallo)
        print(f"  🔴 [{self.nombre}] Circuito ABIERTO — reintentando en {restante:.0f}s")
        return False

    def __call__(self, func: F) -> F:
        """También usable como decorador directo."""
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if not self.puede_llamar():
                raise RuntimeError(
                    f"[{self.nombre}] Circuit breaker ABIERTO — operación bloqueada"
                )
            try:
                resultado = func(*args, **kwargs)
                self.registrar_exito()
                return resultado
            except Exception:
                self.registrar_fallo()
                raise
        return wrapper  # type: ignore


# Circuit breakers globales (uno por servicio de Groq)
cb_transcripcion = CircuitBreaker(nombre="Groq-Whisper")
cb_traduccion    = CircuitBreaker(nombre="Groq-LLM")


# ============================================================================
# UTILIDADES DE RED
# ============================================================================

def calcular_timeout_dinamico(ruta_archivo: str, velocidad_bps: int = VELOCIDAD_MINIMA_BPS) -> int:
    """
    Timeout razonable basado en tamaño del archivo y velocidad mínima esperada.

        timeout = (bytes / bps) * factor_seguridad + overhead_base
    """
    try:
        tamanio = os.path.getsize(ruta_archivo)
    except OSError:
        return TIMEOUT_BASE_TRANSCRIPCION

    segundos_transfer = tamanio / velocidad_bps
    factor_seguridad  = 3.0
    overhead_base     = 30

    timeout = int(segundos_transfer * factor_seguridad + overhead_base)
    timeout = max(timeout, TIMEOUT_BASE_TRANSCRIPCION)
    timeout = min(timeout, 900)  # máximo 15 min

    mb = tamanio / (1024 * 1024)
    print(f"  📡 Timeout dinámico: {timeout}s para {mb:.1f} MB "
          f"@ {velocidad_bps/1000:.1f} kB/s mínimos")
    return timeout


def verificar_conectividad(host: str = "api.groq.com", puerto: int = 443) -> bool:
    """Verifica conectividad TCP al endpoint de la API (más confiable que ping)."""
    try:
        sock = socket.create_connection((host, puerto), timeout=TIMEOUT_PING)
        sock.close()
        return True
    except (socket.timeout, socket.error, OSError):
        return False


def esperar_conectividad(
    intentos: int = 20,
    intervalo_base: float = 10.0,
    host: str = "api.groq.com"
) -> None:
    """
    Bloquea hasta recuperar conectividad o agotar intentos.
    Usa backoff lineal incremental para no desperdiciar recursos.
    """
    for i in range(1, intentos + 1):
        if verificar_conectividad(host):
            if i > 1:
                print(f"  ✅ Conectividad restaurada (intento {i})")
            return

        espera = min(intervalo_base * i, 120)
        print(f"  📶 Sin conexión ({host}) — intento {i}/{intentos} "
              f"— reintentando en {espera:.0f}s...")
        time.sleep(espera)

    raise RuntimeError(
        f"❌ Sin conexión con {host} tras {intentos} intentos.\n"
        "   Verifica tu internet y vuelve a ejecutar el script."
    )


# ============================================================================
# SISTEMA DE CHECKPOINTS (resume automático)
# ============================================================================

class GestorCheckpoint:
    """
    Persiste el progreso en disco para reanudar si el proceso se interrumpe.

    Estructura del JSON:
    {
        "segmentos_originales": [...],   # tras transcripción exitosa
        "lotes_traducidos": {            # lotes traducidos exitosamente
            "0":  [...],
            "10": [...],
            ...
        },
        "timestamp": 1234567890
    }

    Escritura atómica: escribe a .tmp y luego os.replace() para evitar
    corrupción si el proceso se interrumpe durante el guardado.
    """

    def __init__(self, video_path: str, idioma: str):
        os.makedirs(DIR_CHECKPOINTS, exist_ok=True)
        video_hash     = self._hash_archivo(video_path)
        nombre_archivo = f"{video_hash}_{idioma}.json"
        self.ruta      = os.path.join(DIR_CHECKPOINTS, nombre_archivo)
        self._datos    = self._cargar()

    def _hash_archivo(self, ruta: str) -> str:
        """SHA-256 de los primeros 512 KB (rápido para videos grandes)."""
        h = hashlib.sha256()
        try:
            with open(ruta, 'rb') as f:
                h.update(f.read(524_288))
        except OSError:
            h.update(ruta.encode())
        return h.hexdigest()[:16]

    def _cargar(self) -> dict:
        if os.path.exists(self.ruta):
            try:
                with open(self.ruta, 'r', encoding='utf-8') as f:
                    datos = json.load(f)
                print(f"  💾 Checkpoint encontrado — se reanudará el proceso")
                return datos
            except (json.JSONDecodeError, OSError):
                pass
        return {"segmentos_originales": None, "lotes_traducidos": {}}

    def _guardar(self):
        self._datos["timestamp"] = int(time.time())
        ruta_tmp = self.ruta + ".tmp"
        try:
            with open(ruta_tmp, 'w', encoding='utf-8') as f:
                json.dump(self._datos, f, ensure_ascii=False, indent=2)
            os.replace(ruta_tmp, self.ruta)  # atómico en POSIX y Windows
        except OSError as e:
            print(f"  ⚠️  No se pudo guardar checkpoint: {e}")

    def tiene_transcripcion(self) -> bool:
        return bool(self._datos.get("segmentos_originales"))

    def obtener_transcripcion(self) -> list:
        return self._datos.get("segmentos_originales", [])

    def guardar_transcripcion(self, segmentos: list):
        self._datos["segmentos_originales"] = segmentos
        self._guardar()
        print(f"  💾 Transcripción guardada en checkpoint")

    def lote_ya_traducido(self, offset: int) -> bool:
        return str(offset) in self._datos.get("lotes_traducidos", {})

    def obtener_lote_traducido(self, offset: int) -> list:
        return self._datos["lotes_traducidos"].get(str(offset), [])

    def guardar_lote_traducido(self, offset: int, segmentos: list):
        if "lotes_traducidos" not in self._datos:
            self._datos["lotes_traducidos"] = {}
        self._datos["lotes_traducidos"][str(offset)] = segmentos
        self._guardar()

    def limpiar(self):
        try:
            if os.path.exists(self.ruta):
                os.remove(self.ruta)
                print(f"  🗑️  Checkpoint eliminado (proceso completado)")
        except OSError:
            pass


# ============================================================================
# API KEY
# ============================================================================

def cargar_api_key() -> str:
    posibles_rutas = [
        'api_key.txt',
        '.groq_api_key',
        os.path.expanduser('~/.groq_api_key'),
        'key',
    ]
    for ruta in posibles_rutas:
        if os.path.exists(ruta):
            try:
                with open(ruta, 'r') as f:
                    key = f.read().strip()
                    if key:
                        print(f"✓ API key cargada desde: {ruta}")
                        return key
            except Exception as e:
                print(f"⚠️  Error al leer {ruta}: {e}")
    print("❌ No se encontró la API key.")
    print("   Crea un archivo api_key.txt con tu key de Groq.")
    sys.exit(1)


API_KEY = cargar_api_key()


# ============================================================================
# FILTRO DE SEGMENTOS INVÁLIDOS
# ============================================================================

RANGOS_NO_DESEADOS = [
    (0x4E00, 0x9FFF),
    (0x3040, 0x30FF),
    (0x0400, 0x04FF),
    (0xAC00, 0xD7AF),
    (0x0600, 0x06FF),
    (0x0900, 0x097F),
]

ALUCINACIONES_WHISPER = {
    "thank you", "thanks for watching", "subscribe", "like and subscribe",
    "see you next time", "goodbye", "bye", "you", "i", "the", "a",
    "gracias", "suscríbete", "hasta la próxima",
    "...", "…", "♪", "♫", "[ music ]", "[music]", "[silence]",
    "[applause]", "[laughter]", "[noise]", "[inaudible]",
}


def contiene_caracteres_no_deseados(texto: str, idioma_origen: str) -> bool:
    rangos = list(RANGOS_NO_DESEADOS)
    idiomas_cirilicos = {"ru", "bg", "sr", "uk", "mk", "be"}
    if idioma_origen.lower() in idiomas_cirilicos:
        rangos = [(s, e) for s, e in rangos if s != 0x0400]
    for char in texto:
        cp = ord(char)
        for inicio, fin in rangos:
            if inicio <= cp <= fin:
                return True
    return False


def es_segmento_valido(seg: dict, idioma_origen: str) -> bool:
    texto = seg.get('text', '').strip()
    if not texto:
        return False
    if not re.sub(r'[\W_]', '', texto, flags=re.UNICODE):
        return False
    letras = re.sub(
        r'[^a-záéíóúàèìòùâêîôûäëïöüñçěšžýůřőű\u0400-\u04FF]',
        '', texto.lower(), flags=re.IGNORECASE | re.UNICODE
    )
    if len(letras) < 2:
        return False
    duracion = seg.get('end', 0) - seg.get('start', 0)
    if duracion < 0.4 and len(texto) < 4:
        return False
    if texto.lower().strip(" .,!?…") in ALUCINACIONES_WHISPER:
        return False
    if contiene_caracteres_no_deseados(texto, idioma_origen):
        return False
    cjk = sum(1 for c in texto if 0x4E00 <= ord(c) <= 0x9FFF)
    if cjk > 0 and cjk / len(texto) > 0.3:
        return False
    return True


def filtrar_segmentos(segments: list, idioma_origen: str) -> list:
    validos     = [s for s in segments if es_segmento_valido(s, idioma_origen)]
    descartados = len(segments) - len(validos)
    if descartados:
        print(f"  ⚠️  {descartados} segmento(s) descartados (ruido/gestos/artefactos)")
    return validos


# ============================================================================
# EXTRACCIÓN Y CHUNKING DE AUDIO
# ============================================================================

def extraer_audio(video_path: str) -> str:
    """Extrae audio optimizado para upload lento: mono, 16kHz, 64kbps MP3."""
    audio_path = "audio_temp.mp3"
    print(f"📹 Extrayendo audio de: {video_path}")
    cmd = [
        'ffmpeg', '-i', video_path,
        '-vn', '-acodec', 'libmp3lame',
        '-ar', '16000', '-ac', '1', '-b:a', '64k',
        '-y', audio_path
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        size_mb = os.path.getsize(audio_path) / (1024 * 1024)
        print(f"✓ Audio extraído ({size_mb:.2f} MB)")
        return audio_path
    except subprocess.CalledProcessError as e:
        print(f"❌ Error al extraer audio: {e.stderr}")
        sys.exit(1)


def dividir_audio_en_chunks(audio_path: str) -> list:
    """
    Divide el audio en fragmentos si supera CHUNK_MAX_MB.
    Usa ffmpeg -acodec copy para no re-encodear (instantáneo).
    Retorna [audio_path] si el archivo ya es suficientemente pequeño.
    """
    tamanio_mb = os.path.getsize(audio_path) / (1024 * 1024)

    if tamanio_mb <= CHUNK_MAX_MB:
        return [audio_path]

    print(f"  ✂️  Audio grande ({tamanio_mb:.1f} MB) → "
          f"dividiendo en chunks de {CHUNK_MAX_MB} MB...")

    cmd_dur = [
        'ffprobe', '-v', 'quiet', '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1', audio_path
    ]
    try:
        r          = subprocess.run(cmd_dur, capture_output=True, text=True, check=True)
        duracion_s = float(r.stdout.strip())
    except Exception as e:
        print(f"  ⚠️  No se pudo obtener duración ({e}) — enviando sin dividir")
        return [audio_path]

    ratio_dur     = CHUNK_MAX_MB / tamanio_mb
    dur_chunk     = max(duracion_s * ratio_dur, 60)  # mínimo 1 minuto
    num_chunks    = math.ceil(duracion_s / dur_chunk)
    base          = os.path.splitext(audio_path)[0]
    chunks        = []

    for idx in range(num_chunks):
        inicio     = idx * dur_chunk
        ruta_chunk = f"{base}_chunk{idx:03d}.mp3"
        cmd_split  = [
            'ffmpeg', '-i', audio_path,
            '-ss', str(inicio), '-t', str(dur_chunk),
            '-acodec', 'copy', '-y', ruta_chunk
        ]
        try:
            subprocess.run(cmd_split, check=True, capture_output=True, text=True)
            mb = os.path.getsize(ruta_chunk) / (1024 * 1024)
            print(f"    Chunk {idx+1}/{num_chunks}: {mb:.1f} MB")
            chunks.append(ruta_chunk)
        except subprocess.CalledProcessError as e:
            print(f"  ⚠️  Error en chunk {idx}: {e.stderr}")

    return chunks if chunks else [audio_path]


# ============================================================================
# TRANSCRIPCIÓN CON RESILIENCIA COMPLETA
# ============================================================================

@con_reintentos(etiqueta="Whisper-API")
def _llamar_whisper(client: Groq, audio_path: str, idioma: str, timeout: int) -> dict:
    """Llamada atómica a Whisper. El decorador @con_reintentos actúa aquí."""
    if not cb_transcripcion.puede_llamar():
        raise RuntimeError("Circuit breaker de transcripción abierto")

    try:
        with open(audio_path, "rb") as f:
            datos = f.read()

        transcription = client.with_options(timeout=timeout).audio.transcriptions.create(
            file=(os.path.basename(audio_path), datos),
            model="whisper-large-v3-turbo",
            language=idioma,
            response_format="verbose_json",
            timestamp_granularities=["segment"]
        )
        cb_transcripcion.registrar_exito()

    except Exception:
        cb_transcripcion.registrar_fallo()
        raise

    if hasattr(transcription, 'model_dump'):
        return transcription.model_dump()
    elif hasattr(transcription, 'dict'):
        return transcription.dict()
    return transcription


def transcribir_con_timestamps(audio_path: str, idioma_origen: str, checkpoint: GestorCheckpoint) -> list:
    """
    Transcribe con soporte de:
      ✓ Checkpoint/resume
      ✓ Chunking automático para archivos grandes
      ✓ Verificación de conectividad previa
      ✓ Timeout dinámico por tamaño
      ✓ Reintentos exponenciales (vía decorador)
      ✓ Circuit breaker
    """
    if checkpoint.tiene_transcripcion():
        segs = checkpoint.obtener_transcripcion()
        print(f"  ♻️  Transcripción recuperada del checkpoint ({len(segs)} segmentos)")
        return segs

    print(f"🎤 Transcribiendo con Whisper (idioma: {idioma_origen})...")
    print("  📡 Verificando conectividad con api.groq.com...")
    esperar_conectividad()

    client  = Groq(api_key=API_KEY)
    chunks  = dividir_audio_en_chunks(audio_path)
    todos   = []
    offset  = 0.0

    for idx, chunk_path in enumerate(chunks):
        if len(chunks) > 1:
            print(f"\n  📤 Subiendo chunk {idx+1}/{len(chunks)}: {chunk_path}")

        timeout = calcular_timeout_dinamico(chunk_path)

        try:
            resultado = _llamar_whisper(client, chunk_path, idioma_origen, timeout)
        except Exception as e:
            print(f"\n❌ No se pudo transcribir chunk {idx+1}: {e}")
            sys.exit(1)

        segs_chunk = resultado.get('segments', [])

        # Ajustar timestamps al offset acumulado del chunk anterior
        if offset > 0:
            for seg in segs_chunk:
                seg['start'] = seg.get('start', 0) + offset
                seg['end']   = seg.get('end', 0)   + offset

        todos.extend(segs_chunk)

        # Calcular offset para el próximo chunk
        if len(chunks) > 1:
            cmd_dur = [
                'ffprobe', '-v', 'quiet', '-show_entries', 'format=duration',
                '-of', 'default=noprint_wrappers=1:nokey=1', chunk_path
            ]
            try:
                r      = subprocess.run(cmd_dur, capture_output=True, text=True, check=True)
                offset += float(r.stdout.strip())
            except Exception:
                if segs_chunk:
                    offset = segs_chunk[-1].get('end', offset)

            # Limpiar chunk temporal
            if chunk_path != audio_path:
                try:
                    os.remove(chunk_path)
                except OSError:
                    pass

    print(f"✓ Transcripción completada: {len(todos)} segmentos")
    checkpoint.guardar_transcripcion(todos)
    return todos


# ============================================================================
# TRADUCCIÓN CON RESILIENCIA COMPLETA
# ============================================================================

SYSTEM_PROMPT_TRADUCCION = (
    "Eres un traductor profesional especializado en subtítulos audiovisuales. "
    "Tu única función es traducir con FIDELIDAD ABSOLUTA al español. "
    "REGLAS ESTRICTAS que debes seguir sin excepción:\n"
    "1. Traduce TODO el contenido tal como está, incluyendo groserías, insultos, "
    "lenguaje vulgar, jerga callejera y expresiones coloquiales.\n"
    "2. NUNCA censures palabras con asteriscos ni las reemplaces por sinónimos suaves.\n"
    "3. NUNCA omitas ni resumas ningún segmento, por muy ofensivo que parezca.\n"
    "4. Mantén el tono, la agresividad y el estilo del hablante original.\n"
    "5. Mantén el formato [número] al inicio de cada línea sin excepción.\n"
    "6. NO agregues advertencias, comentarios, notas ni explicaciones de ningún tipo.\n"
    "7. Responde ÚNICAMENTE con las líneas traducidas en formato [número] texto.\n"
    "8. Si una línea contiene únicamente sonidos no verbales (tos, suspiro, llanto, "
    "gemido, chasquido, onomatopeya) que no forman una palabra real del idioma de "
    "origen, escribe exactamente: [número] —\n"
    "9. NUNCA escribas 'muy corto', 'inaudible', 'sin traducción', caracteres chinos "
    "ni ningún texto que no sea la traducción real al español o el guion — para "
    "sonidos no verbales.\n"
    "Recuerda: censurar, suavizar o inventar contenido es un ERROR PROFESIONAL grave."
)


def limpiar_traduccion(texto: str) -> str:
    if not texto:
        return ""
    texto = texto.strip()
    frases_invalidas = {
        "muy corto", "muy corto.", "sin traducción", "sin traduccion",
        "inaudible", "[inaudible]", "[ruido]", "[música]", "[music]",
        "[silencio]", "...", "…", "n/a", "none", "null",
        "no hay nada", "no hay contenido", "sin contenido",
    }
    if texto.lower().strip("[]().,! ") in frases_invalidas:
        return ""
    cjk = sum(1 for c in texto if 0x4E00 <= ord(c) <= 0x9FFF)
    if cjk > 0 and cjk / len(texto) > 0.25:
        return ""
    return texto


@con_reintentos(etiqueta="LLM-Traducción")
def _llamar_llm_traduccion(client: Groq, texto_combinado: str) -> str:
    """Llamada atómica al LLM de traducción."""
    if not cb_traduccion.puede_llamar():
        raise RuntimeError("Circuit breaker de traducción abierto")
    try:
        response = client.with_options(timeout=TIMEOUT_BASE_TRADUCCION).chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT_TRADUCCION},
                {"role": "user",   "content": f"Traduce estos subtítulos al español:\n\n{texto_combinado}"}
            ],
            temperature=0.1,
            max_tokens=2000
        )
        cb_traduccion.registrar_exito()
        return response.choices[0].message.content.strip()
    except Exception:
        cb_traduccion.registrar_fallo()
        raise


def _procesar_respuesta_lote(batch: list, traduccion: str) -> list:
    """Parsea la respuesta del LLM y construye segmentos traducidos del lote."""
    lineas     = traduccion.split('\n')
    resultado  = []

    for j, seg in enumerate(batch):
        texto_traducido = None
        for linea in lineas:
            if linea.startswith(f"[{j}]"):
                texto_traducido = linea.replace(f"[{j}]", "").strip()
                break

        if texto_traducido is None:
            resultado.append(seg)
            continue

        texto_limpio = limpiar_traduccion(texto_traducido)

        if texto_limpio in ("—", "-", "–") or not texto_limpio:
            continue

        resultado.append({
            'start': seg['start'],
            'end':   seg['end'],
            'text':  texto_limpio
        })

    return resultado


def traducir_segmentos(segments: list, idioma_origen: str, checkpoint: GestorCheckpoint) -> list:
    """
    Traduce con:
      ✓ Filtrado previo de ruidos
      ✓ Checkpoint por lote
      ✓ Batch size adaptativo (reduce con errores, crece con éxito)
      ✓ Verificación de conectividad ante fallos consecutivos
      ✓ Reintentos exponenciales (vía decorador)
      ✓ Circuit breaker
    """
    print("🔍 Filtrando segmentos...")
    segments = filtrar_segmentos(segments, idioma_origen)
    print(f"🌐 Traduciendo {len(segments)} segmentos al español...")

    client               = Groq(api_key=API_KEY)
    segmentos_traducidos = []
    batch_size           = 10
    fallos_consecutivos  = 0
    i                    = 0

    while i < len(segments):
        batch = segments[i:i + batch_size]

        # ¿Lote ya traducido en sesión anterior?
        if checkpoint.lote_ya_traducido(i):
            lote_cache = checkpoint.obtener_lote_traducido(i)
            segmentos_traducidos.extend(lote_cache)
            print(f"  ♻️  Lote offset={i} recuperado del checkpoint")
            i += batch_size
            continue

        textos          = [seg['text'].strip() for seg in batch]
        texto_combinado = "\n".join([f"[{j}] {txt}" for j, txt in enumerate(textos)])

        try:
            traduccion     = _llamar_llm_traduccion(client, texto_combinado)
            segmentos_lote = _procesar_respuesta_lote(batch, traduccion)

            checkpoint.guardar_lote_traducido(i, segmentos_lote)
            segmentos_traducidos.extend(segmentos_lote)

            progreso = min(i + batch_size, len(segments))
            print(f"  → Traducidos: {progreso}/{len(segments)} "
                  f"(lote={batch_size})")

            # Backoff adaptativo positivo: aumentar lote si todo va bien
            fallos_consecutivos = 0
            batch_size = min(batch_size + 1, 15)
            i += len(batch)

        except Exception as e:
            fallos_consecutivos += 1
            print(f"\n  ⚠️  Fallo en lote offset={i}: {e}")

            # Reducir lote para aliviar la conexión
            batch_size = max(batch_size // 2, 3)
            print(f"     Reduciendo lote a {batch_size} segmentos")

            if fallos_consecutivos >= 3:
                print("  📡 Verificando conectividad...")
                try:
                    esperar_conectividad(intentos=10, intervalo_base=8)
                    fallos_consecutivos = 0
                except RuntimeError:
                    print("\n❌ Sin conexión prolongada. Progreso guardado.")
                    print(f"   Vuelve a ejecutar el script — continuará donde quedó.")
                    print(f"   Checkpoint: {checkpoint.ruta}")
                    sys.exit(1)
            # No avanzamos i → reintentamos el mismo lote (ahora más pequeño)

    print(f"✓ Traducción completada — {len(segmentos_traducidos)} subtítulos finales")
    return segmentos_traducidos


# ============================================================================
# GENERACIÓN DE SRT
# ============================================================================

def formato_tiempo_srt(segundos: float) -> str:
    horas   = int(segundos // 3600)
    minutos = int((segundos % 3600) // 60)
    segs    = int(segundos % 60)
    miliseg = int((segundos % 1) * 1000)
    return f"{horas:02d}:{minutos:02d}:{segs:02d},{miliseg:03d}"


def generar_srt(segments: list, output_path: str):
    print(f"📝 Generando SRT: {output_path}")
    with open(output_path, 'w', encoding='utf-8') as f:
        for i, segment in enumerate(segments, 1):
            inicio = formato_tiempo_srt(segment['start'])
            fin    = formato_tiempo_srt(segment['end'])
            texto  = segment['text'].strip()
            f.write(f"{i}\n{inicio} --> {fin}\n{texto}\n\n")
    print(f"✓ SRT creado con {len(segments)} subtítulos")


# ============================================================================
# LIMPIEZA
# ============================================================================

def limpiar(archivos: list):
    for archivo in archivos:
        if os.path.exists(archivo):
            try:
                os.remove(archivo)
            except OSError:
                pass
    print("🗑️  Archivos temporales eliminados")


# ============================================================================
# MAIN
# ============================================================================

def main():
    print("=" * 64)
    print("  GENERADOR DE SUBTÍTULOS EN ESPAÑOL")
    print("  (resiliencia de red — conexiones lentas/inestables)")
    print("=" * 64)

    if len(sys.argv) < 3:
        print("\n📖 Uso: python subtitulos.py <video.mp4> <idioma>")
        print("\nIdiomas comunes:")
        print("  en → inglés    ru → ruso      fr → francés")
        print("  de → alemán    ja → japonés   zh → chino")
        print("  pt → portugués it → italiano  ko → coreano")
        print("\nEjemplos:")
        print("  python subtitulos.py video.mp4 ru")
        print("  python subtitulos.py pelicula.mp4 en")
        print("\n💡 Si el proceso se interrumpe, vuélvelo a ejecutar con los")
        print("   mismos argumentos — continuará desde donde quedó.")
        sys.exit(1)

    video_path    = sys.argv[1]
    idioma_origen = sys.argv[2]

    if not os.path.exists(video_path):
        print(f"❌ El archivo '{video_path}' no existe")
        sys.exit(1)

    base_name  = os.path.splitext(video_path)[0]
    audio_path = "audio_temp.mp3"
    srt_temp   = f"{base_name}.{idioma_origen}.srt"
    srt_final  = f"{base_name}.es.srt"

    print(f"\n📂 Video: {video_path}")
    print(f"🌍 Idioma origen: {idioma_origen}")
    print(f"🎯 Salida: {srt_final}")
    print(f"📶 Modo red: tolerante a conexiones lentas/inestables\n")

    checkpoint = GestorCheckpoint(video_path, idioma_origen)

    # ── Pipeline ──────────────────────────────────────────────────────────
    audio_path    = extraer_audio(video_path)
    segments_orig = transcribir_con_timestamps(audio_path, idioma_origen, checkpoint)
    segments_es   = traducir_segmentos(segments_orig, idioma_origen, checkpoint)
    generar_srt(segments_es, srt_final)

    limpiar([audio_path, srt_temp])
    checkpoint.limpiar()
    # ──────────────────────────────────────────────────────────────────────

    print("\n" + "=" * 64)
    print("✅ LISTO")
    print("=" * 64)
    print(f"\n📁 Archivo generado:")
    print(f"   • {srt_final}")
    print(f"\n💡 Carga el .srt en VLC, MPV o cualquier reproductor.")


if __name__ == "__main__":
    main()
