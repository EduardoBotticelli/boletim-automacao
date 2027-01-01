"""
Coleta sem Firecrawl: download direto, APIs publicas e leitura das listagens.

O plano gratuito do Firecrawl da 1.000 creditos por mes, e a coleta de antes
gastava 156 por execucao. A investigacao de 30/09 (docs/coleta-sem-firecrawl.md)
mostrou que a maior parte das fontes entrega titulo, data, link e descricao sem
ele. Este modulo faz essa coleta e devolve as publicacoes ja separadas.

Cada fonte declara no fontes.json como e coletada ("coleta"):

  html       listagem do proprio site, lida no HTML (gov.br classico, EPE, CCEE)
  volto      API do Volto, o frontend do Plone 6 (ANATEL, ANVISA, ANPD, SUSEP)
  api_bcb    busca de normativos do Banco Central
  receita    tabela de resultados do SIJUT da Receita Federal
  b3         ofícios e comunicados da B3
  anp_ano    pagina do ano corrente das consultas e pautas da ANP
  wordpress  listagem mais a API do WordPress (Sinoreg-ES / Kollemata)
  planalto   API pública de Legislação Federal do Senado (Resenha Diária / normas)
  rss        feed RSS 2.0 ou Atom oficial (ex.: Câmara, Senado, fallback Eixos)
  wordpress_rss API REST do WordPress com fallback gratuito para RSS (/feed/)
  cnpe       comunicações, resoluções anuais e documentos do CNPE
  email      itens no arquivo entrada/emails/itens.json
  firecrawl  a coleta de antes, para quem nao tem alternativa gratuita

Falhas nos leitores de páginas levantam FalhaColeta, e quem chama cai para o
Firecrawl naquela fonte, registrando o motivo. Entradas de e-mail ausentes ou
inválidas retornam aviso sem tentar o Firecrawl. Nunca se tenta contornar
bloqueio: 401, 403, 429, pagina de desafio ou robots.txt que proibe viram
FalhaColeta, e so.

Respeito ao site: identificacao no User-Agent, robots.txt lido em cada host e
INTERVALO_HOST segundos entre requisicoes ao mesmo host.
"""

import datetime
import email.utils
import gzip
import http.cookiejar
import html
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urljoin, urlparse, urlunparse
from zoneinfo import ZoneInfo

FUSO = ZoneInfo("America/Sao_Paulo")
AGENTE = "BoletimRadarBot"
USER_AGENT = (
    f"{AGENTE}/1.0 (coleta automatizada de publicacoes oficiais para boletim "
    "juridico; uma visita por pagina ao dia)"
)
INTERVALO_HOST = 3.0
TIMEOUT = 30
LIMITE_BYTES = 6_000_000
EMAIL_ITEMS_PATH = Path(__file__).resolve().parent.parent / "entrada" / "emails" / "itens.json"


# ---------------------------------------------------------------------------
# Datas
# ---------------------------------------------------------------------------

MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5,
    "junho": 6, "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10,
    "novembro": 11, "dezembro": 12,
}
DATA_BR = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)")
DATA_PONTO = re.compile(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{4})(?!\d)")
DATA_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
DATA_EXTENSO = re.compile(
    r"(?<!\d)(\d{1,2})(?:º|o)?\s+de\s+(janeiro|fevereiro|mar[cç]o|abril|maio|junho|"
    r"julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(\d{4})",
    re.I,
)


def sem_acento(texto):
    return "".join(
        c for c in unicodedata.normalize("NFD", str(texto))
        if unicodedata.category(c) != "Mn"
    )


def datas_em(texto):
    """Todas as datas reconheciveis num trecho, em ordem de aparicao."""
    achadas = []
    alvo = sem_acento(texto or "")
    for padrao, ordem in ((DATA_BR, "dma"), (DATA_PONTO, "dma"), (DATA_ISO, "amd")):
        for m in padrao.finditer(alvo):
            a, b, c = (int(x) for x in m.groups())
            dia, mes, ano = (a, b, c) if ordem == "dma" else (c, b, a)
            try:
                achadas.append((m.start(), datetime.date(ano, mes, dia)))
            except ValueError:
                pass
    for m in DATA_EXTENSO.finditer(alvo):
        try:
            achadas.append(
                (m.start(), datetime.date(int(m.group(3)), MESES[m.group(2).lower()], int(m.group(1))))
            )
        except ValueError:
            pass
    return [d for _, d in sorted(achadas)]


def data_de_campo(valor):
    """Data de um campo de feed ou API: ISO, RFC 822 ou dd/mm/aaaa."""
    texto = str(valor or "").strip()
    if not texto or texto.startswith(("1969", "1000", "2499", "None")):
        return None
    try:
        return email.utils.parsedate_to_datetime(texto).astimezone(FUSO).date()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        instante = datetime.datetime.fromisoformat(texto.replace("Z", "+00:00"))
        if instante.tzinfo:
            instante = instante.astimezone(FUSO)
        return instante.date()
    except ValueError:
        pass
    datas = datas_em(texto)
    return datas[0] if datas else None


# ---------------------------------------------------------------------------
# HTML -> texto com links, no formato que o Firecrawl entrega
# ---------------------------------------------------------------------------

BLOCO = {
    "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr",
    "td", "th", "table", "tbody", "article", "section", "header", "main", "dd",
    "dt", "dl", "figure", "figcaption", "blockquote", "hr",
}
IGNORAR = {"script", "style", "noscript", "template", "svg"}
NAVEGACAO = {"nav", "footer", "aside"}
TAGS_VAZIAS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
IDS_NAVEGACAO = {"main-navigation", "portal-footer", "portal-header", "navigation", "govbr-busca-input"}
ROLES_NAVEGACAO = {"navigation", "contentinfo"}
MARCAS_SPA = ('id="root"', "id='root'", "<app-root", "ng-version", "__next_data__", 'id="app"', "data-reactroot")


