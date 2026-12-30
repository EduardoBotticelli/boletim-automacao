"""
Leitura e preenchimento dos templates oficiais dos Radares (.msg do Marketing).

Princípio central: o HTML do template nunca é reconstruído.

O corpo dos .msg é HTML encapsulado em RTF (MS-OXRTFEX). Depois de
desencapsular, temos de volta exatamente o HTML que o Marketing escreveu, com
os estilos, as tabelas, os comentários condicionais do Word e as referências
"cid:" às imagens. Este módulo localiza trechos desse HTML por deslocamento de
bytes e monta a edição final concatenando fatias do original. Nenhum
serializador de HTML é usado: qualquer byte que não seja explicitamente
substituído chega intacto ao arquivo final.

A única exceção controlada são os ajustes de compatibilidade com o Outlook
clássico (ver `ajustar_para_outlook_classico`). São substituições de texto
explícitas, feitas logo depois da leitura do template e antes da análise,
validadas em teste no Outlook clássico e no Outlook web.

Nunca use BeautifulSoup/lxml para gerar a saída: os dois reordenam atributos e
alteram os comentários condicionais do Word, o que quebraria o template.
"""

import html as _html
import re
import unicodedata
from dataclasses import dataclass, field
from email import policy as _policy

import compressed_rtf
import olefile
from RTFDE.deencapsulate import DeEncapsulator


# Propriedades MAPI usadas (MS-OXPROPS / MS-OXMSG).
_PROP_RTF_COMPRIMIDO = "__substg1.0_10090102"
_PROP_ASSUNTO = "0037"
_PROP_ANEXO_CONTENT_ID = "3712"
_PROP_ANEXO_NOME_LONGO = "3707"
_PROP_ANEXO_NOME = "3704"
_PROP_ANEXO_MIME = "370E"
_PROP_ANEXO_DADOS = "__substg1.0_37010102"

TEXTO_SEM_NOTICIAS = (
    "Não foram identificadas atualizações para este Radar no período analisado."
)

@dataclass(frozen=True)
class AvisoSemNoticia:
    """
    Como uma fonte sem notícia no período aparece no sumário.

    O cinza é médio sobre o fundo #D9D9D9 da grade, que é o que o próprio
    template usa nas células. A legenda entra em um segundo parágrafo dentro
    da mesma célula, menor que o nome da fonte (10pt no template), para o
    cinza não ficar por conta própria explicando o que significa.
    """

    cor: str = "#808080"
    texto: str = "Sem publicações nesta edição"
    tamanho: str = "7.5pt"


AVISO_SEM_NOTICIA = AvisoSemNoticia()

_PLACEHOLDER_DATA = "00.00.2026"
_PLACEHOLDER_TITULO = "Título | "
_PLACEHOLDER_LINK = "Acesse a matéria"
_PLACEHOLDER_DESCRICAO = "Descrição"


# ---------------------------------------------------------------------------
# Leitura do .msg
# ---------------------------------------------------------------------------


@dataclass
class Recurso:
    """Imagem embutida do template, copiada byte a byte do .msg."""

    content_id: str
    nome_arquivo: str
    mime: str
    dados: bytes


@dataclass
class Template:
    caminho: str
    assunto: str
    html: str
    recursos: list = field(default_factory=list)


def _ler_propriedade_texto(ole, base, tag):
    """Lê uma propriedade MAPI de texto, testando Unicode e depois ANSI."""
    for sufixo, codificacao in (("001F", "utf-16-le"), ("001E", "latin-1")):
        caminho = f"{base}/__substg1.0_{tag}{sufixo}" if base else f"__substg1.0_{tag}{sufixo}"
        if ole.exists(caminho):
            return ole.openstream(caminho).read().decode(codificacao, "replace")
    return ""


def carregar_template(caminho_msg):
    """
    Abre um .msg e devolve o HTML do corpo mais as imagens embutidas.

    O corpo sai de PR_RTF_COMPRESSED: o Outlook grava o HTML encapsulado em
    RTF, e a desencapsulação devolve o HTML original sem perda. Em seguida
    passam os ajustes de compatibilidade com o Outlook clássico. Como isso
    acontece antes de `analisar`, os deslocamentos usados no preenchimento já
    são os do HTML ajustado.
    """
    ole = olefile.OleFileIO(caminho_msg)
    try:
        if not ole.exists(_PROP_RTF_COMPRIMIDO):
            raise ValueError(
                f"{caminho_msg}: não contém corpo RTF (PR_RTF_COMPRESSED)."
            )

        rtf = compressed_rtf.decompress(ole.openstream(_PROP_RTF_COMPRIMIDO).read())

        desencapsulador = DeEncapsulator(rtf)
        desencapsulador.deencapsulate()

        if desencapsulador.get_content_type() != "html":
            raise ValueError(
                f"{caminho_msg}: o corpo RTF não encapsula HTML "
                f"(tipo: {desencapsulador.get_content_type()})."
            )

        corpo = desencapsulador.html
        if isinstance(corpo, bytes):
            corpo = corpo.decode("utf-8", "replace")

        corpo = ajustar_para_outlook_classico(corpo)

        assunto = _ler_propriedade_texto(ole, "", _PROP_ASSUNTO)

        recursos = []
        storages = {
            entrada[0]
            for entrada in ole.listdir(streams=True, storages=True)
            if entrada[0].startswith("__attach")
        }

        for storage in sorted(storages):
            caminho_dados = f"{storage}/{_PROP_ANEXO_DADOS}"
            if not ole.exists(caminho_dados):
                continue

            content_id = _ler_propriedade_texto(ole, storage, _PROP_ANEXO_CONTENT_ID)
            if not content_id:
                continue

            recursos.append(
                Recurso(
                    content_id=content_id,
                    nome_arquivo=(
                        _ler_propriedade_texto(ole, storage, _PROP_ANEXO_NOME_LONGO)
                        or _ler_propriedade_texto(ole, storage, _PROP_ANEXO_NOME)
                        or content_id.split("@")[0]
                    ),
                    mime=(
                        _ler_propriedade_texto(ole, storage, _PROP_ANEXO_MIME)
                        or "application/octet-stream"
                    ),
                    dados=ole.openstream(caminho_dados).read(),
                )
            )

        return Template(
            caminho=caminho_msg,
            assunto=assunto,
            html=corpo,
            recursos=recursos,
        )
    finally:
        ole.close()


