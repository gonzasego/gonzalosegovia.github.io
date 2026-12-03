import hashlib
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
MODELO_GEMINI = "gemini-3.5-flash-lite"

EXTENSIONES_SOPORTADAS = {".jpg", ".jpeg", ".png", ".webp", ".pdf", ".txt", ".md"}
CARPETAS_IGNORADAS = {".git", ".github", "scripts", "node_modules", "assets"}
ARCHIVOS_IGNORADOS = {
    "index.html", "datos.json", "requirements.txt", "README.md", ".gitignore",
    "perfil.jpg", "perfil.jpeg", "perfil.png", "perfil.webp", "package.json",
}

UC_POR_DEFEITO = "Material de estudo / Outros"


# ---------- Utilidades ----------
def limpiar_etiqueta(nombre: str) -> str:
    return re.sub(r"\s+", " ", nombre.replace("_", " ")).strip()


def extraer_uc_curta(nombre_completo: str) -> str:
    m = re.match(r"(UC\s*\d+)", nombre_completo, re.IGNORECASE)
    if m:
        return m.group(1).upper().replace(" ", "")
    return nombre_completo


def extraer_fecha_sesion(nombre_sesion: str) -> str | None:
    m = re.search(r"(\d{2})-(\d{2})-(\d{4})", nombre_sesion)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", nombre_sesion)
    if m:
        return m.group(0)
    return None


def descobrir_ucs(raiz: Path) -> list[str]:
    base = raiz / CARPETA_IEFP
    if not base.exists() or not base.is_dir():
        return [UC_POR_DEFEITO]
    ucs: list[str] = []
    for carpeta_formador in sorted(base.iterdir()):
        if not carpeta_formador.is_dir() or carpeta_formador.name.startswith("."):
            continue
        for carpeta_uc in sorted(carpeta_formador.iterdir()):
            if not carpeta_uc.is_dir() or carpeta_uc.name.startswith("."):
                continue
            etiqueta = limpiar_etiqueta(carpeta_uc.name)
            if etiqueta and etiqueta not in ucs:
                ucs.append(etiqueta)
    return ucs if ucs else [UC_POR_DEFEITO]


def extraer_metadatos_ruta(rel_path: str) -> dict:
    partes = list(Path(rel_path).parts)
    formador = "Geral"
    uc_larga = UC_POR_DEFEITO
    sesion = ""
    fecha_sesion = None

    if partes and partes[0] == CARPETA_IEFP:
        carpetas = partes[1:-1]  # excluye el nombre del archivo
        if len(carpetas) >= 1:
            formador = limpiar_etiqueta(carpetas[0])
        if len(carpetas) >= 2:
            uc_larga = limpiar_etiqueta(carpetas[1])
        if len(carpetas) >= 3:
            sesion = limpiar_etiqueta(carpetas[2])
            fecha_sesion = extraer_fecha_sesion(sesion)

    return {
        "formador": formador,
        "uc": uc_larga,
        "uc_curta": extraer_uc_curta(uc_larga),
        "sesion": sesion,
        "fecha_sesion": fecha_sesion,
    }


def clave_sesion(entrada: dict) -> str:
    fecha = entrada.get("fecha_sesion") or "sem-data"
    formador = entrada.get("formador") or "Geral"
    uc = entrada.get("uc") or UC_POR_DEFEITO
    return f"{fecha}||{formador}||{uc}"


