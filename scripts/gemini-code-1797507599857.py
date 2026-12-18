"""
Script de análise multimodal e auditoria de evidências do curso Técnico de Instalações Elétricas (IEFP Braga).
Escaneia recursivamente Formacao_IEFP/ (todas as pastas e subpastas), calcula hashes SHA-256,
inspeciona imagens e extrai texto de documentos quando possível, gera/limpa resumos em PT-PT
com Gemini (3.x Flash-Lite) e fallback Groq (gpt-oss-120b), cruza o catálogo oficial de UFCDs,
calcula o estado das UCs por formador, seleciona trabalhos realizados e audita datos.json.
"""

import io
import os
import re
import time
import json
import hashlib
from pathlib import Path

from google import genai
from google.genai import types

# ============================================================
# CONFIGURAÇÃO
# ============================================================

RAIZ = Path("Formacao_IEFP")
FICHEIRO_SAIDA = Path("datos.json")

MODELOS_GEMINI = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
MODELO_GROQ = "openai/gpt-oss-120b"

CATALOGO_UFCD = [
    {"codigo": "UC00493", "descricao": "Executar trabalhos em altura em estruturas e plataformas", "horas": 25},
    {"codigo": "UC00668", "descricao": "Executar a instalação de motores elétricos", "horas": 50},
    {"codigo": "UC00673", "descricao": "Projetar e montar sistemas mecatrónicos", "horas": 50},
    {"codigo": "UC00676", "descricao": "Implementar as normas de segurança e saúde no trabalho no setor da eletricidade e eletrónica", "horas": 25},
    {"codigo": "UC01781", "descricao": "Dimensionar condutores, proteções e circuitos de instalações de energia elétrica", "horas": 25},
    {"codigo": "UC01782", "descricao": "Executar circuitos de terra e de proteção contra descargas atmosféricas", "horas": 25},
    {"codigo": "UC01784", "descricao": "Instalar componentes de sistemas de gestão técnica", "horas": 50},
    {"codigo": "UC01788", "descricao": "Instalar equipamentos de contagem inteligente e interligar redes de energia", "horas": 25},
    {"codigo": "UC01792", "descricao": "Efetuar a manutenção preventiva de instalações de utilização MT e BT", "horas": 50},
    {"codigo": "UC01793", "descricao": "Elaborar documentação relativa a ligações à rede de distribuição em BT e MT", "horas": 25},
    {"codigo": "UC01795", "descricao": "Verificar a qualidade da energia elétrica e implementar soluções perante perturbações na rede", "horas": 25},
    {"codigo": "UC01799", "descricao": "Instalar sistema fotovoltaico para autoconsumo", "horas": 25},
    {"codigo": "UC01800", "descricao": "Executar a montagem de sistemas básicos de AVAC", "horas": 50},
    {"codigo": "UC01801", "descricao": "Projetar soluções de armazenamento de energia", "horas": 50},
    {"codigo": "UC01988", "descricao": "Analisar o funcionamento de circuitos elétricos e eletrónicos", "horas": 25},
    {"codigo": "UC01992", "descricao": "Implementar circuitos com componentes eletrónicos passivos", "horas": 25},
    {"codigo": "UC01993", "descricao": "Executar análise de circuitos RLC", "horas": 50},
    {"codigo": "UC01994", "descricao": "Instalar e programar automatismos e autómatos", "horas": 50},
    {"codigo": "UC01995", "descricao": "Implementar circuitos com semicondutores", "horas": 25},
    {"codigo": "UC01997", "descricao": "Efetuar soldadura simples em eletrónica", "horas": 50},
    {"codigo": "UC02845", "descricao": "Implementar circuitos amplificadores com transístores", "horas": 25},
    {"codigo": "UC03077", "descricao": "Executar desenho técnico de esquemas elétricos", "horas": 25},
    {"codigo": "UC03088", "descricao": "Instalar sistemas de conversão de corrente elétrica", "horas": 50},
    {"codigo": "UC03099", "descricao": "Instalar sistemas de domótica", "horas": 25},
    {"codigo": "UC03895", "descricao": "Aplicar transformadores", "horas": 25},
    {"codigo": "UC03918", "descricao": "Implementar circuitos de eletrónica de potência", "horas": 25},
    {"codigo": "UC04672", "descricao": "Executar projetos e instalações de iluminação", "horas": 25},
    {"codigo": "UC04673", "descricao": "Executar projetos e instalações elétricas residenciais", "horas": 50},
    {"codigo": "UC04674", "descricao": "Executar instalações coletivas e de sinalização e emergência", "horas": 25},
    {"codigo": "UC04675", "descricao": "Executar projetos e instalações elétricas industriais", "horas": 50},
    {"codigo": "UC04676", "descricao": "Instalar infraestruturas de carregamento de VE", "horas": 25},
    {"codigo": "UC04677", "descricao": "Propor sistemas de ventilação, aquecimento e refrigeração", "horas": 25},
    {"codigo": "UC04678", "descricao": "Prestar esclarecimentos sobre as características de instalações de produção, transporte, distribuição", "horas": 25},
    {"codigo": "UC04679", "descricao": "Efetuar a manutenção preventiva e o diagnóstico de postos de transformação de energia elétrica", "horas": 50},
    {"codigo": "UC04680", "descricao": "Implementar normas, regulamentos e ensaios em ITED", "horas": 25},
    {"codigo": "UC04681", "descricao": "Efetuar uma instalação em fibra ótica numa ITED", "horas": 25},
    {"codigo": "UC04682", "descricao": "Efetuar uma ITED", "horas": 50},
]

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
MAX_BYTES_IMAGEM = 3_500_000