# ---------------------------------------------------------------------------
# Compatibilidade com o Outlook clássico
# ---------------------------------------------------------------------------

# O Outlook clássico desenha o e-mail com o motor do Word, que mede em pontos.
# Medidas quebradas (14.2pt, 21.25pt...) viram frações de pixel na tela e
# abrem frestas de 1px onde aparece o fundo: as "linhas brancas" das faixas.
# Os valores abaixo trocam essas medidas por múltiplos de 3pt, que dão número
# inteiro de pixels nas escalas comuns do Windows. Validado em teste: com essa
# troca as linhas somem no clássico e o web não muda.
_MEDIDAS_ARREDONDADAS = (
    ("padding:14.2pt 14.2pt 14.2pt 14.2pt", "padding:15.0pt 15.0pt 15.0pt 15.0pt"),
    ("padding:5.65pt 5.65pt 5.65pt 5.65pt", "padding:6.0pt 6.0pt 6.0pt 6.0pt"),
    ("height:21.25pt", "height:21.0pt"),
    ("height:22.7pt", "height:24.0pt"),
    ("height:24.1pt", "height:24.0pt"),
    ("height:28.5pt", "height:27.0pt"),
    ("height:78.45pt", "height:78.0pt"),
    ("height:79.35pt", "height:78.0pt"),
    ("height:82.2pt", "height:81.0pt"),
)

# Quebra de linha órfã ao final de link no sumário (ex.: "diário oficial da união <br>").
_BR_FINAL_LINK_SUMARIO = re.compile(r"\s*<br\s*/?>\s*(?=</span>\s*</b>\s*</a>)", re.I)

# Bordas do rodapé na mesma cor do fundo (#152814). Não aparecem, mas no
# clássico somam 1pt que gera fresta.
_BORDA_RODAPE = re.compile(r"border(?:-top|-bottom)?:solid #152814 1\.0pt;?")

# Faixas coloridas de largura total (data, títulos de seção, "navegue pelas
# fontes"). Nelas a altura da linha de texto é fixada em valor inteiro.
_FAIXA = re.compile(
    r"<td width=718 colspan=3 style='width:538\.45pt;"
    r"background:#(?:0C7526|A6A6A6)[^']*'>.*?</td>",
    re.S,
)

_PERGUNTA_AVALIACAO = "Como você avalia esta edição?"
_VERDE_AVALIACAO = "#0C7526"
_ORDEM_BOTOES = ("EXCELENTE", "NEUTRA", "RUIM")

# Botão na alternativa em PNG do template: <a href="URL"><img ... src="cid:X" ... alt=NOME
_BOTAO_PNG = re.compile(
    r"<a href=\"([^\"]+)\"><img\b[^>]*?\bsrc=\"cid:([^\"]+)\"[^>]*?\balt=[\"']?([A-Z]+)"
)


def _altura_de_linha_exata(faixa):
    """Fixa a altura da linha de texto dos parágrafos de uma faixa colorida."""
    altura = "18.0pt" if "font-size:14.0pt" in faixa else "15.0pt"
    regra = f"mso-line-height-rule:exactly;line-height:{altura}"

    def ajustar(encontrado):
        tag = encontrado.group(0)
        if "style='" in tag:
            return tag.replace("style='", f"style='{regra};", 1)
        return tag[:-1] + f" style='{regra}'>"

    return re.sub(r"<p class=MsoNormal[^>]*>", ajustar, faixa)


def _botoes_em_tabela(html_corpo):
    """
    Troca o bloco dos botões de avaliação por uma tabela simples.

    No template, os três botões são objetos flutuantes do Word, em duas
    versões: VML (aponta para .wmz que não vêm no .msg, então os botões somem
    no clássico) e PNG com position:absolute (ignorado pelo Outlook web, então
    os botões saem desalinhados). A tabela de uma linha e três células
    funciona nos dois. Links e imagens são os mesmos do template.

    A tabela e as células levam o verde da faixa, como atributo e como estilo:
    se o clássico abrir alguma fresta em volta dos botões, ela sai verde, e
    não branca.
    """
    posicao = html_corpo.find(_PERGUNTA_AVALIACAO)
    if posicao == -1:
        return html_corpo

    inicio_td = html_corpo.rfind("<td ", 0, posicao)
    fim_abertura = html_corpo.find(">", inicio_td) + 1
    fim_td = html_corpo.find("</td>", posicao)
    if inicio_td == -1 or fim_abertura == 0 or fim_td == -1:
        return html_corpo

    conteudo = html_corpo[fim_abertura:fim_td]
    sem_comentario = re.sub(r"<!--.*?-->", " ", conteudo, flags=re.S)
    botoes = {nome: (url, cid) for url, cid, nome in _BOTAO_PNG.findall(sem_comentario)}

    if set(_ORDEM_BOTOES) - set(botoes):
        raise ValueError(
            "Bloco de avaliação do template mudou: não encontrei os botões "
            f"{sorted(set(_ORDEM_BOTOES) - set(botoes))}."
        )

    abertura = html_corpo[inicio_td:fim_abertura]
    if "bgcolor" not in abertura:
        abertura = abertura.replace("<td ", f'<td bgcolor="{_VERDE_AVALIACAO}" ', 1)

    verde = f'bgcolor="{_VERDE_AVALIACAO}"'
    celulas = []
    for indice, nome in enumerate(_ORDEM_BOTOES):
        url, cid = botoes[nome]
        espaco = 0 if indice == len(_ORDEM_BOTOES) - 1 else 8
        celulas.append(
            f"<td valign=middle {verde} style='background:{_VERDE_AVALIACAO};"
            f"height:30.0pt;padding:0 {espaco}px 0 0'>"
            f'<a href="{url}"><img border=0 width=138 height=38 '
            f"style='display:block;width:1.4375in;height:.3958in' "
            f'src="cid:{cid}" alt={nome}></a></td>'
        )

    novo = (
        "<p class=MsoNormal style='mso-line-height-rule:exactly;line-height:15.0pt;"
        "margin-bottom:9.0pt'><b><span style='font-size:11.0pt;"
        "font-family:\"Arial\",sans-serif;color:white'>"
        f"{_PERGUNTA_AVALIACAO}</span></b></p>"
        f"<table class=MsoNormalTable border=0 cellspacing=0 cellpadding=0 {verde} "
        f"style='background:{_VERDE_AVALIACAO};border-collapse:collapse'>"
        "<tr style='height:30.0pt'>" + "".join(celulas) + "</tr></table>"
    )

    return html_corpo[:inicio_td] + abertura + novo + html_corpo[fim_td:]