class Leitor(HTMLParser):
    def __init__(self, base, filtrar_navegacao=True):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.filtrar_navegacao = filtrar_navegacao
        self.partes = []
        self.ignorando = 0
        self.navegacao = 0
        self._pilha_nav = []
        self.link = None
        self.titulo = ""
        self.em_titulo = False
        self.meta = {}
        self.feeds = []
        self.scripts = 0
        self.json_embutido = []
        self._json = None
        self.chars_texto = 0
        self.chars_navegacao = 0
        self.links = 0

    def _emitir(self, texto):
        self.partes.append(texto)

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script":
            self.scripts += 1
            tipo = a.get("type", "").lower()
            if "json" in tipo or a.get("id") in ("params", "__NEXT_DATA__"):
                self._json = {"id": a.get("id", ""), "tipo": tipo, "partes": []}
        if tag == "meta":
            nome = (a.get("name") or a.get("property") or "").lower()
            if nome:
                self.meta[nome] = a.get("content", "")
        if tag == "link":
            rel, tipo = a.get("rel", "").lower(), a.get("type", "").lower()
            if "alternate" in rel and ("rss" in tipo or "atom" in tipo) and a.get("href"):
                self.feeds.append({"url": urljoin(self.base, a["href"]), "tipo": tipo, "titulo": a.get("title", "")})
        if tag == "title":
            self.em_titulo = True
        if tag in IGNORAR:
            self.ignorando += 1
        eh_nav = (
            tag in NAVEGACAO
            or a.get("id", "").lower() in IDS_NAVEGACAO
            or a.get("role", "").lower() in ROLES_NAVEGACAO
        )
        if tag not in TAGS_VAZIAS:
            self._pilha_nav.append((tag, eh_nav))
        if eh_nav:
            self.navegacao += 1
        if self.ignorando:
            return
        if tag == "time" and a.get("datetime"):
            self._emitir(" " + a["datetime"][:10] + " ")
        if tag == "a":
            href = a.get("href", "").strip()
            self.link = [urljoin(self.base, href) if href else "", []]
        if tag in BLOCO or tag == "br":
            self._emitir("\n")
        elif self.link is not None:
            self.link[1].append(" ")
        else:
            # Elementos em linha colados ("29/09/2026" + "16h40") viravam um
            # numero so e escondiam a data.
            self._emitir(" ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.em_titulo = False
        if tag == "script" and self._json is not None:
            self.json_embutido.append({"id": self._json["id"], "tipo": self._json["tipo"], "texto": "".join(self._json["partes"])})
            self._json = None
        if tag in IGNORAR and self.ignorando:
            self.ignorando -= 1
            return
        if tag not in TAGS_VAZIAS and any(t == tag for t, _ in self._pilha_nav):
            while self._pilha_nav:
                t_aberta, eh_nav = self._pilha_nav.pop()
                if eh_nav and self.navegacao:
                    self.navegacao -= 1
                if t_aberta == tag:
                    break
        if self.ignorando:
            return
        if tag == "a" and self.link is not None:
            href, textos = self.link
            self.link = None
            texto = " ".join(" ".join(textos).split()).replace("[", "(").replace("]", ")")
            if texto and href.startswith("http") and not (self.filtrar_navegacao and self.navegacao):
                self._emitir(f"[{texto}]({href.replace(' ', '%20').replace(')', '%29')})")
                self.links += 1
            elif texto and not (self.filtrar_navegacao and self.navegacao):
                self._emitir(texto)
        if tag in BLOCO:
            self._emitir("\n")
        elif tag != "a":
            self._emitir(" ")

    def handle_data(self, data):
        if self.em_titulo:
            self.titulo += data
            return
        if self._json is not None:
            self._json["partes"].append(data)
            return
        if self.ignorando:
            return
        limpo = data.strip()
        if self.navegacao:
            self.chars_navegacao += len(limpo)
            if self.filtrar_navegacao:
                return
        self.chars_texto += len(limpo)
        if self.link is not None:
            self.link[1].append(data)
        else:
            self._emitir(data)

    def texto(self):
        bruto = "".join(self.partes)
        linhas = [" ".join(linha.split()) for linha in bruto.split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()


MARCAS_RESULTADOS = ('id="search-results"', 'class="searchResults', "class='searchResults", 'id="searchResults"', 'class="search-results')


def regiao_de_resultados(html_texto):
    """So a lista de resultados de uma pagina de busca, sem menu e rodape."""
    posicoes = [html_texto.find(m) for m in MARCAS_RESULTADOS if m in html_texto]
    if not posicoes:
        return ""
    inicio = min(posicoes)
    fim = min([x for x in (html_texto.find('id="portal-footer', inicio), html_texto.find("<footer", inicio)) if x != -1] or [inicio + 250_000])
    return html_texto[inicio:fim]


def ler_html(html_texto, base):
    """Le o HTML, mantendo navegacao filtrada exceto se uma tag nao fechada engolir o corpo."""
    leitor = Leitor(base, filtrar_navegacao=True)
    try:
        leitor.feed(html_texto)
        leitor.close()
    except Exception:
        pass
    total = leitor.chars_texto + leitor.chars_navegacao
    if leitor.navegacao > 0 and total and leitor.chars_navegacao > 0.7 * total:
        # Um <nav> ou <aside> sem fechamento engoliria a pagina inteira.
        completo = Leitor(base, filtrar_navegacao=False)
        try:
            completo.feed(html_texto)
            completo.close()
        except Exception:
            pass
        completo.feeds, completo.meta = leitor.feeds, leitor.meta
        return completo
    return leitor


def plataforma(html_texto, leitor, url):
    gerador = (leitor.meta.get("generator") or "").lower()
    amostra = html_texto[:200_000].lower()
    if "plone" in gerador or "portaltype-" in amostra or "plone-" in amostra:
        return "plone"
    if "wordpress" in gerador or "/wp-content/" in amostra or "/wp-json/" in amostra:
        return "wordpress"
    if "_layouts/15" in amostra or "microsoft sharepoint" in gerador or "sharepoint" in amostra[:20000]:
        return "sharepoint"
    if "liferay" in amostra:
        return "liferay"
    if urlparse(url).netloc.endswith("gov.br") and "/pt-br/" in url:
        return "plone"
    return "desconhecida"


def parece_spa(html_texto, leitor):
    amostra = html_texto[:200_000].lower()
    marca = any(m in amostra for m in MARCAS_SPA)
    return (leitor.chars_texto < 1500 and leitor.scripts >= 3) or (marca and leitor.chars_texto < 4000)


# ---------------------------------------------------------------------------
# Publicacoes numa listagem
# ---------------------------------------------------------------------------

LINK_MD = re.compile(r"\[([^\]]{1,400})\]\((https?://[^\s)]+)\)")
IMAGEM = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|ico)$", re.I)
SEGMENTOS_RUIDO = (
    "/acesso-a-informacao", "/composicao", "/canais_atendimento", "/agenda",
    "/acessibilidade", "/mapa-do-site", "/fale-conosco", "/ouvidoria",
    "/login", "/search", "/@@search", "/busca", "/rss", "/feed", "/contato",
    "/redes-sociais", "/perguntas-frequentes", "/servicos",
    "/calendario-de-atividades", "/institucional", "/transparencia",
)
DOMINIOS_RUIDO = (
    "facebook.com", "twitter.com", "x.com", "instagram.com", "youtube.com",
    "linkedin.com", "whatsapp.com", "flickr.com", "tiktok.com", "spotify.com",
    "soundcloud.com", "t.me",
)
PAGINACAO = ("b_start", "page", "pagina", "paged", "start", "offset")
HORA = re.compile(r"(?<!\d)(\d{1,2})h(\d{2})(?!\d)|(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
LIXO_DESCRICAO = re.compile(
    r"(publicado em|atualizado em|compartilhe|leia mais|saiba mais|copiar para|"
    r"link para|\d{1,2}h\d{2}|\d{1,2}:\d{2})",
    re.I,
)


def _host(url):
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def parece_publicacao(url, base):
    p, b = urlparse(url), urlparse(base)
    if p.scheme not in ("http", "https") or not p.netloc:
        return False
    if any(d in p.netloc.lower() for d in DOMINIOS_RUIDO):
        return False
    if _host(url) != _host(base):
        return False
    caminho, caminho_base = p.path.rstrip("/").lower(), b.path.rstrip("/").lower()
    if caminho == caminho_base and p.query == b.query:
        return False
    if caminho and caminho_base.startswith(caminho) and not p.query:
        return False  # trilha de navegacao: um ancestral da listagem
    if IMAGEM.search(caminho) or "/@@images" in caminho:
        return False
    for segmento in SEGMENTOS_RUIDO:
        if segmento in caminho and segmento not in caminho_base:
            return False
    consulta = parse_qs(p.query)
    if any(k.split(":")[0] in PAGINACAO for k in consulta) and caminho == caminho_base:
        return False
    return True


# Onde a pagina deixa de ser a noticia: carregamento de carrossel, menu,
# aviso de cookies, rodape, lista de tags. Daqui em diante nada e resumo.
CORTE_RESUMO = re.compile(
    r"Loading\.\.\.|Carregando\.\.\.|Menu de Navega[cç][aã]o|Rolar para cima|"
    r"Voltar ao topo|Entre em contato!|Os cookies|Este site (?:usa|utiliza) cookies|"
    r"Utilizamos cookies|Ao clicar em ['\"‘“]?Aceitar|Aceitar todos os cookies|"
    r"Pular para o conte[uú]do|Ir para o conte[uú]do|"
    r"(?:«\s*)?Anterior(?=\s*(?:\[?\d|$))|Pr[oó]xim[ao]\s*»|"
    r"\[[^\]]{0,80}\]\(|(?<!\w)[Tt]ags?(?::|\s*$)",
)
CONTADOR_FINAL = re.compile(r"\s*(?<!\d)\d{1,3}\s+de\s+\d{1,3}\s*$")
CATEGORIA_FINAL = re.compile(r"\s+:\s+[A-ZÀ-Ý][A-ZÀ-Ý ]{2,40}$")
SEPARADORES = " -–—·•|:"


def limpar_resumo(texto):
    """
    Tira do resumo os restos da pagina de onde ele veio: "Loading...",
    "Menu de Navegacao", avisos de cookies, "Tags: ...", o contador do
    carrossel ("1 de 3"), a categoria colada no fim (" : NOTICIAS") e o
    marcador "- " do comeco. Se nao sobrar texto de verdade, devolve vazio,
    em vez de um resumo quebrado.
    """
    texto = " ".join(html.unescape(str(texto or "")).split())
    corte = CORTE_RESUMO.search(texto)
    if corte:
        texto = texto[:corte.start()]
    anterior = None
    while anterior != texto:
        anterior = texto
        texto = CONTADOR_FINAL.sub("", texto)
        texto = CATEGORIA_FINAL.sub("", texto)
        texto = texto.strip(SEPARADORES)
    return texto if re.search(r"[A-Za-zÀ-ÿ]{3}", texto) else ""


# Linha que so traz metadado da listagem: data, hora, dia da semana,
# "publicado em", "ultima modificacao". Sozinha, nao e resumo.
METADADO_LINHA = re.compile(
    r"publicad[oa] em|atualizad[oa] em|[uú]ltima modifica[cç][aã]o|publica[cç][aã]o em|"
    r"(?:segunda|ter[cç]a|quarta|quinta|sexta)-feira|s[aá]bado|domingo|"
    r"compartilhe|leia mais|saiba mais|copiar para|link para",
    re.I,
)
CHAMADA_FINAL = re.compile(r"\s*\b(?:leia mais|saiba mais|compartilhe)\W*$", re.I)


def _limpar_descricao(trecho):
    """
    O resumo de uma publicacao da listagem, a partir do trecho entre o link
    dela e o da proxima.

    O trecho traz, alem do resumo, as linhas de data e de "ultima
    modificacao", o "-" que precede o resumo, a lista de tags e o chapeu da
    proxima noticia ("PLANEJAMENTO ENERGETICO", "RenovaBio"), que fica na
    ultima linha, logo antes do link dela. Por isso o resumo e montado linha a
    linha: a linha que so tem data, hora ou metadado sai; a que tem frase fica
    inteira, com as datas que fazem parte dela ("realizada em 29/9/2026"); a
    lista de tags encerra o resumo; e a ultima linha sai quando e chapeu
    (caixa alta, ou curta e sem pontuacao final). O resto passa por
    limpar_resumo, sem tirar o acento de nada.
    """
    linhas = []
    for linha in trecho.split("\n"):
        linha = " ".join(LINK_MD.sub(" ", linha).split())
        resto = linha
        for padrao in (DATA_BR, DATA_PONTO, DATA_ISO, DATA_EXTENSO, HORA):
            resto = padrao.sub(" ", resto)
        if len(re.findall(r"[A-Za-zÀ-ÿ]", METADADO_LINHA.sub(" ", resto))) < 3:
            continue
        if re.match(r"(?i)tags?\b", linha):
            break  # daqui em diante e a lista de tags e a paginacao
        linha = CHAMADA_FINAL.sub("", linha).strip(SEPARADORES)
        if linha:
            linhas.append(linha)
    if len(linhas) >= 2:
        ultima = linhas[-1]
        chapeu = ultima.upper() == ultima or (len(ultima) < 40 and not ultima.endswith((".", "!", "?", ")")))
        if chapeu:
            linhas.pop()
    texto = limpar_resumo(" ".join(linhas))
    return texto if len(texto) >= 20 else ""


LINHA_ROTULO_DATA = re.compile(
    r"publicad[oa] em|publica[cç][aã]o(?:\s+em|\s*:)|atualizad[oa] em|[uú]ltima modifica[cç][aã]o|"
    r"consulta(?:\s+e\s+audi[eê]ncia)?\s+p[uú]blica\s*:|audi[eê]ncia\s+p[uú]blica\s*:|"
    r"tomada\s+de\s+subs[ií]dios\s*:|data\s*:|^\s*de\s+\d{1,2}/\d{1,2}/\d{4}\b",
    re.I,
)
NORMAS_COM_DATA = re.compile(
    r"\b(?:lei(?:\s+complementar)?|decreto(?:-lei)?|medida\s+provis[oó]ria|"
    r"resolu[cç][aã]o(?:\s+[A-Za-z0-9/.-]+)?|portaria(?:\s+[A-Za-z0-9/.-]+)?|"
    r"instru[cç][aã]o\s+normativa|emenda\s+constitucional|ato\s+declarat[oó]rio|"
    r"parecer|nota\s+t[eé]cnica|s[uú]mula)\b[^.\n]{0,80}?"
    r"(?:,\s*|\s+)de\s+(?:\d{1,2}(?:º|o)?\s+de\s+(?:janeiro|fevereiro|mar[cç]o|abril|maio|junho|"
    r"julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+\d{4}|\d{1,2}/\d{1,2}/\d{4})",
    re.I,
)


def _linha_so_data(linha):
    resto = linha
    for padrao in (DATA_BR, DATA_PONTO, DATA_ISO, DATA_EXTENSO, HORA):
        resto = padrao.sub(" ", resto)
    resto = METADADO_LINHA.sub(" ", resto)
    resto = re.sub(r"\b(?:de|ate|até|a|em|às|as|e)\b", " ", resto, flags=re.I)
    return len(re.findall(r"[A-Za-zÀ-ÿ]", resto)) < 3


def escolher_data_publicacao(trecho, titulo=""):
    """
    Escolhe a data real da publicacao evitando datas de leis/atos citados no resumo.

    1. Prioriza linhas de metadado/rotulo explicito ("Publicado em", "Consulta
       Publica: ...", linhas que trazem apenas data/hora ou "de DD/MM/AAAA ate ...").
    2. Sem linha de metadado, ignora datas ligadas a citacoes normativas
       ("Lei nº ..., de DD de mes de AAAA").
    3. Por fim, tenta o titulo (tambem sem citacoes normativas).
    """
    for linha in (trecho or "").splitlines():
        limpa = " ".join(LINK_MD.sub(" ", linha).split())
        if not limpa:
            continue
        if LINHA_ROTULO_DATA.search(limpa) or _linha_so_data(limpa):
            achadas = datas_em(limpa)
            if achadas:
                return achadas[0]
    sem_normas = NORMAS_COM_DATA.sub(" ", trecho or "")
    achadas = datas_em(sem_normas)
    if achadas:
        return achadas[0]
    achadas_titulo = datas_em(NORMAS_COM_DATA.sub(" ", titulo or ""))
    return achadas_titulo[0] if achadas_titulo else None


DOCUMENTO_EXT = re.compile(r"\.(?:pdf|docx?|xlsx?|odt|zip)(?:$|\?)", re.I)
TITULO_NAVEGACAO_CURTO = re.compile(
    r"^(?:\d+|pr[oó]xim[oa]s?\b.*|«?\s*anterior\b.*|filtrar|buscar|pesquisar|voltar|topo|in[ií]cio|english|espa[ñn]ol|portugu[eê]s|"
    # Widget de compartilhamento do gov.br: aponta para a própria página, não é publicação.
    r"(?:link para )?copiar para [aá]rea de transfer[eê]ncia)$",
    re.I,
)
CABECALHO_CONTEXTO_DOC = re.compile(
    r"(?:^|\n)\s*[-•*]?\s*((?:Reuni[aã]o(?:\s+de\s+Diretoria)?(?:\s+Extraordin[aá]ria)?|"
    r"Sess[aã]o|Consulta\s+P[uú]blica|Audi[eê]ncia\s+P[uú]blica|Tomada\s+de\s+Subs[ií]dios)\s+[^\n:]{1,90})",
    re.I,
)


def _tem_rotulo_data(trecho):
    for linha in (trecho or "").splitlines():
        limpa = " ".join(LINK_MD.sub(" ", linha).split())
        if limpa and LINHA_ROTULO_DATA.search(limpa) and datas_em(limpa):
            return True
    return False


def _contextualizar_titulo_documento(texto, pos_inicio, titulo):
    """Em índices de documentos (ex.: Pautas e Atas da ANP), prefixa a reunião a rótulos curtos como 'Pauta' ou 'Ata'."""
    if re.search(r"\bn[ºo°]\s*[\d.]+", titulo, re.I):
        return titulo
    janela = texto[max(0, pos_inicio - 900):pos_inicio]
    achados = list(CABECALHO_CONTEXTO_DOC.finditer(janela))
    if not achados:
        return titulo
    contexto = " ".join(achados[-1].group(1).split())
    contexto = re.sub(r"\s*(?:[-–—]|\bde\b|\bem\b)\s*\d{1,2}/\d{1,2}/\d{2,4}\b.*$", "", contexto, flags=re.I)
    contexto = contexto.rstrip(" -–—:;,.")
    if not contexto or contexto.lower() in titulo.lower():
        return titulo
    return f"{contexto} — {titulo}"


def publicacoes_da_listagem(texto, base, inicio, fim, minimo_titulo=15, indice_documentos=False):
    """
    Publicacoes de uma listagem, com a data que as acompanha.

    A data de cada publicacao fica no trecho entre o link dela e o link da
    proxima. Em algumas listagens a data vem antes do titulo; o lado usado
    e o que deixa mais publicacoes com data, decidido pagina a pagina, dando
    prioridade a rotulos explicitos de publicacao logo apos o link.
    """
    candidatos = []
    for m in LINK_MD.finditer(texto):
        titulo, url = " ".join(m.group(1).split()), m.group(2)
        if not parece_publicacao(url, base) or TITULO_NAVEGACAO_CURTO.match(titulo):
            continue
        eh_doc = bool(DOCUMENTO_EXT.search(urlparse(url).path))
        minimo_efetivo = 3 if (eh_doc or (indice_documentos and len(titulo) >= 3)) else minimo_titulo
        if len(titulo) < minimo_efetivo:
            continue
        if eh_doc and len(titulo) < 40:
            titulo = _contextualizar_titulo_documento(texto, m.start(), titulo)
        chave = url.split("#")[0].rstrip("/").lower()
        if candidatos and candidatos[-1]["chave"] == chave:
            if len(titulo) > len(candidatos[-1]["titulo"]):
                candidatos[-1]["titulo"] = titulo
            candidatos[-1]["fim"] = m.end()
            continue
        candidatos.append({"chave": chave, "titulo": titulo, "url": url, "inicio": m.start(), "fim": m.end()})

    # Quando a listagem guarda as publicacoes abaixo do proprio caminho, como
    # o Plone faz, os links de fora dela sao navegacao e so atrapalham.
    caminho_base = urlparse(base).path.rstrip("/").lower() + "/"
    filhos = [c for c in candidatos if urlparse(c["url"]).path.lower().startswith(caminho_base)]
    if len(filhos) >= 2:
        candidatos = filhos

    for i, c in enumerate(candidatos):
        proximo = candidatos[i + 1]["inicio"] if i + 1 < len(candidatos) else min(len(texto), c["fim"] + 600)
        anterior = candidatos[i - 1]["fim"] if i else max(0, c["inicio"] - 300)
        c["depois"] = texto[c["fim"]:proximo]
        c["antes"] = texto[anterior:c["inicio"]]
        if indice_documentos:
            # Em índices de documentos, a data da próxima reunião/sessão não
            # pertence ao documento anterior: corta o trecho no cabeçalho seguinte.
            corte = CABECALHO_CONTEXTO_DOC.search(c["depois"])
            if corte:
                c["depois"] = c["depois"][:corte.start()]

    rotulo_depois = sum(1 for c in candidatos if _tem_rotulo_data(c["depois"]))
    rotulo_antes = sum(1 for c in candidatos if _tem_rotulo_data(c["antes"]))
    depois = sum(1 for c in candidatos if escolher_data_publicacao(c["depois"], c["titulo"]))
    antes = sum(1 for c in candidatos if escolher_data_publicacao(c["antes"], c["titulo"]))
    if rotulo_depois != rotulo_antes:
        lado = "depois" if rotulo_depois > rotulo_antes else "antes"
    else:
        lado = "depois" if depois >= antes else "antes"

    vistos, publicacoes = set(), []
    for c in candidatos:
        if c["chave"] in vistos:
            continue
        vistos.add(c["chave"])
        trecho_data = c["depois"] if (_tem_rotulo_data(c["depois"]) and not _tem_rotulo_data(c["antes"])) else c[lado]
        data = escolher_data_publicacao(trecho_data, c["titulo"])
        hora = HORA.search(trecho_data) if data else None
        publicacoes.append({
            "titulo": c["titulo"][:200],
            "url": c["url"],
            "data": data.isoformat() if data else "",
            "hora": (hora.group(0) if hora else ""),
            "descricao": _limpar_descricao(c["depois"])[:300],
            "na_janela": bool(data and inicio <= data <= fim),
        })
    return publicacoes


class _LeitorJetListing(HTMLParser):
    """Extrai cards de listagens Elementor + JetEngine (.jet-listing-grid__item)."""

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.cards = []
        self._prof_card = 0
        self._ignorar_tag = 0
        self._links_card = []
        self._textos_card = []
        self._href_atual = ""
        self._partes_link = []

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        classes = set((atributos.get("class") or "").split())
        if tag in ("script", "style") and self._prof_card > 0:
            self._ignorar_tag += 1
            return
        if tag == "div":
            if self._prof_card == 0 and "jet-listing-grid__item" in classes:
                self._prof_card = 1
                self._links_card = []
                self._textos_card = []
                self._href_atual = ""
                self._partes_link = []
                return
            if self._prof_card > 0:
                self._prof_card += 1
        if self._prof_card > 0 and tag == "a" and atributos.get("href"):
            href = atributos["href"].strip()
            if href and not href.lower().startswith("javascript:"):
                self._href_atual = urljoin(self.base, href)
                self._partes_link = []

    def handle_data(self, data):
        if self._prof_card <= 0 or self._ignorar_tag > 0:
            return
        if self._href_atual:
            self._partes_link.append(data)
        self._textos_card.append(data)

    def handle_endtag(self, tag):
        if self._prof_card <= 0:
            return
        if tag in ("script", "style") and self._ignorar_tag > 0:
            self._ignorar_tag -= 1
            return
        if tag == "a" and self._href_atual:
            texto = " ".join("".join(self._partes_link).split())
            self._links_card.append((self._href_atual, texto))
            self._href_atual = ""
            self._partes_link = []
        elif tag == "div":
            self._prof_card -= 1
            if self._prof_card == 0:
                texto_card = " ".join("".join(self._textos_card).split())
                self.cards.append((self._links_card, texto_card))
                self._links_card = []
                self._textos_card = []


def publicacoes_jet_listing(html_texto, base, inicio, fim):
    """Extrai publicações de cards .jet-listing-grid__item sem vazar links de rodapé."""
    leitor = _LeitorJetListing(base)
    leitor.feed(html_texto or "")
    leitor.close()
    publicacoes, vistos = [], set()
    for links, texto_card in leitor.cards:
        validos = [(u, t) for u, t in links if parece_publicacao(u, base)]
        if not validos:
            continue
        url_item = validos[0][0]
        chave = url_item.split("#")[0].rstrip("/").lower()
        if not chave or chave in vistos:
            continue
        data_item = None
        textos = []
        for u, t in validos:
            if u.split("#")[0].rstrip("/").lower() != chave or not t:
                continue
            ds = datas_em(t)
            if ds and len(t) <= 12 and data_item is None:
                data_item = ds[0]
            elif t not in textos:
                textos.append(t)
        titulo = textos[0] if textos else ""
        if not titulo:
            continue
        descricao = " ".join(textos[1:]) if len(textos) > 1 else ""
        if data_item is None:
            data_item = escolher_data_publicacao(texto_card, titulo)
        vistos.add(chave)
        publicacoes.append({
            "titulo": titulo[:200],
            "url": url_item,
            "data": data_item.isoformat() if data_item else "",
            "hora": "",
            "descricao": descricao[:300],
            "na_janela": bool(data_item and inicio <= data_item <= fim),
        })
    return publicacoes


# ---------------------------------------------------------------------------
# Feeds e JSON
# ---------------------------------------------------------------------------


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def ler_feed(corpo, inicio, fim):
    """Itens de RSS 2.0, RSS 1.0 (RDF, o do Plone) ou Atom."""
    raiz = ET.fromstring(corpo)
    if _local(raiz.tag) not in ("rss", "rdf", "feed"):
        raise ValueError(f"nao e feed: <{_local(raiz.tag)}>")
    publicacoes = []
    for no in raiz.iter():
        if _local(no.tag) not in ("item", "entry"):
            continue
        campos = {}
        for filho in no:
            nome = _local(filho.tag)
            valor = (filho.text or "").strip()
            if nome == "link" and not valor:
                if filho.get("rel", "alternate") == "alternate":
                    valor = filho.get("href", "")
            if valor and nome not in campos:
                campos[nome] = valor
        data = None
        for nome in ("pubdate", "date", "published", "issued", "updated", "modified"):
            data = data_de_campo(campos.get(nome))
            if data:
                break
        descricao = campos.get("description") or campos.get("summary") or campos.get("encoded") or campos.get("content") or ""
        descricao = " ".join(re.sub(r"<[^>]+>", " ", descricao).split())
        publicacoes.append({
            "titulo": " ".join((campos.get("title") or "").split())[:200],
            "url": campos.get("link") or no.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about", ""),
            "data": data.isoformat() if data else "",
            "descricao": descricao[:300] if len(descricao) >= 20 else "",
            "na_janela": bool(data and inicio <= data <= fim),
        })
    return publicacoes


def _hora_de_campo(valor):
    texto = str(valor or "").strip()
    if not texto or "T" not in texto or texto.startswith(("1969", "1000", "2499", "None")):
        return ""
    try:
        instante = datetime.datetime.fromisoformat(texto.replace("Z", "+00:00"))
        if instante.tzinfo:
            instante = instante.astimezone(FUSO)
        if instante.hour == 0 and instante.minute == 0 and instante.second == 0:
            return ""
        return instante.strftime("%H:%M")
    except ValueError:
        return ""


def itens_plone(dados, inicio, fim):
    publicacoes = []
    for x in dados.get("items") or []:
        if not isinstance(x, dict) or x.get("@type") in ("Image",):
            continue
        campo_data = x.get("effective") if data_de_campo(x.get("effective")) else x.get("created")
        data = data_de_campo(campo_data)
        publicacoes.append({
            "titulo": " ".join(str(x.get("title") or "").split())[:200],
            "url": x.get("@id", ""),
            "data": data.isoformat() if data else "",
            "hora": _hora_de_campo(campo_data) if data else "",
            "descricao": " ".join(str(x.get("description") or "").split())[:300],
            "na_janela": bool(data and inicio <= data <= fim),
            "tipo": x.get("@type", ""),
        })
    return publicacoes


def primeira_lista_de_objetos(dados, profundidade=0):
    """A primeira lista de dicionarios dentro de um JSON qualquer."""
    if profundidade > 4:
        return []
    if isinstance(dados, list) and dados and all(isinstance(x, dict) for x in dados[:5]):
        return dados
    if isinstance(dados, dict):
        for valor in dados.values():
            achado = primeira_lista_de_objetos(valor, profundidade + 1)
            if achado:
                return achado
    return []


def _campo(obj, *pistas):
    for chave, valor in obj.items():
        if isinstance(valor, dict) and "rendered" in valor:
            valor = valor["rendered"]
        if any(p in chave.lower() for p in pistas) and isinstance(valor, (str, int, float)) and str(valor).strip():
            return str(valor)
    return ""


def itens_json_generico(lista, inicio, fim, montar_url=None):
    publicacoes = []
    for x in lista:
        titulo = _campo(x, "title", "titulo")
        data = data_de_campo(_campo(x, "pubdate", "data", "date", "effective", "created"))
        descricao = re.sub(r"<[^>]+>", " ", _campo(x, "assunto", "description", "descricao", "ementa", "excerpt", "content", "resumo"))
        url = montar_url(x) if montar_url else _campo(x, "link", "url", "@id")
        publicacoes.append({
            "titulo": " ".join(re.sub(r"<[^>]+>", " ", titulo).split())[:200],
            "url": url,
            "data": data.isoformat() if data else "",
            "descricao": " ".join(descricao.split())[:300],
            "na_janela": bool(data and inicio <= data <= fim),
        })
    return publicacoes


# ---------------------------------------------------------------------------
# Cliente HTTP educado
# ---------------------------------------------------------------------------

DESAFIOS = (
    "just a moment", "attention required", "cf-browser-verification", "cf-chl",
    "are you a robot", "robot check", "incapsula", "request unsuccessful",
    "perfdrive", "access denied", "acesso negado", "captcha",
    "/tspd/", "bobcmn", "conexão temporariamente restrita", "conexao temporariamente restrita",
)


class Cliente:
    def __init__(self, agente=USER_AGENT):
        self.agente = agente
        # Cookies entre requisicoes, como um navegador: a paginacao da Receita
        # depende da sessao aberta na primeira pagina.
        self.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.ultimo = {}
        self.robots = {}
        self.requisicoes = 0

    def _esperar(self, host, atraso):
        anterior = self.ultimo.get(host)
        if anterior is not None:
            falta = atraso - (time.monotonic() - anterior)
            if falta > 0:
                time.sleep(falta)
        self.ultimo[host] = time.monotonic()

    def regras(self, url):
        p = urlparse(url)
        host = p.netloc.lower()
        if host not in self.robots:
            endereco = f"{p.scheme}://{p.netloc}/robots.txt"
            leitor = urllib.robotparser.RobotFileParser(endereco)
            resposta = self._baixar(endereco, respeitar_robots=False)
            if resposta["status"] is None or resposta["status"] in (500, 502, 503, 504):
                # Falha transitoria de rede ou 5xx no robots.txt: uma segunda tentativa.
                time.sleep(5)
                resposta = self._baixar(endereco, respeitar_robots=False)
            info = {"url": endereco, "status": resposta["status"], "crawl_delay": None,
                    "erro": resposta["erro"], "explicito": False}
            if resposta["status"] == 200 and "<html" not in resposta["texto"][:500].lower():
                leitor.parse(resposta["texto"].splitlines())
                info["explicito"] = True
                try:
                    info["crawl_delay"] = leitor.crawl_delay(AGENTE)
                except Exception:
                    pass
            elif resposta["status"] in (401, 403):
                leitor.disallow_all = True
                info["explicito"] = True
            elif isinstance(resposta["status"], int) and 400 <= resposta["status"] < 500:
                leitor.allow_all = True
            elif resposta["status"] == 200:
                leitor.allow_all = True  # robots.txt respondido com pagina HTML: sem regras
            else:
                leitor.disallow_all = True  # 5xx ou rede: RFC 9309 manda assumir proibido
            if resposta["status"] is None:
                info["regras"] = "inacessivel, tratado como proibido"
            else:
                info["regras"] = "proibe tudo" if leitor.disallow_all else "sem regras" if leitor.allow_all else "lidas"
            self.robots[host] = (leitor, info)
        return self.robots[host]

    def baixar(self, url, aceitar=None, extras=None):
        return self._baixar(url, aceitar=aceitar, respeitar_robots=True, extras=extras)

    def baixar_api_publica(self, url, aceitar="application/json", extras=None):
        """Consome API publica documentada (ex.: Dados Abertos do Senado) respeitando intervalo por host e timeout."""
        return self._baixar(url, aceitar=aceitar, respeitar_robots=False, extras=extras)

    def post_json(self, url, payload, extras=None):
        host = urlparse(url).netloc.lower()
        registro = {"url": url, "status": None, "erro": "", "tipo": "", "bytes": 0, "ms": 0,
                    "url_final": url, "texto": "", "corpo": b"", "bloqueio": ""}
        leitor, info = self.regras(url)
        if not leitor.can_fetch(AGENTE, url):
            registro["status"] = "robots"
            registro["erro"] = "robots.txt nao permite"
            registro["robots_explicito"] = bool(info.get("explicito"))
            return registro
        atraso = max(INTERVALO_HOST, float(info.get("crawl_delay") or 0))
        self._esperar(host, atraso)
        dados_bytes = json.dumps(payload).encode("utf-8") if not isinstance(payload, (bytes, bytearray)) else bytes(payload)
        pedido = urllib.request.Request(url, data=dados_bytes, method="POST", headers={
            "User-Agent": self.agente,
            "Accept": "application/json",
            "Content-Type": "application/json; charset=UTF-8",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            **(extras or {}),
        })
        comeco = time.monotonic()
        corpo, cabecalhos = b"", None
        try:
            with self.abridor.open(pedido, timeout=TIMEOUT) as resposta:
                corpo = resposta.read(LIMITE_BYTES + 1)
                registro["status"] = resposta.status
                registro["url_final"] = resposta.geturl()
                cabecalhos = resposta.headers
        except urllib.error.HTTPError as erro:
            registro["status"] = erro.code
            registro["erro"] = f"HTTP {erro.code}"
            cabecalhos = erro.headers
            try:
                corpo = erro.read(300_000)
            except Exception:
                corpo = b""
        except Exception as erro:
            registro["erro"] = " ".join(str(erro).split())[:200]
        registro["ms"] = int((time.monotonic() - comeco) * 1000)
        self.requisicoes += 1
        charset = None
        if cabecalhos is not None:
            registro["tipo"] = cabecalhos.get("Content-Type", "")
            codificacao = (cabecalhos.get("Content-Encoding") or "").lower()
            try:
                if "gzip" in codificacao:
                    corpo = gzip.decompress(corpo)
                elif "deflate" in codificacao:
                    corpo = zlib.decompress(corpo)
            except Exception:
                pass
            charset = cabecalhos.get_content_charset()
        registro["bytes"] = len(corpo)
        registro["corpo"] = corpo
        registro["texto"] = _decodificar(corpo, charset)
        registro["bloqueio"] = _bloqueio(registro["status"], registro["texto"])
        return registro

    def _baixar(self, url, aceitar=None, respeitar_robots=True, extras=None):
        host = urlparse(url).netloc.lower()
        registro = {"url": url, "status": None, "erro": "", "tipo": "", "bytes": 0, "ms": 0,
                    "url_final": url, "texto": "", "corpo": b"", "bloqueio": ""}
        atraso = INTERVALO_HOST
        if respeitar_robots:
            leitor, info = self.regras(url)
            if not leitor.can_fetch(AGENTE, url):
                registro["status"] = "robots"
                registro["erro"] = "robots.txt nao permite"
                registro["robots_explicito"] = bool(info.get("explicito"))
                return registro
            atraso = max(INTERVALO_HOST, float(info.get("crawl_delay") or 0))
        self._esperar(host, atraso)
        pedido = urllib.request.Request(url, headers={
            "User-Agent": self.agente,
            "Accept": aceitar or "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            **(extras or {}),
        })
        comeco = time.monotonic()
        corpo, cabecalhos = b"", None
        try:
            with self.abridor.open(pedido, timeout=TIMEOUT) as resposta:
                corpo = resposta.read(LIMITE_BYTES + 1)
                registro["status"] = resposta.status
                registro["url_final"] = resposta.geturl()
                cabecalhos = resposta.headers
        except urllib.error.HTTPError as erro:
            registro["status"] = erro.code
            registro["erro"] = f"HTTP {erro.code}"
            cabecalhos = erro.headers
            try:
                corpo = erro.read(300_000)
            except Exception:
                corpo = b""
        except Exception as erro:
            registro["erro"] = " ".join(str(erro).split())[:200]
        registro["ms"] = int((time.monotonic() - comeco) * 1000)
        self.requisicoes += 1
        if cabecalhos is not None:
            registro["tipo"] = cabecalhos.get("Content-Type", "")
            registro["tamanho_declarado"] = cabecalhos.get("Content-Range") or cabecalhos.get("Content-Length") or ""
            codificacao = (cabecalhos.get("Content-Encoding") or "").lower()
            try:
                if "gzip" in codificacao:
                    corpo = gzip.decompress(corpo)
                elif "deflate" in codificacao:
                    corpo = zlib.decompress(corpo)
            except Exception:
                pass
            charset = cabecalhos.get_content_charset()
        else:
            charset = None
        registro["bytes"] = len(corpo)
        registro["corpo"] = corpo
        registro["texto"] = _decodificar(corpo, charset)
        registro["bloqueio"] = _bloqueio(registro["status"], registro["texto"])
        return registro


def _decodificar(corpo, charset):
    if not corpo:
        return ""
    candidatos = [charset] if charset else []
    declarado = re.search(rb"""charset=["']?([\w-]+)""", corpo[:3000], re.I)
    if declarado:
        candidatos.append(declarado.group(1).decode("ascii", "ignore"))
    for nome in candidatos + ["utf-8"]:
        try:
            return corpo.decode(nome)
        except (LookupError, UnicodeDecodeError):
            continue
    return corpo.decode("latin-1", "replace")


def _bloqueio(status, texto):
    if status in (401, 403, 429):
        return f"HTTP {status}"
    trecho = texto[:60_000]
    sem_scripts = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", trecho, flags=re.I | re.S)
    visivel = re.sub(r"<[^>]+>", " ", sem_scripts)
    if len(" ".join(visivel.split())) < 3000:
        amostra = trecho.lower()
        for marca in DESAFIOS:
            if marca in amostra:
                return marca
    return ""


def enxuto(registro):
    """O registro de uma requisicao, sem o corpo."""
    return {k: v for k, v in registro.items() if k not in ("texto", "corpo")}


# ---------------------------------------------------------------------------
# Coleta de producao
# ---------------------------------------------------------------------------

LIMITE_TEXTO = 60_000
MARCAS_CONTEUDO = ('id="content-core"', 'id="content"')
BCB_BUSCA = (
    "https://www.bcb.gov.br/api/search/app/normativos/buscanormativos?"
    "querytext=ContentType:normativo%20AND%20contentSource:normativos"
    "&rowlimit={linhas}&startrow=0&sortlist=Data1OWSDATE:descending{filtro}"
)
TITULO_B3 = re.compile(r"\[(\d{2})/(\d{2})/(\d{2}) ([^\]]+)\]\((https?://[^\s)]+)\)")
PDF_B3 = re.compile(r"\[Download do Documento\]\((https?://[^\s)]+)\)")


class FalhaColeta(Exception):
    """O metodo gratuito nao funcionou; a fonte cai para o Firecrawl (ou registra falha)."""

    def __init__(self, mensagem, tipo="erro", url_fallback="", pular_firecrawl=False):
        super().__init__(mensagem)
        self.tipo = tipo
        self.url_fallback = url_fallback
        self.pular_firecrawl = pular_firecrawl


MARCAS_ERRO_ORIGEM = (
    "estamos em manutenção",
    "estamos em manutencao",
    "conteúdo restrito",
    "conteudo restrito",
    "é necessário autenticar para visualizar",
    "e necessario autenticar para visualizar",
    "require_login",
    "access denied",
    "internal server error",
    "bad gateway",
    "service unavailable",
    "the requested url was rejected",
    "conexão temporariamente restrita",
    "conexao temporariamente restrita",
)


def detectar_falha_conteudo(conteudo, publicacoes=None, url=""):
    """
    Identifica paginas de erro, bloqueio WAF/Cloudflare ou listagens dinamicas
    nao carregadas no HTML/Markdown.

    Devolve (categoria, motivo), onde categoria e '' quando o conteudo parece
    valido, 'erro_conteudo_origem' para bloqueio/manutencao/HTTP de erro ou
    'conteudo_nao_extraido' para SPA/widget vazio.
    """
    t = (conteudo or "").lower()
    if not t.strip():
        return "", ""
    for marcador in MARCAS_ERRO_ORIGEM:
        if marcador in t:
            return "erro_conteudo_origem", f"A origem retornou página de erro/manutenção ({marcador})."
    if "cloudflare" in t and any(
        m in t for m in ("errorcode_520", "origin web server", "attention required", "just a moment", "error 5", "ray id")
    ):
        return "erro_conteudo_origem", "A origem retornou página de erro/bloqueio do Cloudflare."
    sem_links = not publicacoes
    if sem_links and (
        re.search(r"resultados da pesquisa:\s*carregando", t)
        or (("pesquisar notícias" in t or "pesquisar noticias" in t) and "carregando" in t)
    ):
        return "conteudo_nao_extraido", "Listagem dinâmica não carregada no HTML (Carregando)."
    if sem_links and "nenhum item encontrado" in t:
        tem_filtro_data_url = bool(re.search(r"[?&](?:dtini|dt_inicio|datainicio|datainiciobusca|after)=", (url or "").lower()))
        if ("{{" in t and "}}" in t) or (not tem_filtro_data_url and not datas_em(conteudo)):
            return "conteudo_nao_extraido", "Listagem dinâmica não renderizada (Nenhum item encontrado)."
    return "", ""


def novo_cliente():
    agente = USER_AGENT
    if os.getenv("COLETA_CONTATO"):
        agente = agente[:-1] + f"; contato: {os.environ['COLETA_CONTATO']})"
    return Cliente(agente)


def _exigir(registro, contexto):
    if registro["status"] == "robots":
        explicito = bool(registro.get("robots_explicito"))
        raise FalhaColeta(
            f"{contexto}: o robots.txt não permite",
            tipo="robots_explicito" if explicito else "robots",
            pular_firecrawl=explicito,
        )
    if registro["bloqueio"]:
        raise FalhaColeta(f"{contexto}: bloqueio ({registro['bloqueio']})")
    if registro["status"] != 200:
        raise FalhaColeta(f"{contexto}: {registro['erro'] or 'HTTP ' + str(registro['status'])}")
    return registro


def _json(registro, contexto):
    try:
        return json.loads(registro["texto"])
    except ValueError:
        raise FalhaColeta(f"{contexto}: a resposta não é JSON ({registro['tipo'] or 'sem tipo'})") from None


def _regiao_de_conteudo(html_texto):
    """A regiao de conteudo do Plone, sem o menu e rodape do gov.br, quando existe."""
    for marca in MARCAS_CONTEUDO:
        posicao = html_texto.find(marca)
        if posicao != -1:
            fim = min(
                [
                    x
                    for x in (
                        html_texto.find('id="portal-footer', posicao),
                        html_texto.find("id='portal-footer", posicao),
                        html_texto.find("<footer", posicao),
                        html_texto.find('id="main-navigation', posicao),
                        html_texto.find("id='main-navigation", posicao),
                    )
                    if x != -1
                ]
                or [len(html_texto)]
            )
            return html_texto[posicao:fim]
    return ""


def _sem_navegacao(publicacoes):
    """
    Em listagem que mostra data, link sem data e menu: sai. Em listagem que
    nao mostra data, nada sai, porque sem data nao da para distinguir.
    """
    datadas = [p for p in publicacoes if p.get("data")]
    if len(datadas) >= 3 and len(datadas) >= len(publicacoes) / 2:
        return datadas
    return publicacoes


def _url_paginada_plone(base_url, offset):
    sep = "&" if "?" in base_url else "?"
    if "b_start:int=" in base_url:
        return re.sub(r"b_start:int=\d+", f"b_start:int={offset}", base_url)
    return f"{base_url}{sep}b_start:int={offset}"


def listagem_html(cliente, fonte, inicio, fim, max_paginas=4):
    registro = _exigir(cliente.baixar(fonte["url"]), "listagem")
    base = registro["url_final"]
    eh_indice = fonte.get("tipo_coleta") == "indice_documentos"
    regiao = _regiao_de_conteudo(registro["texto"])
    trecho = regiao if regiao else registro["texto"]
    texto = ler_html(trecho, base).texto()
    categoria, motivo = detectar_falha_conteudo(texto, url=base)
    if categoria == "erro_conteudo_origem":
        raise FalhaColeta(motivo, tipo="erro_conteudo_origem", pular_firecrawl=True)
    usou_jet_listing = False
    if "jet-listing-grid__item" in (registro["texto"] or ""):
        pubs_jet = publicacoes_jet_listing(registro["texto"], base, inicio, fim)
        if pubs_jet:
            publicacoes = pubs_jet
            usou_jet_listing = True
    if not usou_jet_listing:
        publicacoes = publicacoes_da_listagem(texto, base, inicio, fim, indice_documentos=eh_indice)
    if fonte.get("padrao_link"):
        publicacoes = [p for p in publicacoes if fonte["padrao_link"] in p["url"]]
    publicacoes = _sem_navegacao(publicacoes)
    url_baixa = (base or fonte.get("url") or "").lower()
    tem_filtro_data_url = bool(re.search(r"[?&](?:dtini|dt_inicio|datainicio|datainiciobusca|after)=", url_baixa))
    marcadores_vazio = (
        "0 documentos listados",
        "nenhum resultado foi encontrado",
        "0 resultados",
        "nenhum registro encontrado",
        "nenhum item encontrado",
    )
    if not publicacoes and tem_filtro_data_url and any(m in texto.lower() for m in marcadores_vazio):
        return {"publicacoes": [], "listadas": 0, "texto": texto, "vazio_legitimo": True}
    categoria, motivo = detectar_falha_conteudo(texto, publicacoes, url=base)
    if categoria:
        raise FalhaColeta(motivo, tipo=categoria, pular_firecrawl=(categoria == "erro_conteudo_origem"))

    # Paginacao Plone (?b_start:int=30): segue enquanto toda a pagina atual
    # ainda estiver dentro/apos 'inicio' e houver link de proxima pagina.
    textos = [texto]
    tem_paginacao_plone = "b_start:int=" in registro["texto"]
    passo = len(publicacoes) if len(publicacoes) >= 10 else 30
    vistos = {p["url"].split("#")[0].rstrip("/").lower() for p in publicacoes}
    limite_paginacao = False
    for pagina in range(1, max_paginas):
        datas = [p["data"] for p in publicacoes if p.get("data")]
        if not tem_paginacao_plone or len(publicacoes) < 10 or not datas or min(datas) < inicio.isoformat():
            break
        url_pag = _url_paginada_plone(base, pagina * passo)
        reg_pag = cliente.baixar(url_pag)
        if reg_pag["status"] != 200 or reg_pag["bloqueio"]:
            limite_paginacao = True
            break
        trecho_pag = _regiao_de_conteudo(reg_pag["texto"]) or reg_pag["texto"]
        texto_pag = ler_html(trecho_pag, base).texto()
        novas = publicacoes_da_listagem(texto_pag, base, inicio, fim, indice_documentos=eh_indice)
        if fonte.get("padrao_link"):
            novas = [p for p in novas if fonte["padrao_link"] in p["url"]]
        novas = _sem_navegacao(novas)
        adicionadas = 0
        for p in novas:
            chave = p["url"].split("#")[0].rstrip("/").lower()
            if chave not in vistos:
                vistos.add(chave)
                publicacoes.append(p)
                adicionadas += 1
        if not adicionadas:
            break
        textos.append(texto_pag)
    else:
        datas_fim = [p["data"] for p in publicacoes if p.get("data")]
        if datas_fim and min(datas_fim) >= inicio.isoformat():
            limite_paginacao = True

    datas_finais = [p["data"] for p in publicacoes if p.get("data")]
    sem_proxima = not tem_paginacao_plone and len(publicacoes) >= 10 and bool(datas_finais) and min(datas_finais) >= inicio.isoformat()
    paginacao_incompleta = bool(limite_paginacao or sem_proxima)
    saida = {
        "publicacoes": publicacoes,
        "listadas": len(publicacoes),
        "texto": "\n\n".join(textos),
        "paginacao_incompleta": paginacao_incompleta,
    }
    if usou_jet_listing:
        saida["jet_listing"] = True
    if paginacao_incompleta:
        saida["aviso"] = f"Paginação HTML potencialmente incompleta ({len(publicacoes)} item(ns) ainda dentro da janela)."
    return saida


def _caminho_volto(url):
    p = urlparse(url)
    partes = [x for x in p.path.split("/") if x]
    if len(partes) < 2:
        raise FalhaColeta(f"API do Volto: caminho inválido em {url}")
    return p.scheme, p.netloc, partes[0], "/".join(partes[1:])


def api_volto(cliente, fonte, inicio, fim, b_size=30, max_paginas=5):
    scheme, netloc, site, caminho = _caminho_volto(fonte["url"])

    def montar_url_busca(s, n, st, cam, offset=0):
        extra = f"&b_start={offset}" if offset > 0 else ""
        return (
            f"{s}://{n}/{st}/++api++/{cam}/@search?portal_type=News%20Item"
            f"&sort_on=effective&sort_order=descending&b_size={b_size}{extra}"
            "&metadata_fields=effective&metadata_fields=created&metadata_fields=Description"
        )

    url_busca = montar_url_busca(scheme, netloc, site, caminho, 0)
    primeiro = cliente.baixar(url_busca, aceitar="application/json")
    if primeiro["status"] == 404:
        # Segue eventual redirecionamento da listagem publica (ex.: /noticias -> /central-de-conteudos/noticias).
        redirecionado = cliente.baixar(fonte["url"])
        if redirecionado["status"] == 200 and redirecionado["url_final"] != fonte["url"]:
            scheme, netloc, site, caminho = _caminho_volto(redirecionado["url_final"])
            url_busca = montar_url_busca(scheme, netloc, site, caminho, 0)
            primeiro = cliente.baixar(url_busca, aceitar="application/json")

    dados = _json(_exigir(primeiro, "API do Volto"), "API do Volto")
    publicacoes = []
    vistos = set()
    paginacao_incompleta = False
    datas = []
    for pagina in range(max_paginas):
        if pagina > 0:
            url_pag = montar_url_busca(scheme, netloc, site, caminho, pagina * b_size)
            reg_pag = cliente.baixar(url_pag, aceitar="application/json")
            if reg_pag["status"] != 200 or reg_pag["bloqueio"]:
                paginacao_incompleta = True
                break
            dados = _json(reg_pag, "API do Volto")
        lote = itens_plone(dados, inicio, fim)
        novos = 0
        for pub in lote:
            pub["url"] = pub["url"].replace("/++api++", "")
            chave = pub["url"].rstrip("/").lower()
            if chave and chave not in vistos:
                vistos.add(chave)
                publicacoes.append(pub)
                novos += 1
        datas = [p["data"] for p in lote if p.get("data")]
        total_disp = dados.get("items_total")
        if (
            len(lote) < b_size
            or novos == 0
            or not datas
            or min(datas) < inicio.isoformat()
            or (isinstance(total_disp, int) and (pagina + 1) * b_size >= total_disp)
        ):
            break
    else:
        if datas and min(datas) >= inicio.isoformat():
            paginacao_incompleta = True

    texto = "\n".join(f"{p['data']} | {p['titulo']} | {p['url']} | {p['descricao']}" for p in publicacoes)
    saida = {"publicacoes": publicacoes, "listadas": len(publicacoes), "texto": texto, "paginacao_incompleta": paginacao_incompleta}
    if paginacao_incompleta:
        saida["aviso"] = f"Limite de {max_paginas} páginas atingido na API do Volto ({len(publicacoes)} item(ns))."
    return saida


def _url_bcb(item):
    tipo = _campo(item, "tipodonormativo", "tipo")
    numero = _campo(item, "numeroowsnmbr", "numero")
    if tipo and numero:
        return f"https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?tipo={tipo}&numero={numero.split('.')[0]}"
    return _campo(item, "link", "url", "path")


def api_bcb(cliente, fonte, inicio, fim, max_paginas=5):
    filtro = f"&refinementfilters=Data:range(datetime({inicio.isoformat()}),datetime({(fim + datetime.timedelta(days=1)).isoformat()}))"
    publicacoes, vistos = [], set()
    paginacao_incompleta = False
    datas = []
    for pagina in range(max_paginas):
        url_busca = BCB_BUSCA.format(linhas=100, filtro=filtro)
        if pagina > 0:
            url_busca = url_busca.replace("&startrow=0", f"&startrow={pagina * 100}")
        dados = _json(_exigir(cliente.baixar(url_busca, aceitar="application/json"), "API do BC"), "API do BC")
        lote = itens_json_generico(primeira_lista_de_objetos(dados), inicio, fim, montar_url=_url_bcb)
        novos = 0
        for pub in lote:
            chave = (pub.get("url") or pub.get("titulo") or "").lower()
            if chave not in vistos:
                vistos.add(chave)
                publicacoes.append(pub)
                novos += 1
        total_rows = dados.get("TotalRows") if isinstance(dados, dict) else None
        datas = [p["data"] for p in lote if p.get("data")]
        if (
            len(lote) < 100
            or novos == 0
            or not datas
            or min(datas) < inicio.isoformat()
            or (isinstance(total_rows, int) and (pagina + 1) * 100 >= total_rows)
        ):
            break
    else:
        if datas and min(datas) >= inicio.isoformat():
            paginacao_incompleta = True

    listadas = len(publicacoes)
    if not publicacoes:
        # Janela sem normativo acontece; confere se a API continua respondendo.
        ultimos = _json(_exigir(cliente.baixar(BCB_BUSCA.format(linhas=5, filtro=""), aceitar="application/json"), "API do BC"), "API do BC")
        listadas = len(primeira_lista_de_objetos(ultimos))
    texto = "\n".join(f"{p['data']} | {p['titulo']} | {p['url']} | {p['descricao']}" for p in publicacoes)
    saida = {"publicacoes": publicacoes, "listadas": listadas, "texto": texto, "paginacao_incompleta": paginacao_incompleta}
    if paginacao_incompleta:
        saida["aviso"] = f"Limite de {max_paginas} páginas atingido na API do BC ({len(publicacoes)} item(ns))."
    return saida


_ABREV_EMENTA_FIM = re.compile(r"(?:\b(?:art|arts|inc|par|al|n|nr|pag|p|fls|sec|ltda|cia)|[A-ZÁÉÍÓÚÂÊÔÃÕÇ])\.$", re.I)


def _cortar_ementa(texto, limite=400):
    limpo = " ".join(str(texto or "").split())
    if len(limpo) <= limite:
        return limpo
    pos = limpo.rfind(". ", 0, limite)
    while pos > limite // 2:
        if not _ABREV_EMENTA_FIM.search(limpo[: pos + 1]):
            return limpo[: pos + 1] + " [...]"
        pos = limpo.rfind(". ", 0, pos)
    corte = limpo.rfind(" ", 0, limite)
    return limpo[: corte if corte > 0 else limite].rstrip(" ,;:-(") + " [...]"


def ler_linhas_receita(html_texto, url_padrao=""):
    """Uma publicacao por linha da tabela de resultados do SIJUT.

    O SIJUT já alterou os atributos CSS das linhas. Identifique a estrutura
    pelo conteúdo da linha e pelo identificador do ato, não pela classe
    visual ``linhaResultados``.
    """
    publicacoes = []
    for linha_bruta in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", html_texto or "", re.S | re.I):
        linha = re.sub(r"<!--.*?-->", "", linha_bruta, flags=re.S)
        celulas = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
                   for c in re.findall(r"<td[^>]*>(.*?)</td>", linha, re.S | re.I)]
        if len(celulas) < 4:
            continue
        ato = (
            re.search(r"consulta/externa/(\d+)", linha, re.I)
            or re.search(r"[?&]idAto=(\d+)", html.unescape(linha), re.I)
            or re.search(r"\bidAto=(\d+)", html.unescape(linha), re.I)
            or re.search(r"""data-(?:id|ato)\s*=\s*["']?(\d{4,})""", linha, re.I)
            or re.search(r"""\b(?:visualizar|abrir|exibir|consultar)\w*\(\s*["']?(\d{4,})""", linha, re.I)
        )
        datas = datas_em(celulas[3])
        if not ato and not (url_padrao and datas and celulas[0] and celulas[1] and sem_acento(celulas[0]).lower() not in ("tipo", "tipo do ato")):
            continue
        tipo, numero, orgao = celulas[0], celulas[1], celulas[2]
        url = (
            f"https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/{ato.group(1)}"
            if ato
            else url_padrao
        )
        publicacoes.append({
            "titulo": " ".join(f"{tipo} {orgao} nº {numero}".split()),
            "url": url,
            "data": datas[0].isoformat() if datas else "",
            "descricao": _cortar_ementa(celulas[4] if len(celulas) > 4 else "", 400),
            "orgao": orgao,
        })
    return publicacoes


def _raizes_orgao(orgao):
    """
    Extrai as siglas-raiz de um campo de orgao da Receita.

    - 'ALF/BSB' ou 'Disit/SRRF08' (sem espacos) e unidade subordinada -> ['ALF'] / ['Disit'].
    - 'RFB / CGIBS' ou 'PGFN / RFB' (separados por ' / ') sao coautores -> ['RFB', 'CGIBS'].
    - 'RFB/PGFN' continua tendo 'RFB' na primeira posicao -> ['RFB'].
    """
    partes = [p.strip() for p in str(orgao or "").split(" / ") if p.strip()]
    return [p.split("/")[0].strip() for p in partes if p.split("/")[0].strip()]


def filtrar_por_orgao(publicacoes, orgaos):
    """
    So os atos dos orgaos da lista vao ao Gemini. Na Receita, a lista traz os
    orgaos centrais (Cosit, Corat, Sutri...); os atos de alfandegas,
    delegacias, inspetorias e superintendencias regionais (ALF/BSB, DRF/SOR,
    IRF/SLS, SRRF08) ficam de fora. Em 30/09 eram 39 dos 52 atos da janela.

    O orgao vale pela parte antes da barra: 'ALF/BSB' e a alfandega de
    Brasilia, 'RFB/PGFN' ou 'PGFN / RFB' e ato conjunto da RFB. Ato sem orgao
    informado continua indo, porque nao da para saber de onde e.

    Nada some: o ato excluido fica na coleta com 'enviar' falso e o motivo,
    e vai assim para o dossier guardado. Devolve a contagem por orgao.
    """
    aceitos = {sem_acento(o).strip().lower() for o in orgaos if str(o).strip()}
    excluidos = Counter()
    for publicacao in publicacoes:
        orgao = (publicacao.get("orgao") or "").strip()
        raizes = _raizes_orgao(orgao)
        if not publicacao.get("enviar") or not raizes or any(sem_acento(r).lower() in aceitos for r in raizes):
            continue
        publicacao["enviar"] = False
        publicacao["excluida_pelo_filtro"] = f"Órgão {orgao} fora da lista de órgãos da fonte."
        excluidos[raizes[0]] += 1
    return dict(excluidos.most_common())


RECEITA_API_URL = "https://normas.receita.fazenda.gov.br/api/indexacao/ato/pesquisar"


def _payload_receita(inicio=None, fim=None, pagina=1, quantidade=100):
    return {
        "tipoPesquisa": "formulario" if (inicio or fim) else "atosDia",
        "termo": "",
        "tipoData": "dataPublicacao",
        "dataInicio": inicio.strftime("%d/%m/%Y") if inicio else "",
        "dataFim": fim.strftime("%d/%m/%Y") if fim else "",
        "anoAto": "",
        "numeroAto": "",
        "apenasAtosVigentes": False,
        "apenasAtosInternos": False,
        "publicado": True,
        "internet": True,
        "orgaosSelecionados": "",
        "tiposAtosSelecionados": "",
        "refino": {"tipoAtoFacet": "", "siglaOrgaoFacet": "", "anoAtoFacet": "", "idTipoAtoFacet": ""},
        "ordenacaoColuna": "publicacao",
        "ordenacaoDirecao": "desc",
        "paginacaoPaginaAtual": pagina,
        "paginacaoQuantidadePorPagina": quantidade,
        "skipAggregations": True,
    }


def _converter_ato_api_receita(ato):
    if not isinstance(ato, dict):
        return None
    id_ato = ato.get("idAto")
    tipo_obj = ato.get("tipoAto") if isinstance(ato.get("tipoAto"), dict) else {}
    tipo = " ".join(str(tipo_obj.get("nomeTipoAto") or "").split())
    numero = " ".join(str(ato.get("numeroAto") or "").split())
    orgaos_lista = [
        " ".join(str(o.get("siglaOrgao") or "").split())
        for o in (ato.get("orgaos") or [])
        if isinstance(o, dict) and str(o.get("siglaOrgao") or "").strip()
    ]
    orgao = " / ".join(orgaos_lista)
    datas = datas_em(str(ato.get("dataPublicacao") or ato.get("dataAto") or ""))
    url = str(ato.get("urlVisualizacao") or "").strip()
    if not url and id_ato:
        url = f"https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/{id_ato}"
    ementa = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(ato.get("ementa") or ""))).split())
    partes_titulo = [x for x in (tipo, orgao) if x]
    prefixo = " ".join(partes_titulo) or "Ato Normativo"
    titulo = f"{prefixo} nº {numero}" if numero else prefixo
    return {
        "titulo": " ".join(titulo.split())[:200],
        "url": url,
        "data": datas[0].isoformat() if datas else "",
        "descricao": _cortar_ementa(ementa, 400),
        "orgao": orgao,
    }