MAX_DOCS_POR_SESSAO = 8
MAX_CHARS_POR_DOC   = 1500
MAX_PAGINAS_PDF     = 8
MAX_SLIDES_PPTX     = 15

MAX_TRABALHOS_GALERIA = 16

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

def eh_material_geral(uc: str | None) -> bool:
    if not uc:
        return True
    return not bool(re.match(r"^UC\d+", uc.strip(), re.IGNORECASE))

def eh_pasta_sessao(nome_pasta: str) -> bool:
    n = nome_pasta.strip().lower()
    if re.match(r"^uc\d+", n):
        return False
    if "sess" in n:
        return True
    if re.search(r"\b\d{2}-\d{2}-\d{4}\b", n) or re.search(r"\b\d{4}-\d{2}-\d{2}\b", n):
        return True
    return False

def normalizar_codigo_uc(uc: str | None) -> str:
    if not uc:
        return ""
    m = re.match(r"^(UC\d+)", uc.strip(), re.IGNORECASE)
    return m.group(1).upper() if m else ""

def inferir_contexto(caminho: Path) -> dict | None:
    try:
        partes = caminho.relative_to(RAIZ).parts
    except ValueError:
        return None

    if len(partes) < 2:
        return None

    formador = partes[0].strip()
    uc = None
    sessao = "Material de Apoio"
    data = None

    for parte in partes[1:-1]:
        parte_limpa = parte.strip()
        if not uc and re.match(r"^UC\d+", parte_limpa, re.IGNORECASE):
            uc = parte_limpa
        if eh_pasta_sessao(parte_limpa):
            sessao = parte_limpa
            m = re.search(r"(\d{2})-(\d{2})-(\d{4})", parte_limpa)
            if m:
                d, mo, a = m.groups()
                data = f"{a}-{mo}-{d}"
            else:
                m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", parte_limpa)
                if m_iso:
                    a, mo, d = m_iso.groups()
                    data = f"{a}-{mo}-{d}"

    if not uc:
        uc = f"Material {formador.split()[0]}" if formador else "Material de Apoio"
        sessao = "Material de Apoio"

    if sessao == "Material de Apoio":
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
        if any(parte.lower() in {"miniaturas", "thumbnails", "__pycache__"} for parte in caminho.parts):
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

        miniatura = f"assets/miniaturas/{hash_ficheiro}.webp" if caminho.suffix.lower() in EXT_IMAGEM else None
        entradas.append({
            "formador": ctx["formador"],
            "uc": ctx["uc"],
            "sessao": ctx["sessao"],
            "fecha": ctx["fecha"],
            "archivo": caminho.name,
            "ruta": str(caminho).replace("\\", "/"),
            "hash": hash_ficheiro,
            "tipo": classificar_tipo(caminho.suffix),
            **({"miniatura": miniatura} if miniatura and Path(miniatura).exists() else {}),
        })

    return entradas