def ajustar_para_outlook_classico(html_corpo):
    """
    Ajustes no HTML do template para o Outlook clássico desenhar igual aos
    demais clientes. Todos são substituições de texto explícitas; o resto do
    template fica intacto.

    1. Altura de linha exata nos parágrafos das faixas coloridas.
    2. Medidas arredondadas (padding e alturas) e rodapé sem as bordas da cor
       do fundo: removem as linhas brancas.
    3. Botões de avaliação em tabela simples, na ordem EXCELENTE, NEUTRA,
       RUIM, sem depender de VML nem de position:absolute.

    É idempotente: aplicar duas vezes dá o mesmo resultado.
    """
    if "mso-line-height-rule:exactly" not in html_corpo:
        html_corpo = _FAIXA.sub(
            lambda encontrado: _altura_de_linha_exata(encontrado.group(0)),
            html_corpo,
        )

    for antes, depois in _MEDIDAS_ARREDONDADAS:
        html_corpo = html_corpo.replace(antes, depois)
    html_corpo = _BORDA_RODAPE.sub("", html_corpo)
    html_corpo = _BR_FINAL_LINK_SUMARIO.sub("", html_corpo)

    if "v:shapes=" in html_corpo[html_corpo.find(_PERGUNTA_AVALIACAO) - 6000 :]:
        html_corpo = _botoes_em_tabela(html_corpo)

    return html_corpo


# ---------------------------------------------------------------------------
# Varredura do HTML por deslocamento
# ---------------------------------------------------------------------------


@dataclass
class Tag:
    nome: str
    inicio: int
    fim: int
    fechamento: bool


def _varrer_tags(texto):
    """
    Percorre o HTML e devolve as tags com seus deslocamentos.

    Trata os casos que aparecem no HTML do Word:
    - comentários "<!-- ... -->", que podem conter tags dentro (os blocos
      condicionais "[if !supportLists]") e por isso são pulados inteiros;
    - declarações "<![if !vml]>", que não são comentários;
    - aspas dentro de atributos, para que um ">" dentro de um style não
      encerre a tag por engano.
    """
    tags = []
    posicao = 0
    tamanho = len(texto)

    while posicao < tamanho:
        abertura = texto.find("<", posicao)
        if abertura == -1:
            break

        if texto.startswith("<!--", abertura):
            fim = texto.find("-->", abertura)
            posicao = tamanho if fim == -1 else fim + 3
            continue

        if texto.startswith("<!", abertura) or texto.startswith("<?", abertura):
            fim = texto.find(">", abertura)
            posicao = tamanho if fim == -1 else fim + 1
            continue

        cursor = abertura + 1
        fechamento = texto.startswith("/", cursor)
        if fechamento:
            cursor += 1

        inicio_nome = cursor
        while cursor < tamanho and (texto[cursor].isalnum() or texto[cursor] in ":-_"):
            cursor += 1
        nome = texto[inicio_nome:cursor].lower()

        if not nome:
            posicao = abertura + 1
            continue

        aspas = None
        while cursor < tamanho:
            caractere = texto[cursor]
            if aspas:
                if caractere == aspas:
                    aspas = None
            elif caractere in "\"'":
                aspas = caractere
            elif caractere == ">":
                break
            cursor += 1

        tags.append(Tag(nome=nome, inicio=abertura, fim=cursor + 1, fechamento=fechamento))
        posicao = cursor + 1

    return tags


def _elementos_de_topo(texto, tags, nome_alvo, nome_container, indice_container=0):
    """
    Devolve os (início, fim) dos elementos `nome_alvo` que estão no primeiro
    nível de aninhamento dentro da n-ésima ocorrência de `nome_container`.

    Usado para pegar as linhas (<tr>) da tabela principal sem capturar as
    linhas de tabelas aninhadas.
    """
    profundidade_container = 0
    ocorrencia = -1
    dentro = False
    profundidade_alvo = 0
    inicio_atual = None
    resultado = []

    for tag in tags:
        if tag.nome == nome_container:
            if not tag.fechamento:
                if profundidade_container == 0:
                    ocorrencia += 1
                    dentro = ocorrencia == indice_container
                profundidade_container += 1
            else:
                profundidade_container -= 1
                if profundidade_container == 0:
                    dentro = False
            continue

        if not dentro or tag.nome != nome_alvo:
            continue

        if not tag.fechamento:
            if profundidade_alvo == 0:
                inicio_atual = tag.inicio
            profundidade_alvo += 1
        else:
            profundidade_alvo -= 1
            if profundidade_alvo == 0 and inicio_atual is not None:
                resultado.append((inicio_atual, tag.fim))
                inicio_atual = None

    return resultado


def _filhos_diretos(texto, nome_alvo, inicio, fim):
    """Devolve os (início, fim) dos elementos `nome_alvo` filhos diretos do trecho."""
    trecho = texto[inicio:fim]
    tags = _varrer_tags(trecho)

    profundidade = 0
    inicio_atual = None
    resultado = []

    # Ignora a própria tag externa do trecho.
    for tag in tags[1:]:
        if tag.nome != nome_alvo:
            continue
        if not tag.fechamento:
            if profundidade == 0:
                inicio_atual = tag.inicio
            profundidade += 1
        else:
            profundidade -= 1
            if profundidade == 0 and inicio_atual is not None:
                resultado.append((inicio + inicio_atual, inicio + tag.fim))
                inicio_atual = None

    return resultado


