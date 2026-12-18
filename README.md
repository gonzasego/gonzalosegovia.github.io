# Diário de Aprendizagem — Gonzalo Segovia

Registo digital da evolução técnica de **Gonzalo Segovia** no percurso de aprendizagem de **Técnico de Instalações Elétricas**, no contexto do IEFP.

**Diário publicado:** https://gonzasego.github.io/gonzalosegovia.github.io/  
**Repositório:** https://github.com/gonzasego/gonzalosegovia.github.io

## Objetivo

Organizar num único espaço as sessões, unidades de competência (UC) e evidências associadas ao percurso de aprendizagem. O diário permite consultar os registos por formador, UC, sessão e tipo de ficheiro.

O conteúdo apresentado é alimentado pelos ficheiros existentes em `Formacao_IEFP/`. Não são estimadas horas de formação nem criados registos sem evidência de origem.

## Autor

O diário é mantido por **Gonzalo Segovia** e documenta o seu percurso de aprendizagem na área das instalações elétricas, através de sessões, unidades de competência e evidências organizadas.

## Funcionalidades

- Navegação hierárquica por formador, UC, sessão e evidência.
- Consulta de fotografias, vídeos e documentos originais.
- Miniaturas WebP para fotografias, mantendo os ficheiros originais.
- Galeria de trabalhos práticos selecionada por análise visual, sem quadros brancos com apontamentos ou imagens sem interesse.
- Resumos de sessões gerados a partir das evidências e dos excertos documentais disponíveis.
- Catálogo de UCs com estados `concluida`, `em_processo` e `por_iniciar`.
- Indicadores calculados a partir de `datos.json`.
- Tema claro/escuro com preferência guardada no navegador.
- Layout adaptável a telemóvel, tablet e computador.
- Navegação por teclado, foco visível e respeito pela preferência de movimento reduzido.
- Atualização automática através de GitHub Actions.

## Tecnologias

- HTML5, CSS3 e JavaScript.
- Python 3.11.
- JSON.
- Pillow para miniaturas WebP.
- Google Gemini como fornecedor principal de geração de resumos.
- Groq como alternativa.
- GitHub Actions para automatização.
- Bibliotecas Python: `google-genai`, `groq`, `pypdf`, `python-docx`, `python-pptx`, `openpyxl`, `Pillow` e `pillow-heif` para imagens HEIC/HEIF.

## Arquitetura

```text
.
├── .github/
│   └── workflows/
│       └── actualizar-progreso.yml
├── Formacao_IEFP/
│   └── [pastas por formador, UC e sessão]
├── assets/
│   └── miniaturas/
├── scripts/
│   ├── analizar_archivos.py
│   ├── classificar_galeria.py
│   ├── gerar_miniaturas.py
│   └── convertir_imagenes_webp.py
├── 404.html
├── datos.json
├── favicon.svg
├── index.html
├── perfil.jpg
├── requirements.txt
├── resumos-i18n.json
└── version.txt
```

`resumos-i18n.json` contém as traduções usadas pelo índice. `cache_galeria.json` é gerado pelo classificador e preserva as avaliações entre execuções.

`Formacao_IEFP/` é a origem dos ficheiros de formação. A estrutura interna deve conservar os nomes de pastas utilizados para identificar formadores, UCs e sessões. Mantenha os ficheiros originais de evidência nessa estrutura, pois são a fonte usada para regenerar `datos.json`.

## Como funciona o processamento

### 1. Geração de miniaturas

O script `scripts/gerar_miniaturas.py` percorre as imagens em `Formacao_IEFP/`, aplica a orientação EXIF, reduz as dimensões para um máximo de 640 × 640 píxeis e grava uma versão WebP em `assets/miniaturas/`.

O nome da miniatura deriva do SHA-256 do ficheiro original. Assim, a miniatura pode ser associada ao mesmo ficheiro sem alterar nem substituir o original. O script pode ser executado repetidamente; não volta a gerar miniaturas que já estejam atualizadas.

### 2. Análise das evidências

O script `scripts/analizar_archivos.py` percorre as pastas de formação e identifica os ficheiros suportados. Calcula SHA-256 para detetar alterações, agrupa as evidências por formador, UC e sessão e extrai texto de PDF, DOCX, PPTX e XLSX, quando possível.

As fotografias podem ser enviadas ao Gemini para análise visual. O texto extraído dos documentos é incluído no contexto do resumo. Os limites de páginas, diapositivos e caracteres são controlados pelas constantes no início do script.

O JSON público não inclui o hash individual dos ficheiros. Os hashes continuam a ser utilizados internamente para as assinaturas das evidências e para identificar miniaturas.

### 3. Seleção de fotografias para a galeria

Depois de atualizar `datos.json`, o workflow executa `scripts/classificar_galeria.py`. O Gemini avalia se cada imagem mostra um trabalho prático nítido e interessante; rejeita quadros brancos com apontamentos, esquemas isolados e fotografias sem contexto técnico. Só imagens com interesse visual elevado entram em `galeria_trabalhos`. A seleção prioriza as imagens mais interessantes, limita a duas fotografias por sessão e a 16 no total. `cache_galeria.json` evita reanálises e é atualizado quando muda o critério de classificação. Se `Formacao_IEFP/` não contiver ficheiros de evidência suportados, o workflow ignora a geração e preserva o `datos.json` publicado.

### 4. Resumos com IA

