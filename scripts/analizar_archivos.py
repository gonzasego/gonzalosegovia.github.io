"""
Script de análise de evidências do curso Técnico de Instalações Elétricas (IEFP Braga).
Escaneia Formacao_IEFP/, calcula hashes SHA-256, agrupa por sessões e gera resumos com Gemini.
"""

import os
import re
import json
import hashlib
from pathlib import Path
from datetime import datetime

from google import genai
from google.genai import types

# ============================================================
# CONFIGURAÇÃO
# ============================================================

RAIZ = Path("Formacao_IEFP")
FICHEIRO_SAIDA = Path("datos.json")

EXT_IMAGEM = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic"}
EXT_PDF    = {".pdf"}
EXT_VIDEO  = {".mp4", ".mov", ".webm", ".avi", ".mkv"}
EXT_VALIDAS = EXT_IMAGEM | EXT_PDF | EXT_VIDEO

SYSTEM_PROMPT = (
    "És um redator do Diário de Aprendizagem do IEFP. "
    "Escreves APENAS um parágrafo corrido em português de Portugal (PT-PT), "
    "de 3 a 5 frases, sem formatação markdown, sem títulos, sem listas, sem assinatura, "
    "e NUNCA repetes os metadados da sessão (nome do formador, código da UC ou data). "
    "Não uses a palavra 'Aqui tens' nem expressões do género. "
    "Foca-te apenas no que foi feito e nas competências consolidadas."
)


# ============================================================
# UTILITÁRIOS
# ============================================================

def sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(65536), b""):
            h.update(bloco)
    return h.hexdigest()


def classificar_tipo(sufixo: str) -> str:
    ext = sufixo.lower()
    if ext in EXT_IMAGEM: return "imagem"
    if ext in EXT_PDF:    return "pdf"
    if ext in EXT_VIDEO:  return "video"
    return "outro"


def inferir_contexto(caminho: Path) -> dict | None:
    """
    A partir de Formacao_IEFP/<Formador>/[<UC>/][<Sessão>/]<ficheiro>
    tenta descobrir formador, UC, sessão e data.
    """
    try:
        partes = caminho.relative_to(RAIZ).parts
    except ValueError:
        return None

    if len(partes) < 2:
        return None  # ficheiro solto na raiz de Formacao_IEFP → ignora

    formador = partes[0]
    uc = None
    sessao = None
    data = None

    # Percorre todas as pastas intermédias (exclui o nome do ficheiro)
    for parte in partes[1:-1]:
        # UC: começa por "UC" seguido de números
        if re.match(r"^UC\d+", parte, re.IGNORECASE):
            uc = parte
        # Sessão: contém "sess" (Sessão, sessao, Session...)
        elif "sess" in parte.lower():
            sessao = parte
            m = re.search(r"(\d{2})-(\d{2})-(\d{4})", parte)
            if m:
                d, mo, a = m.groups()
                data = f"{a}-{mo}-{d}"

    # Fallbacks
    if not uc and len(partes) >= 3:
        uc = partes[1]

    if not sessao:
        sessao = "Sem sessão"
        try:
            ts = caminho.stat().st_mtime
            data = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except Exception:
            data = None

    if not uc:
        return None

    return {"formador": formador, "uc": uc, "sessao": sessao, "fecha": data}


def varrer_repositorio() -> list[dict]:
    """Percorre recursivamente Formacao_IEFP/ e devolve todas as evidências válidas."""
    entradas = []
    if not RAIZ.exists():
        print(f"⚠️  Pasta {RAIZ} não encontrada.")
        return entradas

    for caminho in sorted(RAIZ.rglob("*")):
        if not caminho.is_file():
            continue
        if caminho.suffix.lower() not in EXT_VALIDAS:
            continue

        ctx = inferir_contexto(caminho)
        if not ctx:
            print(f"⏭️  Ignorado (contexto incompleto): {caminho}")
            continue

        try:
            hash_ficheiro = sha256(caminho)
        except Exception as e:
            print(f"⚠️  Não foi possível ler {caminho}: {e}")
            continue

        entradas.append({
            "formador": ctx["formador"],
            "uc": ctx["uc"],
            "sessao": ctx["sessao"],
            "fecha": ctx["fecha"],
            "archivo": caminho.name,
            "ruta": str(caminho).replace("\\", "/"),
            "hash": hash_ficheiro,
            "tipo": classificar_tipo(caminho.suffix),
        })

    return entradas


# ============================================================
# GEMINI — GERAÇÃO DE RESUMOS
# ============================================================