def referencias_cid(html):
    """
    Os cid que o corpo referencia de um jeito que o cliente enxerga.

    Referência dentro de comentário HTML não conta. Isso importa porque o
    Word emite os recursos VML dentro de "<!--[if gte vml 1]> ... <![endif]-->",
    que é comentário de verdade, enquanto a alternativa em PNG fica em
    "<![if !vml]> ... <![endif]>", que não é.

    O Outlook decide o que esconder da lista de anexos casando Content-ID
    com as referências do corpo, e essa varredura ignora comentário. Parte
    referenciada só de dentro de comentário acaba listada como anexo comum.
    """
    sem_comentario = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    return set(re.findall(r"cid:([^\"'\s>)]+)", sem_comentario))


def _texto_visivel(fragmento):
    """Texto legível de um fragmento de HTML, para casar nomes de fontes."""
    sem_comentario = re.sub(r"<!--.*?-->", " ", fragmento, flags=re.S)
    sem_tag = re.sub(r"<[^>]*>", " ", sem_comentario)
    return " ".join(_html.unescape(sem_tag).split())


def _ancora_de_secao(fragmento):
    """
    A âncora que identifica uma seção de fonte dentro de uma linha.

    Só conta âncora que envolve conteúdo: no template, a faixa verde da fonte
    é sempre <a name=X>NOME DA FONTE</a>. Âncora vazia (<a name=X></a>) é
    ponto de destino de link, como a do "VOLTAR AO SUMÁRIO", e não delimita
    seção nenhuma.
    """
    for encontrada in re.finditer(
        r"<a[^>]*\bname=[\"']?([A-Za-z0-9_.-]+)[\"']?[^>]*>", fragmento
    ):
        if fragmento[encontrada.end() :].lstrip().startswith("</a>"):
            continue
        return encontrada

    return None


def normalizar(valor):
    """Minúsculas, sem acento e sem pontuação, para comparar nomes de fontes."""
    texto = "".join(
        caractere
        for caractere in unicodedata.normalize("NFD", str(valor or ""))
        if unicodedata.category(caractere) != "Mn"
    )
    texto = texto.lower().replace("&", " e ")
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    return " ".join(texto.split())


# ---------------------------------------------------------------------------
# Estrutura do template
# ---------------------------------------------------------------------------


@dataclass
class Secao:
    """Uma fonte do Radar: a faixa verde com o nome e a linha das notícias."""

    ancora: str
    nome: str
    inicio_cabecalho: int
    fim_cabecalho: int
    inicio_corpo: int
    fim_corpo: int


@dataclass
class CelulaSumario:
    ancora: str
    nome: str
    inicio: int
    fim: int
    indice_linha: int


@dataclass
class Estrutura:
    linhas: list
    secoes: list
    celulas_sumario: list
    linhas_sumario: dict
    posicao_data: int


def analisar(html_template):
    """Localiza no HTML do template a data, o sumário e as seções de fontes."""
    tags = _varrer_tags(html_template)
    linhas = _elementos_de_topo(html_template, tags, "tr", "table", 0)

    if not linhas:
        raise ValueError("Template sem tabela principal reconhecível.")

    posicao_data = html_template.find(_PLACEHOLDER_DATA)

    secoes = []
    indices_cabecalho = []

    for indice, (inicio, fim) in enumerate(linhas):
        encontrada = _ancora_de_secao(html_template[inicio:fim])
        if not encontrada:
            continue

        if indice + 1 >= len(linhas):
            raise ValueError(
                f"Seção '{encontrada.group(1)}' sem linha de notícias no template."
            )

        inicio_corpo, fim_corpo = linhas[indice + 1]
        secoes.append(
            Secao(
                ancora=encontrada.group(1),
                nome=_texto_visivel(html_template[inicio:fim]),
                inicio_cabecalho=inicio,
                fim_cabecalho=fim,
                inicio_corpo=inicio_corpo,
                fim_corpo=fim_corpo,
            )
        )
        indices_cabecalho.append(indice)

    if not secoes:
        raise ValueError("Template sem seções de fonte (nenhuma âncora encontrada).")

    # O sumário é tudo que vem antes da primeira seção. Só entram no mapa as
    # células que correspondem a uma seção de fonte: as demais linhas dessa
    # faixa (data da edição, banner, rótulos) nunca podem ser removidas.
    primeiro_cabecalho = indices_cabecalho[0]
    ancoras_validas = {secao.ancora for secao in secoes}
    nomes_validos = {normalizar(secao.nome): secao.ancora for secao in secoes}

    celulas = []
    linhas_sumario = {}

    for indice in range(primeiro_cabecalho):
        inicio, fim = linhas[indice]
        identificadas = []

        for inicio_celula, fim_celula in _filhos_diretos(
            html_template, "td", inicio, fim
        ):
            fragmento = html_template[inicio_celula:fim_celula]
            encontrada = re.search(r"href=[\"']?#([A-Za-z0-9_.-]+)", fragmento)
            nome = _texto_visivel(fragmento)

            if encontrada and encontrada.group(1) in ancoras_validas:
                ancora = encontrada.group(1)
            elif normalizar(nome) in nomes_validos:
                # Entrada do sumário sem link interno: casa pelo nome da fonte.
                ancora = nomes_validos[normalizar(nome)]
            else:
                continue

            identificadas.append(
                CelulaSumario(
                    ancora=ancora,
                    nome=nome,
                    inicio=inicio_celula,
                    fim=fim_celula,
                    indice_linha=indice,
                )
            )

        if identificadas:
            celulas.extend(identificadas)
            linhas_sumario[indice] = (inicio, fim, len(identificadas))

    return Estrutura(
        linhas=linhas,
        secoes=secoes,
        celulas_sumario=celulas,
        linhas_sumario=linhas_sumario,
        posicao_data=posicao_data,
    )


# ---------------------------------------------------------------------------
# Preenchimento
# ---------------------------------------------------------------------------


