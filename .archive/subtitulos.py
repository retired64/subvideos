#!/usr/bin/env python3
"""
Generador de subtítulos en español
Uso: python subtitulos.py <video.mp4> <idioma-origen>
Ejemplo: python subtitulos.py video.mp4 ru
Idiomas comunes: en, ru, fr, de, ja, zh, pt, it, ko
"""
import subprocess
import sys
import os
import re
import unicodedata
from groq import Groq

def cargar_api_key():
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
                continue
    print("❌ No se encontró la API key.")
    print("   Crea un archivo api_key.txt con tu key de Groq.")
    print("   Ejemplo: echo 'gsk_tu_key_aqui' > api_key.txt")
    sys.exit(1)

API_KEY = cargar_api_key()

# ---------------------------------------------------------------------------
# Filtro de segmentos inválidos (ruidos, gestos, artefactos de Whisper)
# ---------------------------------------------------------------------------

# Rangos Unicode que NO corresponden a ningún idioma occidental/eslavo/latino
RANGOS_NO_DESEADOS = [
    (0x4E00, 0x9FFF),   # CJK Unificado (chino/japonés/coreano)
    (0x3040, 0x30FF),   # Hiragana + Katakana
    (0x0400, 0x04FF),   # Cirílico — COMENTAR si procesas videos en ruso
    (0xAC00, 0xD7AF),   # Hangul coreano
    (0x0600, 0x06FF),   # Árabe
    (0x0900, 0x097F),   # Devanagari
]

# Frases que Whisper genera como alucinaciones en segmentos de silencio/ruido
ALUCINACIONES_WHISPER = {
    # Inglés
    "thank you", "thanks for watching", "subscribe", "like and subscribe",
    "see you next time", "goodbye", "bye", "you", "i", "the", "a",
    # Español (alucinaciones comunes)
    "gracias", "suscríbete", "hasta la próxima",
    # Genéricos
    "...", "…", "♪", "♫", "[ music ]", "[music]", "[silence]",
    "[applause]", "[laughter]", "[noise]", "[inaudible]",
}

def contiene_caracteres_no_deseados(texto: str, idioma_origen: str) -> bool:
    """Detecta si el texto contiene caracteres de escrituras ajenas al idioma de origen."""
    # Si el idioma es ruso/búlgaro/etc, el cirílico es válido → no filtrarlo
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
    """
    Devuelve True si el segmento contiene diálogo real.
    Filtra: segmentos vacíos, demasiado cortos, alucinaciones de Whisper,
    ruidos fonéticos, y caracteres de escrituras incorrectas.
    """
    texto = seg.get('text', '').strip()

    # 1. Vacío
    if not texto:
        return False

    # 2. Solo puntuación / espacios / símbolos
    solo_simbolos = re.sub(r'[\W_]', '', texto, flags=re.UNICODE)
    if not solo_simbolos:
        return False

    # 3. Muy corto en letras reales (1-2 caracteres): casi siempre ruido
    letras = re.sub(r'[^a-záéíóúàèìòùâêîôûäëïöüñçěšžýůřőű\u0400-\u04FF]',
                    '', texto.lower(), flags=re.IGNORECASE | re.UNICODE)
    if len(letras) < 2:
        return False

    # 4. Duración sospechosamente corta (< 0.4 s) con texto muy breve
    duracion = seg.get('end', 0) - seg.get('start', 0)
    if duracion < 0.4 and len(texto) < 4:
        return False

    # 5. Alucinaciones conocidas de Whisper
    texto_lower = texto.lower().strip(" .,!?…")
    if texto_lower in ALUCINACIONES_WHISPER:
        return False

    # 6. Caracteres de escrituras no relacionadas con el idioma
    if contiene_caracteres_no_deseados(texto, idioma_origen):
        return False

    # 7. Alta proporción de caracteres CJK sin importar idioma
    cjk = sum(1 for c in texto if 0x4E00 <= ord(c) <= 0x9FFF)
    if cjk > 0 and cjk / len(texto) > 0.3:
        return False

    return True

