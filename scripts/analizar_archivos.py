"""
Script de análise multimodal e auditoria de evidências do curso Técnico de Instalações Elétricas (IEFP Braga).
Escaneia recursivamente Formacao_IEFP/ (todas as pastas e subpastas), calcula hashes SHA-256,
inspeciona imagens e extrai texto de documentos quando possível, gera/limpa resumos em PT-PT
com Gemini (gemini-3.5-flash-lite) e fallback Groq, e audita datos.json.
"""

import io
import os
import re
import time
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
EXT_VIDEO  = {".mp4", ".mov", ".webm", ".avi", ".mkv"}
EXT_DOC    = {
    ".pdf",
    ".doc", ".docx", ".odt", ".rtf",
    ".ppt", ".pptx", ".odp",
    ".xls", ".xlsx", ".ods", ".csv",
    ".txt",
}
EXT_VALIDAS = EXT_IMAGEM | EXT_VIDEO | EXT_DOC

MAX_IMAGENS_POR_SESSAO = 4
MAX_BYTES_IMAGEM = 3_500_000  # ~3.5 MB por imagem para manter rapidez e limites gratuitos

RESUMOS_INVALIDOS = {
    "",
    "sem resumo disponível.",
    "sem resumo disponível",
    "sessão sem resumo disponível.",
}

SYSTEM_PROMPT = (
    "És um redator técnico do Diário de Aprendizagem do curso Técnico de Instalações Elétricas (IEFP Braga). "
    "Analisas as evidências da sessão (incluindo o conteúdo visível nas imagens e o texto dos documentos quando fornecido). "
    "Escreves APENAS um parágrafo corrido em português de Portugal (PT-PT), "
    "de 3 a 5 frases, sem formatação markdown, sem títulos, sem listas, sem assinatura, "
    "e NUNCA repetes os metadados da sessão (nome do formador, código da UC ou data). "
    "Não uses a palavra 'Aqui tens' nem expressões do género. "
    "Foca-te no que se vê nas evidências, no trabalho prático/teórico realizado e nas competências consolidadas. "
    "Se for material de apoio, descreve os temas e o tipo de documentos (manuais, apresentações, fichas, esquemas)."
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
    if ext in EXT_IMAGEM:
        return "imagem"
    if ext in EXT_VIDEO:
        return "video"
    if ext == ".pdf":
        return "pdf"
    if ext in {".doc", ".docx", ".odt", ".rtf"}:
        return "word"
    if ext in {".ppt", ".pptx", ".odp"}:
        return "powerpoint"
    if ext in {".xls", ".xlsx", ".ods", ".csv"}:
        return "folha_calculo"
    if ext in EXT_DOC:
        return "documento"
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
    sessao = "Material de Apoio"
    data = None

    for parte in partes[1:-1]:
        if not uc and re.match(r"^UC\d+", parte, re.IGNORECASE):
            uc = parte
        if "sess" in parte.lower():
            sessao = parte
            m = re.search(r"(\d{2})-(\d{2})-(\d{4})", parte)
            if m:
                d, mo, a = m.groups()
                data = f"{a}-{mo}-{d}"

    if not uc:
        if len(partes) >= 3:
            uc = partes[1]
        else:
            uc = f"Material {formador.split()[0]}"

    if sessao == "Material de Apoio":
        try:
            ts = caminho.stat().st_mtime
            data = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except Exception:
            data = None

    return {"formador": formador, "uc": uc, "sessao": sessao, "fecha": data}

def varrer_repositorio() -> list[dict]:
    entradas = []
    if not RAIZ.exists():
        print(f"⚠️  Pasta {RAIZ} não encontrada.")
        return entradas

    for caminho in sorted(RAIZ.rglob("*")):
        if not caminho.is_file():
            continue
        if caminho.name.startswith(".") or caminho.name.startswith("~$"):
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
# LEITURA DE CONTEÚDO (IMAGENS E DOCUMENTOS)
# ============================================================

def preparar_imagem_parte(ruta_str: str) -> types.Part | None:
    ruta = Path(ruta_str)
    if not ruta.exists() or not ruta.is_file():
        return None
    ext = ruta.suffix.lower()
    if ext not in EXT_IMAGEM:
        return None

    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".heic": "image/heic",
    }
    mime = mime_map.get(ext, "image/jpeg")

    try:
        dados = ruta.read_bytes()
        if len(dados) > MAX_BYTES_IMAGEM:
            try:
                from PIL import Image
                img = Image.open(io.BytesIO(dados))
                img.thumbnail((1280, 1280))
                buf = io.BytesIO()
                formato = "PNG" if ext == ".png" else "JPEG"
                mime = "image/png" if formato == "PNG" else "image/jpeg"
                if formato == "JPEG" and img.mode in ("RGBA", "P"):
                    img = img.convert("RGB")
                img.save(buf, format=formato, quality=82)
                dados = buf.getvalue()
            except Exception:
                return None

        return types.Part.from_bytes(data=dados, mime_type=mime)
    except Exception:
        return None

