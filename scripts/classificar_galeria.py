#!/usr/bin/env python3
"""Classifica fotografias da formação para a galeria compacta do Diário IEFP.

Lê os registos já produzidos por scripts/analizar_archivos.py, usa Gemini para
selecionar fotografias que mostrem trabalhos elétricos reais e guarda a seleção
em datos.json. O cache local por SHA-256 evita reanalisar imagens inalteradas.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError
from google import genai
from google.genai import types
from pillow_heif import register_heif_opener

ROOT = Path.cwd()
DATA_FILE = ROOT / "datos.json"
CACHE_FILE = ROOT / "cache_galeria.json"
MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"]
# Intervalos conservadores por modelo para reduzir erros 429 em projetos com
# limites gratuitos. O último modelo tem uma quota típica mais baixa.
MODEL_DELAY_SECONDS = {
    "gemini-3.5-flash-lite": 4.2,
    "gemini-3.1-flash-lite": 4.2,
    "gemini-2.5-flash-lite": 4.2,
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".tif", ".tiff"}
MAX_IMAGE_SIDE = 1280
MAX_GALLERY_ITEMS = 16
MAX_ITEMS_PER_SESSION = 2
MIN_INTEREST = 4

register_heif_opener()

PROMPT = """
És um avaliador visual de evidências práticas de uma formação de Técnico de
Instalações Elétricas. Analisa a fotografia e decide, com critério conservador,
se merece integrar uma pequena galeria profissional de trabalhos realizados.

INCLUIR apenas quando a imagem mostrar claramente um trabalho prático real, por
exemplo: quadro elétrico ou quadro de distribuição montado; montagem de placa,
painel ou breadboard com componentes elétricos/eletrónicos; montagem de
instalação elétrica; cablagem, ligações, proteções ou componentes instalados;
trabalho prático de instalações fotovoltaicas.

Além do conteúdo técnico, a fotografia deve ter interesse visual e mostrar o
trabalho com clareza: o assunto deve estar suficientemente próximo, focado e
visível, com enquadramento que permita perceber o que foi feito. EXCLUIR imagens
em que o trabalho apareça ao longe, parcialmente tapado, cortado, desfocado ou
seja apenas um detalhe sem contexto útil.

EXCLUIR: fotografias de pizarras/quadros brancos com apontamentos, folhas de
caderno, desenhos ou esquemas isolados, páginas de livros, documentos, capturas
de ecrã, fotografias desfocadas, fotografias sem conteúdo técnico identificável
ou imagens que não mostrem um trabalho prático. Uma fotografia de uma aula,
de pessoas ou de uma sala só deve ser incluída se o trabalho prático for o foco
principal e estiver claramente visível.

ATENÇÃO: uma placa física de montagem com componentes e fios é um trabalho a
INCLUIR; uma pizarra/quadro branco com escrita é para EXCLUIR. Não confundir os
dois casos. Não inventes detalhes que não sejam visíveis.

Classifica o interesse visual de 1 a 5: 1 = irrelevante, 2 = pouco claro,
3 = comum, 4 = trabalho prático claro e interessante, 5 = evidência
especialmente informativa e bem apresentada. Só incluir fotografias com
pontuação 4 ou 5.

Responde exclusivamente com JSON válido, sem markdown, com esta estrutura:
{
  "incluir": true,
  "interesse": 4,
  "categoria": "quadro_eletrico",
  "descricao": "Descrição curta em português de Portugal"
}