def filtrar_segmentos(segments: list, idioma_origen: str) -> list:
    validos = [s for s in segments if es_segmento_valido(s, idioma_origen)]
    descartados = len(segments) - len(validos)
    if descartados:
        print(f"  ⚠️  {descartados} segmento(s) descartados (ruido/gestos/artefactos)")
    return validos

# ---------------------------------------------------------------------------

def extraer_audio(video_path):
    audio_path = "audio_temp.mp3"
    print(f"📹 Extrayendo audio de: {video_path}")
    cmd = [
        'ffmpeg', '-i', video_path,
        '-vn',
        '-acodec', 'libmp3lame',
        '-ar', '16000',
        '-ac', '1',
        '-b:a', '64k',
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

def transcribir_con_timestamps(audio_path, idioma_origen):
    print(f"🎤 Transcribiendo con Whisper (idioma: {idioma_origen})...")
    try:
        client = Groq(api_key=API_KEY)
        with open(audio_path, "rb") as file:
            transcription = client.audio.transcriptions.create(
                file=(audio_path, file.read()),
                model="whisper-large-v3-turbo",
                language=idioma_origen,
                response_format="verbose_json",
                timestamp_granularities=["segment"]
            )
        if hasattr(transcription, 'model_dump'):
            result = transcription.model_dump()
        elif hasattr(transcription, 'dict'):
            result = transcription.dict()
        else:
            result = transcription
        segments = result.get('segments', [])
        print(f"✓ Transcripción completada: {len(segments)} segmentos")
        return segments
    except Exception as e:
        print(f"❌ Error en transcripción: {e}")
        sys.exit(1)

def limpiar_traduccion(texto: str) -> str:
    """
    Post-procesa una línea traducida para eliminar respuestas inválidas
    que el LLM puede generar cuando recibe ruido.
    """
    if not texto:
        return ""

    texto = texto.strip()

    # Frases que el LLM genera cuando no sabe qué traducir
    frases_invalidas = {
        "muy corto", "muy corto.", "sin traducción", "sin traduccion",
        "inaudible", "[inaudible]", "[ruido]", "[música]", "[music]",
        "[silencio]", "...", "…", "n/a", "none", "null",
        "no hay nada", "no hay contenido", "sin contenido",
    }
    if texto.lower().strip("[]().,! ") in frases_invalidas:
        return ""

    # Si el LLM devolvió caracteres chinos u otras escrituras raras → descartar
    cjk = sum(1 for c in texto if 0x4E00 <= ord(c) <= 0x9FFF)
    if cjk > 0 and cjk / len(texto) > 0.25:
        return ""

    return texto

def traducir_segmentos(segments, idioma_origen):
    # Filtrar ruidos antes de enviar al LLM
    print(f"🔍 Filtrando segmentos...")
    segments = filtrar_segmentos(segments, idioma_origen)
    print(f"🌐 Traduciendo {len(segments)} segmentos al español...")

    client = Groq(api_key=API_KEY)
    segmentos_traducidos = []

    SYSTEM_PROMPT = (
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
        "   De este modo se preserva el slot sin inventar texto.\n"
        "9. NUNCA escribas 'muy corto', 'inaudible', 'sin traducción', caracteres chinos "
        "ni ningún texto que no sea la traducción real al español o el guion — para "
        "los sonidos no verbales.\n"
        "Recuerda: censurar, suavizar o inventar contenido es un ERROR PROFESIONAL grave."
    )

    batch_size = 10
    for i in range(0, len(segments), batch_size):
        batch = segments[i:i+batch_size]
        textos = [seg['text'].strip() for seg in batch]
        texto_combinado = "\n".join([f"[{j}] {txt}" for j, txt in enumerate(textos)])

        try:
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Traduce estos subtítulos al español:\n\n{texto_combinado}"}
                ],
                temperature=0.1,
                max_tokens=2000
            )
            traduccion = response.choices[0].message.content.strip()
            lineas_traducidas = traduccion.split('\n')

            for j, seg in enumerate(batch):
                texto_traducido = None
                for linea in lineas_traducidas:
                    if linea.startswith(f"[{j}]"):
                        texto_traducido = linea.replace(f"[{j}]", "").strip()
                        break

                if texto_traducido is None:
                    # El LLM no devolvió ese slot → usar original
                    segmentos_traducidos.append(seg)
                    continue

                texto_limpio = limpiar_traduccion(texto_traducido)

                # Slot marcado como sonido no verbal (—) → omitir del SRT
                if texto_limpio in ("—", "-", "–"):
                    continue

                # Traducción vacía tras limpieza → omitir
                if not texto_limpio:
                    continue

                segmentos_traducidos.append({
                    'start': seg['start'],
                    'end': seg['end'],
                    'text': texto_limpio
                })

            progreso = min(i + batch_size, len(segments))
            print(f"  → Traducidos: {progreso}/{len(segments)} segmentos")

        except Exception as e:
            print(f"⚠️  Error en lote {i//batch_size + 1}: {e}")
            segmentos_traducidos.extend(batch)

    print(f"✓ Traducción completada — {len(segmentos_traducidos)} subtítulos finales")
    return segmentos_traducidos