def _escapar(valor):
    return _html.escape(str(valor or ""), quote=True)


def _unidades_de_noticia(html_template, secao):
    """Os parágrafos de notícia dentro da linha de corpo de uma seção."""
    return _filhos_diretos(
        html_template, "p", secao.inicio_corpo, secao.fim_corpo
    )


_ESTILO_LINK_NOTICIA = (
    'font-size:11.0pt;font-family:"Arial",sans-serif;'
    "color:#7F7F7F;text-decoration:none"
)

_RE_PLACEHOLDERS_UNIDADE = re.compile(
    re.escape(_PLACEHOLDER_TITULO)
    + r"|"
    + re.escape(_PLACEHOLDER_LINK)
    + r"(?:<b>\s*<br\s*/?>\s*</b>|<br\s*/?>)?"
    + r"|"
    + re.escape(_PLACEHOLDER_DESCRICAO)
)


def _link_noticia(url, texto):
    """Monta link de notícia com estilo inline explícito no <a> e no <span> interno."""
    return (
        f'<a href="{_escapar(url)}" target="_blank" rel="noopener noreferrer" '
        f"style='{_ESTILO_LINK_NOTICIA}'>"
        f"<span style='{_ESTILO_LINK_NOTICIA}'>{_escapar(texto)}</span></a>"
    )


def _ajustar_margens_paragrafo_noticia(paragrafo_html, ultimo=False):
    """Garante margin-top:0cm inline e, no último item da seção, margin-bottom:0cm."""
    abertura = re.match(r"<p\b[^>]*>", paragrafo_html)
    if not abertura:
        return paragrafo_html
    tag = abertura.group(0)
    nova = tag
    if not re.search(r"(?<![-\w])margin-top\s*:", nova, re.I):
        nova = re.sub(
            r"style=(['\"])",
            lambda m: f"style={m.group(1)}margin-top:0cm;",
            nova,
            count=1,
        )
    if ultimo:
        atualizada = re.sub(
            r"(?<![-\w])margin-bottom\s*:\s*[\d.]+(?:pt|cm|px)?",
            "margin-bottom:0cm",
            nova,
            count=1,
            flags=re.I,
        )
        if atualizada == nova:
            atualizada = re.sub(
                r"style=(['\"])",
                lambda m: f"style={m.group(1)}margin-bottom:0cm;",
                nova,
                count=1,
            )
        nova = atualizada
    if nova == tag:
        return paragrafo_html
    return nova + paragrafo_html[len(tag) :]


def _preencher_unidade(modelo, noticia, ultimo=False):
    """
    Preenche uma cópia do parágrafo de notícia do template em passagem única.

    Título, link e descrição são substituídos em uma única varredura (evita
    colisão caso o texto de um campo contenha outro placeholder). Todo o resto
    do parágrafo (estilos, marcador da lista, estrutura) vem do template.
    """
    titulo_txt = str(noticia.get("titulo") or "")
    url = str(noticia.get("url") or "").strip()
    resumo_txt = str(noticia.get("resumo") or "").strip()
    bloco_grupo = _bloco_atos_do_grupo(noticia, tem_resumo=bool(resumo_txt))
    corpo_descricao = (_escapar(resumo_txt) if resumo_txt else "") + bloco_grupo

    def substituir(encontrado):
        trecho = encontrado.group(0)
        if trecho == _PLACEHOLDER_TITULO:
            return _escapar(titulo_txt) + " | " if url else _escapar(titulo_txt)
        if trecho.startswith(_PLACEHOLDER_LINK):
            sufixo_br = trecho[len(_PLACEHOLDER_LINK) :]
            link_html = _link_noticia(url, _PLACEHOLDER_LINK) if url else ""
            if corpo_descricao:
                return link_html + sufixo_br
            return link_html
        return corpo_descricao

    preenchido = _RE_PLACEHOLDERS_UNIDADE.sub(substituir, modelo)
    return _ajustar_margens_paragrafo_noticia(preenchido, ultimo=ultimo)


def _bloco_trecho(noticia):
    """
    O trecho do ato do DOU não é exibido no e-mail final (permanece apenas no
    boletim.json para uso do portal de curadoria).
    """
    return ""


def _bloco_atos_do_grupo(noticia, tem_resumo=False):
    """
    Lista inline dos atos de um grupo do DOU em Arial 11pt herdado do template,
    com cada número linkado e separador ' · '. Notícia que não é grupo não muda.
    """
    atos = noticia.get("atos_do_grupo") or []
    if not atos:
        return ""
    partes = []
    for ato in atos:
        numero = str(ato.get("numero") or "").strip()
        rotulo = f"nº {numero}" if numero else str(ato.get("titulo") or "Ato").strip()[:60]
        url_ato = str(ato.get("url") or "").strip()
        item_html = _link_noticia(url_ato, rotulo) if url_ato else _escapar(rotulo)
        distintivo = str(ato.get("distintivo") or "").strip()
        if distintivo:
            item_html += f" ({_escapar(distintivo)})"
        partes.append(item_html)
    quebra = "<br>" if tem_resumo else ""
    return f"{quebra}Atos: " + " · ".join(partes)


def _unidade_sem_noticias(modelo, mensagem):
    """
    Linha usada quando o Radar não tem notícias no período: parágrafo limpo
    em Arial 11pt preto, sem bullet, sem negrito e sem <br> órfão.
    """
    if modelo.lstrip().startswith("<p"):
        return (
            "<p class=MsoNormal style='margin-top:0cm;margin-right:0cm;"
            "margin-bottom:0cm;margin-left:0cm'>"
            "<span style='font-size:11.0pt;font-family:\"Arial\",sans-serif;"
            f"color:black'>{_escapar(mensagem)}<o:p></o:p></span></p>"
        )

    def substituir(encontrado):
        trecho = encontrado.group(0)
        if trecho == _PLACEHOLDER_TITULO:
            return _escapar(mensagem)
        return ""

    return _RE_PLACEHOLDERS_UNIDADE.sub(substituir, modelo)