def extrair_texto_documento(ruta_str: str, max_chars: int = 800) -> str:
    ruta = Path(ruta_str)
    if not ruta.exists() or not ruta.is_file():
        return ""
    ext = ruta.suffix.lower()

    try:
        if ext in {".txt", ".csv"}:
            txt = ruta.read_text(encoding="utf-8", errors="ignore")
            return re.sub(r"\s+", " ", txt).strip()[:max_chars]

        if ext == ".docx":
            try:
                import docx
                doc = docx.Document(str(ruta))
                parrafos = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
                return re.sub(r"\s+", " ", " ".join(parrafos)).strip()[:max_chars]
            except Exception:
                return ""

        if ext == ".pptx":
            try:
                from pptx import Presentation
                prs = Presentation(str(ruta))
                textos = []
                for slide in prs.slides[:8]:
                    for shape in slide.shapes:
                        if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                            textos.append(shape.text_frame.text.strip())
                return re.sub(r"\s+", " ", " ".join(textos)).strip()[:max_chars]
            except Exception:
                return ""

        if ext == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(ruta))
                textos = []
                for pagina in reader.pages[:4]:
                    extraido = pagina.extract_text() or ""
                    if extraido.strip():
                        textos.append(extraido.strip())
                    if len(" ".join(textos)) >= max_chars:
                        break
                return re.sub(r"\s+", " ", " ".join(textos)).strip()[:max_chars]
            except Exception:
                return ""
    except Exception:
        return ""

    return ""

# ============================================================
# LIMPEZA E VALIDAÇÃO DE RESUMOS
# ============================================================

def limpar_texto(texto: str) -> str:
    if not isinstance(texto, str):
        return ""
    texto = texto.strip()
    if texto.lower() in RESUMOS_INVALIDOS:
        return ""

    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    linhas_filtradas = []
    for l in linhas:
        l_sem_md = l.replace("**", "").replace("__", "").strip()
        if re.match(r"^(aqui tens|segue-se|diário de aprendizagem|formador:|uc:|sess[ãa]o:|data:)", l_sem_md, re.IGNORECASE):
            continue
        if re.match(r"^(com os melhores cumprimentos|o formador[,:]|\*[^*]+\*)$", l, re.IGNORECASE):
            continue
        linhas_filtradas.append(l_sem_md)

    texto = " ".join(linhas_filtradas)
    texto = re.sub(
        r"^(estimados formandos[,:\s]*|caros formandos[,:\s]*)",
        "",
        texto,
        flags=re.IGNORECASE,
    ).strip()

    if texto:
        texto = texto[0].upper() + texto[1:]

    texto = re.sub(r"\s{2,}", " ", texto).strip()
    return texto

def resumen_es_valido(texto: str) -> bool:
    limpo = limpar_texto(texto)
    if not limpo or limpo.lower() in RESUMOS_INVALIDOS:
        return False
    return len(limpo) >= 40

# ============================================================
# GERAÇÃO DE RESUMOS (GEMINI 3.5 FLASH LITE + GROQ FALLBACK)
# ============================================================