O Gemini é o fornecedor principal. Se não estiver disponível, se ocorrer um erro ou se a resposta não cumprir os critérios mínimos, o processamento tenta recorrer ao Groq.

As chaves são lidas exclusivamente através das variáveis de ambiente `GEMINI_API_KEY` e `GROQ_API_KEY`. Nunca devem ser escritas no HTML, no Python ou em ficheiros versionados.

Se ambos os fornecedores falharem, o erro é registado no resultado de processamento e a execução seguinte pode voltar a tentar gerar o resumo.

## Conversão de imagens para WebP

O script `scripts/convertir_imagenes_webp.py` converte em lote as imagens encontradas no projeto (incluindo `perfil.jpg` e as pastas de evidências) para WebP. Por segurança, **não apaga nem substitui os originais**. Guarda os ficheiros convertidos em `_imagenes_webp/`, mantendo a estrutura de subpastas. Também preserva animações GIF/APNG quando suportadas. As pastas de miniaturas já geradas são ignoradas para evitar duplicação.

Executar no terminal, a partir da pasta principal do repositório, no Windows:

```powershell
python -m pip install -r requirements.txt
python scripts/convertir_imagenes_webp.py
```

Para converter apenas a pasta de evidências para outra pasta:

```powershell
python scripts/convertir_imagenes_webp.py --origen Formacao_IEFP --destino Formacao_IEFP_WebP
```

Pode testar primeiro sem criar ficheiros com `--simular`, ajustar a qualidade com `--qualidade 92` ou forçar a recriação com `--sobrescrever`. A conversão em lote é manual e independente do workflow; o GitHub Actions continua a gerar apenas as miniaturas WebP utilizadas na galeria.

## Estados das unidades de competência

Os estados são calculados separadamente para cada formador:

- A UC mais recente na ordem de trabalho registada para esse formador fica `em_processo`.
- As restantes UCs desse formador ficam `concluida`.
- As UCs sem evidências permanecem `por_iniciar` no catálogo.

A ordem por formador é preservada em `orden_ucs_formador`. Quando não existe uma ordem anterior, o processamento utiliza os estados anteriores para reconstruir a sequência, e depois acrescenta as novas UCs encontradas.

Uma mesma UC pode estar concluída para um formador e em processo para outro. O catálogo global apresenta a UC como `em_processo` se existir pelo menos um registo de formador nesse estado; os estados individuais continuam disponíveis em `estado_ucs`.

## Instalação local

Requer Python 3.11 ou compatível.

```bash
git clone https://github.com/gonzasego/gonzalosegovia.github.io.git
cd gonzalosegovia.github.io
python -m venv .venv
```

Ativar o ambiente virtual:

**Windows PowerShell**
```powershell
.\.venv\Scripts\Activate.ps1
```

**Windows CMD**
```bat
.venv\Scripts\activate.bat
```

Instalar dependências:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Colocar as chaves de API nas variáveis de ambiente antes de executar a análise. Depois:

```bash
python scripts/gerar_miniaturas.py
python scripts/analizar_archivos.py
```

A análise só consegue processar os ficheiros efetivamente presentes em `Formacao_IEFP/`.

## Configuração do GitHub Actions

No GitHub, abrir:

**Settings → Secrets and variables → Actions → New repository secret**

Criar, conforme os fornecedores que pretende utilizar:

- `GEMINI_API_KEY`
- `GROQ_API_KEY`

O Gemini é tentado primeiro. A chave Groq é necessária para o fallback.

O workflow `actualizar-progreso.yml` é executado quando há alterações nas pastas de formação ou nos scripts/dependências relevantes, e também pode ser iniciado manualmente em **Actions → Atualizar Diário de Aprendizagem → Run workflow**.

O workflow instala as dependências a partir de `requirements.txt`, gera miniaturas, analisa os ficheiros, atualiza `datos.json` e escreve `version.txt`. As alterações geradas são publicadas pelo `GITHUB_TOKEN`, com permissões limitadas a `contents: write`.

Os commits automáticos não voltam a disparar o workflow: o workflow observa as pastas de origem e os scripts, não os ficheiros de saída (`datos.json`, `version.txt` e `assets/miniaturas/`).

## Como adicionar novas evidências

1. Abrir `Formacao_IEFP/`.
2. Selecionar a pasta do formador correspondente.
3. Colocar o ficheiro na pasta da UC e sessão adequada.
4. Respeitar a organização existente e os nomes das pastas.
5. Enviar as alterações para a branch `main`.
6. Aguardar a execução do workflow em **Actions**.
7. Confirmar a atualização de `datos.json` e do diário publicado.

Formatos identificados pelo analisador incluem imagens, vídeos, PDF, DOCX, PPTX, XLSX e formatos adicionais declarados nas extensões do script. A extração de conteúdo depende do formato e da biblioteca disponível; alguns formatos antigos podem ser identificados sem terem extração textual integral.

## Publicação

O projeto mantém a configuração atual do GitHub Pages e o nome atual do repositório. Não é alterado o endereço de publicação.

## Capturas de ecrã

Não foram incluídas capturas de ecrã nesta versão do repositório. Podem ser acrescentadas posteriormente, depois de capturar a versão publicada.

## Licença e utilização

Este repositório documenta um percurso de aprendizagem e as respetivas evidências. Antes de divulgar documentos ou imagens, confirmar que não contêm dados pessoais de terceiros ou informação reservada.
