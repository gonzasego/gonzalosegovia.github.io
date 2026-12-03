import json
import mimetypes
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from google import genai
from google.genai import types

CARPETA_IEFP = "Formacao_IEFP"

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

UC_POR_DEFEITO = "Formação Geral / Outros"


def limpiar_etiqueta_uc(nombre: str) -> str:
    # Limpia guiones bajos o espacios extra manteniendo el texto en PT-PT
    limpio = re.sub(r"\s+", " ", nombre.replace("_", " ")).strip()
    return limpio


def descobrir_ucs(raiz: Path) -> list[str]:
    """
    Detecta as UC a partir das subpastas dentro de Formacao_IEFP.
    Se não houver subpastas, tenta extrair prefixos de ficheiros dentro de Formacao_IEFP.
    """
    base_iefp = raiz / CARPETA_IEFP
    if not base_iefp.exists() or not base_iefp.is_dir():
        return [UC_POR_DEFEITO]

    ucs_encontradas: list[str] = []

    # 1) Subpastas diretas dentro de Formacao_IEFP (ex.: Formacao_IEFP/UC_6052_... ou Formacao_IEFP/UC 1 - ...)
    subpastas = sorted([p for p in base_iefp.iterdir() if p.is_dir() and not p.name.startswith(".")])
    for sub in subpastas:
        etiqueta = limpiar_etiqueta_uc(sub.name)
        if etiqueta and etiqueta not in ucs_encontradas:
            ucs_encontradas.append(etiqueta)

    # 2) Caso ainda não existam subpastas, procura menções a "UC" nos nomes dos ficheiros dentro de Formacao_IEFP
    if not ucs_encontradas:
        for arq in sorted(base_iefp.rglob("*")):
            if arq.is_file() and not arq.name.startswith("."):
                m = re.search(r"(UC[\s_-]*\d+[^/\\]*)", arq.stem, re.IGNORECASE)
                if m:
                    etiqueta = limpiar_etiqueta_uc(m.group(1))
                    if etiqueta and etiqueta not in ucs_encontradas:
                        ucs_encontradas.append(etiqueta)

    if not ucs_encontradas:
        ucs_encontradas.append(UC_POR_DEFEITO)

    return ucs_encontradas


def inferir_uc_pelo_caminho(rel_path: str, ucs_validas: list[str]) -> str | None:
    """Se o ficheiro já estiver dentro de uma subpasta de UC em Formacao_IEFP, associa diretamente."""
    partes = Path(rel_path).parts
    # Ex.: ('Formacao_IEFP', 'UC 1 - ...', 'foto.jpg')
    if len(partes) >= 3 and partes[0] == CARPETA_IEFP:
        candidata = limpiar_etiqueta_uc(partes[1])
        if candidata in ucs_validas:
            return candidata
    return None


def cargar_datos(ruta_datos: Path) -> dict:
    if ruta_datos.exists():
        try:
            data = json.loads(ruta_datos.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                entradas = data.get("entradas") if isinstance(data.get("entradas"), list) else []
                ucs = data.get("ucs") if isinstance(data.get("ucs"), list) else []
                return {"ucs": ucs, "entradas": entradas}
        except Exception:
            pass
    return {"ucs": [], "entradas": []}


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


def construir_prompt(ucs_validas: list[str]) -> str:
    lista_ucs = " | ".join(ucs_validas)
    return f"""
És um assistente técnico de formação profissional na área de Técnico de Instalações Elétricas (IEFP Braga).
Escreve SEMPRE em português de Portugal (PT-PT).
Analisa o ficheiro anexado (que pode ser uma fotografia sem nome de uma montagem, breadboard, multímetro, osciloscópio, quadro elétrico ou esquema, ou um documento/PDF de apontamentos) e devolve APENAS um JSON válido com esta estrutura exata:
{{
  "titulo": "Título técnico curto e claro em português de Portugal (máximo 8 palavras)",
  "uc": "Escolhe a UC mais adequada desta lista exata: {lista_ucs}",
  "descripcion": "Resumo técnico conciso em português de Portugal (1 a 2 frases) sobre o que se observa ou aborda, indicando componentes, grandezas, esquemas ou normas visíveis."
}}
Não inclua blocos markdown nem texto adicional fora do JSON.
"""


def analizar_con_gemini(client: genai.Client, ruta: Path, ucs_validas: list[str]) -> dict:
    ext = ruta.suffix.lower()
    mime_type, _ = mimetypes.guess_type(ruta.name)
    if not mime_type:
        mime_type = "application/pdf" if ext == ".pdf" else "application/octet-stream"

    prompt = construir_prompt(ucs_validas)

    if ext in {".txt", ".md"}:
        contenido_texto = ruta.read_text(encoding="utf-8", errors="replace")[:15000]
        contents = [
            f"Nome original do ficheiro: {ruta.name}\n\nConteúdo:\n{contenido_texto}",
            prompt,
        ]
    else:
        file_bytes = ruta.read_bytes()
        contents = [
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            f"Nome original do ficheiro: {ruta.name}",
            prompt,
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
    uc_modelo = str(parsed.get("uc", "")).strip()
    if uc_modelo not in ucs_validas:
        uc_modelo = ucs_validas[0]

    return {
        "titulo": str(parsed.get("titulo", ruta.stem)).strip(),
        "uc": uc_modelo,
        "descripcion": str(parsed.get("descripcion", "Ficheiro técnico registado.")).strip(),
    }


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Erro: falta a variável de ambiente GEMINI_API_KEY.", file=sys.stderr)
        sys.exit(1)

    raiz = Path(".").resolve()
    ruta_datos = raiz / "datos.json"
    data = cargar_datos(ruta_datos)

    ucs_ativas = descobrir_ucs(raiz)
    # Mantém também quaisquer UC já existentes em dados.json para não perder histórico
    for item in data["entradas"]:
        uc_antiga = item.get("uc")
        if uc_antiga and uc_antiga not in ucs_ativas:
            ucs_ativas.append(uc_antiga)

    hubo_cambios = data.get("ucs") != ucs_ativas
    data["ucs"] = ucs_ativas

    ya_procesados = {item.get("archivo") for item in data["entradas"] if item.get("archivo")}
    candidatos = listar_archivos_objetivo(raiz)
    nuevos = [p for p in candidatos if p.relative_to(raiz).as_posix() not in ya_procesados]

    client = None
    for ruta in nuevos:
        rel_path = ruta.relative_to(raiz).as_posix()
        print(f"A analisar: {rel_path}...")
        try:
            uc_por_ruta = inferir_uc_pelo_caminho(rel_path, ucs_ativas)
            if client is None:
                client = genai.Client(api_key=api_key)

            info = analizar_con_gemini(client, ruta, ucs_ativas)
            uc_final = uc_por_ruta or info["uc"]

            entrada = {
                "archivo": rel_path,
                "fecha": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "titulo": info["titulo"],
                "uc": uc_final,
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
        print("datos.json atualizado com as UC e novos registos.")
    else:
        print("Sem alterações nas UC nem ficheiros novos.")


if __name__ == "__main__":
    main()
