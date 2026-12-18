#!/usr/bin/env python3
"""Gera miniaturas WebP para as fotografias de Formacao_IEFP sem alterar os originais."""
from __future__ import annotations

import hashlib
from pathlib import Path
from PIL import Image, ImageOps, UnidentifiedImageError

RAIZ = Path("Formacao_IEFP")
DESTINO = Path("assets/miniaturas")
EXTENSOES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
LARGURA_MAXIMA = 640
QUALIDADE = 78


def sha256_ficheiro(caminho: Path) -> str:
    digest = hashlib.sha256()
    with caminho.open("rb") as ficheiro:
        for bloco in iter(lambda: ficheiro.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def gerar_miniatura(origem: Path, validas: set[str]) -> bool:
    identificador = sha256_ficheiro(origem)
    validas.add(f"{identificador}.webp")
    destino = DESTINO / f"{identificador}.webp"
    if destino.exists() and destino.stat().st_mtime >= origem.stat().st_mtime:
        return False
    try:
        with Image.open(origem) as imagem:
            imagem = ImageOps.exif_transpose(imagem)
            if imagem.mode not in ("RGB", "RGBA"):
                imagem = imagem.convert("RGBA" if "transparency" in imagem.info else "RGB")
            imagem.thumbnail((LARGURA_MAXIMA, LARGURA_MAXIMA), Image.Resampling.LANCZOS)
            imagem.save(destino, "WEBP", quality=QUALIDADE, method=6)
        return True
    except (OSError, UnidentifiedImageError) as erro:
        print(f"[AVISO] Não foi possível criar miniatura para {origem}: {erro}")
        return False


def main() -> None:
    DESTINO.mkdir(parents=True, exist_ok=True)
    if not RAIZ.is_dir():
        print(f"[INFO] {RAIZ} não existe; não há fotografias para miniaturizar.")
        return
    total = criadas = 0
    validas: set[str] = set()
    for origem in sorted(RAIZ.rglob("*")):
        if not origem.is_file() or origem.suffix.lower() not in EXTENSOES:
            continue
        if any(p.lower() in {"miniaturas", "thumbnails"} for p in origem.parts):
            continue
        total += 1
        criadas += int(gerar_miniatura(origem, validas))
    # Apagar miniaturas órfãs: quando uma fotografia é substituída (por
    # exemplo, pela cópia com rostos difuminados), o hash muda e a
    # miniatura antiga ficaria publicada no repo com a cara visível.
    # Só apaga se houve imagens analisadas, para nunca esvaziar a pasta
    # por engano se Formacao_IEFP estiver vazia ou em falta.
    apagadas = 0
    if total > 0:
        for miniatura in DESTINO.glob("*.webp"):
            if miniatura.name not in validas:
                miniatura.unlink()
                apagadas += 1
    print(f"[OK] {criadas} miniaturas WebP criadas/atualizadas; "
          f"{apagadas} órfãs apagadas; {total} imagens analisadas.")


if __name__ == "__main__":
    main()
