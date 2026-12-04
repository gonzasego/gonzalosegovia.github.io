"""
Script de análise de evidências do curso Técnico de Instalações Elétricas (IEFP Braga).
Escaneia Formacao_IEFP/, calcula hashes SHA-256, agrupa por sessões e gera resumos com Gemini e Groq (fallback).
"""

import os
import re
import json
import hashlib
from pathlib import Path
from datetime import datetime

# Bibliotecas de IA
from google import genai
from google.genai import types
from groq import Groq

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
    "Foca-te apenas no que foi feito e nas competências consolidadas. "
    "Se for material de apoio, foca-te em descrever o tipo de documento (ex: manual, esquema, apontamentos)."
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
    try:
        partes = caminho.relative_to(RAIZ).parts
    except ValueError:
        return None

    if len(partes) < 2:
        return None

    formador = partes[0]
    uc = None
    sessao = "Material de Apoio" # NOVO: Valor por defeito para ficheiros soltos
    data = None

    for parte in partes[1:-1]:
        if re.match(r"^UC\d+", parte, re.IGNORECASE):
            uc = parte
        elif "sess" in parte.lower():
            sessao = parte
            m = re.search(r"(\d{2})-(\d{2})-(\d{4})", parte)
            if m:
                d, mo, a = m.groups()
                data = f"{a}-{mo}-{d}"

    # Se a UC não for detetada, tenta a pasta seguinte
    if not uc and len(partes) >= 3:
        uc = partes[1]

    # Se não for uma sessão formal, usa a data de modificação do ficheiro
    if sessao == "Material de Apoio":
        try:
            ts = caminho.stat().st_mtime
            data = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except Exception:
            data = None

    if not uc:
        return None

    return {"formador": formador, "uc": uc, "sessao": sessao, "fecha": data}

def varrer_repositorio() -> list[dict]:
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
# GERAÇÃO DE RESUMOS (GEMINI + GROQ FALLBACK)
# ============================================================

def _limpar_texto(texto: str) -> str:
    texto = texto.strip()
    texto = texto.replace("**", "").replace("__", "")
    for lixo in ("Aqui tens", "Estimados formandos", "Diário de Aprendizagem:", "Segue-se"):
        if texto.startswith(lixo):
            texto = texto[len(lixo):].lstrip(" :,\n")
    if "\n*" in texto:
        texto = texto.split("\n*")[0].strip()
    return texto

def _gerar_com_gemini(prompt: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY não definida.")

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.3,
            max_output_tokens=300,
        ),
    )
    return _limpar_texto(resp.text or "")

def _gerar_com_groq(prompt: str) -> str:
    try:
        from groq import Groq
    except ImportError:
        print("   ⚠️ A biblioteca 'groq' não está instalada. Ignorando Groq.")
        return ""

    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        print("   ⚠️ GROQ_API_KEY não definida.")
        return ""

    try:
        client = Groq(api_key=api_key)
        resp = client.chat.completions.create(
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            model="llama-3.3-70b-versatile",
            temperature=0.3,
            max_tokens=300,
        )
        return _limpar_texto(resp.choices[0].message.content or "")
    except Exception as e:
        print(f"   ❌ Erro na API da Groq: {e}")
        return ""

def gerar_resumo(formador: str, uc: str, sessao: str, arquivos: list[str]) -> str:
    nomes = ", ".join(Path(a).name for a in arquivos[:8])
    prompt = (
        f"Evidências recolhidas ({len(arquivos)} ficheiros: imagens, PDFs ou vídeos) "
        f"na sessão '{sessao}' da UC '{uc}':\n{nomes}\n\n"
        f"Escreve o resumo da sessão."
    )

    try:
        print("   -> Tentando com Gemini...")
        return _gerar_com_gemini(prompt)
    except Exception as e:
        print(f"   ⚠️ Gemini falhou ({e}). A tentar com Groq...")

    try:
        print("   -> Tentando com Groq...")
        return _gerar_com_groq(prompt)
    except Exception as e:
        print(f"   ❌ Groq também falhou ({e}).")
        return ""

# ============================================================
# AGREGAÇÃO
# ============================================================

def agrupar_por_sessao(entradas: list[dict]) -> dict:
    grupos = {}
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

    resumos_existentes = {}
    if FICHEIRO_SAIDA.exists():
        try:
            with open(FICHEIRO_SAIDA, "r", encoding="utf-8") as f:
                dados_antigos = json.load(f)
                resumos_existentes = dados_antigos.get("resumos_diarios", {}) or {}
        except Exception as e:
            print(f"⚠️  Não foi possível ler {FICHEIRO_SAIDA}: {e}")

    grupos = agrupar_por_sessao(entradas)
    print(f"   → {len(grupos)} sessões distintas.")

    resumos_diarios = {}
    for chave, grupo in grupos.items():
        if precisa_resumo(chave, resumos_existentes):
            print(f"🤖 A gerar resumo: {chave}")
            
            try:
                resumo = gerar_resumo(grupo["formador"], grupo["uc"], grupo["sessao"], grupo["arquivos"])
            except Exception as e:
                print(f"⚠️ Erro crítico ao gerar resumo: {e}")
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

    ucs_unicas = sorted({e["uc"] for e in entradas if e.get("uc")})
    formadores_unicos = sorted({e["formador"] for e in entradas if e.get("formador")})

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
