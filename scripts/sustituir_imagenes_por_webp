#!/usr/bin/env python3
"""
Sustituye imágenes compatibles por su equivalente en formato WebP dentro de la
misma carpeta, eliminando el original solo tras verificar el archivo WebP.
Excluye la fotografía de perfil ubicada en la raíz del proyecto.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageOps, UnidentifiedImageError

try:
    from pillow_heif import register_heif_opener  # type: ignore

    register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:
    HEIF_SUPPORTED = False


# Formatos de imagen candidatos a conversión a WebP
CONVERTIBLE_EXTENSIONS: set[str] = {
    ".jpg",
    ".jpeg",
    ".png",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
}
if HEIF_SUPPORTED:
    CONVERTIBLE_EXTENSIONS.update({".heic", ".heif"})

# Formatos que nunca deben convertirse
EXCLUDED_EXTENSIONS: set[str] = {
    ".webp",
    ".svg",
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".mp4",
    ".mov",
    ".webm",
    ".avi",
    ".mkv",
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".txt",
    ".md",
    ".html",
    ".css",
    ".js",
    ".py",
}

# Directorios que se deben omitir al recorrer el repositorio
EXCLUDED_DIRS: set[str] = {
    ".git",
    ".github",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
}

# Nombres base de imagen de perfil en la raíz que no deben tocarse
ROOT_PROFILE_STEMS: set[str] = {
    "perfil",
    "profile",
    "avatar",
}


def configurar_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def es_imagen_perfil_en_raiz(archivo: Path, raiz: Path) -> bool:
    """Devuelve True si el archivo está directamente en la raíz y corresponde al perfil."""
    try:
        rel = archivo.resolve().relative_to(raiz.resolve())
    except ValueError:
        return False

    if len(rel.parts) != 1:
        return False

    return archivo.stem.lower() in ROOT_PROFILE_STEMS


def es_ruta_excluida(archivo: Path, raiz: Path) -> bool:
    """Comprueba si el archivo pertenece a carpetas del sistema/entorno o es un formato excluido."""
    try:
        rel = archivo.resolve().relative_to(raiz.resolve())
    except ValueError:
        return True

    for parte in rel.parts[:-1]:
        if parte in EXCLUDED_DIRS:
            return True

    ext = archivo.suffix.lower()
    if ext in EXCLUDED_EXTENSIONS:
        return True

    if es_imagen_perfil_en_raiz(archivo, raiz):
        return True

    return False


def resolver_ruta_webp_unica(destino_inicial: Path, origen: Path) -> Path:
    """
    Devuelve la ruta WebP destino en la misma carpeta.
    Si el destino ya existe y no proviene del mismo archivo origen (p. ej. existía
    un .jpg y ya existía un .webp con el mismo nombre), evita colisiones.
    """
    if not destino_inicial.exists():
        return destino_inicial

    if destino_inicial.resolve() == origen.resolve():
        return destino_inicial

    contador = 1
    while True:
        candidato = destino_inicial.with_name(
            f"{destino_inicial.stem}_{contador}.webp"
        )
        if not candidato.exists():
            return candidato
        contador += 1


def es_gif_animado(img: Image.Image) -> bool:
    """Detecta si una imagen GIF tiene más de un fotograma."""
    if img.format != "GIF":
        return False
    frames = getattr(img, "n_frames", 1)
    return frames > 1


def verificar_webp(ruta_webp: Path, tamano_esperado: tuple[int, int] | None = None) -> bool:
    """Verifica que el archivo WebP exista, no esté vacío y pueda abrirse sin errores."""
    if not ruta_webp.exists() or not ruta_webp.is_file():
        return False
    if ruta_webp.stat().st_size == 0:
        return False

    try:
        with Image.open(ruta_webp) as verificada:
            verificada.verify()
        with Image.open(ruta_webp) as reapertura:
            reapertura.load()
            if tamano_esperado is not None and reapertura.size != tamano_esperado:
                logging.warning(
                    "Dimensiones distintas tras convertir %s: esperado %s, obtenido %s",
                    ruta_webp.name,
                    tamano_esperado,
                    reapertura.size,
                )
                return False
        return True
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        logging.error("Falló la verificación de %s: %s", ruta_webp, exc)
        return False


def convertir_y_sustituir(
    origen: Path,
    calidad: int = 85,
    dry_run: bool = False,
) -> str:
    """
    Convierte `origen` a WebP en la misma carpeta y elimina `origen` solo si la
    verificación del WebP es correcta.
    Devuelve un estado: 'convertido', 'omitido' o 'error'.
    """
    destino_base = origen.with_suffix(".webp")
    destino_webp = resolver_ruta_webp_unica(destino_base, origen)

    try:
        with Image.open(origen) as img:
            animado = es_gif_animado(img)

            # En GIF animados se conserva la animación; en imágenes estáticas se aplica EXIF transpose
            if animado:
                if dry_run:
                    logging.info("[SIMULACIÓN] Convertiría GIF animado -> %s", destino_webp.name)
                    return "convertido"

                # Intentar guardar WebP animado; si pierde fotogramas o falla, conservar GIF original
                frames = []
                durations = []
                total_frames = getattr(img, "n_frames", 1)
                for idx in range(total_frames):
                    img.seek(idx)
                    frame_rgba = img.convert("RGBA")
                    frames.append(frame_rgba)
                    durations.append(img.info.get("duration", 100))

                if not frames:
                    logging.warning("No se pudieron leer fotogramas de %s; se conserva.", origen)
                    return "omitido"

                primer_frame = frames[0]
                resto_frames = frames[1:]
                primer_frame.save(
                    destino_webp,
                    format="WEBP",
                    save_all=True,
                    append_images=resto_frames,
                    duration=durations,
                    loop=img.info.get("loop", 0),
                    quality=calidad,
                    method=4,
                )

                with Image.open(destino_webp) as check_anim:
                    check_anim.verify()
                with Image.open(destino_webp) as reopen_anim:
                    reopen_anim.load()
                    out_frames = getattr(reopen_anim, "n_frames", 1)
                    if out_frames < total_frames:
                        logging.warning(
                            "Conversión WebP perdió fotogramas en %s (%d/%d). Se conserva el GIF original.",
                            origen.name,
                            out_frames,
                            total_frames,
                        )
                        destino_webp.unlink(missing_ok=True)
                        return "omitido"
            else:
                # Corregir orientación EXIF antes de convertir
                img_corregida = ImageOps.exif_transpose(img)
                if img_corregida.mode not in ("RGB", "RGBA"):
                    if "transparency" in img_corregida.info or img_corregida.mode in ("P", "LA"):
                        img_preparada = img_corregida.convert("RGBA")
                    else:
                        img_preparada = img_corregida.convert("RGB")
                else:
                    img_preparada = img_corregida

                tamano_esperado = img_preparada.size

                if dry_run:
                    logging.info("[SIMULACIÓN] %s -> %s", origen.name, destino_webp.name)
                    return "convertido"

                save_kwargs: dict[str, object] = {
                    "format": "WEBP",
                    "quality": calidad,
                    "method": 4,
                }
                if img_preparada.mode == "RGBA":
                    save_kwargs["lossless"] = False

                img_preparada.save(destino_webp, **save_kwargs)

                if not verificar_webp(destino_webp, tamano_esperado=tamano_esperado):
                    destino_webp.unlink(missing_ok=True)
                    return "error"

        # Eliminar el archivo original solo tras verificar el WebP
        if origen.resolve() != destino_webp.resolve():
            origen.unlink()
            logging.info("Sustituido: %s -> %s", origen, destino_webp.name)
        else:
            logging.info("Verificado en sitio: %s", destino_webp)

        return "convertido"

    except (OSError, UnidentifiedImageError, ValueError, KeyError) as exc:
        logging.error("Error procesando %s: %s", origen, exc)
        if not dry_run and destino_webp.exists() and destino_webp.resolve() != origen.resolve():
            destino_webp.unlink(missing_ok=True)
        return "error"


def recorrer_archivos(raiz: Path) -> Iterable[Path]:
    """Recorre todos los archivos del proyecto de forma determinista."""
    for actual, dirs, files in os.walk(raiz):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        for nombre in sorted(files):
            yield Path(actual) / nombre


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sustituye imágenes por WebP en su misma carpeta y borra originales verificados, excepto la imagen de perfil en la raíz."
    )
    parser.add_argument(
        "--raiz",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Ruta raíz del repositorio (por defecto: carpeta padre de scripts/).",
    )
    parser.add_argument(
        "--calidad",
        type=int,
        default=85,
        help="Calidad WebP de 1 a 100 (por defecto: 85).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula las sustituciones sin escribir ni borrar archivos.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Muestra registros detallados.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configurar_logging(verbose=args.verbose)

    raiz = args.raiz.resolve()
    if not raiz.exists() or not raiz.is_dir():
        logging.error("La ruta raíz no existe o no es un directorio: %s", raiz)
        return 1

    if not (1 <= args.calidad <= 100):
        logging.error("La calidad debe estar entre 1 y 100. Valor recibido: %d", args.calidad)
        return 1

    convertidos = 0
    omitidos = 0
    errores = 0

    for archivo in recorrer_archivos(raiz):
        if es_ruta_excluida(archivo, raiz):
            continue

        ext = archivo.suffix.lower()
        if ext not in CONVERTIBLE_EXTENSIONS:
            continue

        estado = convertir_y_sustituir(
            origen=archivo,
            calidad=args.calidad,
            dry_run=args.dry_run,
        )
        if estado == "convertido":
            convertidos += 1
        elif estado == "omitido":
            omitidos += 1
        else:
            errores += 1

    logging.info(
        "Resumen -> Convertidos: %d | Omitidos: %d | Errores: %d",
        convertidos,
        omitidos,
        errores,
    )
    return 1 if errores > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