def calcular_estado_ucs(
    entradas: list[dict],
    orden_previo: dict[str, list[str]] | None = None,
    estados_previos: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    orden_actual: dict[str, list[str]] = {}
    if isinstance(orden_previo, dict):
        for formador, lista in orden_previo.items():
            if isinstance(lista, list):
                orden_actual[formador] = [
                    u for u in lista if isinstance(u, str) and not eh_material_geral(u)
                ]

    ucs_presentes_por_formador: dict[str, list[str]] = {}
    for e in entradas:
        formador = e.get("formador")
        uc = e.get("uc")
        if not formador or not uc or eh_material_geral(uc):
            continue
        ucs_presentes_por_formador.setdefault(formador, [])
        if uc not in ucs_presentes_por_formador[formador]:
            ucs_presentes_por_formador[formador].append(uc)

    for formador, ucs_en_repo in ucs_presentes_por_formador.items():
        orden_actual.setdefault(formador, [])
        if not orden_actual[formador] and isinstance(estados_previos, dict):
            concluidas_ant = []
            en_proceso_ant = []
            for u in ucs_en_repo:
                est = estados_previos.get(f"{formador}||{u}")
                if est == "em_processo":
                    en_proceso_ant.append(u)
                else:
                    concluidas_ant.append(u)
            orden_actual[formador] = concluidas_ant + en_proceso_ant
        else:
            for u in ucs_en_repo:
                if u not in orden_actual[formador]:
                    orden_actual[formador].append(u)

    estados: dict[str, str] = {}
    for formador, ucs_en_repo in ucs_presentes_por_formador.items():
        orden_f = [u for u in orden_actual.get(formador, []) if u in ucs_en_repo]
        if not orden_f:
            continue
        uc_activa = orden_f[-1]
        for uc in ucs_en_repo:
            chave = f"{formador}||{uc}"
            estados[chave] = "em_processo" if uc == uc_activa else "concluida"

    return estados, orden_actual

def construir_catalogo_ucs(entradas: list[dict], estado_ucs: dict[str, str]) -> list[dict]:
    por_codigo: dict[str, dict] = {}
    for e in entradas:
        uc = e.get("uc")
        if not uc or eh_material_geral(uc):
            continue
        cod = normalizar_codigo_uc(uc)
        if not cod:
            continue
        chave_estado = f"{e.get('formador', '')}||{uc}"
        estado_e = estado_ucs.get(chave_estado, "concluida")

        if cod not in por_codigo:
            por_codigo[cod] = {
                "uc_repo": uc,
                "formador": e.get("formador", ""),
                "estado": estado_e,
            }
        else:
            if estado_e == "em_processo":
                por_codigo[cod]["estado"] = "em_processo"
                por_codigo[cod]["uc_repo"] = uc
                por_codigo[cod]["formador"] = e.get("formador", "")

    catalogo_enriquecido = []
    codigos_vistos = set()

    for item in CATALOGO_UFCD:
        cod = item["codigo"]
        codigos_vistos.add(cod)
        info_repo = por_codigo.get(cod)
        estado_final = info_repo["estado"] if info_repo else "por_iniciar"
        catalogo_enriquecido.append({
            "codigo": cod,
            "descricao": item["descricao"],
            "horas": item["horas"],
            "estado": estado_final,
            "uc_repo": info_repo["uc_repo"] if info_repo else None,
            "formador": info_repo["formador"] if info_repo else None,
        })

    for cod, info_repo in sorted(por_codigo.items()):
        if cod not in codigos_vistos:
            uc_str = info_repo["uc_repo"] or cod
            desc = uc_str.split(" - ", 1)[1].strip() if " - " in uc_str else uc_str
            if desc:
                desc = desc[0].upper() + desc[1:]
            catalogo_enriquecido.append({
                "codigo": cod,
                "descricao": desc,
                "horas": None,
                "estado": info_repo["estado"],
                "uc_repo": uc_str,
                "formador": info_repo["formador"],
            })

    return catalogo_enriquecido

def seleccionar_trabalhos_realizados(entradas: list[dict], limite: int = MAX_TRABALHOS_GALERIA) -> list[dict]:
    """
    Seleciona fotografias reais de trabalhos técnicos (quadros elétricos, montagens em placa,
    instalações/ligações, cablagens e componentes) e exclui duplicados por hash, quadros/pizarras,
    esquemas/apontamentos/textos e registos sem interesse técnico.
    """
    palavras_excluir = (
        "esquema", "diseno", "quadro branco", "lousa", "pizarra",
        "apont", "texto", "grafcet", "cheatsheet", "sin título", "slide", "resumo"
    )
    palavras_prioridade = (
        "montagem quadro", "quadro eletrico", "quadro elétrico", "terminado",
        "panel", "montage", "rele", "relé", "darlington", "soldadura",
        "20261202", "20261019", "20261013"
    )

    hashes_vistos: set[str] = set()
    candidatas: list[tuple[int, str, dict]] = []

    for e in entradas:
        if e.get("tipo") != "imagem":
            continue

        h = e.get("hash")
        if h:
            if h in hashes_vistos:
                continue
            hashes_vistos.add(h)

        texto_meta = f"{e.get('archivo', '')} {e.get('ruta', '')} {e.get('sessao', '')}".lower()
        if any(p in texto_meta for p in palavras_excluir):
            continue

        prioridade = 1 if any(p in texto_meta for p in palavras_prioridade) else 0
        fecha_ord = str(e.get("fecha") or "")
        candidatas.append((prioridade, fecha_ord, e))

    candidatas.sort(key=lambda item: (item[0], item[1], item[2].get("ruta", "")), reverse=True)

    trabalhos: list[dict] = []
    for _, _, item in candidatas[:limite]:
        entrada_limpia = {k: v for k, v in item.items() if k != "hash"}
        trabalhos.append(entrada_limpia)

    return trabalhos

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
                formato = "WEBP" if ext == ".webp" else ("PNG" if ext == ".png" else "JPEG")
                mime = "image/webp" if formato == "WEBP" else ("image/png" if formato == "PNG" else "image/jpeg")
                if formato in ("JPEG", "WEBP") and img.mode in ("RGBA", "P"):
                    img = img.convert("RGB")
                img.save(buf, format=formato, quality=82)
                dados = buf.getvalue()
            except Exception:
                return None

        return types.Part.from_bytes(data=dados, mime_type=mime)
    except Exception:
        return None

def extrair_texto_documento(ruta_str: str, max_chars: int = MAX_CHARS_POR_DOC) -> str:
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
                for slide in list(prs.slides)[:MAX_SLIDES_PPTX]:
                    for shape in slide.shapes:
                        if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                            textos.append(shape.text_frame.text.strip())
                return re.sub(r"\s+", " ", " ".join(textos)).strip()[:max_chars]
            except Exception:
                return ""

        if ext in {".xlsx", ".xls"}:
            try:
                import openpyxl
                wb = openpyxl.load_workbook(str(ruta), read_only=True, data_only=True)
                partes = []
                for ws in wb.worksheets[:3]:
                    for row in ws.iter_rows(max_row=20, values_only=True):
                        linha = " | ".join(str(c) for c in row if c is not None)
                        if linha.strip():
                            partes.append(linha)
                wb.close()
                return re.sub(r"\s+", " ", " ".join(partes)).strip()[:max_chars]
            except Exception:
                return ""

        if ext == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(ruta))
                textos = []
                for pagina in reader.pages[:MAX_PAGINAS_PDF]:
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
# GERAÇÃO DE RESUMOS (GEMINI + GROQ FALLBACK)
# ============================================================