def _chave_url_receita(url):
    """Normaliza URL da Receita preservando hash-route '#/consulta/externa/{id}'."""
    return str(url or "").strip().lower().rstrip("/")


def _chave_titulo_receita(titulo):
    return " ".join(sem_acento(titulo).lower().split())[:80]


def api_receita(cliente, fonte, inicio, fim, paginas=6, por_pagina=100, margem_dias=4, contexto_receita=None):
    """Consulta a API pública oficial do portal Normas da Receita Federal."""
    p = urlparse(fonte.get("url") or RECEITA_API_URL)
    origem = f"{p.scheme or 'https'}://{p.netloc}" if p.netloc else "https://normas.receita.fazenda.gov.br"
    if origem.startswith("http://normas.receita.fazenda.gov.br"):
        origem = "https://normas.receita.fazenda.gov.br"
    url_api = f"{origem}/api/indexacao/ato/pesquisar"
    cabecalhos = {"Origin": origem, "Referer": f"{origem}/pesquisa"}

    vistos_brutos = contexto_receita.get("vistos") if isinstance(contexto_receita, dict) else None
    hist_urls = set()
    hist_titulos = set()
    if isinstance(vistos_brutos, dict):
        for chave in vistos_brutos.get("urls") or ():
            ch = _chave_url_receita(chave)
            if ch:
                hist_urls.add(ch)
        for chave in vistos_brutos.get("titulos") or ():
            ch = _chave_titulo_receita(chave)
            if ch:
                hist_titulos.add(ch)
    elif isinstance(vistos_brutos, (list, set, tuple)):
        for chave in vistos_brutos:
            s = str(chave or "").strip()
            if not s:
                continue
            if s.lower().startswith(("http://", "https://")):
                hist_urls.add(_chave_url_receita(s))
            else:
                hist_titulos.add(_chave_titulo_receita(s))
    tem_historico_vistos = bool(hist_urls or hist_titulos)
    consulta_inicio = inicio - datetime.timedelta(days=margem_dias) if tem_historico_vistos else inicio

    publicacoes, textos, vistos = [], [], set()
    aviso = ""
    paginacao_incompleta = False
    for pagina in range(1, paginas + 1):
        corpo = _payload_receita(consulta_inicio, fim, pagina=pagina, quantidade=por_pagina)
        registro = _exigir(cliente.post_json(url_api, corpo, extras=cabecalhos), "API da Receita")
        dados = _json(registro, "API da Receita")
        if not isinstance(dados, dict) or not isinstance(dados.get("atos"), list):
            raise FalhaColeta("API da Receita: resposta sem lista 'atos'")
        lote = dados["atos"]
        novos = 0
        for bruto in lote:
            convertido = _converter_ato_api_receita(bruto)
            if not convertido:
                continue
            chave = _chave_url_receita(convertido["url"]) or f"{convertido['titulo']}|{convertido['data']}"
            if chave in vistos:
                continue
            vistos.add(chave)
            if tem_historico_vistos and convertido.get("data"):
                try:
                    dt_ato = datetime.date.fromisoformat(convertido["data"][:10])
                except ValueError:
                    dt_ato = None
                if (
                    dt_ato is not None
                    and dt_ato < inicio
                    and 0 <= (fim - dt_ato).days <= margem_dias
                    and _chave_url_receita(convertido["url"]) not in hist_urls
                    and _chave_titulo_receita(convertido["titulo"]) not in hist_titulos
                ):
                    convertido["elegivel_atrasada"] = True
                    convertido["motivo_elegibilidade"] = "indexacao_tardia_receita"
            publicacoes.append(convertido)
            textos.append(f"{convertido['data']} | {convertido['titulo']} | {convertido['url']} | {convertido['descricao']}")
            novos += 1
        qtd_paginas = dados.get("quantidadePaginas")
        datas = [x["data"] for x in publicacoes if x.get("data")]
        if (
            not lote
            or novos == 0
            or len(lote) < por_pagina
            or (isinstance(qtd_paginas, int) and pagina >= qtd_paginas)
            or (datas and min(datas) < consulta_inicio.isoformat())
        ):
            break
    else:
        aviso = f"Limite de {paginas} páginas atingido na API da Receita ({len(publicacoes)} atos coletados)."
        paginacao_incompleta = True

    listadas = len(publicacoes)
    if not publicacoes:
        # Janela sem ato publicado: verifica se o indice da API responde (evita
        # falso positivo de 'zero publicacoes listadas' em manhas sem edicao).
        sonda = dict(_payload_receita(None, None, pagina=1, quantidade=5), tipoPesquisa="formulario")
        reg_sonda = _exigir(cliente.post_json(url_api, sonda, extras=cabecalhos), "API da Receita")
        dados_sonda = _json(reg_sonda, "API da Receita")
        atos_sonda = dados_sonda.get("atos") if isinstance(dados_sonda, dict) else None
        if isinstance(atos_sonda, list):
            listadas = len(atos_sonda)

    return {
        "publicacoes": publicacoes,
        "listadas": listadas,
        "texto": "\n".join(textos),
        "aviso": aviso,
        "paginacao_incompleta": paginacao_incompleta,
    }


