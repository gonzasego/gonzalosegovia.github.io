#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analizar_archivos.py
Escanea Formacao_IEFP/ y genera datos.json con:
  - ucs
  - formadores
  - entradas (evidencias)
  - resumos_diarios (generados con Gemini 3.5 Flash Lite)
"""

import os
import json
import hashlib
import re
from pathlib import Path
from datetime import datetime

from google import genai
from google.genai import types

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
BASE_DIR = Path("Formacao_IEFP")
DATOS_JSON = Path("datos.json")
MODELO = "gemini-3.5-flash-lite"

EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
EXTENSIONES_PDF = {".pdf"}
EXTENSIONES_VALIDAS = EXTENSIONES_IMAGEN | EXTENSIONES_PDF

# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def calcular_hash(ruta: Path) -> str:
    """SHA-256 del contenido del archivo."""
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()

def cargar_datos_existentes() -> dict:
    """Carga datos.json y migra formato antiguo si es necesario."""
    if not DATOS_JSON.exists():
        return {"ucs": [], "formadores": [], "entradas": [], "resumos_diarios": {}}

    try:
        with open(DATOS_JSON, "r", encoding="utf-8") as f:
            datos = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {"ucs": [], "formadores": [], "entradas": [], "resumos_diarios": {}}

    # Migración: si solo tiene "entradas", añadir claves nuevas
    if "ucs" not in datos:
        datos["ucs"] = []
    if "formadores" not in datos:
        datos["formadores"] = []
    if "entradas" not in datos:
        datos["entradas"] = []
    if "resumos_diarios" not in datos:
        datos["resumos_diarios"] = {}

    return datos

def parsear_sessao(nombre_carpeta: str):
    """
    Extrae la fecha de una carpeta tipo 'Sessão 19-10-2026'.
    Devuelve (etiqueta, fecha_iso) o (nombre_carpeta, None) si no coincide.
    """
    m = re.match(r"Sess[ãa]o\s+(\d{2})-(\d{2})-(\d{4})", nombre_carpeta, re.IGNORECASE)
    if not m:
        return nombre_carpeta, None
    dia, mes, anio = m.groups()
    try:
        fecha = datetime(int(anio), int(mes), int(dia))
        return nombre_carpeta, fecha.strftime("%Y-%m-%d")
    except ValueError:
        return nombre_carpeta, None

# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------
def crear_cliente():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY no está definida o está vacía. "
            "Configúrala en Settings > Secrets and variables > Actions."
        )
    return genai.Client(api_key=api_key)

def resumir_sessao(client, archivos: list, formador: str, uc: str, sessao: str) -> str:
    """
    Pide a Gemini un párrafo de 'Diário de Aprendizagem' para una sesión.
    Solo se envían los nombres de archivo (no el contenido binario) para
    mantener el coste bajo y evitar límites de tamaño.
    """
    nombres = "\n".join(f"- {a.name}" for a in archivos)
    prompt = (
        f"Eres un formador del IEFP. Escribe un párrafo breve (3-5 frases) en "
        f"portugués de Portugal (PT-PT) para el 'Diário de Aprendizagem'.\n\n"
        f"Formador: {formador}\n"
        f"UC: {uc}\n"
        f"Sessão: {sessao}\n"
        f"Evidências entregues nesta sessão:\n{nombres}\n\n"
        f"Resume o que provavelmente se aprendeu nesta sessão com base nos "
        f"nomes das evidências. Não inventes detalhes técnicos que não se "
        f"possam inferir. Usa um tom profissional e claro."
    )

    try:
        respuesta = client.models.generate_content(
            model=MODELO,
            contents=prompt,
        )
        texto = (respuesta.text or "").strip()
        return texto if texto else "Sem resumo disponível."
    except Exception as e:
        print(f"  -> Erro ao gerar resumo da sessão {sessao}: {e}")
        return "Sem resumo disponível."

# ---------------------------------------------------------------------------
# Escaneo
# ---------------------------------------------------------------------------
def escanear(base: Path):
    """
    Recorre Formacao_IEFP/Formador/UC/Sessão/archivos.
    Devuelve lista de dicts con metadatos de cada evidencia.
    """
    evidencias = []
    if not base.exists():
        print(f"AVISO: {base} no existe. Nada que escanear.")
        return evidencias

    for ruta_formador in sorted(base.iterdir()):
        if not ruta_formador.is_dir():
            continue
        formador = ruta_formador.name

        for ruta_uc in sorted(ruta_formador.iterdir()):
            if not ruta_uc.is_dir():
                continue
            uc = ruta_uc.name

            for ruta_sessao in sorted(ruta_uc.iterdir()):
                if not ruta_sessao.is_dir():
                    continue
                sessao, fecha_iso = parsear_sessao(ruta_sessao.name)

                for archivo in sorted(ruta_sessao.iterdir()):
                    if not archivo.is_file():
                        continue
                    if archivo.suffix.lower() not in EXTENSIONES_VALIDAS:
                        continue

                    evidencias.append({
                        "formador": formador,
                        "uc": uc,
                        "sessao": sessao,
                        "fecha": fecha_iso,
                        "archivo": archivo.name,
                        "ruta": str(archivo).replace("\\", "/"),
                        "hash": calcular_hash(archivo),
                        "tipo": "pdf" if archivo.suffix.lower() in EXTENSIONES_PDF else "imagem",
                    })

    return evidencias

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print("== Iniciando análise ==")
    datos = cargar_datos_existentes()

    # Índice de hashes ya procesados
    hashes_procesados = {e["hash"] for e in datos["entradas"] if "hash" in e}

    nuevas = escanear(BASE_DIR)
    print(f"Evidências encontradas: {len(nuevas)}")

    # Añadir solo las nuevas (por hash)
    anadidas = 0
    for ev in nuevas:
        if ev["hash"] in hashes_procesados:
            continue
        datos["entradas"].append(ev)
        hashes_procesados.add(ev["hash"])
        anadidas += 1
    print(f"Evidências novas: {anadidas}")

    # Recalcular listas de UCs y formadores
    datos["ucs"] = sorted({e["uc"] for e in datos["entradas"]})
    datos["formadores"] = sorted({e["formador"] for e in datos["entradas"]})

    # Agrupar por (formador, uc, sessao) para generar resúmenes
    grupos = {}
    for e in datos["entradas"]:
        clave = (e["formador"], e["uc"], e["sessao"])
        grupos.setdefault(clave, []).append(e)

    # Solo generar resúmenes para grupos que aún no tienen uno
    client = None
    for (formador, uc, sessao), items in sorted(grupos.items()):
        clave_resumen = f"{formador}||{uc}||{sessao}"
        if clave_resumen in datos["resumos_diarios"]:
            continue

        if client is None:
            client = crear_cliente()

        print(f"Gerando resumo: {formador} / {uc} / {sessao}")
        archivos_reales = [Path(e["ruta"]) for e in items]
        resumen = resumir_sessao(client, archivos_reales, formador, uc, sessao)
        datos["resumos_diarios"][clave_resumen] = {
            "formador": formador,
            "uc": uc,
            "sessao": sessao,
            "fecha": items[0].get("fecha"),
            "resumo": resumen,
        }

    # Guardar
    with open(DATOS_JSON, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)

    print("== Análise concluída ==")
    print(f"Total entradas: {len(datos['entradas'])}")
    print(f"Total UCs: {len(datos['ucs'])}")
    print(f"Total formadores: {len(datos['formadores'])}")
    print(f"Total resumos: {len(datos['resumos_diarios'])}")


if __name__ == "__main__":
    main()