Categorias permitidas: quadro_eletrico, montagem_placa, instalacao, cablagem,
excluir. Se não houver certeza suficiente, define incluir=false e categoria=excluir.
""".strip()
PROMPT_HASH = hashlib.sha256(f"{PROMPT}\nminimum-interest={MIN_INTEREST}".encode("utf-8")).hexdigest()


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"[AVISO] Não foi possível ler {path.name}: {error}")
        return default


def write_json_atomic(path: Path, value: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_part(path: Path) -> types.Part | None:
    """Normaliza orientação e formato para JPEG antes de enviar ao Gemini."""
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            elif image.mode == "L":
                image = image.convert("RGB")
            image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=84, optimize=True)
            return types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/jpeg")
    except (OSError, UnidentifiedImageError, ValueError) as error:
        print(f"[AVISO] Não foi possível preparar {path}: {error}")
        return None


def parse_model_response(text: str) -> dict[str, Any] | None:
    """Interpreta apenas uma resposta JSON com campos do contrato esperado."""
    try:
        result = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(result, dict) or not isinstance(result.get("incluir"), bool):
        return None
    interest = result.get("interesse")
    if type(interest) is not int or not 1 <= interest <= 5:
        return None
    allowed = {"quadro_eletrico", "montagem_placa", "instalacao", "cablagem", "excluir"}
    category = result.get("categoria", "excluir")
    if category not in allowed:
        category = "excluir"
    include = result["incluir"] and interest >= MIN_INTEREST and category != "excluir"
    description = str(result.get("descricao", ""))[:180].strip()
    return {
        "incluir": include,
        "interesse": interest,
        "categoria": category if include else "excluir",
        "descricao": description,
    }


def classify_image(client: genai.Client, path: Path) -> tuple[dict[str, Any], str] | None:
    part = image_part(path)
    if part is None:
        return None
    for index, model in enumerate(MODELS):
        try:
            response = client.models.generate_content(
                model=model,
                contents=[PROMPT, part],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                    max_output_tokens=180,
                ),
            )
            parsed = parse_model_response(response.text or "")
            if parsed is not None:
                return parsed, model
            print(f"[AVISO] Resposta JSON inválida do modelo {model} para {path.name}.")
        except Exception as error:  # noqa: BLE001 - erro API pode variar por modelo
            print(f"[AVISO] Gemini {model} falhou para {path.name}: {type(error).__name__}: {error}")
            if index < len(MODELS) - 1:
                time.sleep(min(2 ** (index + 1), 8))
    return None


def relative_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def select_gallery(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(
        items,
        key=lambda item: (
            int(item.get("interesse_visual") or 0),
            str(item.get("fecha") or ""),
            str(item.get("ruta") or ""),
        ),
        reverse=True,
    )
    gallery: list[dict[str, Any]] = []
    session_counts: dict[str, int] = {}
    for item in ordered:
        session_key = "||".join(str(item.get(field) or "") for field in ("formador", "uc", "sessao"))
        if not session_key.strip("|"):
            session_key = str(item.get("ruta") or "")
        if session_counts.get(session_key, 0) >= MAX_ITEMS_PER_SESSION:
            continue
        gallery.append(item)
        session_counts[session_key] = session_counts.get(session_key, 0) + 1
        if len(gallery) >= MAX_GALLERY_ITEMS:
            break
    return gallery


def main() -> int:
    if not DATA_FILE.is_file():
        print("[ERRO] datos.json não existe. Executa primeiro scripts/analizar_archivos.py.")
        return 1

    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"[ERRO] Não foi possível ler {DATA_FILE.name}: {error}")
        return 1
    if not isinstance(data, dict):
        print("[ERRO] datos.json não contém um objeto JSON válido.")
        return 1

    entries = data.get("entradas", [])
    if not isinstance(entries, list):
        print("[ERRO] datos.json não contém a lista 'entradas'.")
        return 1

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[ERRO] GEMINI_API_KEY não está definida; a galeria existente foi preservada.")
        return 1

    cache = load_json(CACHE_FILE, {})
    if not isinstance(cache, dict):
        cache = {}

    client = genai.Client(api_key=api_key)
    selected: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    failures: list[str] = []
    photos = [item for item in entries if isinstance(item, dict) and (item.get("tipo") == "imagem" or Path(str(item.get("ruta", ""))).suffix.lower() in IMAGE_EXTENSIONS)]
    print(f"[INFO] Fotografias encontradas para avaliação: {len(photos)}")

    for index, item in enumerate(photos, start=1):
        route_text = str(item.get("ruta", "")).strip()
        if not route_text:
            failures.append(f"entrada de imagem {index} sem caminho")
            continue
        path = relative_path(route_text)
        if path.suffix.lower() not in IMAGE_EXTENSIONS:
            failures.append(f"formato de imagem não suportado: {path}")
            continue
        if not path.is_file():
            failures.append(f"ficheiro de imagem não encontrado: {path}")
            continue

        try:
            image_hash = sha256_file(path)
        except OSError as error:
            print(f"[AVISO] Não foi possível calcular hash de {path}: {error}")
            failures.append(str(path))
            continue

        if image_hash in seen_hashes:
            continue
        seen_hashes.add(image_hash)

        classification = cache.get(image_hash)
        if (
            not isinstance(classification, dict)
            or classification.get("status") != "done"
            or classification.get("prompt_hash") != PROMPT_HASH
        ):
            print(f"[INFO] A avaliar fotografia {index}/{len(photos)}: {path.name}")
            classified = classify_image(client, path)
            if classified is None:
                failures.append(str(path))
                continue
            result, used_model = classified
            classification = {"status": "done", "prompt_hash": PROMPT_HASH, **result}
            cache[image_hash] = classification
            write_json_atomic(CACHE_FILE, cache)
            time.sleep(MODEL_DELAY_SECONDS.get(used_model, 4.2))

        if not classification.get("incluir"):
            continue

        thumbnail = str(item.get("miniatura") or route_text).replace("\\", "/")
        selected.append({
            "formador": item.get("formador"),
            "uc": item.get("uc"),
            "sessao": item.get("sessao"),
            "fecha": item.get("fecha"),
            "archivo": item.get("archivo"),
            "ruta": route_text.replace("\\", "/"),
            "miniatura": thumbnail,
            "categoria_visual": classification.get("categoria", "trabalho_eletrico"),
            "descricao_visual": classification.get("descricao", "Trabalho prático realizado na formação"),
            "interesse_visual": classification.get("interesse", 0),
        })

    if failures:
        print(f"[ERRO] {len(failures)} fotografia(s) ficaram por classificar; a galeria existente foi preservada.")
        for path in failures:
            print(f"  - {path}")
        return 1

    gallery = select_gallery(selected)
    data["galeria_trabalhos"] = gallery
    write_json_atomic(DATA_FILE, data)
    write_json_atomic(CACHE_FILE, cache)

    print(f"[OK] Galeria atualizada com {len(gallery)} fotografias selecionadas por interesse visual.")
    print(f"[OK] Cache visual guardado em {CACHE_FILE.name} ({len(cache)} classificações).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