def tabela_receita(cliente, fonte, inicio, fim, paginas=6, contexto_receita=None):
    """
    Coleta normas da Receita Federal:
    - usa a API JSON oficial do portal Angular ('/api/indexacao/ato/pesquisar')
      quando configurada para '/pesquisa' (ou quando 'consulta.action' já migrou
      para o SPA Angular sem tabela HTML);
    - preserva compatibilidade com tabelas HTML legadas ('consulta.action') em
      fixtures/mocks de teste.
    """
    url_cfg = fonte.get("url") or ""
    suporta_post = hasattr(cliente, "post_json")
    if suporta_post and "consulta.action" not in url_cfg:
        return api_receita(cliente, fonte, inicio, fim, paginas=paginas, contexto_receita=contexto_receita)

    publicacoes, textos, aviso = [], [], ""
    filtro = f"&dt_inicio={inicio.strftime('%d/%m/%Y')}&dt_fim={fim.strftime('%d/%m/%Y')}".replace("/", "%2F")
    base = url_cfg if "dt_inicio=" in url_cfg else url_cfg + filtro
    for pagina in range(1, paginas + 1):
        url = re.sub(r"([?&])p=\d+", rf"\g<1>p={pagina}", base)
        registro = _exigir(cliente.baixar(url), "tabela da Receita")
        linhas = ler_linhas_receita(registro["texto"], url_padrao=url)
        if pagina == 1 and not linhas and suporta_post and "<table" not in (registro["texto"] or "").lower():
            return api_receita(cliente, fonte, inicio, fim, paginas=paginas, contexto_receita=contexto_receita)
        if pagina == 2 and not linhas and len(publicacoes) >= 100:
            aviso = f"A página 1 trouxe {len(publicacoes)} atos e a página 2 veio vazia: pode haver atos da janela fora da coleta."
        publicacoes.extend(linhas)
        textos.extend(f"{p['data']} | {p['titulo']} | {p['url']} | {p['descricao']}" for p in linhas)
        datas = [p["data"] for p in linhas if p["data"]]
        if not linhas or not datas or min(datas) < inicio.isoformat() or url == url_cfg and "p=" not in url:
            break
    return {"publicacoes": publicacoes, "listadas": len(publicacoes), "texto": "\n".join(textos), "aviso": aviso}


def ler_oficios_b3(texto):
    """Cada oficio e um titulo 'dd/mm/aa codigo titulo', uma chamada e o PDF."""
    achados = list(TITULO_B3.finditer(texto))
    publicacoes = []
    for posicao, achado in enumerate(achados):
        dia, mes, ano, titulo, ancora = achado.groups()
        fim_trecho = achados[posicao + 1].start() if posicao + 1 < len(achados) else len(texto)
        trecho = texto[achado.end():fim_trecho]
        pdf = PDF_B3.search(trecho)
        try:
            data = datetime.date(2000 + int(ano), int(mes), int(dia)).isoformat()
        except ValueError:
            data = ""
        publicacoes.append({
            "titulo": " ".join(titulo.split()),
            "url": pdf.group(1) if pdf else ancora,
            "data": data,
            "descricao": " ".join(LINK_MD.sub(" ", trecho).split())[:400],
        })
    return publicacoes


def listagem_b3(cliente, fonte, inicio, fim):
    registro = _exigir(cliente.baixar(fonte["url"]), "listagem da B3")
    texto = ler_html(registro["texto"], registro["url_final"]).texto()
    publicacoes = ler_oficios_b3(texto)
    return {"publicacoes": publicacoes, "listadas": len(publicacoes), "texto": texto}


