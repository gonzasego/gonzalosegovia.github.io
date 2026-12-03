import json
import mimetypes
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from google import genai
from google.genai import types

EXTENSIONES_SOPORTADAS = {
    ".jpg", ".jpeg", ".png", ".webp",
    ".pdf", ".txt", ".md"
}

CARPETAS_IGNORADAS = {
    ".git", ".github", "scripts", "node_modules"
}

ARCHIVOS_IGNORADOS = {
    "index.html", "datos.json", "requirements.txt", "README.md", ".gitignore"
}

CATEGORIAS_VALIDAS = [
    "Electrotecnia y AC",
    "Electrónica Analógica",
    "Instalaciones y RTIEBT",
    "Seguridad y Medidas",
]

PROMPT_SISTEMA = """
Eres un asistente técnico de formación profesional en Instalaciones Eléctricas y Electrotecnia (IEFP Braga).
Analiza el archivo adjunto (que puede ser una foto sin nombre de un montaje, protoboard, multímetro, osciloscopio, cuadro eléctrico o esquema, o un documento/PDF de apuntes) y devuelve ÚNICAMENTE un JSON válido con esta estructura exacta:
{
  "titulo": "Título técnico breve y claro en español (máximo 8 palabras)",
  "categoria": "Una de estas opciones exactas: Electrotecnia y AC | Electrónica Analógica | Instalaciones y RTIEBT | Seguridad y Medidas",
  "descripcion": "Resumen técnico conciso (1 a 2 frases) de lo que se observa o trata el archivo, mencionando componentes, magnitudes, esquemas o normas si son visibles."
}
No incluyas bloques markdown ni texto adicional fuera del JSON.
"""


def cargar_datos(ruta_datos: Path) -> dict:
    if ruta_datos.exists():
        try:
            data = json.loads(ruta_datos.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entradas"), list):
                return data
        except Exception:
            pass
    return {"entradas": []}


def guardar_datos(ruta_datos: Path, data: dict) -> None:
    ruta_datos.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def listar_archivos_objetivo(raiz: Path) -> list[Path]:
    archivos = []
    for actual, dirs, files in os.walk(raiz):
        dirs[:] = [d for d in dirs if d not in CARPETAS_IGNORADAS and not d.startswith(".")]
        for nombre in sorted(files):
            if nombre in ARCHIVOS_IGNORADOS or nombre.startswith("."):
                continue
            ruta = Path(actual) / nombre
            if ruta.suffix.lower() in EXTENSIONES_SOPORTADAS:
                archivos.append(ruta)
    return archivos


def analizar_con_gemini(client: genai.Client, ruta: Path) -> dict:
    ext = ruta.suffix.lower()
    mime_type, _ = mimetypes.guess_type(ruta.name)
    if not mime_type:
        mime_type = "application/pdf" if ext == ".pdf" else "application/octet-stream"

    if ext in {".txt", ".md"}:
        contenido_texto = ruta.read_text(encoding="utf-8", errors="replace")[:15000]
        contents = [
            f"Nombre original del archivo: {ruta.name}\n\nContenido:\n{contenido_texto}",
            PROMPT_SISTEMA,
        ]
    else:
        file_bytes = ruta.read_bytes()
        contents = [
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            f"Nombre original del archivo: {ruta.name}",
            PROMPT_SISTEMA,
        ]

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )

    parsed = json.loads(response.text)
    categoria = parsed.get("categoria", "Seguridad y Medidas")
    if categoria not in CATEGORIAS_VALIDAS:
        categoria = "Seguridad y Medidas"

    return {
        "titulo": str(parsed.get("titulo", ruta.stem)).strip(),
        "categoria": categoria,
        "descripcion": str(parsed.get("descripcion", "Archivo técnico registrado en la bitácora.")).strip(),
    }


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Error: falta la variable de entorno GEMINI_API_KEY.", file=sys.stderr)
        sys.exit(1)

    raiz = Path(".").resolve()
    ruta_datos = raiz / "datos.json"
    data = cargar_datos(ruta_datos)

    ya_procesados = {item.get("archivo") for item in data["entradas"] if item.get("archivo")}
    candidatos = listar_archivos_objetivo(raiz)
    nuevos = [p for p in candidatos if p.relative_to(raiz).as_posix() not in ya_procesados]

    if not nuevos:
        print("No hay archivos nuevos para analizar.")
        return

    client = genai.Client(api_key=api_key)
    hubo_cambios = False

    for ruta in nuevos:
        rel_path = ruta.relative_to(raiz).as_posix()
        print(f"Analizando: {rel_path}...")
        try:
            info = analizar_con_gemini(client, ruta)
            entrada = {
                "archivo": rel_path,
                "fecha": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "titulo": info["titulo"],
                "categoria": info["categoria"],
                "descripcion": info["descripcion"],
            }
            data["entradas"].append(entrada)
            hubo_cambios = True
            print(f"  -> Añadido: {entrada['titulo']} [{entrada['categoria']}]")
        except Exception as exc:
            print(f"  -> Error analizando {rel_path}: {exc}", file=sys.stderr)

        # Pausa breve para respetar límites del nivel gratuito
        time.sleep(4)

    if hubo_cambios:
        guardar_datos(ruta_datos, data)
        print("datos.json actualizado correctamente.")


if __name__ == "__main__":
    main()