def _gerar_com_gemini(prompt: str, partes_imagem: list[types.Part]) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY não definida.")

    client = genai.Client(api_key=api_key)
    conteudos = [prompt, *partes_imagem] if partes_imagem else prompt

    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=conteudos,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            max_output_tokens=340,
        ),
    )
    return limpar_texto(resp.text or "")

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

    client = Groq(api_key=api_key)
    for tentativa in range(3):
        try:
            resp = client.chat.completions.create(
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                model="llama-3.3-70b-versatile",
                temperature=0.3,
                max_tokens=340,
            )
            return limpar_texto(resp.choices[0].message.content or "")
        except Exception as e:
            espera = 4 * (tentativa + 1)
            print(f"   ⚠️ Groq tentativa {tentativa + 1} falhou ({e}). A aguardar {espera}s...")
            time.sleep(espera)
    return ""

def gerar_resumo(formador: str, uc: str, sessao: str, arquivos: list[str]) -> str:
    nomes = ", ".join(Path(a).name for a in arquivos[:12])

    # Seleciona até MAX_IMAGENS_POR_SESSAO distribuídas ao longo da sessão
    rutas_imagens = [a for a in arquivos if Path(a).suffix.lower() in EXT_IMAGEM]
    partes_imagem: list[types.Part] = []
    if rutas_imagens:
        paso = max(1, len(rutas_imagens) // MAX_IMAGENS_POR_SESSAO)
        seleccionadas = rutas_imagens[::paso][:MAX_IMAGENS_POR_SESSAO]
        for r_img in seleccionadas:
            parte = preparar_imagem_parte(r_img)
            if parte:
                partes_imagem.append(parte)

    # Extrae texto de documentos (hasta 3 archivos para no exceder contexto)
    extractos_docs: list[str] = []
    rutas_docs = [a for a in arquivos if Path(a).suffix.lower() in EXT_DOC]
    for r_doc in rutas_docs[:3]:
        txt_doc = extrair_texto_documento(r_doc, max_chars=700)
        if txt_doc:
            extractos_docs.append(f"[{Path(r_doc).name}]: {txt_doc}")

    bloque_docs = ""
    if extractos_docs:
        bloque_docs = "\n\nExcertos de documentos encontrados:\n" + "\n".join(extractos_docs)

    prompt = (
        f"Contexto da sessão '{sessao}' na UC '{uc}' ({len(arquivos)} ficheiros no total): {nomes}."
        f"{bloque_docs}\n\n"
        f"Com base nas imagens anexadas (se existirem), nos excertos de documentos e nos ficheiros recolhidos, "
        f"escreve o resumo técnico da sessão."
    )

    try:
        print(f"   -> Tentando com Gemini (gemini-3.5-flash-lite) [{len(partes_imagem)} imagens, {len(extractos_docs)} docs lidos]...")
        res = _gerar_com_gemini(prompt, partes_imagem)
        if resumen_es_valido(res):
            return res
    except Exception as e:
        print(f"   ⚠️ Gemini falhou ({e}). A tentar com Groq...")

    res_groq = _gerar_com_groq(prompt)
    if resumen_es_valido(res_groq):
        return res_groq

    return ""

# ============================================================
# AGREGAÇÃO E AUDITORIA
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
                "hashes": [],
            }
        grupos[chave]["arquivos"].append(e["ruta"])
        grupos[chave]["hashes"].append(e["hash"])

    for g in grupos.values():
        g["firma_evidencias"] = hashlib.sha256("|".join(sorted(g["hashes"])).encode("utf-8")).hexdigest()[:16]
    return grupos

def precisa_resumo(grupo: dict, r_existente: dict | None) -> bool:
    if not r_existente or not isinstance(r_existente, dict):
        return True
    if not resumen_es_valido(r_existente.get("resumo", "")):
        return True
    firma_antiga = r_existente.get("firma_evidencias")
    if firma_antiga and firma_antiga != grupo["firma_evidencias"]:
        return True
    return False