_COR_PRETA = re.compile(r"color:(?:black|#000000|#000)\b")


def _legenda_sem_noticia(fragmento, aviso):
    """
    Acrescenta, dentro da mesma célula, a linha "Sem publicações nesta
    edição" abaixo do nome da fonte.

    O parágrafo novo é uma cópia da tag de abertura do parágrafo do nome, com
    a mesma classe e o mesmo alinhamento do template, e o texto vai em um
    <span> com estilo em linha — a mesma forma que o template usa, que é a
    que o Outlook preserva. Sem versalete e sem negrito: é legenda, não
    outro nome de fonte.

    A célula em si não é tocada: largura, altura declarada, bordas e fundo
    continuam sendo os do template.
    """
    if not aviso.texto:
        return fragmento

    abertura = re.search(r"<p\b[^>]*>", fragmento)
    fechamento = fragmento.rfind("</td>")
    if not abertura or fechamento == -1:
        return fragmento

    legenda = (
        abertura.group(0)
        + "<span style='font-size:%s;font-family:\"Arial\",sans-serif;"
        "color:%s'>%s<o:p></o:p></span></p>"
        % (aviso.tamanho, aviso.cor, _escapar(aviso.texto))
    )

    return fragmento[:fechamento] + legenda + fragmento[fechamento:]


def _celula_sem_noticia(fragmento, aviso):
    """
    A célula do sumário de uma fonte que não teve notícia no período.

    Tira o link — não existe seção para onde ir —, troca a cor do texto pelo
    cinza e escreve a legenda embaixo. Todo o resto vem intacto do template:
    a célula com largura, fundo e bordas, o versalete, o espaçamento entre
    letras e a fonte.
    """
    cor = aviso.cor
    abertura = re.search(r'<a\b[^>]*href=["\']?#[^"\'>]+["\']?[^>]*>', fragmento)
    if abertura:
        fechamento = fragmento.find("</a>", abertura.end())
        if fechamento != -1:
            fragmento = (
                fragmento[: abertura.start()]
                + fragmento[abertura.end() : fechamento]
                + fragmento[fechamento + len("</a>") :]
            )

    if _COR_PRETA.search(fragmento):
        fragmento = _COR_PRETA.sub("color:" + cor, fragmento)
        return _legenda_sem_noticia(fragmento, aviso)

    # Célula que não declara cor: o cinza entra por fora, envolvendo o
    # conteúdo, sem tocar no <td> nem no que há dentro.
    abertura_td = re.match(r"<td\b[^>]*>", fragmento)
    fim_td = fragmento.rfind("</td>")
    if not abertura_td or fim_td == -1:
        return fragmento

    fragmento = (
        fragmento[: abertura_td.end()]
        + f"<span style='color:{cor}'>"
        + fragmento[abertura_td.end() : fim_td]
        + "</span>"
        + fragmento[fim_td:]
    )

    return _legenda_sem_noticia(fragmento, aviso)


def _corpo_preenchido(html_template, secao, noticias, mensagem_vazio=None):
    """Reescreve a linha de notícias de uma seção mantendo a linha original."""
    unidades = _unidades_de_noticia(html_template, secao)
    if not unidades:
        raise ValueError(
            f"Seção '{secao.ancora}': linha de notícias sem parágrafo de modelo."
        )

    modelo = html_template[unidades[0][0] : unidades[0][1]]

    if mensagem_vazio is not None:
        conteudo = _unidade_sem_noticias(modelo, mensagem_vazio)
    else:
        # Regra: duplicar a estrutura já existente e descartar as sobras.
        ultimo_idx = len(noticias) - 1
        conteudo = "".join(
            _preencher_unidade(modelo, item, ultimo=(indice == ultimo_idx))
            for indice, item in enumerate(noticias)
        )

    antes = html_template[secao.inicio_corpo : unidades[0][0]]
    depois = html_template[unidades[-1][1] : secao.fim_corpo]

    return antes + conteudo + depois