def pagina_do_ano(cliente, fonte, inicio, fim):
    """
    As consultas e as pautas da ANP ficam em abas por ano, cada uma carregada
    de uma pagina propria (.../2026). Le a do ano da janela.
    """
    publicacoes, textos, achou_pagina = [], [], False
    for ano in sorted({inicio.year, fim.year}):
        url = f"{fonte['url'].rstrip('/')}/{ano}"
        registro = cliente.baixar(url)
        if registro["status"] == 404:
            continue
        try:
            _exigir(registro, f"página de {ano}")
        except FalhaColeta as erro:
            erro.url_fallback = url
            raise
        achou_pagina = True
        base = registro["url_final"].rstrip("/")
        eh_indice = fonte.get("tipo_coleta") == "indice_documentos"
        trecho = _regiao_de_conteudo(registro["texto"]) or registro["texto"]
        texto = ler_html(trecho, base).texto()
        categoria, motivo = detectar_falha_conteudo(texto, url=base)
        if categoria == "erro_conteudo_origem":
            raise FalhaColeta(motivo, tipo=categoria, url_fallback=url, pular_firecrawl=True)
        textos.append(texto)
        encontradas = [
            p for p in publicacoes_da_listagem(texto, base, inicio, fim, indice_documentos=eh_indice)
            if urlparse(p["url"]).path.rstrip("/").lower().startswith(urlparse(base).path.lower() + "/")
        ]
        categoria, motivo = detectar_falha_conteudo(texto, encontradas, url=base)
        if categoria:
            raise FalhaColeta(motivo, tipo=categoria, url_fallback=url)
        publicacoes.extend(encontradas)
    if not achou_pagina:
        raise FalhaColeta("nenhuma página de ano encontrada", url_fallback=f"{fonte['url'].rstrip('/')}/{fim.year}")
    return {"publicacoes": publicacoes, "listadas": len(publicacoes), "texto": "\n\n".join(textos)}


def wordpress(cliente, fonte, inicio, fim, per_page=50, max_paginas=5):
    """A listagem da fonte mais as postagens do endpoint WordPress configurado na janela."""
    listagem = listagem_html(cliente, fonte, inicio, fim)
    p = urlparse(fonte["url"])
    wp_api_url = (fonte.get("wp_api_url") or "").strip()
    if wp_api_url:
        endpoint, _, query_fixa = wp_api_url.partition("?")
        filtro_extra = f"&{query_fixa}" if query_fixa else ""
    elif listagem.get("jet_listing"):
        endpoint = ""
        filtro_extra = ""
    else:
        endpoint = f"{p.scheme}://{p.netloc}/wp-json/wp/v2/posts"
        filtro_extra = ""

    postagens = []
    paginacao_incompleta = False
    datas = []
    if endpoint:
        for pagina in range(1, max_paginas + 1):
            extra = f"&page={pagina}" if pagina > 1 else ""
            api = (
                f"{endpoint}?per_page={per_page}{extra}{filtro_extra}"
                f"&_fields=date,link,title,excerpt&after={inicio.isoformat()}T00:00:00"
            )
            reg = cliente.baixar(api, aceitar="application/json")
            if pagina > 1 and reg["status"] in (400, 404):
                break
            dados = _json(_exigir(reg, "API do WordPress"), "API do WordPress")
            lote = itens_json_generico(dados if isinstance(dados, list) else [], inicio, fim)
            postagens.extend(lote)
            datas = [x["data"] for x in lote if x.get("data")]
            if len(lote) < per_page or not datas or min(datas) < inicio.isoformat():
                break
        else:
            if datas and min(datas) >= inicio.isoformat():
                paginacao_incompleta = True

    combinadas, por_chave = [], {}
    for origem_lista, lista in (("html", listagem["publicacoes"]), ("api", postagens)):
        for item in lista:
            chave = (item.get("url") or "").split("#")[0].rstrip("/").lower() or item.get("titulo", "").lower()
            if not chave:
                continue
            if chave not in por_chave:
                copia = dict(item)
                por_chave[chave] = copia
                combinadas.append(copia)
                continue
            existente = por_chave[chave]
            if not existente.get("descricao") and item.get("descricao"):
                existente["descricao"] = item["descricao"]
            if not existente.get("hora") and item.get("hora"):
                existente["hora"] = item["hora"]
            if origem_lista == "api" and not existente.get("na_janela") and item.get("na_janela"):
                data_api = data_de_campo(item.get("data"))
                data_html = data_de_campo(existente.get("data"))
                if data_api and (not data_html or abs((data_api - data_html).days) <= 30):
                    existente["data"] = data_api.isoformat()
                    existente["na_janela"] = True
    return {
        "publicacoes": combinadas,
        "listadas": len(combinadas),
        "texto": listagem["texto"],
        "paginacao_incompleta": paginacao_incompleta,
    }


TITULO_UTILITARIO = re.compile(r"^(link para )?(copiar|compartilh|imprimir|ir para|voltar|acessibilidade)", re.I)


def _normalizar(publicacao):
    limpo = {k: " ".join(html.unescape(str(publicacao.get(k) or "")).split())
             for k in ("titulo", "url", "data", "hora", "descricao")}
    limpo["url"] = limpo["url"].replace(" ", "%20")
    limpo["descricao"] = limpar_resumo(limpo["descricao"])
    if publicacao.get("orgao"):
        limpo["orgao"] = " ".join(str(publicacao["orgao"]).split())
    for campo in ("disponibilizado_em", "recebido_em", "estado_historico_anterior", "motivo_elegibilidade"):
        if publicacao.get(campo):
            limpo[campo] = str(publicacao[campo]).strip()
    for flag in ("elegivel_atrasada", "suprimida_ja_publicada", "newsletter_atrasada"):
        if publicacao.get(flag):
            limpo[flag] = True
    return limpo


def marcar_envio(publicacoes, inicio, fim, futuras=False):
    """
    O que vai ao Gemini: o que cai na janela, o que foi liberado tardiamente
    em newsletter elegivel ou o que nao tem data. Itens de newsletter ja
    publicados em edicao anterior ('suprimida_ja_publicada') nao sao reenviados.
    """
    for publicacao in publicacoes:
        data = publicacao.get("data") or ""
        publicacao["na_janela"] = bool(data) and inicio.isoformat() <= data[:10] <= fim.isoformat()
        if publicacao.get("suprimida_ja_publicada"):
            publicacao["enviar"] = False
        else:
            publicacao["enviar"] = (
                publicacao["na_janela"]
                or bool(publicacao.get("elegivel_atrasada"))
                or not data
                or (futuras and data[:10] > fim.isoformat())
            )
    return publicacoes


IRIB_WP_POSTS_URL = "https://www.irib.org.br/wp-json/wp/v2/posts"
_HOSTS_RECONCILIAR_IRIB = (
    "list-manage.com",
    "mailchi.mp",
    "checkpoint.com",
    "tinyurl.com",
    "irib.org.br",
)
_URLS_IGNORAR_IRIB = (
    "campaign-archive.com",
    "list-manage.com/unsubscribe",
    "list-manage.com/profile",
    "list-manage.com/about",
    "eepurl.com",
    "mailchi.mp",
    "mailto:",
) + DOMINIOS_RUIDO
_STOPWORDS_IRIB = {
    "a", "as", "o", "os", "de", "da", "do", "das", "dos", "e", "em", "na", "no",
    "nas", "nos", "para", "por", "com", "sem", "sobre", "que", "se", "ao", "aos",
    "um", "uma", "n", "pelo", "pela", "pelos", "pelas", "entre", "ate", "ja",
    "esta", "sao", "foi", "ser", "seu", "sua", "mais", "como", "irib",
}
_ROTULOS_CTA_IRIB = ("saiba mais", "leia a integra", "veja a integra", "acesse o boletim")
_SECOES_CABECALHO_IRIB = {
    "artigos", "jurisprudencia", "irib responde", "noticias", "boletim kollgen",
}


def _url_artigo_irib_valida(href):
    """Filtra links estruturais/utilitários do Mailchimp e a home vazia do IRIB."""
    u = html.unescape(str(href or "")).strip()
    if not u.lower().startswith(("http://", "https://")):
        return ""
    low = u.lower()
    if any(s in low for s in _URLS_IGNORAR_IRIB):
        return ""
    p = urlparse(u)
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "irib.org.br" and not p.path.strip("/") and not p.query:
        return ""
    return _canonicalizar_url_feed(u)