def auditar_dados(resultado: dict) -> list[str]:
    avisos = []
    entradas = resultado.get("entradas", [])
    resumos = resultado.get("resumos_diarios", {})

    if not entradas:
        avisos.append("Lista 'entradas' está vazia.")

    rutas_vistas = set()
    for i, e in enumerate(entradas):
        for campo in ("formador", "uc", "sessao", "archivo", "ruta", "hash", "tipo"):
            if not e.get(campo):
                avisos.append(f"Entrada #{i} sem campo obrigatório '{campo}'.")
        ruta = e.get("ruta", "")
        if ruta in rutas_vistas:
            avisos.append(f"Rota duplicada detetada: {ruta}")
        rutas_vistas.add(ruta)
        if ruta and not Path(ruta).exists():
            avisos.append(f"Ficheiro em falta no disco: {ruta}")

    sem_resumo = [k for k, v in resumos.items() if not resumen_es_valido(v.get("resumo", ""))]
    if sem_resumo:
        avisos.append(f"{len(sem_resumo)} sessões ainda sem resumo válido.")

    return avisos

# ============================================================
# MAIN
# ============================================================

def main():
    print("🔍 A varrer Formacao_IEFP/ (todas as pastas e subpastas)...")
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
    print(f"   → {len(grupos)} sessões/grupos distintos.")

    resumos_diarios = {}
    for chave, grupo in grupos.items():
        existente = resumos_existentes.get(chave)

        if existente and isinstance(existente.get("resumo"), str):
            existente["resumo"] = limpar_texto(existente["resumo"])

        if precisa_resumo(grupo, existente):
            print(f"🤖 A gerar/atualizar resumo: {chave}")
            try:
                resumo = gerar_resumo(grupo["formador"], grupo["uc"], grupo["sessao"], grupo["arquivos"])
            except Exception as e:
                print(f"⚠️ Erro crítico ao gerar resumo: {e}")
                resumo = ""

            if resumen_es_valido(resumo):
                resumos_diarios[chave] = {
                    "formador": grupo["formador"],
                    "uc": grupo["uc"],
                    "sessao": grupo["sessao"],
                    "fecha": grupo["fecha"],
                    "firma_evidencias": grupo["firma_evidencias"],
                    "resumo": resumo,
                }
                time.sleep(2.0)
            else:
                resumos_diarios[chave] = {
                    "formador": grupo["formador"],
                    "uc": grupo["uc"],
                    "sessao": grupo["sessao"],
                    "fecha": grupo["fecha"],
                    "firma_evidencias": grupo["firma_evidencias"],
                    "resumo": (existente or {}).get("resumo") or "Sem resumo disponível.",
                }
                print(f"⚠️  Sem resumo válido para {chave} — será re-tentado na próxima execução.")
        else:
            resumos_diarios[chave] = {
                "formador": grupo["formador"],
                "uc": grupo["uc"],
                "sessao": grupo["sessao"],
                "fecha": grupo["fecha"],
                "firma_evidencias": grupo["firma_evidencias"],
                "resumo": existente["resumo"],
            }

    ucs_unicas = sorted({
        e["uc"] for e in entradas
        if e.get("uc") and not e["uc"].lower().startswith("material")
    })
    formadores_unicos = sorted({e["formador"] for e in entradas if e.get("formador")})

    resultado = {
        "entradas": entradas,
        "ucs": ucs_unicas,
        "formadores": formadores_unicos,
        "resumos_diarios": resumos_diarios,
    }

    avisos = auditar_dados(resultado)
    if avisos:
        print("📋 Auditoria de datos.json:")
        for av in avisos:
            print(f"   - {av}")

    with open(FICHEIRO_SAIDA, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    print(f"✅ {FICHEIRO_SAIDA} atualizado: "
          f"{len(entradas)} entradas, {len(ucs_unicas)} UCs, "
          f"{len(formadores_unicos)} formadores, {len(resumos_diarios)} resumos.")

if __name__ == "__main__":
    main()