def preencher(
    html_template,
    estrutura,
    data_edicao,
    noticias_por_ancora,
    ancoras_opcionais=(),
    aviso=AVISO_SEM_NOTICIA,
):
    """
    Devolve o HTML da edição final.

    `noticias_por_ancora` mapeia a âncora da seção para a lista de notícias
    aprovadas. Seções ausentes do mapa (ou com lista vazia) são removidas do
    corpo: o Radar mostra só o que tem conteúdo.

    O sumário, ao contrário, lista todas as fontes previstas no template. A
    que teve notícia continua com o link para a seção; a que não teve aparece
    em cinza, sem link e com a legenda do `aviso` logo abaixo do nome,
    dizendo a quem lê que a fonte foi consultada e não houve publicação
    relevante. Como nenhuma célula sai, a grade de três células por linha
    fica intacta.

    `ancoras_opcionais` são as âncoras que não representam fonte consultada e
    por isso continuam saindo do sumário quando não têm notícia — hoje, a
    faixa "Outras publicações". Se a âncora opcional divide a linha com
    outras fontes, a célula dela fica em branco em vez de sumir, para a
    grade continuar com três células; se a linha era só dela, a linha inteira
    sai.

    Quando nenhuma seção tem notícia, o template é preservado e uma única
    seção exibe a mensagem padrão, com o sumário inteiro em cinza.
    """
    com_noticias = [
        secao
        for secao in estrutura.secoes
        if noticias_por_ancora.get(secao.ancora)
    ]
    radar_vazio = not com_noticias

    ancoras_mantidas = {secao.ancora for secao in com_noticias}
    opcionais = set(ancoras_opcionais or ())

    # Sumário: a fonte sem notícia continua listada, só que em cinza e sem
    # link. Saem do sumário apenas as âncoras opcionais sem notícia, que não
    # são fonte consultada. Uma linha que perde todas as células é removida
    # inteira, para não deixar faixa vazia.
    celulas_removidas = {
        (celula.inicio, celula.fim)
        for celula in estrutura.celulas_sumario
        if celula.ancora not in ancoras_mantidas and celula.ancora in opcionais
    }

    celulas_sem_noticia = {
        (celula.inicio, celula.fim)
        for celula in estrutura.celulas_sumario
        if celula.ancora not in ancoras_mantidas and celula.ancora not in opcionais
    }

    linhas_esvaziadas = set()
    for indice, (_, _, total) in estrutura.linhas_sumario.items():
        removidas = sum(
            1
            for celula in estrutura.celulas_sumario
            if celula.indice_linha == indice
            and (celula.inicio, celula.fim) in celulas_removidas
        )
        if removidas == total:
            linhas_esvaziadas.add(indice)

    # Monta a saída concatenando fatias do template original.
    partes = []
    cursor = 0

    def emitir_ate(posicao):
        nonlocal cursor
        if posicao > cursor:
            partes.append(html_template[cursor:posicao])
        cursor = max(cursor, posicao)

    # 1. Data da edição.
    if estrutura.posicao_data != -1:
        emitir_ate(estrutura.posicao_data)
        partes.append(_escapar(data_edicao))
        cursor = estrutura.posicao_data + len(_PLACEHOLDER_DATA)

    # 2. Sumário.
    for indice in sorted(estrutura.linhas_sumario):
        inicio_linha, fim_linha, _ = estrutura.linhas_sumario[indice]
        if indice in linhas_esvaziadas:
            emitir_ate(inicio_linha)
            cursor = fim_linha
            continue
        for celula in estrutura.celulas_sumario:
            if celula.indice_linha != indice:
                continue
            chave = (celula.inicio, celula.fim)
            if chave in celulas_removidas:
                # A célula é esvaziada, não retirada: tirar o <td> deixaria a
                # linha com duas células e quebraria a grade de três. A célula
                # vazia é uma das duas formas que os próprios templates usam
                # quando sobra posição na grade.
                emitir_ate(celula.inicio)
                abertura = re.match(
                    r"<td\b[^>]*>", html_template[celula.inicio : celula.fim]
                )
                if abertura:
                    partes.append(abertura.group(0) + "</td>")
                cursor = celula.fim
            elif chave in celulas_sem_noticia:
                emitir_ate(celula.inicio)
                partes.append(
                    _celula_sem_noticia(
                        html_template[celula.inicio : celula.fim], aviso
                    )
                )
                cursor = celula.fim

    # 3. Seções.
    for posicao, secao in enumerate(estrutura.secoes):
        noticias = noticias_por_ancora.get(secao.ancora) or []

        if radar_vazio and posicao == 0:
            # Radar sem nada no período: some a faixa verde com o nome da
            # fonte (não há notícia dela) e fica só a linha com a mensagem,
            # montada a partir do parágrafo do próprio template.
            emitir_ate(secao.inicio_cabecalho)
            partes.append(
                _corpo_preenchido(
                    html_template, secao, [], mensagem_vazio=TEXTO_SEM_NOTICIAS
                )
            )
            cursor = secao.fim_corpo
            continue

        if not noticias:
            # Remove a faixa da fonte e a linha de notícias dela.
            emitir_ate(secao.inicio_cabecalho)
            cursor = secao.fim_corpo
            continue

        emitir_ate(secao.inicio_corpo)
        partes.append(_corpo_preenchido(html_template, secao, noticias))
        cursor = secao.fim_corpo

    partes.append(html_template[cursor:])
    return "".join(partes)


# ---------------------------------------------------------------------------
# Artefatos de saída
# ---------------------------------------------------------------------------

# Política de serialização da mensagem: quebras de linha CRLF, como exige o
# padrão de e-mail. Com LF isolado, a importação no Exchange (Graph, criação
# de rascunho por MIME) interpreta errado o quoted-printable e corrompe o
# HTML ("nes=a edição", cid quebrado). Usada na raiz e nas subpartes, para que
# as_bytes()/bytes() já saiam em CRLF sem depender de quem grava o arquivo.
_POLITICA_EML = _policy.SMTP


def montar_eml(
    assunto,
    html_corpo,
    recursos,
    data_cabecalho=None,
    remetente="",
    destinatario="",
):
    """
    Monta a mensagem final como .eml (RFC 5322), pronta para envio.

    A estrutura espelha o que o .msg oficial declara para os anexos
    (PR_ATTACH_FLAGS = ATT_MHTML_REF, PR_ATTACHMENT_HIDDEN = 1,
    PR_RENDERING_POSITION = -1): imagem embutida, referenciada pelo corpo,
    que não aparece na lista de anexos.

        multipart/related; type="multipart/alternative"
          multipart/alternative
            text/plain
            text/html
          image/*  (Content-Disposition: inline + Content-ID)

    O multipart/related por fora é o formato que o próprio Outlook gera e
    deixa as imagens visíveis para o corpo HTML qualquer que seja a
    alternativa escolhida pelo cliente. O "type" diz qual é a parte raiz.

    Cada imagem vai com disposição "inline": com "attachment" o Outlook
    lista as doze imagens como anexos e não as resolve no corpo, que foi
    exatamente o defeito observado.

    A mensagem sai com a política SMTP (CRLF). Para gravar, use
    `eml_em_bytes(mensagem)`.

    Usa apenas a biblioteca padrão: roda em qualquer Linux, inclusive no
    runner do GitHub Actions.
    """
    from email.message import EmailMessage, MIMEPart
    from email.utils import formatdate, make_msgid

    mensagem = EmailMessage(policy=_POLITICA_EML)
    # O assunto vem do .msg; espaço sobrando nas pontas (caso do Radar de
    # Mercado de Capitais) sai aqui.
    mensagem["Subject"] = " ".join(str(assunto or "").split())
    mensagem["Date"] = data_cabecalho or formatdate(localtime=True)
    mensagem["Message-ID"] = make_msgid(domain="ldr.com.br")

    if remetente:
        mensagem["From"] = remetente
    if destinatario:
        mensagem["To"] = destinatario

    # Não usar X-Unsent aqui. Ele faz o Outlook abrir o arquivo em modo de
    # composição, que passa o corpo pelo editor do Word, e o editor normaliza
    # o CSS do template: descarta font-variant:small-caps (o sumário aparece
    # em minúsculas) e recolore os hiperlinks com a cor do tema. Sem o
    # cabeçalho, o Outlook abre em modo de leitura e a edição sai igual ao
    # template do Marketing.

    # Corpo: texto puro para quem não renderiza HTML, e o HTML do template.
    # Vai em MIMEPart (e não EmailMessage) para as subpartes não ganharem um
    # MIME-Version próprio: esse cabeçalho é só da raiz.
    alternativa = MIMEPart(policy=_POLITICA_EML)
    alternativa.set_content(
        _texto_visivel(html_corpo) or assunto,
        subtype="plain",
        charset="utf-8",
    )
    alternativa.add_alternative(html_corpo, subtype="html", charset="utf-8")

    # A árvore é montada à mão: make_related() se recusa a converter um
    # multipart/alternative já existente em multipart/related.
    mensagem.set_type("multipart/related")
    mensagem.set_param("type", "multipart/alternative")
    mensagem.attach(alternativa)

    # Só entram na mensagem os recursos que o corpo referencia fora de
    # comentário. Com os botões em tabela, os .wmz do VML não são mais
    # referenciados e ficam de fora; sem esse filtro apareceriam como anexos.
    visiveis = referencias_cid(html_corpo)

    for recurso in recursos:
        if recurso.content_id not in visiveis:
            continue

        tipo, _, subtipo = recurso.mime.partition("/")
        parte = MIMEPart(policy=_POLITICA_EML)
        parte.set_content(
            recurso.dados,
            maintype=tipo or "application",
            subtype=subtipo or "octet-stream",
            cid=f"<{recurso.content_id}>",
            filename=recurso.nome_arquivo,
            disposition="inline",
        )
        mensagem.attach(parte)

    return mensagem