def gerar_resumo(formador: str, uc: str, sessao: str, arquivos: list[str]) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("❌ GEMINI_API_KEY não definida no ambiente.")
        return ""

    client = genai.Client(api_key=api_key)

    nomes = ", ".join(Path(a).name for a in arquivos[:8])
    prompt = (
        f"Evidências recolhidas ({len(arquivos)} ficheiros: imagens, PDFs ou vídeos) "
        f"na sessão '{sessao}' da UC '{uc}':\n{nomes}\n\n"
        f"Escreve o resumo da sessão."
    )

    try:
        resp = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.3,
                max_output_tokens=300,
            ),
        )
        texto = (resp.text or "").strip()

        # Limpezas de segurança
        texto = texto.replace("**", "").replace("__", "")
        for lixo in ("Aqui tens", "Estimados formandos", "Diário de Aprendizagem:", "Segue-se"):
            if texto.startswith(lixo):
                texto = texto[len(lixo):].lstrip(" :,\n")
        if "\n*" in texto:
            texto = texto.split("\n*")[0].strip()

        return texto
    except Exception as e:
        print(f"❌ Erro Gemini [{formador} / {uc} / {sessao}]: {e}")
        return ""


# ============================================================
# AGREGAÇÃO
# ============================================================

def agrupar_por_sessao(entradas: list[dict]) -> dict:
    grupos: dict = {}
    for e in entradas:
        chave = f"{e['formador']}||{e['uc']}||{e['sessao']}"
        if chave not in grupos:
            grupos[chave] = {
                "formador": e["formador"],
                "uc": e["uc"],
                "sessao": e["sessao"],
                "fecha": e["fecha"],
                "arquivos": [],
            }
        grupos[chave]["arquivos"].append(e["ruta"])
    return grupos


def precisa_resumo(chave: str, resumos_existentes: dict) -> bool:
    r = resumos_existentes.get(chave)
    return not (r and isinstance(r.get("resumo"), str) and len(r["resumo"].strip()) > 20)


# ============================================================
# MAIN
# ============================================================

def main():
    print("🔍 A varrer Formacao_IEFP/ ...")
    entradas = varrer_repositorio()
    print(f"   → {len(entradas)} evidências encontradas.")

    # Carregar resumos existentes (para reutilizar e para saber o que falta)
    resumos_existentes: dict = {}
    if FICHEIRO_SAIDA.exists():
        try:
            with open(FICHEIRO_SAIDA, "r", encoding="utf-8") as f:
                dados_antigos = json.load(f)
                resumos_existentes = dados_antigos.get("resumos_diarios", {}) or {}
        except Exception as e:
            print(f"⚠️  Não foi possível ler {FICHEIRO_SAIDA}: {e}")

    # Agrupar por sessão
    grupos = agrupar_por_sessao(entradas)
    print(f"   → {len(grupos)} sessões distintas.")

    # Gerar/atualizar resumos apenas para as que faltam
    resumos_diarios: dict = {}
    for chave, grupo in grupos.items():
        if precisa_resumo(chave, resumos_existentes):
            print(f"🤖 A gerar resumo: {chave}")
            
            # PROTECCIÓN: Si Gemini falla, no rompemos el Action
            try:
                resumo = gerar_resumo(grupo["formador"], grupo["uc"], grupo["sessao"], grupo["arquivos"])
            except Exception as e:
                print(f"⚠️ Error en Gemini, saltando esta sesión: {e}")
                resumo = ""
                
            if resumo:
                resumos_diarios[chave] = {
                    "formador": grupo["formador"],
                    "uc": grupo["uc"],
                    "sessao": grupo["sessao"],
                    "fecha": grupo["fecha"],
                    "resumo": resumo,
                }
            else:
                if chave in resumos_existentes:
                    resumos_diarios[chave] = resumos_existentes[chave]
                print(f"⚠️  Sem resumo para {chave} — será re-tentado na próxima execução.")
        else:
            resumos_diarios[chave] = resumos_existentes[chave]

    # Listas auxiliares
    ucs_unicas = sorted({e["uc"] for e in entradas if e.get("uc")})
    formadores_unicos = sorted({e["formador"] for e in entradas if e.get("formador")})

    # Output final
    resultado = {
        "entradas": entradas,
        "ucs": ucs_unicas,
        "formadores": formadores_unicos,
        "resumos_diarios": resumos_diarios,
    }

    with open(FICHEIRO_SAIDA, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    print(f"✅ {FICHEIRO_SAIDA} atualizado: "
          f"{len(entradas)} entradas, {len(ucs_unicas)} UCs, "
          f"{len(formadores_unicos)} formadores, {len(resumos_diarios)} resumos.")


if __name__ == "__main__":
    main()