class _ParserEmailIRIB(HTMLParser):
    """Agrupa células mcnTextContent/mcnButtonContent por tabela de bloco do Mailchimp."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocos = []
        self._bloco_stack = []
        self._cell = None
        self._cell_depth = 0
        self._in_bold = 0
        self._href = None
        self._a_text = []
        self._a_has_img = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = ad.get("class", "")
        if t == "table" and ("mcnTextBlock" in cls or "mcnButtonBlock" in cls):
            bloco = {
                "tipo": "button" if "mcnButtonBlock" in cls else "text",
                "celulas": [],
                "depth": 1,
            }
            self._bloco_stack.append(bloco)
            return
        if self._bloco_stack and t == "table":
            self._bloco_stack[-1]["depth"] += 1

        if t == "td" and ("mcnTextContent" in cls or "mcnButtonContent" in cls):
            self._cell = {
                "tipo": "button" if "mcnButtonContent" in cls else "text",
                "linhas": [],
                "cur_linha": [],
                "cur_bold": [],
                "titulo_bold": "",
                "titulo_bloqueado": False,
                "links": [],
            }
            self._cell_depth = 1
            return
        if self._cell is not None:
            if t == "td":
                self._cell_depth += 1
            elif t in ("strong", "b", "h1", "h2", "h3", "h4"):
                self._in_bold += 1
            elif t == "a":
                self._href = ad.get("href", "")
                self._a_text = []
                self._a_has_img = False
            elif t == "img" and self._href is not None:
                self._a_has_img = True
            elif t in ("br", "p", "div", "li", "tr"):
                self._flush_line()

    def _flush_line(self):
        if self._cell is None:
            return
        txt = " ".join("".join(self._cell["cur_linha"]).split())
        btxt = " ".join("".join(self._cell["cur_bold"]).split())
        if txt:
            if not self._cell["titulo_bold"] and not self._cell["titulo_bloqueado"]:
                if btxt and txt.startswith(btxt[:15]) and len(btxt) >= max(8, int(len(txt) * 0.7)):
                    self._cell["titulo_bold"] = btxt
                else:
                    self._cell["titulo_bloqueado"] = True
            self._cell["linhas"].append(txt)
        self._cell["cur_linha"] = []
        self._cell["cur_bold"] = []

    def handle_data(self, data):
        if self._cell is None:
            return
        self._cell["cur_linha"].append(data)
        if self._in_bold > 0:
            self._cell["cur_bold"].append(data)
        if self._href is not None:
            self._a_text.append(data)

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._cell is not None:
            if t in ("strong", "b", "h1", "h2", "h3", "h4") and self._in_bold > 0:
                self._in_bold -= 1
            elif t == "a" and self._href is not None:
                u = _url_artigo_irib_valida(self._href)
                atxt = " ".join("".join(self._a_text).split())
                if u:
                    self._cell["links"].append({"url": u, "texto": atxt, "img": self._a_has_img})
                self._href = None
                self._a_text = []
                self._a_has_img = False
            elif t in ("p", "div", "li", "tr"):
                self._flush_line()
            elif t == "td":
                self._cell_depth -= 1
                if self._cell_depth <= 0:
                    self._flush_line()
                    if self._bloco_stack:
                        self._bloco_stack[-1]["celulas"].append(self._cell)
                    self._cell = None
        if self._bloco_stack and t == "table":
            self._bloco_stack[-1]["depth"] -= 1
            if self._bloco_stack[-1]["depth"] <= 0:
                self.blocos.append(self._bloco_stack.pop())


def extrair_itens_email_irib(html_texto):
    """
    Extrai notícias do HTML Mailchimp do Boletim do IRIB preservando o
    pareamento exato título × URL em blocos de 1 e 2 colunas e em botões
    só-imagem (sem texto âncora).
    """
    parser = _ParserEmailIRIB()
    parser.feed(str(html_texto or ""))
    parser.close()

    def _eh_cta_cell(celula):
        if not celula["links"]:
            return False
        texto_total = " ".join(celula["linhas"]).strip()
        if not texto_total and any(link["img"] for link in celula["links"]):
            return True
        if celula["tipo"] == "button":
            return True
        low = sem_acento(texto_total).lower()
        return len(celula["links"]) == 1 and any(low.startswith(r) for r in _ROTULOS_CTA_IRIB)

    itens = []
    pendentes = []

    for bloco in parser.blocos:
        cels = bloco["celulas"]
        if not cels:
            continue
        if all(_eh_cta_cell(c) for c in cels):
            if pendentes and len(pendentes) == len(cels):
                for cp, cl in zip(pendentes, cels):
                    cp["url"] = cl["links"][-1]["url"]
                    itens.append(cp)
                pendentes = []
            elif len(pendentes) == 1 and len(cels) == 1:
                pendentes[0]["url"] = cels[0]["links"][-1]["url"]
                itens.append(pendentes[0])
                pendentes = []
            continue

        for cp in pendentes:
            if cp.get("url"):
                itens.append(cp)
        pendentes = []

        novos_pend = []
        for celula in cels:
            tit = celula["titulo_bold"].strip()
            linhas = celula["linhas"]
            if len(linhas) == 1 and tit and sem_acento(tit).lower().strip(" :") in _SECOES_CABECALHO_IRIB:
                continue
            if not tit:
                continue
            resto = [linha for linha in linhas if linha != tit]
            desc = " ".join(resto).strip()
            cta_links = [
                link["url"]
                for link in celula["links"]
                if link["img"] or any(r in sem_acento(link["texto"]).lower() for r in _ROTULOS_CTA_IRIB)
            ]
            inline_url = cta_links[-1] if cta_links else (celula["links"][-1]["url"] if len(celula["links"]) == 1 else "")
            novos_pend.append({"titulo": tit, "descricao": desc[:400], "url": inline_url})
        pendentes = novos_pend

    for cp in pendentes:
        if cp.get("url"):
            itens.append(cp)
    return [item for item in itens if item.get("url")]


def _precisa_reconciliar_url_irib(url):
    texto = str(url or "").strip()
    if not texto:
        return True
    host = urlparse(texto).netloc.lower()
    return any(alvo in host for alvo in _HOSTS_RECONCILIAR_IRIB)


def _tokens_irib(texto):
    limpo = sem_acento(_limpar_texto_feed(texto or "", limite=0)).lower()
    limpo = re.sub(r"(\d)\.(\d{3})\b", r"\1\2", limpo)
    return {w for w in re.findall(r"[a-z0-9]{2,}", limpo) if w not in _STOPWORDS_IRIB}


def _pontuar_post_irib(item, post):
    pt_txt = _limpar_texto_feed((post.get("title") or {}).get("rendered", ""), limite=0)
    pe_txt = _limpar_texto_feed((post.get("excerpt") or {}).get("rendered", ""), limite=0)
    pc_txt = _limpar_texto_feed((post.get("content") or {}).get("rendered", ""), limite=0)[:1200]
    link = str(post.get("link") or "")
    slug_txt = urlparse(link).path.strip("/").replace("-", " ")

    t_it = _tokens_irib(item.get("titulo", ""))
    d_it = _tokens_irib(item.get("descricao", ""))
    all_it = t_it | d_it

    t_p = _tokens_irib(pt_txt) | _tokens_irib(slug_txt)
    body_p = t_p | _tokens_irib(pe_txt) | _tokens_irib(pc_txt)
    if not t_it or not body_p:
        return 0.0, 0.0, 0.0

    rec_tit_in_pt = len(t_it & t_p) / len(t_it)
    rec_tit_in_body = len(t_it & body_p) / len(t_it)
    rec_all_in_body = len(all_it & body_p) / max(1, len(all_it))
    jacc_tit = len(t_it & t_p) / max(1, len(t_it | t_p))

    dt_item = str(item.get("data") or "")[:10]
    dt_post = str(post.get("date") or "")[:10]
    bonus_dt = 0.0
    if dt_item and dt_post:
        if dt_post == dt_item:
            bonus_dt = 0.25
        elif dt_post < dt_item:
            bonus_dt = 0.10
        else:
            bonus_dt = -0.30

    score = 2.0 * rec_tit_in_pt + 1.2 * rec_tit_in_body + 1.5 * rec_all_in_body + 0.8 * jacc_tit + bonus_dt
    return score, rec_tit_in_body, rec_all_in_body


def _chave_post_irib(post):
    pid = post.get("id")
    if pid is not None and str(pid).strip():
        return f"id:{pid}"
    return f"link:{str(post.get('link') or '').strip().lower()}"


def reconciliar_itens_irib(cliente, publicacoes, posts_precarregados=None):
    """
    Reconcilia URLs trocadas/deslocadas do IRIB (ex.: links list-manage.com
    originados pelo extrator do e-mail) com os artigos oficiais na API pública
    WordPress de www.irib.org.br. Em qualquer falha de rede/API, preserva os
    itens originais sem levantar exceção.
    """
    alvos = [
        item for item in (publicacoes or [])
        if isinstance(item, dict) and item.get("titulo") and _precisa_reconciliar_url_irib(item.get("url"))
    ]
    if not alvos:
        return 0

    catalogo = {}
    if posts_precarregados is not None:
        for post in posts_precarregados:
            if isinstance(post, dict) and post.get("link"):
                catalogo[_chave_post_irib(post)] = post
    elif cliente is not None:
        datas_validas = []
        for item in alvos:
            ds = str(item.get("data") or "")[:10]
            try:
                datas_validas.append(datetime.date.fromisoformat(ds))
            except ValueError:
                continue
        min_dt = (min(datas_validas) - datetime.timedelta(days=7)) if datas_validas else (datetime.date.today() - datetime.timedelta(days=14))
        url_janela = (
            f"{IRIB_WP_POSTS_URL}?per_page=100"
            f"&_fields=id,date,link,title,excerpt,content&after={min_dt.isoformat()}T00:00:00"
        )
        try:
            reg = cliente.baixar(url_janela, aceitar="application/json")
            if not isinstance(reg, dict) or reg.get("status") != 200:
                return 0
            lote = json.loads(reg.get("texto") or "[]")
            if not isinstance(lote, list):
                return 0
            for post in lote:
                if isinstance(post, dict) and post.get("link"):
                    catalogo[_chave_post_irib(post)] = post
        except Exception:
            return 0
    else:
        return 0

    cache_buscas = {}

    def _buscar_wp(termo):
        chave_q = " ".join(str(termo or "").split()).strip()
        if not chave_q or chave_q in cache_buscas or cliente is None or posts_precarregados is not None:
            return
        cache_buscas[chave_q] = True
        url_busca = (
            f"{IRIB_WP_POSTS_URL}?per_page=10"
            f"&_fields=id,date,link,title,excerpt,content&search={quote(chave_q)}"
        )
        try:
            reg = cliente.baixar(url_busca, aceitar="application/json")
            if not isinstance(reg, dict) or reg.get("status") != 200:
                return
            lote = json.loads(reg.get("texto") or "[]")
            if not isinstance(lote, list):
                return
            for post in lote:
                if isinstance(post, dict) and post.get("link"):
                    catalogo[_chave_post_irib(post)] = post
        except Exception:
            return

    def _melhor(item):
        melhor_post = None
        melhor_tupla = (0.0, 0.0, 0.0)
        for post in catalogo.values():
            tupla = _pontuar_post_irib(item, post)
            if tupla[0] > melhor_tupla[0]:
                melhor_tupla = tupla
                melhor_post = post
        return melhor_post, melhor_tupla

    alterados = 0
    for item in alvos:
        melhor_post, (score, rec_tit, rec_all) = _melhor(item)
        if score < 2.4 and posts_precarregados is None and cliente is not None:
            t_words = [
                w for w in re.findall(r"[A-Za-zÀ-ÿ0-9./-]{3,}", item.get("titulo", ""))
                if sem_acento(w).lower() not in _STOPWORDS_IRIB
            ]
            if t_words:
                _buscar_wp(" ".join(t_words[:5]))
                melhor_post, (score, rec_tit, rec_all) = _melhor(item)
        if score < 2.4 and posts_precarregados is None and cliente is not None:
            d_words = re.findall(
                r"\b(?:[A-Z]{3,}|\d+[.,]\d+|\d{4,})\b",
                f"{item.get('titulo', '')} {item.get('descricao', '')}",
            )
            if d_words:
                _buscar_wp(" ".join(d_words[:4]))
                melhor_post, (score, rec_tit, rec_all) = _melhor(item)

        if melhor_post is not None and score >= 2.0 and (rec_tit >= 0.35 or rec_all >= 0.35):
            nova_url = _canonicalizar_url_feed(melhor_post.get("link") or "", url_base="https://www.irib.org.br")
            if nova_url and nova_url != str(item.get("url") or "").strip():
                item["url"] = nova_url
                alterados += 1
    return alterados


def coleta_email(cliente, fonte, inicio, fim, contexto_email=None):
    """Lê do arquivo compartilhado os itens da fonte e avalia janela normal e atraso elegível."""
    try:
        dados = json.loads(EMAIL_ITEMS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {
            "publicacoes": [], "listadas": 0, "texto": "",
            "aviso": "Arquivo de entrada não encontrado: entrada/emails/itens.json",
        }
    except (OSError, UnicodeError, json.JSONDecodeError) as erro:
        return {
            "publicacoes": [], "listadas": 0, "texto": "",
            "aviso": f"Arquivo de entrada de e-mails inválido: {erro}",
        }

    def entrada_invalida(motivo):
        return {
            "publicacoes": [], "listadas": 0, "texto": "",
            "aviso": f"Arquivo de entrada de e-mails inválido: {motivo}",
        }

    if not isinstance(dados, dict) or not isinstance(dados.get("itens"), list):
        return entrada_invalida("esperado um objeto JSON com uma lista 'itens'.")
    atualizado_em = dados.get("atualizado_em")
    if not isinstance(atualizado_em, str):
        return entrada_invalida("'atualizado_em' deve ser uma data ISO 8601.")
    try:
        datetime.datetime.fromisoformat(atualizado_em)
    except ValueError:
        return entrada_invalida("'atualizado_em' deve ser uma data ISO 8601.")

    itens = dados["itens"]
    for posicao, item in enumerate(itens, 1):
        if not isinstance(item, dict):
            return entrada_invalida(f"item {posicao} não é um objeto.")
        if any(not isinstance(item.get(campo), str) for campo in ("fonte", "titulo", "url", "data", "descricao")):
            return entrada_invalida(f"item {posicao} não contém campos textuais fonte, titulo, url, data e descricao.")
        if not item["fonte"].strip() or not item["titulo"].strip() or not item["url"].strip():
            return entrada_invalida(f"item {posicao} precisa de fonte, título e URL.")
        # "data" é quando o e-mail chegou (AAAA-MM-DD), não a data do ato.
        try:
            data = datetime.date.fromisoformat(item["data"])
        except ValueError:
            return entrada_invalida(f"data inválida no item {posicao}; use AAAA-MM-DD.")
        if data.isoformat() != item["data"]:
            return entrada_invalida(f"data inválida no item {posicao}; use AAAA-MM-DD.")
        for campo_iso in ("disponibilizado_em", "recebido_em"):
            valor_iso = item.get(campo_iso)
            if valor_iso is not None:
                if not isinstance(valor_iso, str) or not valor_iso.strip():
                    return entrada_invalida(f"{campo_iso} inválido no item {posicao}; use data ISO 8601.")
                try:
                    datetime.datetime.fromisoformat(valor_iso.replace("Z", "+00:00"))
                except ValueError:
                    return entrada_invalida(f"{campo_iso} inválido no item {posicao}; use data ISO 8601.")

    import controle_newsletters

    nome = fonte["fonte"]
    itens_fonte = [item for item in itens if item["fonte"] == nome]
    ctx = contexto_email if isinstance(contexto_email, dict) else {}
    publicacoes, resumo_newsletters = controle_newsletters.avaliar_elegibilidade_email(
        itens_fonte,
        inicio,
        fim,
        ultima_coleta_em=ctx.get("ultima_coleta_em"),
        historico=ctx.get("historico"),
    )

    if nome == "IRIB":
        candidatos = [
            p for p in publicacoes
            if not p.get("suprimida_ja_publicada")
            and (p.get("na_janela") or p.get("elegivel_atrasada") or not p.get("data"))
        ]
        urls_originais = {id(p): str(p.get("url") or "") for p in candidatos}
        reconciliados = reconciliar_itens_irib(cliente, candidatos)
        if reconciliados:
            hist_bruto = ctx.get("historico")
            hist_itens = hist_bruto.get("itens", hist_bruto) if isinstance(hist_bruto, dict) else {}
            if isinstance(hist_itens, dict) and hist_itens:
                titulos_lote_por_url = {}
                for pub in publicacoes:
                    ch_u_pub = controle_newsletters.chave_url(nome, pub.get("url"))
                    if ch_u_pub and controle_newsletters.normalizar_url(pub.get("url")):
                        titulos_lote_por_url.setdefault(ch_u_pub, set()).add(
                            controle_newsletters.normalizar_texto(pub.get("titulo"))
                        )
                titulos_hist_por_url = controle_newsletters._contagem_urls_historico(hist_itens)
                hist_por_url = controle_newsletters._indice_url_historico(hist_itens)
                for pub in candidatos:
                    if str(pub.get("url") or "") == urls_originais[id(pub)]:
                        continue
                    ch_item = controle_newsletters.chave_item(nome, pub.get("url"), pub.get("titulo"))
                    ch_u = controle_newsletters.chave_url(nome, pub.get("url"))
                    url_compartilhada = (
                        len(titulos_lote_por_url.get(ch_u, set())) > 1
                        or len(titulos_hist_por_url.get(ch_u, set())) > 1
                    )
                    reg_ant = hist_itens.get(ch_item)
                    if reg_ant is None and not url_compartilhada and ch_u in hist_por_url:
                        reg_ant = hist_por_url[ch_u]
                    estado_ant = str(reg_ant.get("estado") or "") if isinstance(reg_ant, dict) else ""
                    if estado_ant in controle_newsletters.ESTADOS_PUBLICADOS:
                        if pub.get("na_janela") and resumo_newsletters["janela_normal"] > 0:
                            resumo_newsletters["janela_normal"] -= 1
                        elif pub.get("elegivel_atrasada") and resumo_newsletters["atrasadas_elegiveis"] > 0:
                            resumo_newsletters["atrasadas_elegiveis"] -= 1
                        resumo_newsletters["suprimidas_ja_publicadas"] += 1
                        pub["suprimida_ja_publicada"] = True
                        pub["enviar"] = False
                        pub["estado_historico_anterior"] = estado_ant
                        pub["motivo_elegibilidade"] = f"suprimida_{estado_ant}"

    return {
        "publicacoes": publicacoes,
        "listadas": len(publicacoes),
        "texto": "",
        "resumo_newsletters": resumo_newsletters,
    }



# ---------------------------------------------------------------------------
# MME | Consultas Públicas: API pública utilizada pelo portal Angular.
# A listagem é POST de leitura; não acessa rotas administrativas ou detalhes 403.
# ---------------------------------------------------------------------------
MME_API = "https://consultas-publicas.mme.gov.br/consulta-publica/v1/public/listagem-sem-filtros"
MME_PORTAL = "https://consultas-publicas.mme.gov.br/home"


def _mme_post(cliente, pagina, tamanho=20):
    """POST público com robots.txt, intervalo por host e timeout existentes."""
    url = MME_API + "?" + urlencode({
        "pageNumber": pagina, "pageSize": tamanho,
        "sortBy": "id", "sortDirection": "desc",
    })
    regras, info = cliente.regras(url)
    if not regras.can_fetch(AGENTE, url):
        raise FalhaColeta("MME: robots.txt não permite a consulta")
    host = urlparse(url).netloc.lower()
    cliente._esperar(host, max(INTERVALO_HOST, float(info.get("crawl_delay") or 0)))
    pedido = urllib.request.Request(url, data=b"{}", method="POST", headers={
        "User-Agent": cliente.agente,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": "https://consultas-publicas.mme.gov.br",
        "Referer": MME_PORTAL,
    })
    cliente.requisicoes += 1
    try:
        with cliente.abridor.open(pedido, timeout=TIMEOUT) as resposta:
            if resposta.status != 200:
                raise FalhaColeta(f"MME: HTTP {resposta.status}")
            corpo = resposta.read(LIMITE_BYTES + 1)
    except urllib.error.HTTPError as erro:
        raise FalhaColeta(f"MME: HTTP {erro.code}") from None
    except (OSError, TimeoutError) as erro:
        raise FalhaColeta(f"MME: falha de rede ({type(erro).__name__})") from None
    if len(corpo) > LIMITE_BYTES:
        raise FalhaColeta("MME: resposta excedeu limite de tamanho")
    try:
        dados = json.loads(corpo)
    except (ValueError, UnicodeDecodeError):
        raise FalhaColeta("MME: resposta não é JSON válido") from None
    if not isinstance(dados, dict) or not isinstance(dados.get("content"), list):
        raise FalhaColeta("MME: resposta sem lista content")
    return dados


def _id_consulta_mme(valor):
    """Normaliza o identificador inteiro oficial da consulta MME, ou None."""
    if isinstance(valor, bool) or valor is None:
        return None
    if isinstance(valor, int):
        return valor if valor > 0 else None
    texto = str(valor).strip()
    if texto.isdigit():
        numero = int(texto)
        return numero if numero > 0 else None
    return None


def coleta_mme_consultas(cliente, fonte, inicio, fim):
    """
    Lista consultas recentes da API pública do MME; conserva o identificador
    oficial ('id_consulta_mme') e a data oficial sem inventar URL individual.
    """
    publicacoes, vistos = [], set()
    total_listadas = 0
    limite_paginas = 10  # 200 consultas; para ao alcançar datas anteriores à janela.
    ultima_datas_validas = []
    ultima_teve_novos = False
    ultima_encerrada = False

    for pagina in range(limite_paginas):
        dados = _mme_post(cliente, pagina)
        itens = dados["content"]
        if not itens:
            ultima_encerrada = True
            break
        total_listadas += len(itens)
        datas_validas = []
        novos_na_pagina = 0
        for item in itens:
            if not isinstance(item, dict):
                raise FalhaColeta("MME: consulta com formato inválido")
            identificador = _id_consulta_mme(item.get("id"))
            titulo = " ".join(str(item.get("titulo") or "").split())
            data = data_de_campo(item.get("dtPublicadoDou"))
            if data:
                datas_validas.append(data)
            if identificador is None or identificador in vistos or not titulo:
                continue
            vistos.add(identificador)
            novos_na_pagina += 1
            area = " ".join(str(item.get("area") or "").split())
            situacao = " ".join(str(item.get("status") or "").split())
            inicio_consulta = str(item.get("dtInicio") or "")
            fim_consulta = str(item.get("dtFim") or "")
            resumo = (
                f"Consulta Pública MME nº {identificador}. "
                f"Área: {area or 'não informada'}. Situação: {situacao or 'não informada'}. "
                f"Contribuições: {inicio_consulta or '?'} a {fim_consulta or '?'}."
            )
            publicacoes.append({
                "id_consulta_mme": identificador,
                "titulo": f"Consulta Pública MME nº {identificador}: {titulo}"[:200],
                "url": MME_PORTAL,  # Link geral validado; detalhes individuais retornaram 403.
                "data": data.isoformat() if data else "",
                "hora": "",
                "descricao": resumo,
            })
        ultima_datas_validas = datas_validas
        ultima_teve_novos = novos_na_pagina > 0
        if novos_na_pagina == 0:
            ultima_encerrada = True
            break
        if datas_validas and max(datas_validas) < inicio:
            ultima_encerrada = True
            break
        total_paginas = dados.get("totalPages")
        if (
            dados.get("last") is True
            or len(itens) < 20
            or (isinstance(total_paginas, int) and pagina + 1 >= total_paginas)
        ):
            ultima_encerrada = True
            break
    else:
        # Se o limite de páginas foi atingido ainda dentro da janela (ou com
        # páginas novas sem data que não permitem afirmar fim da janela), falha.
        if not ultima_encerrada and (
            (ultima_datas_validas and max(ultima_datas_validas) >= inicio)
            or (not ultima_datas_validas and ultima_teve_novos)
        ):
            raise FalhaColeta("MME: limite de páginas atingido antes do fim da janela")
    return {"publicacoes": publicacoes, "listadas": total_listadas, "texto": ""}


ONS_API_URL = (
    "https://proxyportais.ons.org.br/ons.portalempregado.proxy/attachment/"
    "_api/web/lists/getbytitle('Multicanais%20-%20Not%C3%ADcias')/items"
)
ONS_TERMO_SITE = "902c3577-c4b1-4d76-9780-bcb001c0e0c3"
ONS_DETALHE_URL = "https://www.ons.org.br/paginas/noticias/details.aspx?i={id}"


def _extrair_skiptoken_ons(proximo):
    if not proximo or "?" not in str(proximo):
        return ""
    qs = parse_qs(urlparse(str(proximo)).query)
    valores = qs.get("$skiptoken") or qs.get("skiptoken") or []
    return valores[0] if valores else ""


def api_ons(cliente, fonte, inicio, fim, por_pagina=30, max_paginas=5):
    """
    Consulta o endpoint público OData ('Multicanais - Notícias') consumido pelo
    front-end oficial de www.ons.org.br/paginas/imprensa/noticias (wp_noticias.js),
    sem necessidade de autenticação ou token.
    """
    filtro = quote(
        f"PublishStatus eq 'Aprovado' and TaxCatchAll/IdForTerm eq '{ONS_TERMO_SITE}'"
    )
    cabecalhos = {
        "Content-Type": "application/json;odata=verbose",
        "odata-version": "3.0",
        "CacheLevel": "User",
        "Origin": "https://www.ons.org.br",
        "Referer": "https://www.ons.org.br/paginas/imprensa/noticias",
    }
    publicacoes, textos, vistos = [], [], set()
    skiptoken = ""
    paginacao_incompleta = False
    datas = []
    for _ in range(max_paginas):
        extra_skip = f"$skiptoken={quote(skiptoken)}&" if skiptoken else ""
        url = (
            f"{ONS_API_URL}?{extra_skip}$select=Id,Title,Subtitle,PublishDate"
            f"&$filter={filtro}&$orderby=PublishDate%20desc,Title%20asc&$top={por_pagina}"
        )
        registro = _exigir(
            cliente.baixar(url, aceitar="application/json;odata=verbose", extras=cabecalhos),
            "API do ONS",
        )
        dados = _json(registro, "API do ONS")
        envelope = dados.get("d") if isinstance(dados, dict) else None
        lote = envelope.get("results") if isinstance(envelope, dict) else None
        if not isinstance(lote, list):
            raise FalhaColeta("API do ONS: resposta sem lista 'd.results'")
        novos = 0
        for bruto in lote:
            if not isinstance(bruto, dict):
                continue
            ident = bruto.get("Id")
            titulo = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(bruto.get("Title") or ""))).split())[:200]
            if not titulo:
                continue
            subtitulo = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(bruto.get("Subtitle") or ""))).split())[:300]
            campo_data = str(bruto.get("PublishDate") or "")
            data = data_de_campo(campo_data)
            hora = _hora_de_campo(campo_data) if data else ""
            url_item = ONS_DETALHE_URL.format(id=ident) if ident is not None and str(ident).strip() else fonte["url"]
            chave = str(ident) if ident is not None and str(ident).strip() else f"{url_item}|{titulo}"
            if chave in vistos:
                continue
            vistos.add(chave)
            pub = {
                "titulo": titulo,
                "url": url_item,
                "data": data.isoformat() if data else "",
                "hora": hora,
                "descricao": subtitulo,
                "na_janela": bool(data and inicio <= data <= fim),
            }
            publicacoes.append(pub)
            textos.append(f"{pub['data']} {pub['hora']} | {pub['titulo']} | {pub['url']} | {pub['descricao']}".strip())
            novos += 1
        skiptoken = _extrair_skiptoken_ons(envelope.get("__next"))
        datas = [p["data"] for p in publicacoes if p.get("data")]
        if (
            not lote
            or novos == 0
            or len(lote) < por_pagina
            or not skiptoken
            or (datas and min(datas) < inicio.isoformat())
        ):
            break
    else:
        if datas and min(datas) >= inicio.isoformat():
            paginacao_incompleta = True
    return {
        "publicacoes": publicacoes,
        "listadas": len(publicacoes),
        "texto": "\n".join(textos),
        "paginacao_incompleta": paginacao_incompleta,
    }


SENADO_LEGIS_LISTA = "https://legis.senado.leg.br/dadosabertos/legislacao/lista?ano={ano}&tipo={tipo}"
SENADO_LEGIS_DETALHE = "https://legis.senado.leg.br/dadosabertos/legislacao/{codigo}"
SENADO_NORMA_URL = "https://legis.senado.leg.br/norma/{codigo}"
TIPOS_PLANALTO = ("EMC", "LCP", "LEI", "MPV", "DEC", "MSV")


def _lista_dict(valor):
    if isinstance(valor, dict):
        return [valor]
    if isinstance(valor, list):
        return [item for item in valor if isinstance(item, dict)]
    return []


def _data_senado(valor):
    texto = str(valor or "").strip()
    if not texto:
        return None
    try:
        return datetime.datetime.strptime(texto[:10], "%d/%m/%Y").date()
    except ValueError:
        return data_de_campo(texto)


def _numero_ordenacao(valor):
    m = re.search(r"\d+", str(valor or ""))
    return int(m.group(0)) if m else 0


def _publicacao_dou_senado(doc):
    pubs_box = doc.get("publicacoes") if isinstance(doc, dict) else None
    pubs_raw = pubs_box.get("publicacao") if isinstance(pubs_box, dict) else None
    primeiro = None
    for pub in _lista_dict(pubs_raw):
        sigla_f = str(pub.get("siglaFonte") or "").upper()
        fonte_f = sem_acento(pub.get("fonte") or "").lower()
        if "DOU" not in sigla_f and "diario oficial" not in fonte_f:
            continue
        dt_pub = _data_senado(pub.get("data"))
        url_pub = str(pub.get("urlPubOficial") or "").strip()
        if dt_pub is None and not url_pub:
            continue
        if str(pub.get("tipo") or "").strip().upper() == "PUB" and dt_pub is not None:
            return dt_pub, url_pub
        if primeiro is None or (primeiro[0] is None and dt_pub is not None):
            primeiro = (dt_pub, url_pub)
    return primeiro or (None, "")


def _chave_url_planalto(url):
    return str(url or "").strip().lower().rstrip("/")


def _chave_titulo_planalto(titulo):
    return " ".join(sem_acento(titulo).lower().split())[:80]


def coleta_planalto(cliente, fonte, inicio, fim, margem_assinatura=7, max_detalhes=50, contexto_planalto=None):
    """
    Coleta atos da Resenha Diaria pela API publica Dados Abertos do Senado Federal.

    Quando portaldalegislacao.presidencia.gov.br impoe desafio anti-bot/CAPTCHA,
    a API publica do Senado entrega os mesmos atos federais (EMC, LCP, LEI, MPV,
    DEC, MSV), suas ementas oficiais, datas de publicacao no DOU e URLs permanentes.

    Como a API do Senado pode indexar atos com 1 a 3 dias de atraso, quando
    'contexto_planalto' fornece o historico nao vazio 'vistos' (URLs/titulos
    ja enviados em edicoes anteriores), atos com data de publicacao anterior a
    'inicio' (ate 'margem_assinatura' dias antes de 'fim') que ainda nao foram
    vistos sao marcados com 'elegivel_atrasada=True' e
    'motivo_elegibilidade="indexacao_tardia_senado"'.
    """
    baixar = getattr(cliente, "baixar_api_publica", cliente.baixar)
    margem_inicio = inicio - datetime.timedelta(days=margem_assinatura)
    anos = sorted({margem_inicio.year, fim.year})
    candidatos = []
    vistos_id = set()
    listadas = 0
    sucessos_lista = 0
    erros_lista = []

    vistos_brutos = contexto_planalto.get("vistos") if isinstance(contexto_planalto, dict) else None
    vistos_urls = set()
    vistos_titulos = set()
    if isinstance(vistos_brutos, dict):
        for chave in vistos_brutos.get("urls") or ():
            ch = _chave_url_planalto(chave)
            if ch:
                vistos_urls.add(ch)
        for chave in vistos_brutos.get("titulos") or ():
            ch = _chave_titulo_planalto(chave)
            if ch:
                vistos_titulos.add(ch)
    elif isinstance(vistos_brutos, (list, set, tuple)):
        for chave in vistos_brutos:
            s = str(chave or "").strip()
            if not s:
                continue
            if s.lower().startswith(("http://", "https://")):
                vistos_urls.add(_chave_url_planalto(s))
            else:
                vistos_titulos.add(_chave_titulo_planalto(s))
    tem_historico_vistos = bool(vistos_urls or vistos_titulos)

    for ano in anos:
        for tipo in TIPOS_PLANALTO:
            url_lista = SENADO_LEGIS_LISTA.format(ano=ano, tipo=tipo)
            try:
                reg = baixar(url_lista, aceitar="application/json")
                dados = _json(_exigir(reg, f"API de Legislação do Senado ({tipo}/{ano})"), f"API de Legislação do Senado ({tipo}/{ano})")
            except FalhaColeta as erro:
                erros_lista.append(str(erro))
                continue
            sucessos_lista += 1
            docs_box = (dados.get("ListaDocumento") or {}).get("documentos") if isinstance(dados, dict) else None
            docs = _lista_dict(docs_box.get("documento") if isinstance(docs_box, dict) else None)
            listadas += len(docs)
            for doc in docs:
                doc_id = str(doc.get("id") or "").strip()
                if not doc_id or doc_id in vistos_id:
                    continue
                dt_ass = _data_senado(doc.get("dataassinatura") or doc.get("data"))
                if not dt_ass or not (margem_inicio <= dt_ass <= fim):
                    continue
                vistos_id.add(doc_id)
                candidatos.append((dt_ass, _numero_ordenacao(doc.get("numero")), doc_id, doc))

    if sucessos_lista == 0:
        raise FalhaColeta(
            f"API de Legislação Federal (Senado) indisponível: {'; '.join(erros_lista[:3])}",
            pular_firecrawl=True,
        )

    candidatos.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    publicacoes = []
    urls_vistas = set()
    avisos_detalhe = []

    for idx, (dt_ass, _, doc_id, doc_lista) in enumerate(candidatos):
        dt_pub = dt_ass
        url = SENADO_NORMA_URL.format(codigo=doc_id)
        titulo = str(doc_lista.get("normaNome") or "").strip()
        descricao = str(doc_lista.get("ementa") or "").strip()

        if idx < max_detalhes:
            url_detalhe = SENADO_LEGIS_DETALHE.format(codigo=doc_id)
            try:
                reg_det = baixar(url_detalhe, aceitar="application/json")
                det = _json(_exigir(reg_det, f"Detalhe da norma {doc_id}"), f"Detalhe da norma {doc_id}")
                det_box = (det.get("DetalheDocumento") or {}).get("documentos") if isinstance(det, dict) else None
                det_lista = _lista_dict(det_box.get("documento") if isinstance(det_box, dict) else None)
                det_doc = det_lista[0] if det_lista else {}
                ident = det_doc.get("identificacao") if isinstance(det_doc.get("identificacao"), dict) else {}
                dt_dou, url_dou = _publicacao_dou_senado(det_doc)
                if dt_dou:
                    dt_pub = dt_dou
                url = str(ident.get("urlDocumento") or "").strip() or url_dou or url
                titulo = str(ident.get("normaNome") or titulo).strip()
                descricao = str(det_doc.get("ementa") or descricao).strip()
            except FalhaColeta as erro:
                avisos_detalhe.append(f"{doc_id}: {erro}")

        if not titulo:
            desc_tipo = str(doc_lista.get("descricao") or "").strip()
            numero = str(doc_lista.get("numero") or "").strip()
            titulo = f"{desc_tipo} nº {numero}".strip() if desc_tipo and numero else (desc_tipo or numero)

        chave_url = (url.split("#")[0].rstrip("/") or "").lower() or f"id:{doc_id}"
        if chave_url in urls_vistas:
            continue
        urls_vistas.add(chave_url)

        pub = {
            "titulo": titulo,
            "url": url,
            "data": dt_pub.isoformat(),
            "hora": "",
            "descricao": descricao,
        }
        if (
            tem_historico_vistos
            and dt_pub < inicio
            and 0 <= (fim - dt_pub).days <= margem_assinatura
            and _chave_url_planalto(url) not in vistos_urls
            and _chave_titulo_planalto(titulo) not in vistos_titulos
        ):
            pub["elegivel_atrasada"] = True
            pub["motivo_elegibilidade"] = "indexacao_tardia_senado"
        publicacoes.append(pub)

    publicacoes.sort(key=lambda pub: (pub["data"], pub["titulo"]), reverse=True)
    selecionadas = [
        pub for pub in publicacoes
        if (inicio.isoformat() <= pub["data"] <= fim.isoformat()) or pub.get("elegivel_atrasada")
    ]
    para_texto = selecionadas or publicacoes
    texto = "\n".join(f"{pub['data']} | {pub['titulo']} | {pub['url']} | {pub['descricao']}" for pub in para_texto)

    avisos = []
    if erros_lista:
        avisos.append(f"Tipos indisponíveis na API do Senado ({len(erros_lista)}): {'; '.join(erros_lista[:3])}")
    if avisos_detalhe:
        avisos.append(f"Detalhes indisponíveis ({len(avisos_detalhe)}): {'; '.join(avisos_detalhe[:2])}")
    if len(candidatos) > max_detalhes:
        avisos.append(f"Limite de {max_detalhes} consultas de detalhe atingido ({len(candidatos)} candidatas).")

    return {
        "publicacoes": publicacoes,
        "listadas": listadas,
        "texto": texto,
        "aviso": " ".join(avisos),
        "vazio_legitimo": listadas == 0 and sucessos_lista > 0,
    }


# ---------------------------------------------------------------------------
# Frente 1: RSS 2.0 / Atom e WordPress REST API com fallback gratuito RSS
# ---------------------------------------------------------------------------

_PARAMS_RASTREAMENTO = ("fbclid", "gclid", "mc_cid", "mc_eid", "ref_src")


def _canonicalizar_url_feed(url, url_base=""):
    """Normaliza URL de feed/API preservando query legitima e hash-routes (#/)."""
    bruto = html.unescape(str(url or "").strip())
    if not bruto:
        return ""
    if url_base and not bruto.lower().startswith(("http://", "https://")):
        bruto = urljoin(url_base, bruto)
    p = urlparse(bruto)
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        return ""
    query_limpa = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _PARAMS_RASTREAMENTO
    ]
    fragmento = p.fragment if p.fragment.startswith("/") else ""
    return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path, p.params, urlencode(query_limpa), fragmento))


