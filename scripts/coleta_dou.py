"""
Diario Oficial da Uniao pela leitura do jornal, via Firecrawl.

O in.gov.br derruba a conexao que vem do runner do GitHub e o INLABS esta
fora do ar; o Firecrawl le o in.gov.br normalmente. A leitura do jornal
(in.gov.br/leiturajornal?secao=dou1&data=DD-MM-AAAA), baixada em HTML bruto,
traz embutido um JSON com todos os atos da edicao: titulo, tipo, orgao,
pagina e endereco de cada um. Em 02/10/2026 foram 415 atos na Secao 1 e
2.334 na Secao 3, os mesmos totais da busca do in.gov.br.

O caminho, por execucao:

1. uma leitura por secao (1 credito cada), com max_age=0 para nao receber a
   edicao em cache de antes de ela sair inteira;
2. o filtro do dou.json decide os Radares de cada ato. A Secao 1 e fonte
   generica dos nove Radares: entra o ato com palavras-chave do Radar no
   prompt.md (dois termos ou um composto; um termo basta se o orgao for de
   'reforco'). No Regulatorio, CADE, MEC e MDIC entram sempre, como no
   documento "Distribuicao de Clusters e Fontes";
3. atos repetidos viram uma noticia so: lote do mesmo orgao e tipo na
   edicao, ou serie com o mesmo texto-base (agrupar);
4. abre um ato por noticia (1 credito cada), com teto por execucao, para
   tirar a ementa e o trecho do texto. O que nao abre entra com o comeco do
   texto que a leitura do jornal ja traz, e o motivo fica registrado.

Nenhuma IA: os Radares vem do filtro, e o resumo e o trecho, do proprio ato.
"""

import datetime
import http.cookiejar
import html
import io
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CONFIG = BASE / "dou.json"
LEITURA = "https://www.in.gov.br/leiturajornal?secao={secao}&data={data}"
ATO = "https://www.in.gov.br/web/dou/-/{endereco}"
INLABS_LOGIN_URL = "https://inlabs.in.gov.br/logar.php"
INLABS_DOWNLOAD_URL = "https://inlabs.in.gov.br/index.php?p={dia}&dl={arquivo}"
INLABS_ORIGEM_HEADER = {"origem": "736372697074"}
CODIGOS_INLABS = {"dou1": "DO1", "dou2": "DO2", "dou3": "DO3"}
JORNAIS_PESQUISA = {"dou1": 515, "dou2": 529, "dou3": 530}
TAMANHO_RESUMO = 320
# Ordem para abrir quando o teto aperta: o que e norma vem antes do que e
# expediente. Tipo fora da lista vai para o fim, na ordem da edicao.
PRIORIDADE_TIPOS = (
    "Lei", "Lei Complementar", "Medida Provisória", "Decreto", "Resolução", "Instrução Normativa", "Convênio",
    "Ajuste", "Ato Normativo", "Portaria Normativa", "Circular", "Deliberação", "Súmula", "Provimento",
    "Portaria", "Portaria Conjunta", "Despacho Decisório", "Decisão", "Acórdão", "Ato Declaratório",
    "Despacho", "Ato", "Edital", "Aviso",
)
GABINETES = ("gabinete", "secretaria-executiva", "secretaria executiva")
# Onde comeca o preambulo de competencia ("O DIRETOR-GERAL DA ANTT, no uso
# das atribuicoes..."). As palavras-chave so valem no titulo e na ementa,
# antes dele: no preambulo, toda resolucao citada e toda sigla de agencia
# viravam "dois termos" e punham no Radar ato que nao trata do tema.
PREAMBULO = re.compile(
    r"\b(?:O|A|OS|AS)\s+(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ-]+\s+){0,2}(?:DIRETOR|DIRETORA|SECRET[AÁ]RI[OA]|MINISTR[OA]|PRESIDENTE|"
    r"SUPERINTENDENTE|COORDENADOR|COORDENADORA|CHEFE|REITOR|REITORA|DELEGAD[OA]|PROCURADOR|PROCURADORA|DIRETORIA|"
    r"CONSELHO|COLEGIADO|PLEN[AÁ]RIO|GERENTE|INSPETOR|INSPETORA|COMANDANTE|AUDITOR|SUBSECRET[AÁ]RI[OA]|INTERVENTOR|"
    r"CORREGEDOR|OUVIDOR|PREFEIT[OA]|GOVERNADOR)\b|no uso d[ae]s? (?:suas )?(?:atribui|compet)"
)

# O DOU segue como procedência no boletim e na auditoria; este destino só
# escolhe uma seção que já existe no template regulatório.
SECOES_EMAIL_POR_ORGAO = {
    "conselho administrativo de defesa economica": "CADE",
    "ministerio da educacao": "MEC",
    "ministerio do desenvolvimento, industria, comercio e servicos": "MDIC",
}


class FalhaDou(Exception):
    """A leitura do jornal ou a pagina do ato nao veio como esperado."""


def carregar_config(caminho=CONFIG):
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


def normalizar(valor):
    sem = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    return " ".join(sem.lower().split())


_TAGS_INLINE = re.compile(r"</?(?:sup|sub|b|strong|i|em|u|small|span)\b[^>]*>", re.I)
_ABREVIACOES_FIM = re.compile(
    r"(?:\b(?:art|arts|inc|incs|par|pars|al|als|n|nr|nro|pag|pags|pág|págs|p|pp|fl|fls|sec|secc|seç|"
    r"cap|caps|incis|disp|reg|proc|ref|doc|docs|res|port|dec|instr|ed|vol|obs|ex|cf|v|jr|sr|sra|"
    r"dr|dra|min|des|prof|ltda|cia|gov|mun|est|fed|nac|int|adm|op|ind|com)|s\.a|s/a)\.$",
    re.I,
)
_PREAMBULO_INICIO = re.compile(
    r"^(?:O\s+V\s+I\s+C\s+E\s*-\s*P\s+R\s+E\s+S\s+I\s+D\s+E\s+N\s+T\s+E\b|"
    r"O\s+P\s+R\s+E\s+S\s+I\s+D\s+E\s+N\s+T\s+E\b|"
    r"(?:O|A|OS|AS)\s+(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ-]+\s+){0,8}"
    r"(?:DIRETOR|DIRETORA|SECRET[AÁ]RI[OA]|MINISTR[OA]|PRESIDENTE|"
    r"SUPERINTENDENTE|COORDENADOR|COORDENADORA|CHEFE|REITOR|REITORA|DELEGAD[OA]|PROCURADOR|PROCURADORA|"
    r"DIRETORIA|CONSELHO|COLEGIADO|PLEN[AÁ]RIO|COMIT[ÊE]|GERENTE|INSPETOR|INSPETORA|COMANDANTE|"
    r"AUDITOR|SUBSECRET[AÁ]RI[OA]|INTERVENTOR|CORREGEDOR|OUVIDOR|PREFEIT[OA]|GOVERNADOR)\b|"
    r"COMISS[ÃA]O\s+INTERGOVERNAMENTAL\b)",
    re.I,
)
_TRANSICAO_COM_DOIS_PONTOS = re.compile(
    r"(?:\b(?:resolve|decide|determina|delibera|decreta(?:\s+e\s+eu\s+sanciono[^:\n]{0,60})?|"
    r"aprova\s+a\s+seguinte[^:\n]{0,40}|expede\s+a\s+seguinte[^:\n]{0,40}|baixa\s+a\s+seguinte[^:\n]{0,40}|"
    r"torna\s+p[úu]blic[oa]\s+que[^:\n]{0,120}(?:aprovou|deliberou)[^:\n]{0,60})\s*:|"
    r"declara\s+ratificad[oa]s[^:\n]{0,220}:)",
    re.I,
)
_VERBO_OPERATIVO_DIRETO = re.compile(
    r"\b(?:declara\s+ratificad\w*|torna\s+p[úu]blic[oa]\b|faz\s+saber\b|"
    r"submete\s+[àa](?:o\b|\s+coment[áa]rios\b|\s+consulta\b|\s+aprecia[çc][ãa]o\b|\s+contribui[çc][õo]es\b)|"
    r"ratifica\b|comunica\b|informa\b|notifica\b)",
    re.I,
)


def _limpo(fragmento):
    sem_inline = _TAGS_INLINE.sub("", str(fragmento or ""))
    texto = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", sem_inline)).split())
    return re.sub(r"\bn\s+(o|os|a|as)\b", lambda m: "n" + m.group(1), texto)


def _chave_ordenacao_natural(texto):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(texto or ""))]