def _gerar_com_gemini(prompt: str, partes_imagem: list[types.Part]) -> tuple[str, str]:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return "", "GEMINI_API_KEY não definida."

    client = genai.Client(api_key=api_key)
    conteudos = [prompt, *partes_imagem] if partes_imagem else prompt

    erros = []
    for indice, modelo in enumerate(MODELOS_GEMINI):
        try:
            resp = client.models.generate_content(
                model=modelo,
                contents=conteudos,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    max_output_tokens=340,
                ),
            )
            res = limpar_texto(resp.text or "")
            if resumen_es_valido(res):
                return res, ""
            erros.append(f"{modelo}: resposta inválida ({len(res)} chars)")
        except Exception as e:
            erros.append(f"{modelo}: {type(e).__name__}: {e}")
            if indice < len(MODELOS_GEMINI) - 1:
                espera = min(2 ** (indice + 1), 8)
                print(f"   ⚠️ Gemini {modelo} falhou; nova tentativa em {espera}s.")
                time.sleep(espera)

    return "", " | ".join(erros) or "gemini sem resposta"

def _gerar_com_groq(prompt: str) -> tuple[str, str]:
    try:
        from groq import Groq
    except ImportError:
        return "", "biblioteca 'groq' não instalada"

    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return "", "GROQ_API_KEY não definida"

    client = Groq(api_key=api_key)
    ultimo_erro = ""
    for tentativa in range(3):
        try:
            resp = client.chat.completions.create(
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                model=MODELO_GROQ,
                temperature=0.3,
                max_tokens=340,
            )
            res = limpar_texto(resp.choices[0].message.content or "")
            if resumen_es_valido(res):
                return res, ""
            ultimo_erro = f"groq devolveu texto inválido ({len(res)} chars)"
        except Exception as e:
            ultimo_erro = f"groq: {type(e).__name__}: {e}"
            espera = 4 * (tentativa + 1)
            print(f"   ⚠️ Groq tentativa {tentativa + 1} falhou ({e}). A aguardar {espera}s...")
            time.sleep(espera)

    return "", ultimo_erro or "groq sem resposta"