def _parse_data_feed(valor):
    """
    Converte data RFC 2822 ou ISO 8601 em (datetime.date, 'HH:MM') no fuso de Brasilia.
    Retorna (None, '') para valores ausentes/invalidos.
    """
    texto = str(valor or "").strip()
    if not texto or texto.startswith(("1969", "1000", "2499", "None")):
        return None, ""
    instante = None
    try:
        instante = email.utils.parsedate_to_datetime(texto)
    except (TypeError, ValueError, IndexError):
        instante = None
    if instante is None:
        try:
            instante = datetime.datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            instante = None
    if instante is not None:
        if instante.tzinfo is not None:
            instante = instante.astimezone(FUSO)
        hora = "" if (instante.hour == 0 and instante.minute == 0 and instante.second == 0) else instante.strftime("%H:%M")
        return instante.date(), hora
    datas = datas_em(texto)
    return (datas[0], "") if datas else (None, "")


def _tag_local(tag):
    texto = str(tag or "")
    return texto.split("}", 1)[1].lower() if "}" in texto else texto.lower()


def _limpar_texto_feed(valor, limite=400):
    texto = html.unescape(str(valor or ""))
    texto = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", texto, flags=re.I | re.S)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = " ".join(texto.split())
    return _cortar_ementa(texto, limite) if limite else texto


_RE_PREFIXO_AUDIO_SENADO = re.compile(r"^\s*[ÁAáa]udio\s*:\s*")


def _normalizar_titulo_feed_senado(titulo, url_item="", url_base=""):
    """
    Remove o prefixo editorial 'Áudio: ' injetado pelo feed unificado do Senado
    (todasnoticias/RSS) nas notas da Rádio Senado (/noticias/audios/...),
    preservando o título real exibido na página oficial.
    """
    texto = str(titulo or "").strip()
    if not texto:
        return ""
    alvos = f"{url_item or ''} {url_base or ''}".lower()
    if "senado.leg.br" not in alvos:
        return texto
    sem_prefixo = _RE_PREFIXO_AUDIO_SENADO.sub("", texto, count=1).strip()
    if not sem_prefixo or sem_prefixo == texto:
        return texto
    if sem_prefixo[0].islower():
        sem_prefixo = sem_prefixo[0].upper() + sem_prefixo[1:]
    return sem_prefixo


def ler_feed_rss(xml_texto, url_base=""):
    """
    Le feed RSS 2.0 ou Atom preservando titulo original, URL canonica e data
    real de publicacao (nunca priorizando updated/modified sobre pubDate/published).
    """
    bruto = str(xml_texto or "").lstrip("\ufeff \t\r\n")
    if not bruto:
        raise FalhaColeta("RSS inválido: resposta vazia")
    try:
        raiz = ET.fromstring(bruto)
    except ET.ParseError as erro:
        raise FalhaColeta(f"RSS inválido: {erro}") from None

    nome_raiz = _tag_local(raiz.tag)
    entradas = []
    if nome_raiz in ("rss", "rdf"):
        canal = next((el for el in raiz if _tag_local(el.tag) == "channel"), None)
        if canal is not None:
            entradas = [el for el in canal if _tag_local(el.tag) == "item"]
        else:
            entradas = [el for el in raiz.iter() if _tag_local(el.tag) == "item"]
        eh_atom = False
    elif nome_raiz == "channel":
        entradas = [el for el in raiz if _tag_local(el.tag) == "item"]
        eh_atom = False
    elif nome_raiz == "feed":
        entradas = [el for el in raiz if _tag_local(el.tag) == "entry"]
        eh_atom = True
    else:
        raise FalhaColeta(f"RSS inválido: elemento raiz inesperado <{nome_raiz}>")

    publicacoes = []
    vistos = set()
    for entrada in entradas:
        titulo = ""
        url = ""
        url_guid = ""
        data_pub_txt = ""
        data_updated_txt = ""
        descricao = ""
        link_atom_fallback = ""

        for filho in entrada:
            tag = _tag_local(filho.tag)
            txt = "".join(filho.itertext()).strip()
            if tag == "title" and not titulo:
                titulo = _limpar_texto_feed(txt, limite=0)[:200]
            elif tag == "link":
                if eh_atom or (not txt and filho.attrib.get("href")):
                    href = str(filho.attrib.get("href") or "").strip()
                    rel = str(filho.attrib.get("rel") or "alternate").strip().lower()
                    if href and rel == "alternate" and not url:
                        url = href
                    elif href and not link_atom_fallback:
                        link_atom_fallback = href
                elif txt and not url:
                    url = txt
            elif tag == "guid" and txt and not url_guid:
                is_perm = str(filho.attrib.get("isPermaLink") or "").strip().lower()
                if is_perm == "true" or (is_perm != "false" and txt.lower().startswith(("http://", "https://"))):
                    url_guid = txt
            elif tag in ("pubdate", "published", "date") and txt and not data_pub_txt:
                data_pub_txt = txt
            elif tag == "updated" and txt and not data_updated_txt:
                data_updated_txt = txt
            elif tag in ("description", "summary") and txt and not descricao:
                descricao = _limpar_texto_feed(txt, limite=400)
            elif tag == "encoded" and txt and not descricao:
                descricao = _limpar_texto_feed(txt, limite=400)

        url_final = _canonicalizar_url_feed(url or link_atom_fallback or url_guid, url_base=url_base)
        titulo = _normalizar_titulo_feed_senado(titulo, url_item=url_final, url_base=url_base)
        campo_data = data_pub_txt or (data_updated_txt if eh_atom else "")
        dt, hora = _parse_data_feed(campo_data)
        data_iso = dt.isoformat() if dt else ""
        if not titulo:
            continue
        chave = url_final.lower().rstrip("/") or f"{sem_acento(titulo).lower()}|{data_iso}"
        if chave in vistos:
            continue
        vistos.add(chave)
        publicacoes.append({
            "titulo": titulo,
            "url": url_final,
            "data": data_iso,
            "hora": hora,
            "descricao": descricao,
        })

    return publicacoes


def _formatar_texto_publicacoes(publicacoes, inicio, fim):
    na_janela = [p for p in publicacoes if p.get("data") and inicio.isoformat() <= p["data"][:10] <= fim.isoformat()]
    alvo = na_janela or publicacoes
    return "\n".join(f"{p['data']} | {p['titulo']} | {p['url']} | {p['descricao']}" for p in alvo)


def coleta_rss(cliente, fonte, inicio, fim):
    """Coleta noticias/publicacoes de feed RSS 2.0 ou Atom oficial sem Firecrawl."""
    url = fonte.get("rss_url") or fonte.get("url") or ""
    if not url:
        raise FalhaColeta("RSS sem URL configurada")
    aceitar = "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8"
    registro = _exigir(cliente.baixar(url, aceitar=aceitar), f"RSS de {fonte.get('fonte', 'fonte')}")
    publicacoes = ler_feed_rss(registro["texto"], url_base=registro.get("url_final") or url)
    publicacoes.sort(key=lambda p: (p.get("data", ""), p.get("hora", ""), p.get("titulo", "")), reverse=True)
    return {
        "publicacoes": publicacoes,
        "listadas": len(publicacoes),
        "texto": _formatar_texto_publicacoes(publicacoes, inicio, fim),
        "aviso": "",
        "vazio_legitimo": len(publicacoes) == 0,
    }


def _url_wp_posts(base_url, per_page, pagina, after_iso=""):
    p = urlparse(base_url)
    origem = f"{p.scheme}://{p.netloc}" if p.netloc else ""
    if not origem:
        raise FalhaColeta("WordPress API sem URL válida")
    if "/wp-json/" in p.path:
        endpoint = urlunparse((p.scheme, p.netloc, p.path, "", "", ""))
        params = dict(parse_qsl(p.query, keep_blank_values=False))
    else:
        endpoint = f"{origem}/wp-json/wp/v2/posts"
        params = {}
    params["per_page"] = str(per_page)
    params["_fields"] = "id,date,link,title,excerpt"
    if after_iso:
        params["after"] = after_iso
    else:
        params.pop("after", None)
    if pagina > 1:
        params["page"] = str(pagina)
    else:
        params.pop("page", None)
    return f"{endpoint}?{urlencode(params)}"


def coleta_wordpress_rss(cliente, fonte, inicio, fim, per_page=50, max_paginas=5):
    """
    Coleta publicacoes via WordPress REST API (estritamente pelo campo 'date',
    nunca 'modified') com fallback automatico e gratuito para RSS (/feed/).
    """
    url_base = fonte.get("wp_api_url") or fonte.get("url") or ""
    p = urlparse(fonte.get("url") or url_base)
    origem = f"{p.scheme}://{p.netloc}" if p.netloc else ""
    rss_url = fonte.get("rss_url") or (f"{origem}/feed/" if origem else "")

    try:
        publicacoes = []
        vistos = set()
        paginacao_incompleta = False
        datas_coletadas = []
        after_iso = f"{inicio.isoformat()}T00:00:00"
        for pagina in range(1, max_paginas + 1):
            api = _url_wp_posts(url_base, per_page=per_page, pagina=pagina, after_iso=after_iso)
            reg = cliente.baixar(api, aceitar="application/json")
            if pagina > 1 and reg["status"] in (400, 404):
                break
            dados = _json(_exigir(reg, f"API WordPress de {fonte.get('fonte', 'fonte')}"), f"API WordPress de {fonte.get('fonte', 'fonte')}")
            if not isinstance(dados, list):
                raise FalhaColeta("API WordPress: resposta inesperada (esperava lista JSON)")
            lote_datas = []
            for post in dados:
                if not isinstance(post, dict):
                    continue
                titulo_raw = post.get("title")
                if isinstance(titulo_raw, dict):
                    titulo_raw = titulo_raw.get("rendered", "")
                excerpt_raw = post.get("excerpt")
                if isinstance(excerpt_raw, dict):
                    excerpt_raw = excerpt_raw.get("rendered", "")
                titulo = _limpar_texto_feed(titulo_raw, limite=0)[:200]
                link = _canonicalizar_url_feed(post.get("link") or "", url_base=origem)
                # Usa exclusivamente 'date' (publicacao original), nunca 'modified'.
                dt, hora = _parse_data_feed(post.get("date"))
                data_iso = dt.isoformat() if dt else ""
                if data_iso:
                    lote_datas.append(data_iso)
                post_id = post.get("id")
                if not titulo:
                    continue
                chave = link.lower().rstrip("/") or (f"id:{post_id}" if post_id else f"{sem_acento(titulo).lower()}|{data_iso}")
                if chave in vistos or (post_id is not None and f"id:{post_id}" in vistos):
                    continue
                vistos.add(chave)
                if post_id is not None:
                    vistos.add(f"id:{post_id}")
                publicacoes.append({
                    "titulo": titulo,
                    "url": link,
                    "data": data_iso,
                    "hora": hora,
                    "descricao": _limpar_texto_feed(excerpt_raw, limite=400),
                })
            datas_coletadas.extend(lote_datas)
            if len(dados) < per_page or not lote_datas or min(lote_datas) < inicio.isoformat():
                break
        else:
            if datas_coletadas and min(datas_coletadas) >= inicio.isoformat():
                paginacao_incompleta = True

        listadas = len(publicacoes)
        vazio_legitimo = False
        if not publicacoes:
            sonda_url = _url_wp_posts(url_base, per_page=1, pagina=1, after_iso="")
            reg_sonda = _exigir(cliente.baixar(sonda_url, aceitar="application/json"), "sonda da API WordPress")
            dados_sonda = _json(reg_sonda, "sonda da API WordPress")
            if not isinstance(dados_sonda, list):
                raise FalhaColeta("sonda da API WordPress: resposta inesperada")
            listadas = len(dados_sonda)
            vazio_legitimo = True

        publicacoes.sort(key=lambda item: (item.get("data", ""), item.get("hora", ""), item.get("titulo", "")), reverse=True)
        return {
            "publicacoes": publicacoes,
            "listadas": listadas,
            "texto": _formatar_texto_publicacoes(publicacoes, inicio, fim),
            "aviso": "",
            "paginacao_incompleta": paginacao_incompleta,
            "vazio_legitimo": vazio_legitimo,
        }
    except FalhaColeta as erro_wp:
        if not rss_url:
            raise
        fonte_rss = {**fonte, "url": rss_url, "rss_url": rss_url}
        try:
            res_rss = coleta_rss(cliente, fonte_rss, inicio, fim)
        except FalhaColeta as erro_rss:
            raise FalhaColeta(f"WordPress API falhou ({erro_wp}) e fallback RSS falhou ({erro_rss})") from None
        aviso_extra = f"Fallback gratuito RSS acionado ({rss_url}) após falha na API WordPress: {erro_wp}."
        res_rss["aviso"] = f"{res_rss['aviso']} {aviso_extra}".strip() if res_rss.get("aviso") else aviso_extra
        return res_rss


