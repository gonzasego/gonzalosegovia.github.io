#!/usr/bin/env python3
"""Converte imagens do projeto para WebP sem modificar os ficheiros originais.

Por omissão, percorre o repositório a partir da pasta atual e guarda os resultados
em ``_imagenes_webp/``, preservando a estrutura de subpastas. Os ficheiros originais
permanecem intactos. As imagens animadas (GIF/APNG animados) são preservadas como
WebP animado quando a biblioteca Pillow consegue descodificá-las.

Exemplos (Windows):
    python scripts/convertir_imagenes_webp.py
    python scripts/convertir_imagenes_webp.py --origen Formacao_IEFP --destino Formacao_IEFP_WebP
    python scripts/convertir_imagenes_webp.py --qualidade 92 --sobrescrever
    python scripts/convertir_imagenes_webp.py --simular

Para imagens HEIC/HEIF, instalar também pillow-heif (incluído em requirements.txt).
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIF_DISPONIVEL = True
except ImportError:
    HEIF_DISPONIVEL = False

EXTENSOES_IMAGEM = {
    ".jpg", ".jpeg", ".jpe", ".png", ".gif", ".bmp", ".dib",
    ".tif", ".tiff", ".webp", ".heic", ".heif", ".avif",
}
PASTAS_IGNORADAS = {
    ".git", ".github", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", "miniaturas", "thumbnails",
}


def argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Converte imagens do projeto para WebP sem apagar os originais."
    )
    parser.add_argument(
        "--origen", "--origem", dest="origem", type=Path, default=Path("."),
        help="Pasta que contém as imagens (por omissão: pasta atual).",
    )
    parser.add_argument(
        "--destino", type=Path, default=Path("_imagenes_webp"),
        help="Pasta de saída (por omissão: _imagenes_webp).",
    )
    parser.add_argument(
        "--qualidade", "--quality", dest="qualidade", type=int, default=88,
        help="Qualidade WebP entre 1 e 100 (por omissão: 88).",
    )
    parser.add_argument(
        "--sobrescrever", action="store_true",
        help="Volta a gerar os WebP mesmo quando o destino já existe e está atualizado.",
    )
    parser.add_argument(
        "--simular", action="store_true",
        help="Mostra o que seria convertido sem criar ficheiros.",
    )
    parser.add_argument(
        "--incluir-miniaturas", action="store_true",
        help="Inclui também pastas chamadas miniaturas/thumbnails.",
    )
    return parser.parse_args()


def preparar_modo(imagem: Image.Image) -> Image.Image:
    """Normaliza o modo de cor mantendo transparência quando existe."""
    imagem = ImageOps.exif_transpose(imagem)
    if imagem.mode in ("RGB", "RGBA"):
        return imagem
    if imagem.mode in ("LA", "PA") or "transparency" in imagem.info:
        return imagem.convert("RGBA")
    if imagem.mode == "P":
        return imagem.convert("RGBA" if "transparency" in imagem.info else "RGB")
    return imagem.convert("RGB")


def recolher_imagens(origem: Path, destino: Path, incluir_miniaturas: bool) -> Iterable[Path]:
    destino_resolvido = destino.resolve()
    for caminho in sorted(origem.rglob("*")):
        if not caminho.is_file() or caminho.suffix.lower() not in EXTENSOES_IMAGEM:
            continue
        resolvido = caminho.resolve()
        # Nunca voltar a ler a pasta de destino se esta estiver dentro da origem.
        try:
            resolvido.relative_to(destino_resolvido)
            continue
        except ValueError:
            pass
        partes = {parte.lower() for parte in caminho.relative_to(origem).parts[:-1]}
        ignoradas = PASTAS_IGNORADAS - ({"miniaturas", "thumbnails"} if incluir_miniaturas else set())
        if partes & ignoradas:
            continue
        yield caminho


def caminho_destino(ficheiro: Path, origem: Path, destino: Path) -> Path:
    relativo = ficheiro.relative_to(origem)
    saida = (destino / relativo).with_suffix(".webp")
    # Se existirem, na mesma pasta, duas imagens com o mesmo nome-base e
    # extensões diferentes, acrescenta a extensão original para evitar colisões.
    conflitos = [
        item for item in ficheiro.parent.glob(f"{ficheiro.stem}.*")
        if item.is_file() and item.suffix.lower() in EXTENSOES_IMAGEM
    ]
    if len(conflitos) > 1:
        extensao = ficheiro.suffix.lower().lstrip(".")
        saida = saida.with_name(f"{ficheiro.stem}-{extensao}.webp")
    return saida


def guardar_webp(ficheiro: Path, destino: Path, qualidade: int) -> None:
    with Image.open(ficheiro) as original:
        formato = (original.format or "").upper()
        informacao_icc = original.info.get("icc_profile")

        # Preserva animações GIF/APNG. Os WebP já existentes são copiados sem
        # recompressão para evitar perda de qualidade desnecessária.
        if ficheiro.suffix.lower() == ".webp":
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ficheiro, destino)
            return

        if getattr(original, "is_animated", False) and getattr(original, "n_frames", 1) > 1:
            frames: list[Image.Image] = []
            duracoes: list[int] = []
            for frame in ImageSequence.Iterator(original):
                normalizada = preparar_modo(frame.copy())
                frames.append(normalizada.copy())
                duracoes.append(int(frame.info.get("duration", original.info.get("duration", 100))))
            if not frames:
                raise ValueError("A imagem animada não contém fotogramas legíveis.")
            opcoes = {
                "format": "WEBP",
                "save_all": True,
                "append_images": frames[1:],
                "duration": duracoes,
                "loop": int(original.info.get("loop", 0)),
                "quality": qualidade,
                "method": 6,
            }
            if informacao_icc:
                opcoes["icc_profile"] = informacao_icc
            destino.parent.mkdir(parents=True, exist_ok=True)
            frames[0].save(destino, **opcoes)
            for frame in frames:
                frame.close()
            return

        imagem = preparar_modo(original.copy())
        opcoes = {"format": "WEBP", "quality": qualidade, "method": 6}
        if informacao_icc:
            opcoes["icc_profile"] = informacao_icc
        destino.parent.mkdir(parents=True, exist_ok=True)
        imagem.save(destino, **opcoes)
        imagem.close()


def converter(arquivo: Path, saida: Path, qualidade: int, sobrescrever: bool, simular: bool) -> str:
    if saida.exists() and not sobrescrever and saida.stat().st_mtime >= arquivo.stat().st_mtime:
        return "ignorada"
    if simular:
        print(f"[SIMULAÇÃO] {arquivo} -> {saida}")
        return "simulacao"
    try:
        guardar_webp(arquivo, saida, qualidade)
        return "convertida"
    except (OSError, ValueError, UnidentifiedImageError, RuntimeError) as erro:
        print(f"[ERRO] {arquivo}: {erro}")
        return "erro"


def main() -> int:
    args = argumentos()
    origem = args.origem.expanduser().resolve()
    destino = args.destino.expanduser().resolve()

    if not 1 <= args.qualidade <= 100:
        print("[ERRO] --qualidade deve ser um valor entre 1 e 100.", file=sys.stderr)
        return 2
    if not origem.is_dir():
        print(f"[ERRO] A pasta de origem não existe: {origem}", file=sys.stderr)
        return 2
    if origem == destino:
        print("[ERRO] A pasta de destino não pode ser igual à pasta de origem.", file=sys.stderr)
        return 2

    imagens = list(recolher_imagens(origem, destino, args.incluir_miniaturas))
    if not imagens:
        print(f"[INFO] Não foram encontradas imagens suportadas em: {origem}")
        return 0

    if not args.simular:
        destino.mkdir(parents=True, exist_ok=True)

    totais = {"convertida": 0, "ignorada": 0, "simulacao": 0, "erro": 0}
    for arquivo in imagens:
        saida = caminho_destino(arquivo, origem, destino)
        resultado = converter(arquivo, saida, args.qualidade, args.sobrescrever, args.simular)
        totais[resultado] += 1

    print("\nResumo da conversão WebP")
    print(f"  Imagens encontradas: {len(imagens)}")
    print(f"  Convertidas:         {totais['convertida']}")
    print(f"  Já atualizadas:      {totais['ignorada']}")
    print(f"  Simuladas:           {totais['simulacao']}")
    print(f"  Com erro:            {totais['erro']}")
    if not HEIF_DISPONIVEL and any(p.suffix.lower() in {".heic", ".heif"} for p in imagens):
        print("[AVISO] Há ficheiros HEIC/HEIF. Instale as dependências com: pip install -r requirements.txt")
    print(f"\nOriginais preservados. Os WebP foram guardados em: {destino}")
    return 1 if totais["erro"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