def data_iso(valor):
    """'02/10/2026' -> '2026-10-02'; vazio se nao der para ler."""
    try:
        return datetime.datetime.strptime(str(valor).strip(), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return ""


def _eh_ponto_abreviacao(texto_ate_ponto):
    trecho = texto_ate_ponto.rstrip()
    if _ABREVIACOES_FIM.search(trecho):
        return True
    if re.search(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ]\.$", trecho):
        return True
    if re.search(r"\d\.$", trecho):
        # Numeros de artigo/inciso/item (ex.: "1. Considerando")
        return True
    return False


def cortar(texto, tamanho):
    """Corta no fim de frase valido (sem quebrar abreviacoes) ou de palavra antes de 'tamanho'."""
    texto = _limpo(texto)
    if len(texto) <= tamanho:
        return texto
    minimo_frase = max(20, tamanho // 2)
    pos = texto.rfind(". ", 0, tamanho)
    while pos > minimo_frase:
        if not _eh_ponto_abreviacao(texto[: pos + 1]):
            return texto[: pos + 1] + " [...]"
        pos = texto.rfind(". ", 0, pos)
    corte = texto.rfind(" ", 0, tamanho)
    if corte <= 0:
        corte = tamanho
    cabeca = texto[:corte].rstrip(" ,;:-(")
    if _ABREVIACOES_FIM.search(cabeca) and " " in cabeca:
        cand = cabeca.rsplit(" ", 1)[0].rstrip(" ,;:-(")
        if len(cand) >= tamanho // 2:
            cabeca = cand
    return (cabeca or texto[:corte]).rstrip(" ,;:-(") + " [...]"


def _texto_comparacao(texto):
    norm = normalizar(re.sub(r"\[\.{3}\]", " ", str(texto or "")))
    norm = re.sub(r"\bn\s+(o|os|a|as)\b", lambda m: "n" + m.group(1), norm)
    return re.sub(r"[^a-z0-9]+", " ", norm).strip()


_INDICADOR_PREAMBULO_BUROCRATICO = re.compile(
    r"\b(?:no\s+uso\s+d[aeo]s?\b|atribui[çc][õo]es|compet[êe]ncia|com\s+fulcro|com\s+amparo|"
    r"tendo\s+em\s+vista|considerando|em\s+conformidade)\b",
    re.I,
)


def _remover_preambulo_inicio(texto, exigir_operativo=False):
    t = " ".join(str(texto or "").split()).lstrip(".,;: -–—")
    if not t:
        return ""
    if not (_PREAMBULO_INICIO.match(t) or PREAMBULO.match(t[:260])):
        return t
    cabeca = t[:850]
    m_art = re.search(r"\bArt\.\s*1[ºo°]?\b", cabeca, re.I)
    m_col = _TRANSICAO_COM_DOIS_PONTOS.search(cabeca)
    if m_art and (not m_col or m_art.start() <= m_col.end() + 45):
        cand = t[m_art.start():].lstrip(".,;: -–—")
        if len(cand) >= 35:
            return cand
    if m_col:
        resto = t[m_col.end():].lstrip(".,;: -–—")
        if resto and not _PREAMBULO_INICIO.match(resto) and len(resto) >= 35:
            return resto
        return "" if exigir_operativo else t
    m_verbo = _VERBO_OPERATIVO_DIRETO.search(cabeca)
    if m_verbo and m_verbo.start() > 0:
        cand = t[m_verbo.start():].lstrip(".,;: -–—")
        if len(cand) >= 35:
            # Evita frases puramente burocraticas como "declara ratificados os convenios ICMS a seguir identificados" sem conteudo depois.
            if re.match(r"^declara\s+ratificados\s+os\s+conv[êe]nios\s+icms\s+a\s+seguir\s+identificad", cand, re.I) and len(cand) < 95:
                return "" if exigir_operativo else cand
            return cand
    if exigir_operativo and _INDICADOR_PREAMBULO_BUROCRATICO.search(cabeca):
        return ""
    return t


def _trecho_duplicado(resumo, candidato):
    comp_resumo = _texto_comparacao(resumo)
    comp_cand = _texto_comparacao(candidato)
    if not comp_resumo or not comp_cand:
        return False
    if comp_cand in comp_resumo or comp_resumo in comp_cand:
        return True
    if len(comp_cand) >= 40 and comp_cand[:40] in comp_resumo:
        return True
    if len(comp_resumo) >= 40 and comp_resumo[:40] in comp_cand:
        return True
    return False


def extrair_trecho_substantivo(texto, resumo="", tamanho=900):
    """Extrai trecho literal substantivo do ato, pulando preambulo e duplicacoes do resumo."""
    limpo = _limpo(texto).lstrip(".,;: -–—")
    if not limpo:
        return ""
    candidato = _remover_preambulo_inicio(limpo, exigir_operativo=True)
    if not candidato:
        return ""
    norm_resumo = _texto_comparacao(resumo)
    if norm_resumo and len(norm_resumo) >= 30:
        trecho_cand = _texto_comparacao(candidato)
        if trecho_cand == norm_resumo:
            return ""
        if candidato[:len(resumo)].lower() == str(resumo or "").lower().rstrip("[]. "):
            resto = candidato[len(resumo):].lstrip(".,;: -–—")
            candidato = resto
    if not candidato or _trecho_duplicado(resumo, candidato):
        return ""
    candidato = re.sub(r"\.{5,}", "(...)", candidato)
    return cortar(candidato, tamanho)


def _resumo_substantivo_sem_ementa(texto, titulo="", tamanho=TAMANHO_RESUMO):
    limpo = _limpo(texto).lstrip(".,;: -–—")
    if not limpo:
        return ""
    if titulo and limpo.lower().startswith(str(titulo).strip().lower()):
        limpo = limpo[len(str(titulo).strip()):].lstrip(".,;: -–—")
    m_assunto = re.search(r"\bAssunto\s*:", limpo[:120], re.I)
    if m_assunto:
        limpo = limpo[m_assunto.start():]
        m_tese = re.search(r"\.\s+([A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{2,})", limpo)
        if m_tese:
            fim_frase = limpo.find(". ", m_tese.start() + 2)
            alvo_len = (fim_frase + 1) if fim_frase != -1 else max(tamanho, m_tese.end() + 180)
            alvo_len = min(max(tamanho, alvo_len), 520)
            return cortar(limpo, alvo_len)
        return cortar(limpo, 480)
    base = _remover_preambulo_inicio(limpo, exigir_operativo=False) or limpo
    if base and base != limpo and base[0].islower():
        base = base[0].upper() + base[1:]
    return cortar(base, tamanho)


_MESES_PT_REGEX = (
    r"(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|"
    r"setembro|outubro|novembro|dezembro)"
)
_DATA_TITULO_DOU = re.compile(
    r"\b(de)\s+(\d{1,2}(?:[ºo°])?)\s+(de)\s+(" + _MESES_PT_REGEX + r")\s+(de)\s+(\d{4})\b",
    re.I,
)
_PLACEHOLDER_MODELO_RE = re.compile(
    r"(?:^|(?<=\s))(?:"
    r"(?:digite|insira|inserir|escreva|informe|coloque|preencha)\s+aqui\b[^.!?\n]{0,180}[.!?]?"
    r"|\[(?:digite|insira|inserir|escreva|informe|preencha)\b[^\]\n]{0,160}\]"
    r"|<(?:digite|insira|inserir|escreva|informe|preencha)\b[^>\n]{0,160}>"
    r")",
    re.I,
)
_STOPWORDS_DISTINTIVO = {
    "a", "o", "as", "os", "de", "da", "do", "das", "dos", "e", "ou", "em",
    "na", "no", "nas", "nos", "para", "por", "com", "sem", "que", "ao", "aos",
    "à", "às", "um", "uma", "uns", "umas", "pelo", "pela", "pelos", "pelas",
    "sobre",
}
_MARCADOR_TECNICO_ROTULO = re.compile(
    r"_|capes[-_]?format|formatado|\bformat\b|\bincom\b|__[A-Z0-9]{3,}|\.(?:xml|docx?|pdf|rtf)$",
    re.I,
)


def _remover_placeholders_modelo(texto):
    """Remove instrucoes de modelo SEI/Word deixadas na fonte (ex.: 'Digite aqui...')."""
    if not texto:
        return ""
    limpo = _PLACEHOLDER_MODELO_RE.sub(" ", str(texto))
    return " ".join(limpo.split()).strip()


def _normalizar_data_titulo_dou(titulo):
    """Padroniza caixa do mes/conectores da data no titulo do DOU (ex.: 'DE 21 DE dezembro DE 2026')."""
    t = str(titulo or "")
    if not t:
        return t

    def ajustar(match):
        prefixo = t[: match.start()]
        letras = [c for c in prefixo if c.isalpha()]
        ratio_upper = (sum(1 for c in letras if c.isupper()) / len(letras)) if letras else 1.0
        _, dia, de_antes_mes, mes, _, ano = match.groups()
        if ratio_upper >= 0.7 or de_antes_mes == "DE":
            return f"DE {dia} DE {mes.upper()} DE {ano}"
        return f"de {dia} de {mes.lower()} de {ano}"

    return _DATA_TITULO_DOU.sub(ajustar, t)


def nota_continuacao_dou(partes, pagina_principal=0):
    """Gera nota de continuacao contando paginas distintas (nunca excede a faixa)."""
    if not partes:
        return ""
    pag_pai = int(pagina_principal or 0)
    pags_distintas = sorted({
        int(p["pagina"])
        for p in partes
        if isinstance(p, dict) and p.get("pagina") and int(p["pagina"]) != pag_pai
    })
    if len(pags_distintas) == 1:
        return f" (+1 página de continuação no DOU, p. {pags_distintas[0]})"
    if len(pags_distintas) >= 2:
        return f" (+{len(pags_distintas)} páginas de continuação no DOU, págs. {pags_distintas[0]}–{pags_distintas[-1]})"
    qtd = len(partes)
    suf = f", p. {pag_pai}" if pag_pai else ""
    rot = "parte" if qtd == 1 else "partes"
    return f" (+{qtd} {rot} de continuação no DOU{suf})"


def paginas_continuacao_dou(partes, pagina_principal=0):
    """Retorna contagem de paginas distintas de continuacao (ou blocos se na mesma pagina)."""
    if not partes:
        return 0
    pag_pai = int(pagina_principal or 0)
    pags_distintas = {
        int(p["pagina"])
        for p in partes
        if isinstance(p, dict) and p.get("pagina") and int(p["pagina"]) != pag_pai
    }
    return len(pags_distintas) if pags_distintas else len(partes)


def formatar_faixa_numeros(numeros):
    """Formata faixas de numeros de um grupo apenas quando estritamente contiguas."""
    if not numeros or not all(str(n or "").strip() for n in numeros):
        return ""
    parsed = []
    vistos = set()
    for n in numeros:
        s = str(n).strip()
        if "/" in s:
            num_p, ano_p = s.split("/", 1)
            suf = "/" + ano_p.strip()
        else:
            num_p, suf = s, ""
        digs = re.sub(r"\D", "", num_p)
        if not digs:
            return ""
        chave = (suf, int(digs))
        if chave not in vistos:
            vistos.add(chave)
            parsed.append((suf, int(digs), s))
    if not parsed:
        return ""
    parsed.sort(key=lambda x: (x[0], x[1]))
    if len(parsed) == 1:
        return f", nº {parsed[0][2]}"
    blocos = []
    inicio = fim = parsed[0]
    for item in parsed[1:]:
        if item[0] == fim[0] and item[1] == fim[1] + 1:
            fim = item
        else:
            blocos.append((inicio, fim))
            inicio = fim = item
    blocos.append((inicio, fim))
    partes = []
    for ini, fn in blocos:
        if ini[1] == fn[1]:
            partes.append(ini[2])
        elif fn[1] == ini[1] + 1:
            partes.append(f"{ini[2]}, {fn[2]}")
        else:
            partes.append(f"{ini[2]} a {fn[2]}")
    if len(partes) == 1:
        return f", nº {partes[0]}"
    if len(partes) > 4:
        return ""
    texto = ", ".join(partes[:-1]) + f" e {partes[-1]}"
    if len(texto) > 50:
        return ""
    return f", nº {texto}"


def _fallback_rotulo_dou(tipo="", pagina=0):
    tipo_limpo = _limpo(tipo)
    pag = int(pagina or 0) if str(pagina or "").isdigit() or isinstance(pagina, int) else 0
    if tipo_limpo and pag > 0:
        return f"{tipo_limpo} (p. {pag})"
    if tipo_limpo:
        return tipo_limpo
    if pag > 0:
        return f"Ato (p. {pag})"
    return "Ato"


def _normalizar_tipo_rotulo(palavra):
    mapa = {
        "resolucao": "Resolução",
        "portaria": "Portaria",
        "circular": "Circular",
        "sumula": "Súmula",
        "decisao": "Decisão",
        "deliberacao": "Deliberação",
        "instrucao": "Instrução",
        "acordao": "Acórdão",
        "ato": "Ato",
    }
    return mapa.get(normalizar(palavra), palavra.capitalize())


def rotulo_ato_grupo(titulo_raw, tipo="", pagina=0):
    """Converte nomes tecnicos de arquivo XML do DOU em rotulos legiveis sem vazar artefatos."""
    t = _limpo(titulo_raw)
    if not t:
        return _fallback_rotulo_dou(tipo, pagina)
    if not _eh_nome_arquivo_tecnico(t):
        return _normalizar_data_titulo_dou(t)
    # Ex.: Resolucao_4746_4637511_2026_002 -> Resolução 4746/2026 (parte 2)
    m_res = re.match(r"^([A-Za-zÀ-ÿ]+)_(\d+)(?:_\d+)*?(?:_(20\d{2}))?_(\d{2,4})$", t)
    if m_res:
        tipo_t, num, ano, parte = m_res.groups()
        tipo_leg = _normalizar_tipo_rotulo(tipo_t)
        suf_ano = f"/{ano}" if ano else ""
        return f"{tipo_leg} {num}{suf_ano} (parte {int(parte)})"
    # Ex.: Resolucao parte 1_002 ou Resolucao Parte 2 final_009
    m_parte = re.match(r"^(Resolucao|Portaria|Ato)[ _]+parte\s*(\d+)(?:\s+final)?_(\d{2,4})$", t, re.I)
    if m_parte:
        tipo_t, grp_p, bloco = m_parte.groups()
        tipo_leg = _normalizar_tipo_rotulo(tipo_t)
        return f"{tipo_leg} — Parte {int(grp_p)} (bloco {int(bloco)})"
    # Ex.: Circular SECEX 120_2026_010 -> Circular SECEX 120/2026 (parte 10)
    m_sigla = re.match(r"^([A-Za-zÀ-ÿ]+)(?:\s+([A-Z]{2,10}))?[ _]+(\d{1,6})[-_/ ](20\d{2})_(\d{2,4})$", t)
    if m_sigla:
        tipo_t, sigla, num, ano, parte = m_sigla.groups()
        tipo_leg = _normalizar_tipo_rotulo(tipo_t)
        prefixo = f"{tipo_leg} {sigla}" if sigla else tipo_leg
        return f"{prefixo} {num}/{ano} (parte {int(parte)})"
    return _fallback_rotulo_dou(tipo, pagina)


# ---------------------------------------------------------------------------
# Leitura do jornal
# ---------------------------------------------------------------------------


def ementa_da_leitura(texto):
    """O comeco do texto ate o preambulo de competencia: a ementa, quando o ato tem."""
    achado = PREAMBULO.search(texto or "")
    return (texto[: achado.start()] if achado else texto or "").strip()


def ler_leitura(html_bruto, secao):
    """Os atos que a leitura do jornal traz no JSON embutido (<script id="params">)."""
    achado = re.search(r'<script[^>]*id="params"[^>]*>(.*?)</script>', html_bruto or "", re.S)
    if not achado:
        import coleta_direta

        _, motivo = coleta_direta.detectar_falha_conteudo(html_bruto)
        if motivo:
            raise FalhaDou(motivo)
        raise FalhaDou("a leitura do jornal não trouxe o JSON dos atos")
    try:
        dados = json.loads(achado.group(1))
    except json.JSONDecodeError:
        dados = json.loads(html.unescape(achado.group(1)))
    atos = []
    for posicao, item in enumerate(dados.get("jsonArray") or []):
        titulo_bruto = _limpo(item.get("title") or item.get("titulo"))
        titulo = _normalizar_data_titulo_dou(titulo_bruto)
        conteudo = _remover_placeholders_modelo(_limpo(item.get("content")))
        if titulo_bruto and conteudo.startswith(titulo_bruto):
            conteudo = conteudo[len(titulo_bruto):].strip()
        elif titulo and conteudo.startswith(titulo):
            conteudo = conteudo[len(titulo):].strip()
        niveis = item.get("hierarchyList") or [n for n in str(item.get("hierarchyStr") or "").split("/") if n]
        endereco = str(item.get("urlTitle") or "").strip()
        atos.append({
            "secao": secao,
            "posicao": posicao,
            "titulo": titulo,
            "tipo": _limpo(item.get("artType")),
            "orgao": _limpo(item.get("hierarchyStr")),
            "niveis": [_limpo(n) for n in niveis],
            "url": ATO.format(endereco=endereco) if endereco else "",
            "pagina": int(re.sub(r"\D", "", str(item.get("numberPage") or "")) or 0),
            "edicao": str(item.get("editionNumber") or ""),
            "data": data_iso(item.get("pubDate")),
            # O comeco do texto, como a leitura do jornal mostra (cerca de 400
            # caracteres, terminando em "...").
            "inicio_do_texto": re.sub(r"\.\.\.$", "", conteudo).strip(),
        })
        atos[-1]["ementa_da_leitura"] = ementa_da_leitura(atos[-1]["inicio_do_texto"])
    return atos


# ---------------------------------------------------------------------------
# Filtro
# ---------------------------------------------------------------------------


def casa(ato, regra):
    """O ato casa com a regra de orgao do dou.json ('orgao', 'unidade', 'tipos', 'termos', 'excluir')."""
    niveis = [normalizar(n) for n in ato["niveis"]]
    if normalizar(regra["orgao"]) not in niveis:
        return False
    if regra.get("unidade") and normalizar(regra["unidade"]) not in niveis:
        return False
    for trecho in regra.get("excluir") or []:
        alvo = normalizar(trecho)
        if any(alvo in nivel for nivel in niveis):
            return False
    if regra.get("tipos") and normalizar(ato["tipo"]) not in {normalizar(t) for t in regra["tipos"]}:
        return False
    if regra.get("termos"):
        texto = normalizar(ato["titulo"] + " " + ato["inicio_do_texto"])
        if not any(normalizar(t) in texto for t in regra["termos"]):
            return False
    return True


def termos_dos_radares():
    """Os termos de cada Radar no prompt.md, como o sugestor sem IA os le."""
    import sugestao_sem_ia

    return sugestao_sem_ia.termos_do_prompt((BASE / "prompt.md").read_text(encoding="utf-8"))


class Filtro:
    """
    Os Radares de um ato numa secao.

    - 'orgaos': regra de orgao que, sozinha, poe o ato no Radar (o
      Regulatorio do documento);
    - 'palavras_chave_nos_radares': Radares em que o ato entra pelas
      palavras-chave do titulo e da ementa, com a regra das fontes
      genericas: dois termos do Radar ou um termo composto;
    - 'reforco': orgaos que baixam para um termo o minimo do Radar. Sem
      palavra-chave, o orgao nao basta.
    """

    def __init__(self, config, secao, termos):
        definicao = config["secoes"].get(secao) or {}
        regra = config.get("palavras_chave") or {}
        self.centrais = config.get("somente_unidades_centrais") or []
        self.exclusoes = config.get("exclusoes") or []
        self.excluidos = {}
        self.orgaos = definicao.get("orgaos") or {}
        self.reforco = definicao.get("reforco") or {}
        self.radares_por_palavra = definicao.get("palavras_chave_nos_radares") or []
        self.minimo = regra.get("minimo_termos", 2)
        self.minimo_reforco = regra.get("minimo_termos_com_reforco", 1)
        self.termos = termos or {}

    def excluido(self, ato):
        """
        O motivo, se o ato fica fora de todos os Radares antes de qualquer
        regra: unidade local de um orgao que so vale pelas unidades centrais
        (a Receita, como na fonte 'Receita Federal | Normas'), ou uma das
        'exclusoes' por orgao e tipo de ato.
        """
        niveis = [normalizar(n) for n in ato["niveis"]]
        for regra in self.centrais:
            if normalizar(regra["orgao"]) in niveis and any(normalizar(u) in n for u in regra.get("unidades_locais") or [] for n in niveis):
                return regra.get("motivo") or f"unidade local de {regra['orgao']}"
        for regra in self.exclusoes:
            if casa(ato, regra):
                return regra.get("motivo") or "exclusão por órgão e tipo de ato (dou.json)"
        return ""

    def radares(self, ato):
        """{slug: motivo}, na ordem dos Radares do dou.json."""
        import sugestao_sem_ia

        # Titulo e ementa, como titulo e descricao nas outras fontes genericas.
        texto = sugestao_sem_ia.sem_acento(ato["titulo"] + " " + ato.get("ementa_da_leitura", ato["inicio_do_texto"]))
        motivos, palavras = {}, {}
        for slug in list(self.radares_por_palavra) + [s for s in self.orgaos if s not in self.radares_por_palavra]:
            regra = next((r for r in self.orgaos.get(slug, []) if casa(ato, r)), None)
            if regra:
                motivos[slug] = f"órgão {regra['orgao']}" + (f" com '{regra['termos'][0]}'" if regra.get("termos") else "")
            if slug not in self.radares_por_palavra:
                continue
            casados = sorted({t.original for t in self.termos.get(slug, []) if t.casa(texto)})
            if not casados:
                continue
            reforco = next((r for r in self.reforco.get(slug, []) if casa(ato, r)), None)
            composto = any(" " in t.strip() for t in casados)
            if len(casados) >= self.minimo or composto or (reforco and len(casados) >= self.minimo_reforco):
                palavras[slug] = casados
                texto_motivo = "palavras-chave " + ", ".join(f"'{t}'" for t in casados[:4])
                if reforco and len(casados) < self.minimo and not composto:
                    texto_motivo += f" (reforço: {reforco['orgao']})"
                motivos[slug] = f"{motivos[slug]}; {texto_motivo}" if slug in motivos else texto_motivo
        ato["palavras_chave"] = sorted({t for v in palavras.values() for t in v})
        ato["por_orgao"] = any(m.startswith("órgão") for m in motivos.values())
        return motivos


# ---------------------------------------------------------------------------
# Agrupamento e quais atos abrir
# ---------------------------------------------------------------------------


def prioridade(tipo):
    alvo = normalizar(tipo)
    for posicao, nome in enumerate(PRIORIDADE_TIPOS):
        if alvo == normalizar(nome):
            return posicao
    return len(PRIORIDADE_TIPOS)


def chave_de_serie(ato):
    """Mesma secao, mesmo orgao, mesmo tipo e o mesmo comeco de texto, sem os numeros."""
    return (ato["secao"], ato["orgao"], normalizar(ato["tipo"]), re.sub(r"\d+", "#", normalizar(ato["inicio_do_texto"]))[:200])


def _ordem(ato):
    return (prioridade(ato["tipo"]), ato["secao"], ato["posicao"])


_SUFIXO_TECNICO_XML = re.compile(
    r"(?:[-_]|\b)(?:capes[-_]?format|formatado|format|incom)(?:[-_]\w*)?$"
    r"|\.(?:xml|docx?|pdf|rtf)$"
    r"|__[A-Z0-9]{3,}$",
    re.I,
)
_CABECALHO_TECNICO_SEM_NUMERO = re.compile(
    r"^(?:resolucao|portaria|sumula|instrucao|deliberacao|decisao|acordao|circular|ato)\s+"
    r".*(?:parte\s*\d+|capes|formatado|\bformat\b|\bincom\b|_\d+)",
    re.I,
)


def _eh_nome_arquivo_tecnico(titulo):
    t = str(titulo or "").strip()
    if not t:
        return False
    if "_" in t or _SUFIXO_TECNICO_XML.search(t):
        return True
    if not re.search(r"\bn[ºo°]\b|\bde\s+\d{1,2}(?:[ºo°])?\s+de\s+", t, re.I):
        if _CABECALHO_TECNICO_SEM_NUMERO.match(t):
            return True
    return False


def _subtipo_agrupamento(ato):
    titulo_norm = normalizar(ato.get("titulo"))
    tipo_norm = normalizar(ato.get("tipo"))
    if titulo_norm.startswith("retificacao") or "retificacao" in tipo_norm:
        return "retificacao"
    return tipo_norm


def _ordem_representante(ato):
    eh_retif = _subtipo_agrupamento(ato) == "retificacao"
    eh_arquivo = _eh_nome_arquivo_tecnico(ato.get("titulo"))
    sem_ementa = not bool((ato.get("ementa_da_leitura") or ato.get("_resumo_xml") or "").strip())
    return (eh_retif, eh_arquivo, sem_ementa) + _ordem(ato)


def agrupar(atos, config):
    """
    Junta os atos repetidos de uma edicao. Devolve a lista de grupos, cada um
    {"tipo": "lote" | "serie" | "avulso", "atos": [...]}, e marca em cada ato
    o grupo dele ('grupo') e quem o representa.

    Primeiro o lote: a partir de 'lote_a_partir_de' atos do mesmo orgao, do
    mesmo tipo e para os mesmos Radares na mesma secao (as pautas do CARF, os
    despachos sancionadores da SENACON). Depois a serie: a partir de
    'serie_a_partir_de' atos com o mesmo texto-base (as portarias conjuntas
    iguais do MEC). Retificacoes nao sao misturadas a atos principais. Os
    orgaos de 'nunca_agrupar' (CADE, STF) saem ato por ato.
    """
    regra = config.get("agrupamento") or {}
    lote_min = regra.get("lote_a_partir_de", 4)
    serie_min = regra.get("serie_a_partir_de", 2)
    nunca = {normalizar(n) for n in regra.get("nunca_agrupar") or []}
    elegiveis = [a for a in atos if not nunca & {normalizar(n) for n in a["niveis"]}]

    grupos, usados = [], set()
    lotes = {}
    for ato in elegiveis:
        lotes.setdefault((ato["secao"], orgao_curto(ato), _subtipo_agrupamento(ato), tuple(ato["radares"])), []).append(ato)
    for membros in lotes.values():
        if len(membros) >= lote_min:
            grupos.append({"tipo": "lote", "atos": membros})
            usados.update(id(a) for a in membros)
    series = {}
    for ato in elegiveis:
        if id(ato) not in usados:
            series.setdefault(chave_de_serie(ato) + (tuple(ato["radares"]),), []).append(ato)
    for membros in series.values():
        if len(membros) >= serie_min:
            grupos.append({"tipo": "serie", "atos": membros})
            usados.update(id(a) for a in membros)
    grupos += [{"tipo": "avulso", "atos": [a]} for a in atos if id(a) not in usados]

    grupos.sort(key=lambda g: min((a["secao"], a["posicao"]) for a in g["atos"]))
    for numero, grupo in enumerate(grupos, 1):
        grupo["atos"].sort(
            key=lambda a: (
                1 if _eh_nome_arquivo_tecnico(a.get("titulo")) else 0,
                _chave_ordenacao_natural(a.get("titulo")) if _eh_nome_arquivo_tecnico(a.get("titulo")) else [],
                a["posicao"],
            )
        )
        grupo["representante"] = min(grupo["atos"], key=_ordem_representante)
        grupo["id"] = f"{grupo['atos'][0]['secao']}-{numero}"
        for ato in grupo["atos"]:
            ato["grupo"] = {"id": grupo["id"], "tipo": grupo["tipo"], "tamanho": len(grupo["atos"]),
                            "representante": ato is grupo["representante"]}
    return grupos


def faixa_de_abertura(grupo):
    """
    Quem abre primeiro quando o teto aperta: 0 para CADE, MEC e MDIC (as
    regras de orgao do Regulatorio), 1 para os grupos, 2 para o restante.
    """
    if any(a.get("por_orgao") for a in grupo["atos"]):
        return 0
    return 1 if grupo["tipo"] in ("lote", "serie") else 2


def escolher_para_abrir(grupos, limite):
    """
    Abre o representante de cada grupo (o ato de maior prioridade do tipo),
    ate o teto, na ordem de faixa_de_abertura e, dentro dela, das normas para
    o expediente. Marca o motivo em quem nao abre e devolve quem abre.
    """
    abrir = []
    for grupo in sorted(grupos, key=lambda g: (faixa_de_abertura(g),) + _ordem(g["representante"])):
        representante = grupo["representante"]
        for ato in grupo["atos"]:
            if ato is not representante:
                ato["nao_aberto"] = f"agrupado: o grupo abre um ato só ({representante['titulo'][:80]})"
        if len(abrir) >= limite:
            representante["nao_aberto"] = f"teto de {limite} atos abertos por execução"
            continue
        abrir.append(representante)
    return abrir


# ---------------------------------------------------------------------------
# Pagina do ato
# ---------------------------------------------------------------------------


class _LeitorAto(HTMLParser):
    """Os blocos de texto dentro de <div class="texto-dou">, com a classe de cada um."""

    BLOCOS = {"p", "td", "th", "li", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.profundidade = 0  # dentro do texto-dou, quantos div abertos
        self.blocos = []
        self.atual = None
        self.achou = False

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag == "div":
            if self.profundidade:
                self.profundidade += 1
            elif "texto-dou" in classes:
                self.profundidade, self.achou = 1, True
            return
        if self.profundidade and tag in self.BLOCOS:
            self._fechar()
            self.atual = [" ".join(classes), []]
        elif self.profundidade and tag == "br" and self.atual:
            self.atual[1].append(" ")

    def handle_endtag(self, tag):
        if tag == "div" and self.profundidade:
            self.profundidade -= 1
            if not self.profundidade:
                self._fechar()
        elif self.profundidade and tag in self.BLOCOS:
            self._fechar()

    def handle_data(self, dados):
        if self.profundidade and self.atual is not None:
            self.atual[1].append(dados)

    def _fechar(self):
        if self.atual:
            texto = " ".join("".join(self.atual[1]).split())
            if texto:
                self.blocos.append((self.atual[0], texto))
        self.atual = None


def ler_ato(html_bruto):
    """Identificacao, ementa, paragrafos e assinatura do ato."""
    leitor = _LeitorAto()
    leitor.feed(html_bruto or "")
    leitor.close()
    if not leitor.achou:
        raise FalhaDou("a página do ato não trouxe o bloco de texto (texto-dou)")
    lido = {"identifica": "", "ementa": "", "paragrafos": [], "assinatura": []}
    for classe, texto in leitor.blocos:
        if "identifica" in classe and not lido["identifica"]:
            lido["identifica"] = _normalizar_data_titulo_dou(texto)
        elif "ementa" in classe and not lido["ementa"]:
            lido["ementa"] = _remover_placeholders_modelo(texto)
        elif "assina" in classe or "cargo" in classe:
            lido["assinatura"].append(texto)
        else:
            texto_limpo = _remover_placeholders_modelo(texto)
            if texto_limpo:
                lido["paragrafos"].append(texto_limpo)
    if not (lido["identifica"] or lido["ementa"] or lido["paragrafos"]):
        raise FalhaDou("o bloco de texto do ato veio vazio")
    return lido


def resumo_e_trecho(lido, tamanho_trecho):
    """
    O resumo e a ementa; sem ementa, o comeco substantivo do primeiro bloco.
    O trecho vem dos paragrafos seguintes, pulando preambulos burocraticos e
    sem repetir o resumo.
    """
    paragrafos = [_remover_placeholders_modelo(p) for p in lido["paragrafos"]]
    paragrafos = [p for p in paragrafos if p]
    ementa = _remover_placeholders_modelo(lido.get("ementa", ""))
    if ementa:
        resumo = cortar(ementa, max(TAMANHO_RESUMO, 520))
        trecho = extrair_trecho_substantivo(" ".join(paragrafos), resumo=resumo, tamanho=tamanho_trecho)
        return resumo, trecho
    # Sem ementa, o primeiro paragrafo as vezes e so "Processo nº ...": junta
    # os seguintes ate o tamanho do resumo.
    usados = []
    while paragrafos and (not usados or len(" ".join(usados)) < TAMANHO_RESUMO // 2):
        usados.append(paragrafos.pop(0))
    resumo = _resumo_substantivo_sem_ementa(
        " ".join(usados), titulo=lido.get("identifica", ""), tamanho=TAMANHO_RESUMO
    )
    trecho = extrair_trecho_substantivo(" ".join(paragrafos), resumo=resumo, tamanho=tamanho_trecho)
    return resumo, trecho


# ---------------------------------------------------------------------------
# INLABS (canal estruturado oficial da Imprensa Nacional em XML)
# ---------------------------------------------------------------------------

_CACHE_PACOTES_INLABS = {}
_SESSOES_INLABS = {}


def credenciais_inlabs(credenciais=None):
    """Retorna (email, senha) se ambos estiverem configurados, ou ('', '')."""
    if credenciais is not None:
        email, senha = credenciais
        return (str(email or "").strip(), str(senha or "").strip())
    return (os.getenv("INLABS_EMAIL", "").strip(), os.getenv("INLABS_SENHA", "").strip())


def limpar_cache_inlabs():
    _CACHE_PACOTES_INLABS.clear()
    _SESSOES_INLABS.clear()


def url_visualizador_dou(data, secao, pagina):
    jornal = JORNAIS_PESQUISA.get(secao, 515)
    pag = pagina if isinstance(pagina, int) and pagina > 0 else 1
    return (
        f"https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?"
        f"data={data.strftime('%d/%m/%Y')}&jornal={jornal}&pagina={pag}"
    )


def _remover_prefixo_repetido(texto, prefixo):
    if prefixo and texto.startswith(prefixo):
        return texto[len(prefixo):].strip(" -–—:.;,")
    return texto


def _stem_continuacao_xml(titulo):
    t = str(titulo or "").strip()
    if not _eh_nome_arquivo_tecnico(t):
        return ""
    base = re.sub(r"(?:__[A-Z0-9]{3,}|_\d{2,4})+$", "", t)
    base = re.sub(r"_+$", "", base)
    base = re.sub(
        r"(?:[ _-]+(?:capes[-_]?format|formatado|format|incom|final|parte\s*\d+(?:\s+final)?))+$",
        "",
        base,
        flags=re.I,
    )
    return normalizar(re.sub(r"[^a-zA-Z0-9À-ÿ]+", "_", base).strip("_"))


def _numero_de_arquivo_tecnico(titulo):
    base = re.sub(r"(?:__[A-Z0-9]{3,}|_\d{2,4})+$", "", str(titulo or "").strip())
    base = re.sub(r"_+$", "", base)
    base = re.sub(
        r"(?:[ _-]+(?:capes[-_]?format|formatado|format|incom|final|dire|coafe|parte\s*\d+(?:\s+final)?))+$",
        "",
        base,
        flags=re.I,
    )
    # Ex.: Resolucao_4746_4637511_2026 -> 4746 (nao confundir ID interno 4637511 com numero)
    m0 = re.match(r"^[A-Za-zÀ-ÿ]+_(\d{1,6})_\d{6,}_20\d{2}\b", base)
    if m0:
        return m0.group(1)
    # Ex.: Sumula CES 480-2026, Resolucao CD ANPD 37 2026, Circular SECEX 120_2026
    m1 = re.search(r"(?:^|[\s_-])(\d{1,6})[-_/ ]20\d{2}\b", base)
    if m1:
        return m1.group(1)
    # Ex.: Resolucao_4746_4637511, Portaria suframa_2834
    m2 = re.search(r"_(?!20\d{2}\b)(\d{2,6})\b", base)
    if m2:
        return m2.group(1)
    m3 = re.match(r"^[A-Za-zÀ-ÿ]+_(\d{2,6})(?:_|$)", base)
    return m3.group(1) if m3 else ""


def _consolidar_continuacoes_inlabs(brutos):
    pais_por_chave = {}
    pais_por_orgao_curto = {}
    ultimo_pai_por_chave = {}
    pendentes_continuacao = {}
    ordenados = []

    for item in brutos:
        eh_retif = _subtipo_agrupamento(item) == "retificacao"
        ident_explicito = bool(item.pop("_identifica_explicito", False))
        # Alguns arquivos XML do INLABS (ex.: Sumula CES 480-2026_Capes-format,
        # Resolucao CD ANPD 37 2026 INCOM_) repetem o nome tecnico mesmo dentro de <Identifica>.
        eh_chunk = _eh_nome_arquivo_tecnico(item["titulo"]) and not eh_retif
        if not eh_chunk and not ident_explicito and not eh_retif:
            chave_dup = (item["secao"], item["orgao"], _subtipo_agrupamento(item))
            pai_mesmo_tit = next(
                (p for p in pais_por_chave.get(chave_dup, []) if normalizar(p["titulo"]) == normalizar(item["titulo"])),
                None,
            )
            if pai_mesmo_tit is not None:
                eh_chunk = True
        chave_org = (item["secao"], item["orgao"], _subtipo_agrupamento(item))
        chave_curto = (item["secao"], normalizar(orgao_curto(item)), _subtipo_agrupamento(item))
        if not eh_chunk:
            pais_por_chave.setdefault(chave_org, []).append(item)
            pais_por_orgao_curto.setdefault(chave_curto, []).append(item)
            ultimo_pai_por_chave[chave_org] = item
            ordenados.append(item)
        else:
            item["_pai_anterior"] = ultimo_pai_por_chave.get(chave_org)
            pendentes_continuacao.setdefault((chave_org, _stem_continuacao_xml(item["titulo"])), []).append(item)

    for (chave_org, stem), chunks in pendentes_continuacao.items():
        chunks.sort(key=lambda c: (_chave_ordenacao_natural(c["titulo"]), c["pagina"], c["posicao"]))
        pai = None
        candidatos = pais_por_chave.get(chave_org) or []
        num_arq = _numero_de_arquivo_tecnico(chunks[0]["titulo"])
        if num_arq:
            for cand in candidatos:
                if re.sub(r"\D", "", numero_do_ato(cand).split("/")[0]) == num_arq:
                    pai = cand
                    break
            if pai is None:
                chave_curto = (chunks[0]["secao"], normalizar(orgao_curto(chunks[0])), _subtipo_agrupamento(chunks[0]))
                for cand in pais_por_orgao_curto.get(chave_curto) or []:
                    if (
                        re.sub(r"\D", "", numero_do_ato(cand).split("/")[0]) == num_arq
                        and abs((chunks[0].get("pagina") or 0) - (cand.get("pagina") or 0)) <= 30
                    ):
                        pai = cand
                        break
        else:
            # Ex.: Resolucao parte 1_002 -> pai imediato anterior do mesmo orgao e tipo (Resolucao CIF 30)
            pai_ant = chunks[0].get("_pai_anterior")
            if pai_ant is not None and 0 <= (chunks[0].get("pagina", 0) - pai_ant.get("pagina", 0)) <= 30:
                pai = pai_ant
        for ch in chunks:
            ch.pop("_pai_anterior", None)

        if pai is not None:
            partes = pai.setdefault("_partes_continuacao", [])
            for ch in chunks:
                partes.append({
                    "titulo": rotulo_ato_grupo(ch["titulo"], tipo=ch.get("tipo", ""), pagina=ch.get("pagina", 0)),
                    "url": ch["url"],
                    "pagina": ch["pagina"],
                })
        else:
            # Grupo composto exclusivamente de paginas XML tecnicas (ex.: Resolucao_4746_4637511_2026_002..052)
            cabeca = chunks[0]
            rotulo_cab = rotulo_ato_grupo(cabeca["titulo"], tipo=cabeca.get("tipo", ""), pagina=cabeca.get("pagina", 0))
            rotulo_base = re.sub(r"\s*\((?:parte|bloco)\s+\d+\)$", "", rotulo_cab).strip()
            if not rotulo_base or _MARCADOR_TECNICO_ROTULO.search(rotulo_base):
                rotulo_base = _fallback_rotulo_dou(cabeca.get("tipo", ""), cabeca.get("pagina", 0))
            cabeca["titulo"] = rotulo_base
            cabeca["identificacao"] = rotulo_base
            cabeca["_partes_continuacao"] = [
                {
                    "titulo": rotulo_ato_grupo(ch["titulo"], tipo=ch.get("tipo", ""), pagina=ch.get("pagina", 0)),
                    "url": ch["url"],
                    "pagina": ch["pagina"],
                }
                for ch in chunks
            ]
            ordenados.append(cabeca)

    ordenados.sort(key=lambda a: a["posicao"])
    for idx, item in enumerate(ordenados):
        item.pop("_pai_anterior", None)
        item["posicao"] = idx
        partes = item.get("_partes_continuacao") or []
        if partes:
            nota = nota_continuacao_dou(partes, pagina_principal=item.get("pagina", 0))
            if nota and nota not in item.get("_resumo_xml", ""):
                res_atual = re.sub(r"\s*\(\+\d+\s+(?:p[aá]ginas?|partes?)\s+de\s+continua[cç][aã]o\s+no\s+DOU[^)]*\)", "", item.get("_resumo_xml") or "")
                item["_resumo_xml"] = res_atual.rstrip() + nota
    return ordenados


def ler_pacote_inlabs(conteudo_zip, secao, data_padrao=None):
    """
    Extrai os atos estruturados de um pacote diario ZIP/XML do INLABS
    (ex.: '2026-12-02-DO1.zip' ou '2026-12-02-DO3.zip').

    Como o XML oficial do INLABS ja traz <Identifica>, <Ementa> e <Texto>
    integrais de cada materia, ordena os XMLs naturalmente, consolida
    paginas divididas em multiplos arquivos e extrai resumo/trecho sem abrir
    paginas individuais em www.in.gov.br.
    """
    if not isinstance(conteudo_zip, (bytes, bytearray)) or not bytes(conteudo_zip).startswith(b"PK"):
        raise FalhaDou("pacote INLABS inválido (não é arquivo ZIP)")
    try:
        pacote = zipfile.ZipFile(io.BytesIO(conteudo_zip))
    except zipfile.BadZipFile as erro:
        raise FalhaDou(f"pacote ZIP corrompido no INLABS: {erro}") from None

    brutos = []
    posicao = 0
    with pacote:
        nomes_xml = sorted(
            (
                n for n in pacote.namelist()
                if n.lower().endswith(".xml") and not n.startswith("__MACOSX")
            ),
            key=_chave_ordenacao_natural,
        )
        for nome in nomes_xml:
            bruto_xml = pacote.read(nome)
            try:
                raiz = ET.fromstring(bruto_xml)
            except ET.ParseError:
                # Alguns XMLs antigos trazem caracteres de controle invalidos.
                limpo_xml = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b" ", bruto_xml)
                raiz = ET.fromstring(limpo_xml)
            artigos = [raiz] if raiz.tag.lower().endswith("article") else raiz.findall(".//article")
            for artigo in artigos:
                corpo = artigo.find("body")
                campo = (lambda tag: (corpo.findtext(tag) or "") if corpo is not None else "")
                identifica_bruto = _limpo(campo("Identifica"))
                titulo_bruto = identifica_bruto or _limpo(artigo.get("name"))
                identifica = _normalizar_data_titulo_dou(identifica_bruto)
                titulo = _normalizar_data_titulo_dou(titulo_bruto)
                ementa = _remover_placeholders_modelo(_limpo(campo("Ementa")))
                texto_bruto = _remover_placeholders_modelo(_limpo(campo("Texto")))
                sem_titulo = _remover_prefixo_repetido(texto_bruto, titulo_bruto)
                if sem_titulo == texto_bruto:
                    sem_titulo = _remover_prefixo_repetido(texto_bruto, titulo)
                corpo_pos_ementa = _remover_prefixo_repetido(sem_titulo, ementa)
                inicio = (f"{ementa} {corpo_pos_ementa}".strip() if ementa else sem_titulo)[:600]

                orgao = _limpo(artigo.get("artCategory") or artigo.get("hierarchyStr"))
                niveis = [_limpo(n) for n in orgao.split("/") if _limpo(n)]
                pagina = int(re.sub(r"\D", "", str(artigo.get("numberPage") or "")) or 0)
                edicao = str(artigo.get("editionNumber") or "")
                data_str = data_iso(artigo.get("pubDate")) or (data_padrao.isoformat() if data_padrao else "")
                data_ref = data_padrao or (datetime.date.fromisoformat(data_str) if data_str else datetime.date.today())

                url_title = str(artigo.get("urlTitle") or "").strip()
                pdf_page = str(artigo.get("pdfPage") or "").strip()
                if url_title:
                    url = ATO.format(endereco=url_title)
                elif pdf_page:
                    url = pdf_page
                else:
                    url = url_visualizador_dou(data_ref, secao, pagina)

                destaque_bruto = " ".join(
                    str(x or "").strip()
                    for x in (
                        artigo.get("highlightType"),
                        artigo.get("highlightPriority"),
                        artigo.get("highlight"),
                        campo("Destaque"),
                    )
                    if str(x or "").strip()
                )
                eh_destaque = bool(destaque_bruto)
                resumo_xml = (
                    cortar(ementa, max(TAMANHO_RESUMO, 520))
                    if ementa
                    else _resumo_substantivo_sem_ementa(sem_titulo, titulo=titulo, tamanho=TAMANHO_RESUMO)
                )
                corpo_xml = extrair_trecho_substantivo(
                    corpo_pos_ementa if ementa else sem_titulo,
                    resumo=resumo_xml,
                    tamanho=880,
                )

                brutos.append({
                    "secao": secao,
                    "posicao": posicao,
                    "titulo": titulo,
                    "identificacao": identifica or titulo,
                    "tipo": _limpo(artigo.get("artType")),
                    "orgao": orgao,
                    "niveis": niveis,
                    "url": url,
                    "pagina": pagina,
                    "edicao": edicao,
                    "data": data_str,
                    "inicio_do_texto": inicio,
                    "ementa_da_leitura": ementa or ementa_da_leitura(inicio),
                    "destaque": eh_destaque,
                    "destaque_tipo": _limpo(artigo.get("highlightType") or ""),
                    "_origem_inlabs": True,
                    "_identifica_explicito": bool(identifica),
                    "_resumo_xml": resumo_xml,
                    "_corpo_xml": corpo_xml,
                })
                posicao += 1
    return _consolidar_continuacoes_inlabs(brutos)


def _sessao_inlabs(email, senha):
    import coleta_direta

    chave = (email, senha)
    if chave in _SESSOES_INLABS:
        return _SESSOES_INLABS[chave]
    abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    dados_login = urllib.parse.urlencode({"email": email, "password": senha}).encode("utf-8")
    pedido = urllib.request.Request(
        INLABS_LOGIN_URL,
        data=dados_login,
        headers={
            "User-Agent": coleta_direta.USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with abridor.open(pedido, timeout=60) as resposta:
        resposta.read(200_000)
    _SESSOES_INLABS[chave] = abridor
    return abridor


def baixar_pacote_inlabs(secao, data, email, senha):
    """Autentica no INLABS (reaproveitando sessao) e baixa o pacote ZIP da secao."""
    import coleta_direta

    codigo = CODIGOS_INLABS.get(secao)
    if not codigo:
        raise FalhaDou(f"seção INLABS desconhecida: {secao}")
    chave_cache = (data.isoformat(), codigo, email)
    if chave_cache in _CACHE_PACOTES_INLABS:
        return _CACHE_PACOTES_INLABS[chave_cache]

    abridor = _sessao_inlabs(email, senha)
    dia = data.isoformat()
    nome_zip = f"{dia}-{codigo}.zip"
    url = INLABS_DOWNLOAD_URL.format(dia=dia, arquivo=nome_zip)
    pedido = urllib.request.Request(
        url,
        headers={"User-Agent": coleta_direta.USER_AGENT, **INLABS_ORIGEM_HEADER},
    )
    with abridor.open(pedido, timeout=120) as resposta:
        conteudo = resposta.read(200_000_000)
    if not conteudo.startswith(b"PK"):
        raise FalhaDou(
            f"INLABS não devolveu pacote ZIP para {nome_zip} (credenciais recusadas ou edição ainda indisponível)"
        )
    _CACHE_PACOTES_INLABS[chave_cache] = conteudo
    return conteudo


def coletar_destaques_inlabs(data, credenciais=None, baixador_inlabs=None, secoes=("dou1", "dou2", "dou3")):
    """
    Extrai as matérias marcadas como Destaque oficial nos pacotes XML do INLABS,
    no formato estruturado esperado por gerar_boletim.py (sem Firecrawl).
    """
    email, senha = credenciais_inlabs(credenciais)
    if baixador_inlabs is None and not (email and senha):
        raise FalhaDou("INLABS_EMAIL e INLABS_SENHA não configurados")
    baixar_zip = baixador_inlabs or (lambda sec, dt: baixar_pacote_inlabs(sec, dt, email, senha))
    destaques = []
    total_listados = 0
    for secao in secoes:
        try:
            pacote = baixar_zip(secao, data)
        except Exception:
            if secao == "dou1":
                raise
            continue
        atos = ler_pacote_inlabs(pacote, secao, data_padrao=data)
        total_listados += len(atos)
        for ato in atos:
            if not ato.get("destaque"):
                continue
            orgao = orgao_curto(ato)
            titulo_base = _normalizar_data_titulo_dou(ato["titulo"])
            titulo = f"{titulo_base} ({orgao})" if orgao and orgao not in titulo_base else titulo_base
            descricao = _remover_placeholders_modelo(ato.get("_resumo_xml") or ato.get("ementa_da_leitura") or "")
            destaques.append({
                "titulo": titulo[:200],
                "url": ato["url"],
                "data": ato["data"] or data.isoformat(),
                "hora": "",
                "descricao": descricao[:320],
                "na_janela": True,
                "enviar": True,
            })
    texto = "\n".join(f"{p['data']} | {p['titulo']} | {p['url']} | {p['descricao']}" for p in destaques)
    return {"publicacoes": destaques, "listadas": total_listados, "texto": texto}


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------


def _baixar(fc, url, max_age=None, _info=None):
    import controle_firecrawl

    opcoes = {"formats": ["rawHtml"], "only_main_content": False}
    if max_age is not None:
        opcoes["max_age"] = max_age
    doc = fc.scrape(url, **opcoes)
    meta = getattr(doc, "metadata", None)
    creditos, medido = controle_firecrawl.creditos_resposta_firecrawl(
        doc, padrao=1, operacao="dou", opcoes=opcoes
    )
    if isinstance(_info, dict):
        _info["medido"] = medido
    status = getattr(meta, "status_code", None)
    if isinstance(status, int) and status >= 400:
        erro = FalhaDou(f"HTTP {status}")
        erro.creditos = creditos
        erro.creditos_medidos = medido
        raise erro
    return getattr(doc, "raw_html", "") or "", creditos


def orgao_curto(ato):
    """O nivel do orgao que identifica o ato para quem le: a autarquia ou secretaria, e nao o gabinete."""
    niveis = ato["niveis"] or [ato["orgao"]]
    if len(niveis) > 1 and not normalizar(niveis[1]).startswith(GABINETES):
        return niveis[1]
    return niveis[0]


def coletar(fc, secoes, data, config=None, esperar=None, termos=None, credenciais=None, baixador_inlabs=None, controlador_firecrawl=None):
    """
    Coleta as secoes pedidas da edicao de 'data' (datetime.date).

    Prioriza o canal estruturado oficial INLABS (XML em ZIP diario, 0 creditos
    Firecrawl e imune ao bloqueio WAF de www.in.gov.br) quando INLABS_EMAIL e
    INLABS_SENHA estao configurados ou 'baixador_inlabs' e fornecido; caso
    contrario (ou se o INLABS falhar e 'fc' estiver disponivel), utiliza a
    leitura do jornal via Firecrawl.
    """
    import controle_firecrawl

    config = config or carregar_config()
    esperar = esperar or (lambda: None)
    termos = termos if termos is not None else termos_dos_radares()
    email_inlabs, senha_inlabs = credenciais_inlabs(credenciais)
    usar_inlabs = baixador_inlabs is not None or bool(email_inlabs and senha_inlabs)
    baixar_zip = baixador_inlabs or (lambda sec, dt: baixar_pacote_inlabs(sec, dt, email_inlabs, senha_inlabs))

    resultado = {
        "edicao": data.isoformat(),
        "origem": "inlabs" if usar_inlabs else "firecrawl",
        "secoes": {},
        "grupos": [],
        "creditos": 0,
        "limite_atos_abertos": config.get("limite_atos_abertos", 20),
    }
    todos = []
    for secao in secoes:
        filtro = Filtro(config, secao, termos)
        registro = {
            "listados": 0, "selecionados": 0, "excluidos": {}, "abertos": 0,
            "creditos": 0, "atos": [], "erro": "", "aviso": "", "origem": "",
        }
        resultado["secoes"][secao] = registro
        atos = None
        erro_inlabs = ""
        if usar_inlabs:
            try:
                pacote = baixar_zip(secao, data)
                atos = ler_pacote_inlabs(pacote, secao, data_padrao=data)
                registro["origem"] = "inlabs"
            except Exception as erro:
                erro_inlabs = f"{type(erro).__name__}: {erro}"[:240]
                if fc is None:
                    registro["erro"] = erro_inlabs
                    continue
        if atos is None:
            url_leitura = LEITURA.format(secao=secao, data=data.strftime("%d-%m-%Y"))
            if controlador_firecrawl is not None:
                permitido, motivo_fc = controlador_firecrawl.autorizar_dou("leitura", secao=secao, custo=1)
                if not permitido:
                    motivo_txt = f"Firecrawl bloqueado ({motivo_fc})"
                    registro["erro"] = f"INLABS ({erro_inlabs}); {motivo_txt}"[:300] if erro_inlabs else motivo_txt
                    continue
            esperar()
            info_fc = {}
            try:
                bruto, creditos = _baixar(fc, url_leitura, max_age=0, _info=info_fc)
            except Exception as erro:  # a secao fica com erro registrado e a coleta segue
                custo_erro, medido_erro, classif_erro = controle_firecrawl.creditos_erro_firecrawl(
                    erro, operacao="dou", padrao=1
                )
                registro["creditos"] += custo_erro
                if controlador_firecrawl is not None:
                    controlador_firecrawl.registrar_uso(
                        "DOU", "dou", custo_erro, sucesso=False, status="erro", erro=str(erro), url=url_leitura,
                        creditos_medidos=medido_erro, classificacao=classif_erro,
                    )
                detalhe_fc = f"{type(erro).__name__}: {erro}"[:240]
                registro["erro"] = f"INLABS ({erro_inlabs}); Firecrawl ({detalhe_fc})"[:300] if erro_inlabs else detalhe_fc
                continue
            registro["creditos"] += creditos
            if controlador_firecrawl is not None:
                controlador_firecrawl.registrar_uso(
                    "DOU", "dou", creditos, sucesso=True, status="ok", url=url_leitura,
                    creditos_medidos=bool(info_fc.get("medido")),
                )
            try:
                atos = ler_leitura(bruto, secao)
                registro["origem"] = "firecrawl"
                if erro_inlabs:
                    registro["aviso"] = f"Queda do INLABS para Firecrawl ({erro_inlabs})."
            except Exception as erro:
                detalhe_fc = f"{type(erro).__name__}: {erro}"[:240]
                registro["erro"] = f"INLABS ({erro_inlabs}); Firecrawl ({detalhe_fc})"[:300] if erro_inlabs else detalhe_fc
                continue
        registro["listados"] = len(atos)
        if not atos:
            registro["aviso"] = (f"A leitura do jornal de {data:%d/%m/%Y} veio sem atos: feriado, "
                                 "ou a edição ainda não tinha saído na hora da coleta.")
        registro["atos"] = selecionar(atos, filtro)
        registro["selecionados"] = len(registro["atos"])
        registro["excluidos"] = dict(filtro.excluidos)
        todos.extend(registro["atos"])

    tamanho = config.get("tamanho_trecho", 900)
    # Atos vindos do XML do INLABS ja trazem ementa e texto integrais sem Firecrawl.
    for ato in todos:
        if ato.pop("_origem_inlabs", False):
            resumo_xml = ato.pop("_resumo_xml", "") or cortar(ato["inicio_do_texto"], TAMANHO_RESUMO)
            corpo_xml = ato.pop("_corpo_xml", "")
            ato.update(
                aberto=True,
                resumo=resumo_xml,
                trecho=cortar(corpo_xml, tamanho) if corpo_xml else "",
                identificacao=ato.get("identificacao") or ato["titulo"],
            )
            resultado["secoes"][ato["secao"]]["abertos"] += 1

    pendentes_abertura = [a for a in todos if not a.get("aberto")]
    resultado["grupos"] = agrupar(todos, config)
    if pendentes_abertura:
        grupos_pendentes = [g for g in resultado["grupos"] if any(not a.get("aberto") for a in g["atos"])]
        for ato in escolher_para_abrir(grupos_pendentes, resultado["limite_atos_abertos"]):
            if ato.get("aberto"):
                continue
            registro = resultado["secoes"][ato["secao"]]
            if controlador_firecrawl is not None:
                permitido, motivo_fc = controlador_firecrawl.autorizar_dou("ato", secao=ato["secao"], custo=1)
                if not permitido:
                    ato["nao_aberto"] = f"cota/teto Firecrawl ({motivo_fc})"
                    continue
            esperar()
            info_ato = {}
            try:
                bruto, creditos = _baixar(fc, ato["url"], _info=info_ato)
            except Exception as erro:  # o ato entra com o comeco do texto da leitura
                custo_erro, medido_erro, classif_erro = controle_firecrawl.creditos_erro_firecrawl(
                    erro, operacao="dou", padrao=1
                )
                registro["creditos"] += custo_erro
                if controlador_firecrawl is not None:
                    controlador_firecrawl.registrar_uso(
                        "DOU", "dou", custo_erro, sucesso=False, status="erro", erro=str(erro), url=ato["url"],
                        creditos_medidos=medido_erro, classificacao=classif_erro,
                    )
                ato["nao_aberto"] = f"falha ao abrir: {type(erro).__name__}: {erro}"[:240]
                continue
            registro["creditos"] += creditos
            if controlador_firecrawl is not None:
                controlador_firecrawl.registrar_uso(
                    "DOU", "dou", creditos, sucesso=True, status="ok", url=ato["url"],
                    creditos_medidos=bool(info_ato.get("medido")),
                )
            try:
                lido = ler_ato(bruto)
            except Exception as erro:
                ato["nao_aberto"] = f"falha ao abrir: {type(erro).__name__}: {erro}"[:240]
                continue
            resumo, trecho = resumo_e_trecho(lido, tamanho)
            ato.update(aberto=True, resumo=resumo, trecho=trecho, identificacao=lido["identifica"])
            registro["abertos"] += 1

    for ato in todos:
        if not ato.get("aberto"):
            ato.update(aberto=False, resumo=cortar(ato["inicio_do_texto"], TAMANHO_RESUMO), trecho="")
    resultado["creditos"] = sum(r["creditos"] for r in resultado["secoes"].values())
    return resultado


def selecionar(atos, filtro):
    """
    Os atos que entram em algum Radar, com os Radares e o motivo de cada um.
    Os excluidos antes do filtro ficam contados em 'filtro.excluidos'.
    """
    selecionados = []
    for ato in atos:
        motivo = filtro.excluido(ato)
        if motivo:
            filtro.excluidos[motivo] = filtro.excluidos.get(motivo, 0) + 1
            continue
        motivos = filtro.radares(ato)
        if motivos:
            ato["radares"] = list(motivos)
            ato["regras"] = motivos
            selecionados.append(ato)
    return selecionados


def numero_do_ato(ato):
    achado = re.search(r"N[ºo°]\s*([\d\.]+(?:/\d{4})?)", ato["titulo"], re.I)
    return achado.group(1) if achado else ""


def plural(tipo):
    """'Portaria Conjunta' -> 'portarias conjuntas'; 'Despacho' -> 'despachos'."""
    saida = []
    for palavra in tipo.lower().split():
        if palavra in ("de", "da", "do", "e"):
            saida.append(palavra)
        elif palavra.endswith("ão"):
            saida.append(palavra[:-2] + "ões")
        elif palavra.endswith("l"):
            saida.append(palavra[:-1] + "is")
        elif palavra.endswith(("r", "z")):
            saida.append(palavra + "es")
        elif palavra.endswith("s"):
            saida.append(palavra)
        else:
            saida.append(palavra + "s")
    return " ".join(saida)


_IDENT_DISTINTIVOS = (
    re.compile(r"\bParecer(?:\s+[A-Z0-9/-]+)?\s+n[ºo°]\s*[0-9A-Za-z./-]+(?:/[A-Z0-9-]+)*", re.I),
    re.compile(r"\bProcesso(?:\s+Administrativo)?(?:\s+[A-Za-z-]+)?\s*n?[ºo°:]?\s*\d{4,7}[.\d/-]+\d", re.I),
    re.compile(r"\be-MEC\s*(?:n[ºo°])?\s*\d{5,}", re.I),
)


def _limpar_fim_distintivo(texto, limite=60):
    t = " ".join(str(texto or "").split()).strip(" .:;,-–—(")
    if len(t) > limite:
        corte = t.rfind(" ", 0, limite + 1)
        t = t[: corte if corte > limite // 2 else limite].rstrip(" .:;,-–—(")
    tokens = t.split()
    while tokens and normalizar(tokens[-1].strip(".,;:()-")) in _STOPWORDS_DISTINTIVO:
        tokens.pop()
    return " ".join(tokens).strip(" .:;,-–—(")


def distintivos(atos):
    """O que distingue cada ato do grupo: identificador formal, bloco contiguo divergente ou inicio da ementa."""
    if not atos:
        return []

    # Passo 1: identificador formal estruturado (Parecer, Processo NUP, e-MEC).
    for padrao in _IDENT_DISTINTIVOS:
        achados = []
        for a in atos:
            m = padrao.search(_limpo(a.get("inicio_do_texto", "")))
            achados.append(_limpar_fim_distintivo(m.group(0), 60) if m else "")
        preenchidos = [x for x in achados if x]
        if len(preenchidos) >= max(2, int(0.8 * len(atos))) and len(set(preenchidos)) >= 2:
            return achados

    # Passo 2: primeiro bloco contiguo de tokens divergentes (evita salada bag-of-words).
    def palavras(texto):
        return re.findall(r"[\wÀ-ÿ/ºª.\-]+", _limpo(texto))

    conjuntos = [{normalizar(p) for p in palavras(a["titulo"] + " " + a["inicio_do_texto"])} for a in atos]
    contagem = {}
    for conjunto in conjuntos:
        for p in conjunto:
            contagem[p] = contagem.get(p, 0) + 1
    comuns = {p for p, n in contagem.items() if n >= 0.8 * len(atos)}
    saida = []
    for a in atos:
        toks = palavras(a["inicio_do_texto"])
        bloco = []
        for p in toks:
            if normalizar(p) not in comuns:
                bloco.append(p)
                if len(bloco) >= 12:
                    break
            elif bloco:
                break
        texto = _limpar_fim_distintivo(" ".join(bloco), 65)
        # Passo 3: se o trecho contiguo for vazio ou so numero/ruido curto, tenta ementa distinta.
        if not texto or re.fullmatch(r"[\d./ºª-]+", texto):
            ementa = _limpo(a.get("ementa_da_leitura") or "")
            if ementa and not _PREAMBULO_INICIO.match(ementa):
                texto = _limpar_fim_distintivo(ementa, 65)
            else:
                texto = ""
        saida.append(texto)
    return saida


def _base_do_item(ato, fonte):
    secao = re.sub(r"\D", "", ato["secao"]) or ato["secao"]
    item = {
        "fonte": fonte,
        "categoria": "Diário Oficial da União",
        "url": ato["url"],
        "data_publicacao": ato["data"],
        "trecho_do_ato": {"texto": ato.get("trecho", ""), "secao": secao, "pagina": ato["pagina"]} if ato.get("trecho") else None,
        "boletins_confirmados": list(ato["radares"]),
        "boletins_rejeitados": [],
        "palavras_chave_detectadas": list(ato.get("palavras_chave") or []),
        "motivo_filtragem": "DOU: " + "; ".join(f"{slug}: {motivo}" for slug, motivo in ato["regras"].items()),
    }
    niveis = {normalizar(nivel) for nivel in ato.get("niveis", [])}
    destino = next(
        (secao_email for orgao, secao_email in SECOES_EMAIL_POR_ORGAO.items() if orgao in niveis),
        "",
    )
    if destino:
        item["secao_email"] = destino
    return item


def item_do_ato(ato, fonte):
    """O item do boletim.json para um ato que passou no filtro."""
    dou_meta = {
        "orgao": ato["orgao"],
        "tipo": ato["tipo"],
        "pagina": ato["pagina"],
        "edicao": ato["edicao"],
        "aberto": ato.get("aberto", False),
        "nao_aberto": ato.get("nao_aberto", ""),
    }
    partes = ato.get("_partes_continuacao") or []
    if partes:
        dou_meta["partes_continuacao"] = partes
        dou_meta["paginas_continuacao"] = paginas_continuacao_dou(partes, ato.get("pagina", 0))
        dou_meta["blocos_continuacao"] = len(partes)
    return dict(
        _base_do_item(ato, fonte),
        titulo=f"{_normalizar_data_titulo_dou(ato['titulo'])} ({orgao_curto(ato)})",
        resumo=_remover_placeholders_modelo(ato.get("resumo", "")),
        dou=dou_meta,
    )


def item_do_grupo(atos, tipo, fonte):
    """
    A noticia de um grupo: o titulo diz quantos atos sao, o resumo e o trecho
    sao os do ato aberto (o representante), e 'atos_do_grupo' lista todos,
    com link e o que distingue cada um.
    """
    representante = next(a for a in atos if a["grupo"]["representante"])
    numeros = [numero_do_ato(a) for a in atos]
    faixa = formatar_faixa_numeros(numeros)
    qual = "de mesmo teor" if tipo == "serie" else "na mesma edição"
    exemplo = numero_do_ato(representante)
    abertura = (f"{len(atos)} atos com o mesmo texto-base" if tipo == "serie" else f"{len(atos)} atos do mesmo órgão e tipo nesta edição")
    resumo_rep = _remover_placeholders_modelo(representante.get("resumo", ""))
    resumo = f"{abertura}. Exemplo{f' (nº {exemplo})' if exemplo else ''}: {resumo_rep}".strip()
    return dict(
        _base_do_item(representante, fonte),
        titulo=f"{orgao_curto(representante)}: {len(atos)} {plural(representante['tipo'])} {qual}{faixa}",
        resumo=resumo,
        atos_do_grupo=[
            {
                "titulo": rotulo_ato_grupo(a["titulo"], tipo=a.get("tipo", representante["tipo"]), pagina=a.get("pagina", 0)),
                "numero": numero_do_ato(a),
                "url": a["url"],
                "distintivo": d,
                "pagina": a.get("pagina", 0),
            }
            for a, d in zip(atos, distintivos(atos))
        ],
        palavras_chave_detectadas=sorted({t for a in atos for t in a.get("palavras_chave") or []}),
        dou={"orgao": representante["orgao"], "tipo": representante["tipo"], "pagina": representante["pagina"],
             "edicao": representante["edicao"], "grupo": tipo, "atos": len(atos), "aberto": representante.get("aberto", False),
             "nao_aberto": representante.get("nao_aberto", "")},
    )


def itens(atos, fonte):
    """Os itens do boletim.json para os atos de uma secao: uma noticia por grupo."""
    por_grupo = {}
    for ato in atos:
        chave = (ato.get("grupo") or {}).get("id") or id(ato)
        por_grupo.setdefault(chave, []).append(ato)
    saida = []
    for membros in por_grupo.values():
        grupo = membros[0].get("grupo") or {}
        if grupo.get("tipo") in ("lote", "serie") and len(membros) > 1:
            saida.append(item_do_grupo(membros, grupo["tipo"], fonte))
        else:
            saida.extend(item_do_ato(a, fonte) for a in membros)
    return saida


def resumo_para_o_log(atos):
    """Contagens por Radar (atos e noticias), dos grupos e do motivo de nao abrir."""
    por_radar, noticias, por_motivo, grupos = {}, {}, {}, {}
    vistos = set()
    for ato in atos:
        grupo = ato.get("grupo") or {}
        for slug in ato["radares"]:
            por_radar[slug] = por_radar.get(slug, 0) + 1
        chave = grupo.get("id") or id(ato)
        if chave not in vistos:
            vistos.add(chave)
            for slug in ato["radares"]:
                noticias[slug] = noticias.get(slug, 0) + 1
            if grupo.get("tipo") in ("lote", "serie"):
                grupos[grupo["tipo"]] = grupos.get(grupo["tipo"], 0) + 1
        if not ato.get("aberto"):
            motivo = (ato.get("nao_aberto") or "").split(":")[0]
            por_motivo[motivo] = por_motivo.get(motivo, 0) + 1
    return {"por_radar": por_radar, "noticias_por_radar": noticias, "grupos": grupos, "nao_abertos_por_motivo": por_motivo}


def saldo_firecrawl(fc):
    """
    O saldo de creditos que a API do Firecrawl informa (get_credit_usage,
    sem custo). Se ela nao informar, diz por que, e a coleta segue.
    """
    try:
        uso = fc.get_credit_usage()
    except Exception as erro:  # sem saldo no log, mas sem derrubar a execucao
        return {"saldo_restante": None, "saldo_nao_informado": f"{type(erro).__name__}: {erro}"[:200]}
    campo = (lambda k: uso.get(k)) if isinstance(uso, dict) else (lambda k: getattr(uso, k, None))
    restante = campo("remaining_credits")
    if not isinstance(restante, int):
        return {"saldo_restante": None, "saldo_nao_informado": "a API não devolveu remaining_credits"}
    return {"saldo_restante": restante, "creditos_do_plano": campo("plan_credits"),
            "periodo": {"inicio": campo("billing_period_start"), "fim": campo("billing_period_end")}}


def esperar_entre(pausa):
    """Uma funcao 'esperar' que garante 'pausa' segundos entre pedidos."""
    ultimo = [None]

    def esperar():
        if ultimo[0] is not None:
            falta = pausa - (time.monotonic() - ultimo[0])
            if falta > 0:
                time.sleep(falta)
        ultimo[0] = time.monotonic()

    return esperar


def main():
    """
    Ensaio: coleta as Secoes 1 e 3 de uma edicao e grava o resultado, sem
    passar pelo pipeline. Gasta os mesmos creditos da coleta diaria.

        python scripts/coleta_dou.py --data 02-10-2026 --saida output/ensaio_dou
    """
    import argparse
    import os
    import sys

    parser = argparse.ArgumentParser(description=main.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", required=True, help="DD-MM-AAAA")
    parser.add_argument("--saida", default=str(BASE / "output" / "ensaio_dou"))
    parser.add_argument("--secoes", nargs="+", default=["dou1", "dou3"])
    args = parser.parse_args()
    if not os.getenv("FIRECRAWL_API_KEY"):
        raise SystemExit("FIRECRAWL_API_KEY é obrigatória.")
    from firecrawl import Firecrawl

    data = datetime.datetime.strptime(args.data, "%d-%m-%Y").date()
    config = carregar_config()
    resultado = coletar(Firecrawl(api_key=os.environ["FIRECRAWL_API_KEY"]), args.secoes, data, config, esperar_entre(6.5))
    noticias = [i for secao, parte in resultado["secoes"].items() for i in itens(parte["atos"], config["secoes"][secao]["fonte"])]
    saida = Path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)
    atos = [a for parte in resultado["secoes"].values() for a in parte["atos"]]
    resumo = {"edicao": resultado["edicao"], "creditos_firecrawl": resultado["creditos"], "limite_atos_abertos": resultado["limite_atos_abertos"],
              "por_secao": {s: {k: v for k, v in p.items() if k != "atos"} for s, p in resultado["secoes"].items()}, **resumo_para_o_log(atos)}
    (saida / "resultado.json").write_text(json.dumps({"resumo": resumo, "itens": noticias}, ensure_ascii=False, indent=1), encoding="utf-8")
    for secao, parte in resultado["secoes"].items():
        print(f"{secao}: {parte['listados']} na edição, {parte['selecionados']} no filtro, {parte['abertos']} aberto(s), "
              f"{parte['creditos']} crédito(s){' | erro: ' + parte['erro'] if parte['erro'] else ''}")
    print(f"Por Radar: {resumo['por_radar']}")
    print(f"Não abertos: {resumo['nao_abertos_por_motivo']}")
    print(f"Créditos do Firecrawl: {resultado['creditos']}")
    return 0 if not any(p["erro"] for p in resultado["secoes"].values()) else 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