def formato_tiempo_srt(segundos):
    horas = int(segundos // 3600)
    minutos = int((segundos % 3600) // 60)
    segs = int(segundos % 60)
    miliseg = int((segundos % 1) * 1000)
    return f"{horas:02d}:{minutos:02d}:{segs:02d},{miliseg:03d}"

def generar_srt(segments, output_path):
    print(f"📝 Generando SRT: {output_path}")
    with open(output_path, 'w', encoding='utf-8') as f:
        for i, segment in enumerate(segments, 1):
            inicio = formato_tiempo_srt(segment['start'])
            fin = formato_tiempo_srt(segment['end'])
            texto = segment['text'].strip()
            f.write(f"{i}\n{inicio} --> {fin}\n{texto}\n\n")
    print(f"✓ SRT creado con {len(segments)} subtítulos")

def limpiar(archivos):
    for archivo in archivos:
        if os.path.exists(archivo):
            os.remove(archivo)
    print("🗑️  Archivos temporales eliminados")

def main():
    print("=" * 60)
    print("  GENERADOR DE SUBTÍTULOS EN ESPAÑOL (traducción fiel)")
    print("=" * 60)

    if len(sys.argv) < 3:
        print("\n📖 Uso: python subtitulos.py <video.mp4> <idioma>")
        print("\nIdiomas comunes:")
        print("  en → inglés    ru → ruso      fr → francés")
        print("  de → alemán    ja → japonés   zh → chino")
        print("  pt → portugués it → italiano  ko → coreano")
        print("\nEjemplos:")
        print("  python subtitulos.py video.mp4 ru")
        print("  python subtitulos.py pelicula.mp4 en")
        sys.exit(1)

    video_path = sys.argv[1]
    idioma_origen = sys.argv[2]

    if not os.path.exists(video_path):
        print(f"❌ El archivo '{video_path}' no existe")
        sys.exit(1)

    base_name = os.path.splitext(video_path)[0]
    audio_path = "audio_temp.mp3"
    srt_temp   = f"{base_name}.{idioma_origen}.srt"
    srt_final  = f"{base_name}.es.srt"

    print(f"\n📂 Video: {video_path}")
    print(f"🌍 Idioma de origen: {idioma_origen}")
    print(f"🎯 Salida: {srt_final}\n")

    # Pipeline
    audio_path    = extraer_audio(video_path)
    segments_orig = transcribir_con_timestamps(audio_path, idioma_origen)
    segments_es   = traducir_segmentos(segments_orig, idioma_origen)
    generar_srt(segments_es, srt_final)

    # Limpiar temporales
    limpiar([audio_path, srt_temp])

    print("\n" + "=" * 60)
    print("✅ LISTO")
    print("=" * 60)
    print(f"\n📁 Archivo generado:")
    print(f"   • {srt_final}")
    print(f"\n💡 Carga el .srt en VLC, MPV o cualquier reproductor.")

if __name__ == "__main__":
    main()