def calcular_hash(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()


# ---------- Persistencia ----------
def cargar_datos(ruta: Path) -> dict:
    if ruta.exists():
        try:
            data = json.loads(ruta.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "ucs": data.get("ucs") if isinstance(data.get("ucs"), list) else [],
                    "formadores": data.get("formadores") if isinstance(data.get("formadores"), list) else [],
                    "entradas": data.get("entradas") if isinstance(data.get("entradas"), list) else [],
                    "resumos_diarios": data.get("resumos_diarios") if isinstance(data.get("resumos_diarios"), dict) else {},
                }
        except Exception:
            pass
    return {"ucs": [], "formadores": [], "entradas": [], "resumos_diarios": {}}


def guardar_datos(ruta: Path, data: dict) -> None:
    ruta.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def migrar_entradas(data: dict) -> bool:
    """Re-deriva formador, UC, sesión y fecha desde la ruta para entradas antiguas."""
    cambios = False
    for entrada in data["entradas"]:
        archivo = entrada.get("archivo", "")
        if not archivo:
            continue
        metadatos = extraer_metadatos_ruta(archivo)
        for campo, valor in metadatos.items():
            if entrada.get(campo) != valor:
                entrada[campo] = valor
                cambios = True
        if "tipo" not in entrada or not entrada.get("tipo"):
            entrada["tipo"] = mimetypes.guess_type(archivo)[0] or ""
            cambios = True
    return cambios


# ---------- Detección de archivos ----------
def listar_archivos_objetivo(raiz: Path) -> list[Path]:
    archivos = []
    for actual, dirs, files in os.walk(raiz):
        dirs[:] = [d for d in dirs if d not in CARPETAS_IGNORADAS and not d.startswith(".")]
        for nombre in sorted(files):
            if nombre in ARCHIVOS_IGNORADOS or nombre.startswith("."):
                continue
            ruta = Path(actual) / nombre
            if ruta.suffix.lower() in EXTENSIONES_SOPORTADAS:
                try:
                    rel = ruta.relative_to(raiz).as_posix()
                except ValueError:
                    continue
                if rel.startswith(CARPETA_IEFP + "/") or "/" + CARPETA_IEFP + "/" in "/" + rel:
                    archivos.append(ruta)
    return archivos


# ---------- Prompts ----------
def construir_prompt_archivo(formador: str, uc_larga: str, uc_curta: str, sesion: str) -> str:
    return f"""
És um assistente técnico de formação profissional na área de Técnico de Instalações Elétricas (IEFP Braga).
Escreve SEMPRE em português de Portugal (PT-PT).

Contexto (já conhecido, não o repitas):
- Formador: {formador}
- Unidade de Competência: {uc_larga} ({uc_curta})
- Sessão: {sesion or "não indicada"}

Analisa o ficheiro anexado (pode ser fotografia de montagem, breadboard, multímetro, osciloscópio, quadro elétrico, esquema, ou documento/PDF de apontamentos) e devolve APENAS um objeto JSON válido com esta estrutura exata:
{{
  "titulo": "Título técnico curto e claro em PT-PT (máximo 8 palavras)",
  "descripcion": "Resumo técnico conciso em PT-PT (1 a 2 frases) sobre componentes, grandezas, esquemas ou normas visíveis."
}}
Não incluas blocos markdown nem texto fora do JSON.
"""


def construir_prompt_resumen(formador: str, uc_larga: str, sesion: str, entradas: list[dict]) -> str:
    lineas = "\n".join(f"- {e.get('titulo', '')}: {e.get('descripcion', '')}" for e in entradas)
    return f"""
És um assistente técnico de formação profissional na área de Técnico de Instalações Elétricas (IEFP Braga).
Escreve SEMPRE em português de Portugal (PT-PT).

Sessão de formação:
- Formador: {formador}
- Unidade de Competência: {uc_larga}
- Sessão: {sesion}

Evidências registadas nesta sessão:
{lineas}

Escreve um parágrafo curto (3 a 5 frases), em PT-PT, que resuma o que foi abordado/aprendido nesta sessão. Tom profissional e didático, como uma entrada de diário de aprendizagem. Não uses listas. Não repitas literalmente os títulos; sintetiza.
"""


# ---------- Gemini ----------
def analizar_archivo_con_gemini(client, ruta: Path, metadatos: dict) -> dict:
    ext = ruta.suffix.lower()
    mime_type, _ = mimetypes.guess_type(ruta.name)
    if not mime_type:
        mime_type = "application/pdf" if ext == ".pdf" else "application/octet-stream"

    prompt = construir_prompt_archivo(
        metadatos["formador"], metadatos["uc"], metadatos["uc_curta"], metadatos["sesion"]
    )

    if ext in {".txt", ".md"}:
        contenido = ruta.read_text(encoding="utf-8", errors="replace")[:15000]
        contents = [
            f"Nome original do ficheiro: {ruta.name}\n\nConteúdo:\n{contenido}",
            prompt,
        ]
    else:
        contents = [
            types.Part.from_bytes(data=ruta.read_bytes(), mime_type=mime_type),
            f"Nome original do ficheiro: {ruta.name}",
            prompt,
        ]

    response = client.models.generate_content(
        model=MODELO_GEMINI,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    parsed = json.loads(response.text)
    return {
        "titulo": str(parsed.get("titulo", ruta.stem)).strip() or ruta.stem,
        "descripcion": str(parsed.get("descripcion", "Ficheiro técnico registado.")).strip()
            or "Ficheiro técnico registado.",
    }


def generar_resumen_sesion(client, formador: str, uc_larga: str, sesion: str, entradas: list[dict]) -> str:
    prompt = construir_prompt_resumen(formador, uc_larga, sesion, entradas)
    response = client.models.generate_content(
        model=MODELO_GEMINI,
        contents=[prompt],
        config=types.GenerateContentConfig(temperature=0.4),
    )
    return (response.text or "").strip()


# ---------- Main ----------
def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Erro: falta a variável de ambiente GEMINI_API_KEY.", file=sys.stderr)
        sys.exit(1)

    raiz = Path(".").resolve()
    ruta_datos = raiz / "datos.json"
    data = cargar_datos(ruta_datos)
    hubo_cambios = False

    # 1) Migrar entradas antiguas
    if migrar_entradas(data):
        hubo_cambios = True
        print("Entradas antigas migradas para o novo formato.")

    # 2) Descubrir UCs e formadores
    ucs_activas = descobrir_ucs(raiz)
    for item in data["entradas"]:
        uc_antiga = item.get("uc")
        if uc_antiga and uc_antiga not in ucs_activas:
            ucs_activas.append(uc_antiga)
    formadores = sorted({e.get("formador") for e in data["entradas"] if e.get("formador")})

    if data.get("ucs") != ucs_activas:
        data["ucs"] = ucs_activas
        hubo_cambios = True

    # 3) Procesar archivos nuevos
    ya_procesados = {item.get("archivo") for item in data["entradas"] if item.get("archivo")}
    candidatos = listar_archivos_objetivo(raiz)
    nuevos = [p for p in candidatos if p.relative_to(raiz).as_posix() not in ya_procesados]

    client = None
    sesiones_afectadas: set[str] = set()

    for ruta in nuevos:
        rel_path = ruta.relative_to(raiz).as_posix()
        print(f"A analisar: {rel_path}...")
        try:
            if client is None:
                client = genai.Client(api_key=api_key)
            metadatos = extraer_metadatos_ruta(rel_path)
            info = analizar_archivo_con_gemini(client, ruta, metadatos)
            ext = ruta.suffix.lower().lstrip(".")
            tipo = mimetypes.guess_type(ruta.name)[0] or f"application/{ext}"

            entrada = {
                "archivo": rel_path,
                "formador": metadatos["formador"],
                "uc": metadatos["uc"],
                "uc_curta": metadatos["uc_curta"],
                "sesion": metadatos["sesion"],
                "fecha_sesion": metadatos["fecha_sesion"],
                "titulo": info["titulo"],
                "descripcion": info["descripcion"],
                "fecha_analisis": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "tipo": tipo,
                "hash": calcular_hash(ruta),
            }
            data["entradas"].append(entrada)
            sesiones_afectadas.add(clave_sesion(entrada))
            if metadatos["formador"] not in formadores:
                formadores.append(metadatos["formador"])
            hubo_cambios = True
            print(f"  -> Adicionado: {entrada['titulo']} [{entrada['uc_curta']}]")
        except Exception as exc:
            print(f"  -> Erro ao analisar {rel_path}: {exc}", file=sys.stderr)
        time.sleep(4)

    # 4) Regenerar resúmenes de sesiones afectadas (nuevas evidencias)
    for clave in sorted(sesiones_afectadas):
        entradas = [e for e in data["entradas"] if clave_sesion(e) == clave]
        if not entradas:
            continue
        if client is None:
            client = genai.Client(api_key=api_key)
        formador = entradas[0].get("formador", "Geral")
        uc_larga = entradas[0].get("uc", UC_POR_DEFEITO)
        sesion = entradas[0].get("sesion", "")
        print(f"A gerar resumo da sessão: {sesion or clave}...")
        try:
            resumen = generar_resumen_sesion(client, formador, uc_larga, sesion, entradas)
            data["resumos_diarios"][clave] = {
                "fecha": entradas[0].get("fecha_sesion") or "",
                "formador": formador,
                "uc": uc_larga,
                "uc_curta": entradas[0].get("uc_curta", ""),
                "sesion": sesion,
                "resumen": resumen,
                "num_evidencias": len(entradas),
            }
            hubo_cambios = True
        except Exception as exc:
            print(f"  -> Erro ao gerar resumo: {exc}", file=sys.stderr)
        time.sleep(4)

    # 5) Generar resúmenes que aún falten (migración o sesiones antiguas)
    claves_todas = sorted({clave_sesion(e) for e in data["entradas"]})
    for clave in claves_todas:
        if clave in data["resumos_diarios"]:
            continue
        entradas = [e for e in data["entradas"] if clave_sesion(e) == clave]
        if not entradas:
            continue
        if client is None:
            client = genai.Client(api_key=api_key)
        formador = entradas[0].get("formador", "Geral")
        uc_larga = entradas[0].get("uc", UC_POR_DEFEITO)
        sesion = entradas[0].get("sesion", "")
        print(f"A gerar resumo em falta: {sesion or clave}...")
        try:
            resumen = generar_resumen_sesion(client, formador, uc_larga, sesion, entradas)
            data["resumos_diarios"][clave] = {
                "fecha": entradas[0].get("fecha_sesion") or "",
                "formador": formador,
                "uc": uc_larga,
                "uc_curta": entradas[0].get("uc_curta", ""),
                "sesion": sesion,
                "resumen": resumen,
                "num_evidencias": len(entradas),
            }
            hubo_cambios = True
        except Exception as exc:
            print(f"  -> Erro: {exc}", file=sys.stderr)
        time.sleep(4)

    # 6) Guardar
    data["ucs"] = ucs_activas
    data["formadores"] = formadores

    if hubo_cambios:
        guardar_datos(ruta_datos, data)
        print("datos.json atualizado.")
    else:
        print("Sem alterações.")


if __name__ == "__main__":
    main()
