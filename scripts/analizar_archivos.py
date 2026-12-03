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

UCS_VALIDAS = [
    "UC 1 - Eletrotecnia e CA",
    "UC 2 - Eletrónica e Medidas",
    "UC 3 - Instalações e RTIEBT",
    "UC 4 - Segurança Elétrica",
]

PROMPT_SISTEMA = """
És um assistente técnico de formação profissional na área de Técnico de Instalações Elétricas (IEFP Braga).
Escreve SEMPRE em português de Portugal (PT-PT).
Analisa o ficheiro anexado (que pode ser uma fotografia sem nome de uma montagem, breadboard, multímetro, osciloscópio, quadro elétrico ou esquema, ou um documento/PDF de apontamentos) e devolve APENAS um JSON válido com esta estrutura exata:
{
  "titulo": "Título técnico curto e claro em português de Portugal (máximo 8 palavras)",
  "uc": "Uma destas opções exatas: UC 1 - Eletrotecnia e CA | UC 2 - Eletrónica e Medidas | UC 3 - Instalações e RTIEBT | UC 4 - Segurança Elétrica",
  "descripcion": "Resumo técnico conciso em português de Portugal (1 a 2 frases) sobre o que se observa ou aborda, indicando componentes, grandezas, esquemas ou normas visíveis."
}
Não inclua blocos markdown nem texto adicional fora do JSON.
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
            f"Nome original do ficheiro: {ruta.name}\n\nConteúdo:\n{contenido_texto}",
            PROMPT_SISTEMA,
        ]
    else:
        file_bytes = ruta.read_bytes()
        contents = [
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            f"Nome original do ficheiro: {ruta.name}",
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
    uc = parsed.get("uc", "UC 4 - Segurança Elétrica")
    if uc not in UCS_VALIDAS:
        uc = "UC 4 - Segurança Elétrica"

    return {
        "titulo": str(parsed.get("titulo", ruta.stem)).strip(),
        "uc": uc,
        "descripcion": str(parsed.get("descripcion", "Ficheiro técnico registado na bitácora.")).strip(),
    }


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Erro: falta a variável de ambiente GEMINI_API_KEY.", file=sys.stderr)
        sys.exit(1)

    raiz = Path(".").resolve()
    ruta_datos = raiz / "datos.json"
    data = cargar_datos(ruta_datos)

    ya_procesados = {item.get("archivo") for item in data["entradas"] if item.get("archivo")}
    candidatos = listar_archivos_objetivo(raiz)
    nuevos = [p for p in candidatos if p.relative_to(raiz).as_posix() not in ya_procesados]

    if not nuevos:
        print("Não existem ficheiros novos para analisar.")
        return

    client = genai.Client(api_key=api_key)
    hubo_cambios = False

    for ruta in nuevos:
        rel_path = ruta.relative_to(raiz).as_posix()
        print(f"A analisar: {rel_path}...")
        try:
            info = analizar_con_gemini(client, ruta)
            entrada = {
                "archivo": rel_path,
                "fecha": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "titulo": info["titulo"],
                "uc": info["uc"],
                "descripcion": info["descripcion"],
            }
            data["entradas"].append(entrada)
            hubo_cambios = True
            print(f"  -> Adicionado: {entrada['titulo']} [{entrada['uc']}]")
        except Exception as exc:
            print(f"  -> Erro ao analisar {rel_path}: {exc}", file=sys.stderr)

        time.sleep(4)

    if hubo_cambios:
        guardar_datos(ruta_datos, data)
        print("datos.json atualizado com sucesso.")


if __name__ == "__main__":
    main()