# ---------------------------------------------------------------------------
# Frente 2: CNPE (comunicacoes, resolucoes anuais dinamicas e documentos raiz)
# ---------------------------------------------------------------------------

class _ParserTabelasCNPE(HTMLParser):
    """Extrai linhas de tabelas ignorando data-mce-href='resolveuid/...'."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tabelas = []
        self._tabela = None
        self._linha = None
        self._celula_txt = None
        self._celula_hrefs = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "table":
            self._tabela = []
        elif t == "tr" and self._tabela is not None:
            self._linha = []
        elif t in ("td", "th") and self._linha is not None:
            self._celula_txt = []
            self._celula_hrefs = []
        elif t == "a" and self._celula_hrefs is not None:
            href = ""
            for k, v in attrs:
                if k.lower() == "href" and v:
                    href = v.strip()
                    break
            if href and "resolveuid/" not in href.lower():
                self._celula_hrefs.append(href)
        elif t == "br" and self._celula_txt is not None:
            self._celula_txt.append(" ")

    def handle_data(self, data):
        if self._celula_txt is not None:
            self._celula_txt.append(data)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self._celula_txt is not None:
            texto = " ".join("".join(self._celula_txt).split())
            self._linha.append((texto, list(self._celula_hrefs)))
            self._celula_txt = None
            self._celula_hrefs = None
        elif t == "tr" and self._linha is not None:
            if self._linha:
                self._tabela.append(self._linha)
            self._linha = None
        elif t == "table" and self._tabela is not None:
            if self._tabela:
                self.tabelas.append(self._tabela)
            self._tabela = None


def _resolver_url_cnpe(href, url_pagina):
    if not href or "resolveuid/" in href.lower():
        return ""
    alvo = urljoin(url_pagina, href.strip())
    p = urlparse(alvo)
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        return ""
    return alvo


def _normalizar_titulo_resolucao_cnpe(texto):
    limpo = " ".join(str(texto or "").split())
    limpo = re.sub(r"\bd\s+e\b", "de", limpo, flags=re.I)
    if re.match(r"^resolu[cç][aã]o\s+n[º°o.]?\s*\d+", limpo, re.I) and "cnpe" not in limpo.lower():
        limpo = re.sub(r"^(resolu[cç][aã]o)\s+", r"\1 CNPE ", limpo, count=1, flags=re.I)
    return limpo[:200]


def ler_atos_cnpe(html_texto, url_pagina):
    """
    Le resolucoes anuais (3+ celulas) e documentos datados da pagina raiz do CNPE
    (2 celulas). Le links somente da ultima celula e ignora CANCELADA/Aguardando.
    """
    parser = _ParserTabelasCNPE()
    parser.feed(str(html_texto or ""))
    parser.close()

    atos = []
    vistos = set()
    for tabela in parser.tabelas:
        for linha in tabela:
            if len(linha) < 2:
                continue
            col0 = linha[0][0]
            col0_norm = re.sub(r"\bd\s+e\b", "de", " ".join(col0.split()), flags=re.I)
            col0_low = sem_acento(col0_norm).lower()
            if not col0_norm or col0_low in ("resolucao", "documento", "atos", "norma", "agenda"):
                continue

            links_ultima = [
                _resolver_url_cnpe(h, url_pagina)
                for h in linha[-1][1]
            ]
            links_ultima = [u for u in links_ultima if u]
            if not links_ultima:
                continue
            url_ato = links_ultima[0]

            if len(linha) >= 3:
                ementa = " ".join(linha[1][0].split())
                ementa_low = sem_acento(ementa).lower()
                if (
                    "cancelada" in ementa_low
                    or "aguardando publicacao" in ementa_low
                    or "em aprovacao" in ementa_low
                ):
                    continue
                datas = datas_em(col0_norm)
                if not datas:
                    continue
                data_iso = datas[0].isoformat()
                titulo = _normalizar_titulo_resolucao_cnpe(col0_norm)
                descricao = _cortar_ementa(ementa, 400)
            else:
                # Tabela de Documentos na pagina raiz (/cnpe): exige data completa.
                datas = datas_em(col0_norm)
                if not datas:
                    continue
                data_iso = datas[0].isoformat()
                m_sep = re.search(r"(\d{1,2}/\d{1,2}/\d{4})\s*[,;:\-–—]\s*(.+)$", col0_norm)
                if m_sep:
                    titulo = col0_norm[: m_sep.end(1)].strip(" ,;:-–—")[:200]
                    descricao = _cortar_ementa(m_sep.group(2).strip(), 400)
                else:
                    titulo = col0_norm[:200]
                    descricao = ""

            chave = url_ato.lower().rstrip("/")
            if chave in vistos:
                continue
            vistos.add(chave)
            atos.append({
                "titulo": titulo,
                "url": url_ato,
                "data": data_iso,
                "hora": "",
                "descricao": descricao,
            })
    return atos


def _descobrir_urls_resolucoes_cnpe(html_idx, url_idx, anos):
    """
    Descobre URLs anuais exclusivamente sob o prefixo '/resolucoes-do-cnpe/',
    evitando links de menu de outras areas do MME.
    """
    p_idx = urlparse(url_idx)
    prefixo = p_idx.path.rstrip("/") + "/"
    mapa_anos = {}

    class _LeitorLinks(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self._href = None
            self._txt = []

        def handle_starttag(self, tag, attrs):
            if tag.lower() == "a":
                for k, v in attrs:
                    if k.lower() == "href" and v and "resolveuid/" not in v.lower():
                        self._href = v.strip()
                        self._txt = []
                        break

        def handle_data(self, data):
            if self._href is not None:
                self._txt.append(data)

        def handle_endtag(self, tag):
            if tag.lower() == "a" and self._href is not None:
                alvo = urljoin(url_idx, self._href)
                pa = urlparse(alvo)
                if pa.netloc.lower() == p_idx.netloc.lower() and pa.path.startswith(prefixo):
                    segmento = pa.path.rstrip("/").rsplit("/", 1)[-1]
                    texto = " ".join("".join(self._txt).split())
                    m = re.search(r"\b(20\d{2})\b", segmento) or re.search(r"\b(20\d{2})\b", texto)
                    if m:
                        mapa_anos.setdefault(int(m.group(1)), alvo)
                self._href = None
                self._txt = []

    leitor = _LeitorLinks()
    leitor.feed(str(html_idx or ""))
    leitor.close()
    return [mapa_anos.get(ano, f"{url_idx.rstrip('/')}/{ano}") for ano in anos]


def coleta_cnpe(cliente, fonte, inicio, fim):
    """
    Coleta complementar do CNPE preservando comunicacoes e incluindo resolucoes
    anuais dinamicas (funciona em 2026, 2027+) e documentos datados da pagina raiz.
    """
    url_comunicacoes = (fonte.get("url") or "").strip()
    url_cnpe_base = re.sub(r"/comunicacoes/?$", "", url_comunicacoes.rstrip("/"))
    url_resolucoes_idx = f"{url_cnpe_base}/resolucoes-do-cnpe"
    anos = sorted({inicio.year, fim.year})

    publicacoes = []
    textos = []
    avisos = []
    sucessos = 0
    erros = []

    # 1. Preserva comunicacoes existentes (/cnpe/comunicacoes).
    try:
        res_com = listagem_html(cliente, fonte, inicio, fim)
        publicacoes.extend(res_com.get("publicacoes") or [])
        if res_com.get("texto"):
            textos.append(res_com["texto"])
        sucessos += 1
    except FalhaColeta as erro:
        erros.append(f"comunicações: {erro}")

    # 2. Indice de resolucoes + paginas anuais dinamicas (ignora 404 em ano novo sem pagina).
    urls_anuais = [f"{url_resolucoes_idx.rstrip('/')}/{ano}" for ano in anos]
    try:
        reg_idx = _exigir(cliente.baixar(url_resolucoes_idx), "índice de resoluções do CNPE")
        urls_anuais = _descobrir_urls_resolucoes_cnpe(reg_idx["texto"], reg_idx.get("url_final") or url_resolucoes_idx, anos)
        sucessos += 1
    except FalhaColeta as erro:
        avisos.append(f"Índice de resoluções CNPE indisponível ({erro}); usando URLs diretas por ano.")

    for url_ano in urls_anuais:
        reg_ano = cliente.baixar(url_ano)
        if reg_ano["status"] == 404:
            continue
        try:
            reg_ok = _exigir(reg_ano, f"resoluções CNPE ({url_ano.rsplit('/', 1)[-1]})")
            atos_ano = ler_atos_cnpe(reg_ok["texto"], reg_ok.get("url_final") or url_ano)
            publicacoes.extend(atos_ano)
            sucessos += 1
        except FalhaColeta as erro:
            erros.append(f"resoluções ({url_ano.rsplit('/', 1)[-1]}): {erro}")

    # 3. Pagina raiz (/cnpe) — tabela Documentos (ex.: Portaria nº 1/CNPE, de 15/12/2026).
    try:
        reg_root = _exigir(cliente.baixar(url_cnpe_base), "página principal do CNPE")
        atos_root = ler_atos_cnpe(reg_root["texto"], reg_root.get("url_final") or url_cnpe_base)
        publicacoes.extend(atos_root)
        sucessos += 1
    except FalhaColeta as erro:
        erros.append(f"documentos CNPE: {erro}")

    if sucessos == 0:
        raise FalhaColeta(f"CNPE indisponível: {'; '.join(erros[:3])}")
    if erros:
        avisos.append(f"Subfontes CNPE com falha ({len(erros)}): {'; '.join(erros[:3])}.")

    dedup = []
    vistos_url = set()
    vistos_chave = set()
    for pub in publicacoes:
        chave_url = str(pub.get("url") or "").strip().lower().rstrip("/")
        chave_tit_dt = (sem_acento(pub.get("titulo") or "").lower().strip()[:100], str(pub.get("data") or "")[:10])
        if (chave_url and chave_url in vistos_url) or (chave_tit_dt[0] and chave_tit_dt in vistos_chave):
            continue
        if chave_url:
            vistos_url.add(chave_url)
        if chave_tit_dt[0]:
            vistos_chave.add(chave_tit_dt)
        dedup.append(pub)

    dedup.sort(key=lambda p: (p.get("data", ""), p.get("titulo", "")), reverse=True)
    texto_atos = _formatar_texto_publicacoes(dedup, inicio, fim)
    if texto_atos:
        textos.append(texto_atos)
    return {
        "publicacoes": dedup,
        "listadas": len(dedup),
        "texto": "\n\n".join(textos),
        "aviso": " ".join(avisos),
        "vazio_legitimo": len(dedup) == 0 and sucessos > 0,
    }


# ---------------------------------------------------------------------------
# Frente 3: deduplicacao auxiliar Portal Institucional x DOU
# ---------------------------------------------------------------------------

_RE_ATO_NORMATIVO = re.compile(
    r"\b("
    r"instru[cç][aã]o\s+normativa|resolu[cç][aã]o|portaria|decreto|despacho(?:\s+decis[oó]rio)?|"
    r"edital|s[uú]mula|nota\s+t[eé]cnica|ato\s+(?:declarat[oó]rio|conjunto)|decis[aã]o"
    r")\b(?:\s+[a-z0-9./-]{1,25}){0,3}?\s*n[º°o.]?\s*([\d.]+)(?:\s*/\s*(\d{2,4}))?",
    re.I,
)
_STOPWORDS_PORTAL_DOU = {
    "a", "as", "o", "os", "de", "da", "do", "das", "dos", "e", "em", "na", "no", "nas", "nos",
    "para", "por", "com", "sem", "sobre", "que", "se", "ao", "aos", "um", "uma", "novo", "nova",
    "publica", "aprova", "altera", "dispoe", "institui", "sobre", "diario", "oficial", "uniao",
}


def _assinaturas_ato(texto):
    assinaturas = set()
    alvo = sem_acento(str(texto or "")).lower()
    for m in _RE_ATO_NORMATIVO.finditer(alvo):
        tipo = " ".join(m.group(1).split())
        num = m.group(2).replace(".", "")
        ano = m.group(3) or ""
        if len(ano) == 2:
            ano = f"20{ano}"
        if num.isdigit():
            assinaturas.add((tipo, str(int(num)), ano))
    return assinaturas


def _tokens_titulo_portal_dou(texto):
    bruto = sem_acento(str(texto or "")).lower()
    return {t for t in re.findall(r"[a-z0-9]{3,}", bruto) if t not in _STOPWORDS_PORTAL_DOU}


def identificar_duplicatas_portal_dou(itens_portal, itens_dou, tolerancia_dias=2):
    """
    Identifica noticias de portais institucionais (ex.: CADE, MEC, MDIC) que
    cobrem o mesmo ato oficial presente no DOU, sem remover atos do DOU nem
    noticias distintas do portal.
    """
    indice_dou = []
    for item in itens_dou or []:
        if not isinstance(item, dict):
            continue
        dt = data_de_campo(item.get("data_publicacao") or item.get("data"))
        url_c = _canonicalizar_url_feed(item.get("url") or "").lower().rstrip("/")
        texto_dou = f"{item.get('titulo', '')} {item.get('resumo') or item.get('descricao') or ''}"
        indice_dou.append({
            "item": item,
            "data": dt,
            "url": url_c,
            "atos": _assinaturas_ato(texto_dou),
            "tokens": _tokens_titulo_portal_dou(item.get("titulo", "")),
        })

    anotados = []
    duplicatas = []
    for item_p in itens_portal or []:
        if not isinstance(item_p, dict):
            continue
        copia = dict(item_p)
        dt_p = data_de_campo(item_p.get("data_publicacao") or item_p.get("data"))
        url_p = _canonicalizar_url_feed(item_p.get("url") or "").lower().rstrip("/")
        texto_p = f"{item_p.get('titulo', '')} {item_p.get('resumo') or item_p.get('descricao') or ''}"
        atos_p = _assinaturas_ato(texto_p)
        tokens_p = _tokens_titulo_portal_dou(item_p.get("titulo", ""))

        correspondencia = None
        motivo = ""
        for entry in indice_dou:
            dentro_janela = (
                dt_p is None
                or entry["data"] is None
                or abs((dt_p - entry["data"]).days) <= tolerancia_dias
            )
            if url_p and entry["url"] and url_p == entry["url"]:
                correspondencia = entry["item"]
                motivo = "url_identica"
                break
            if not dentro_janela:
                continue
            if atos_p and entry["atos"]:
                comum = False
                for t_p, n_p, a_p in atos_p:
                    for t_d, n_d, a_d in entry["atos"]:
                        if t_p == t_d and n_p == n_d and (not a_p or not a_d or a_p == a_d):
                            comum = True
                            break
                    if comum:
                        break
                if comum:
                    correspondencia = entry["item"]
                    motivo = "ato_normativo"
                    break
            if len(tokens_p) >= 4 and len(entry["tokens"]) >= 4:
                inter = len(tokens_p & entry["tokens"])
                uniao = len(tokens_p | entry["tokens"])
                if uniao and (inter / uniao) >= 0.65:
                    correspondencia = entry["item"]
                    motivo = "titulo_similar"
                    break

        if correspondencia is not None:
            ref = {
                "titulo": correspondencia.get("titulo", ""),
                "url": correspondencia.get("url", ""),
                "data": correspondencia.get("data_publicacao") or correspondencia.get("data") or "",
                "motivo": motivo,
            }
            copia["duplicata_dou"] = True
            copia["referencia_dou"] = ref
            duplicatas.append({"portal": copia, "dou": ref})
        else:
            copia["duplicata_dou"] = False
        anotados.append(copia)

    return {
        "itens_portal": anotados,
        "duplicatas": duplicatas,
        "itens_dou_preservados": len(indice_dou),
    }


METODOS = {
    "mme_consultas": coleta_mme_consultas,
    "ons": api_ons,
    "planalto": coleta_planalto,
    "rss": coleta_rss,
    "wordpress_rss": coleta_wordpress_rss,
    "cnpe": coleta_cnpe,
    "email": coleta_email,
    "html": listagem_html,
    "volto": api_volto,
    "api_bcb": api_bcb,
    "receita": tabela_receita,
    "b3": listagem_b3,
    "anp_ano": pagina_do_ano,
    "wordpress": wordpress,
}


def coletar(cliente, fonte, inicio, fim, contexto_email=None, contexto_planalto=None, contexto_receita=None):
    """
    Coleta uma fonte pelo metodo gratuito dela.

    Devolve {"publicacoes", "listadas", "texto", "requisicoes"}. 'listadas' e
    quanto a fonte expoe, dentro ou fora da janela: e o que diz se o leitor
    funcionou. Levanta FalhaColeta quando nao da.
    """
    metodo = fonte.get("coleta", "firecrawl")
    if metodo not in METODOS:
        raise FalhaColeta(f"método sem coleta gratuita: {metodo}")
    antes = cliente.requisicoes
    try:
        if metodo == "email":
            resultado = METODOS[metodo](cliente, fonte, inicio, fim, contexto_email=contexto_email)
        elif metodo == "planalto":
            resultado = METODOS[metodo](cliente, fonte, inicio, fim, contexto_planalto=contexto_planalto)
        elif metodo == "receita":
            resultado = METODOS[metodo](cliente, fonte, inicio, fim, contexto_receita=contexto_receita)
        else:
            resultado = METODOS[metodo](cliente, fonte, inicio, fim)
    except FalhaColeta:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as erro:
        raise FalhaColeta(f"resposta inesperada: {' '.join(str(erro).split())[:160]}") from None
    publicacoes = [_normalizar(p) for p in resultado["publicacoes"]]
    publicacoes = [p for p in publicacoes if p["titulo"] and not TITULO_UTILITARIO.match(p["titulo"])]
    publicacoes = marcar_envio(publicacoes, inicio, fim, futuras=metodo == "anp_ano")
    excluidas = filtrar_por_orgao(publicacoes, fonte["orgaos"]) if fonte.get("orgaos") else {}
    saida = {
        "publicacoes": publicacoes,
        "listadas": resultado["listadas"],
        "texto": resultado["texto"][:LIMITE_TEXTO],
        "requisicoes": cliente.requisicoes - antes,
        "aviso": resultado.get("aviso", ""),
        "excluidas_por_orgao": excluidas,
        "paginacao_incompleta": bool(resultado.get("paginacao_incompleta")),
        "vazio_legitimo": bool(resultado.get("vazio_legitimo")),
    }
    if resultado.get("resumo_newsletters") is not None:
        saida["resumo_newsletters"] = resultado["resumo_newsletters"]
    return saida