def eml_em_bytes(mensagem):
    """
    Os bytes do .eml, com toda quebra de linha em CRLF.

    Grave sempre com isto (em modo binário, "wb"). Não use as_string() com
    arquivo em modo texto: em alguns ambientes as quebras são convertidas.
    """
    return mensagem.as_bytes(policy=_POLITICA_EML)


def conferir_eml(mensagem):
    """
    Confere a estrutura da mensagem antes de gravar.

    Devolve a lista de problemas encontrados; vazia quer dizer que a
    mensagem está no formato que o Outlook embute. É uma rede de segurança
    contra regressão na montagem MIME.
    """
    problemas = []

    if mensagem.get_content_type() != "multipart/related":
        problemas.append(
            f"a raiz é {mensagem.get_content_type()}, deveria ser multipart/related"
        )

    if mensagem.get_param("type") != "multipart/alternative":
        problemas.append(
            'o multipart/related não declara type="multipart/alternative"'
        )

    for cabecalho in ("Subject", "Date", "Message-ID"):
        if not mensagem.get(cabecalho):
            problemas.append(f"falta o cabeçalho {cabecalho}")

    assunto = str(mensagem.get("Subject") or "")
    if assunto != assunto.strip():
        problemas.append("o assunto começa ou termina com espaço")

    if mensagem.get("X-Unsent"):
        problemas.append(
            "a mensagem tem X-Unsent, que faz o Outlook abrir em modo de "
            "composição e descaracterizar o CSS do template"
        )

    dados = eml_em_bytes(mensagem)
    if dados.count(b"\n") != dados.count(b"\r\n"):
        problemas.append(
            "o .eml tem quebra de linha LF isolada; o Exchange corrompe o "
            "quoted-printable na importação"
        )

    corpo = mensagem.get_body(preferencelist=("html",))
    if corpo is None:
        problemas.append("a mensagem não tem corpo HTML")
        return problemas

    conteudo = corpo.get_content()
    referenciados = referencias_cid(conteudo)

    if "v:shapes=" in conteudo and _PERGUNTA_AVALIACAO in conteudo:
        problemas.append(
            "os botões de avaliação ainda estão no formato do Word "
            "(somem no Outlook clássico); falta ajustar_para_outlook_classico"
        )

    for medida in ("14.2pt", "22.7pt", "78.45pt"):
        if medida in conteudo:
            problemas.append(
                f"o corpo ainda tem medidas quebradas ({medida}), que geram linhas "
                "brancas no Outlook clássico"
            )

    embutidos = {}
    for parte in mensagem.walk():
        identificador = parte.get("Content-ID")
        if not identificador:
            continue

        if not (identificador.startswith("<") and identificador.endswith(">")):
            problemas.append(f"Content-ID fora do formato <...>: {identificador}")

        disposicao = (parte.get_content_disposition() or "").lower()
        if disposicao != "inline":
            problemas.append(
                f"{identificador} está como '{disposicao or 'sem disposição'}', "
                "deveria ser inline"
            )

        if parte.get("Content-Transfer-Encoding", "").lower() != "base64":
            problemas.append(
                f"{identificador} não está em base64"
            )

        embutidos[identificador.strip("<>")] = parte

    faltando = sorted(referenciados - set(embutidos))
    if faltando:
        problemas.append(f"cid sem parte correspondente: {faltando}")

    sobrando = sorted(set(embutidos) - referenciados)
    if sobrando:
        problemas.append(f"parte embutida sem referência no corpo: {sobrando}")

    anexos = [
        parte.get_filename() or parte.get_content_type()
        for parte in mensagem.walk()
        if (parte.get_content_disposition() or "").lower() == "attachment"
    ]
    if anexos:
        problemas.append(f"a mensagem tem anexo visível: {anexos}")

    return problemas


def html_para_previa(html_corpo, pasta_recursos):
    """
    Versão do HTML em que as referências "cid:" apontam para os arquivos de
    imagem gravados em disco, para conferir a edição no navegador.

    É uma troca mecânica do atributo src. O corpo, os estilos e a estrutura
    continuam sendo os do template; o .eml é que carrega o corpo original.
    """

    def trocar(encontrada):
        content_id = encontrada.group(1)
        nome = content_id.split("@")[0]
        return f'src="{pasta_recursos}/{nome}"'

    return re.sub(r'src="cid:([^"]+)"', trocar, html_corpo)