def gerar_resumo(formador: str, uc: str, sessao: str, arquivos: list[str]) -> tuple[str, str]:
    nomes = ", ".join(Path(a).name for a in arquivos[:12])

    rutas_imagens = [a for a in arquivos if Path(a).suffix.lower() in EXT_IMAGEM]
    partes_imagem: list[types.Part] = []
    if rutas_imagens:
        paso = max(1, len(rutas_imagens) // MAX_IMAGENS_POR_SESSAO)
        seleccionadas = rutas_imagens[::paso][:MAX_IMAGENS_POR_SESSAO]
        for r_img in seleccionadas:
            parte = preparar_imagem_parte(r_img)
            if parte:
                partes_imagem.append(parte)

    extractos_docs: list[str] = []
    rutas_docs = [a for a in arquivos if Path(a).suffix.lower() in EXT_DOC]
    for r_doc in rutas_docs[:MAX_DOCS_POR_SESSAO]:
        txt_doc = extrair_texto_documento(r_doc, max_chars=MAX_CHARS_POR_DOC)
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

    print(f"   -> Tentando com Gemini [{len(partes_imagem)} imagens, {len(extractos_docs)} docs lidos]...")
    res_gemini, erro_gemini = _gerar_com_gemini(prompt, partes_imagem)
    if resumen_es_valido(res_gemini):
        return res_gemini, ""

    print(f"   ⚠️ Gemini falhou ({erro_gemini}). A tentar com Groq...")

    res_groq, erro_groq = _gerar_com_groq(prompt)
    if resumen_es_valido(res_groq):
        return res_groq, ""

    erro_final = f"Gemini: {erro_gemini} || Groq: {erro_groq}"
    return "", erro_final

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
                "fecha": None if e["sessao"] == "Material de Apoio" else e["fecha"],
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
    if not RAIZ.is_dir():
        print(f"⛔ A pasta de origem {RAIZ} não existe. A manter {FICHEIRO_SAIDA} sem alterações.")
        return

    print("🔍 A varrer Formacao_IEFP/ (todas as pastas e subpastas)...")
    entradas = varrer_repositorio()
    print(f"   → {len(entradas)} evidências encontradas.")
    if not entradas:
        print(f"⛔ Não foram encontradas evidências. A manter {FICHEIRO_SAIDA} sem alterações para evitar perda de dados.")
        return

    resumos_existentes = {}
    orden_previo = {}
    estados_previos = {}
    if FICHEIRO_SAIDA.exists():
        try:
            with open(FICHEIRO_SAIDA, "r", encoding="utf-8") as f:
                dados_antigos = json.load(f)
                resumos_existentes = dados_antigos.get("resumos_diarios", {}) or {}
                orden_previo = dados_antigos.get("orden_ucs_formador", {}) or {}
                estados_previos = dados_antigos.get("estado_ucs", {}) or {}
        except Exception as e:
            print(f"⚠️  Não foi possível ler {FICHEIRO_SAIDA}: {e}")

    estado_ucs, orden_ucs_formador = calcular_estado_ucs(
        entradas,
        orden_previo=orden_previo,
        estados_previos=estados_previos,
    )

    for e in entradas:
        if e.get("sessao") == "Material de Apoio":
            e["fecha"] = None
        chave_uc = f"{e['formador']}||{e['uc']}"
        if chave_uc in estado_ucs:
            e["estado_uc"] = estado_ucs[chave_uc]

    catalogo_ucs = construir_catalogo_ucs(entradas, estado_ucs)
    trabalhos_realizados = seleccionar_trabalhos_realizados(entradas)

    grupos = agrupar_por_sessao(entradas)
    print(f"   → {len(grupos)} grupos distintos.")

    resumos_diarios = {}
    for chave, grupo in grupos.items():
        existente = resumos_existentes.get(chave)
        data_sessao = None if grupo["sessao"] == "Material de Apoio" else grupo["fecha"]

        if existente and isinstance(existente.get("resumo"), str):
            existente["resumo"] = limpar_texto(existente["resumo"])

        if precisa_resumo(grupo, existente):
            print(f"🤖 A gerar/atualizar resumo: {chave}")
            try:
                resumo, erro = gerar_resumo(grupo["formador"], grupo["uc"], grupo["sessao"], grupo["arquivos"])
            except Exception as e:
                resumo, erro = "", f"exception em gerar_resumo: {type(e).__name__}: {e}"
                print(f"⚠️ Erro crítico ao gerar resumo: {e}")

            if resumen_es_valido(resumo):
                resumos_diarios[chave] = {
                    "formador": grupo["formador"],
                    "uc": grupo["uc"],
                    "sessao": grupo["sessao"],
                    "fecha": data_sessao,
                    "firma_evidencias": grupo["firma_evidencias"],
                    "resumo": resumo,
                }
                time.sleep(2.0)
            else:
                resumos_diarios[chave] = {
                    "formador": grupo["formador"],
                    "uc": grupo["uc"],
                    "sessao": grupo["sessao"],
                    "fecha": data_sessao,
                    "firma_evidencias": grupo["firma_evidencias"],
                    "resumo": (existente or {}).get("resumo") or "Sem resumo disponível.",
                    "last_error": erro or "desconhecido",
                }
                print(f"⚠️  Sem resumo válido para {chave} — será re-tentado na próxima execução.")
                print(f"   [diagnóstico] {erro}")
        else:
            resumos_diarios[chave] = {
                "formador": grupo["formador"],
                "uc": grupo["uc"],
                "sessao": grupo["sessao"],
                "fecha": data_sessao,
                "firma_evidencias": grupo["firma_evidencias"],
                "resumo": existente["resumo"],
            }

    ucs_unicas = sorted({
        e["uc"] for e in entradas
        if e.get("uc") and not eh_material_geral(e["uc"])
    })
    formadores_unicos = sorted({e["formador"] for e in entradas if e.get("formador")})

    resultado = {
        "entradas": entradas,
        "ucs": ucs_unicas,
        "formadores": formadores_unicos,
        "estado_ucs": estado_ucs,
        "orden_ucs_formador": orden_ucs_formador,
        "catalogo_ucs": catalogo_ucs,
        "resumos_diarios": resumos_diarios,
        "trabalhos_realizados": trabalhos_realizados,
    }

    avisos = auditar_dados(resultado)
    if avisos:
        print("📋 Auditoria de datos.json:")
        for av in avisos:
            print(f"   - {av}")

    resultado_publico = dict(resultado)
    resultado_publico["entradas"] = [
        {k: v for k, v in e.items() if k != "hash"}
        for e in entradas
    ]

    with open(FICHEIRO_SAIDA, "w", encoding="utf-8") as f:
        json.dump(resultado_publico, f, ensure_ascii=False, indent=2)

    print(f"✅ {FICHEIRO_SAIDA} atualizado com sucesso ({len(trabalhos_realizados)} trabalhos selecionados).")

if __name__ == "__main__":
    main()