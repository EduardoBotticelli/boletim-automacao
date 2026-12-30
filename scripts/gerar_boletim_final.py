"""
Gera os nove Radares finais em HTML após a revisão no portal.

Entradas:
- output/boletim.json
- output/decisoes_alice.json
- templates/Template_Radar *.msg (templates oficiais do Marketing)
- templates/mapeamento_radares.json

Saídas:
- output/email_<slug>.eml (mensagem pronta para envio, corpo do template)
- output/email_<slug>.html (mesma edição, para conferência no navegador)
- output/recursos_radar/ (imagens dos templates)
- output/resumo_geracao_final.json

Princípios:
- mantém os nove slugs técnicos;
- não publica itens sem decisão aprovada;
- aceita edições de título, resumo, URL, fonte, data e Radares;
- publica itens adicionados manualmente no portal, que chegam com o conteúdo
  embutido na própria decisão por não existirem no boletim.json;
- ignora itens rejeitados;
- não exibe metadados técnicos de IA, filtros ou auditoria;
- usa integralmente o template oficial de cada Radar: o HTML não é recriado
  aqui, apenas preenchido (ver scripts/templates_radar.py);
- não sobrescreve e-mails finais se o arquivo de decisões estiver ausente,
  inválido ou não representar uma revisão concluída;
- grava os arquivos de forma atômica.
"""

import datetime
import html
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ajustes_templates
import coleta_dou
import templates_radar


BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "output"
TEMPLATES_DIR = BASE_DIR / "templates"
MAPEAMENTO_PATH = TEMPLATES_DIR / "mapeamento_radares.json"
BOLETIM_PATH = OUTPUT_DIR / "boletim.json"
DECISOES_PATH = OUTPUT_DIR / "decisoes_alice.json"
RESUMO_PATH = OUTPUT_DIR / "resumo_geracao_final.json"
RECURSOS_DIRNAME = "recursos_radar"

SLUGS = [
    "trabalhista-empresarial",
    "direito-tributario",
    "societario-ma",
    "mercado-capitais-fundos",
    "regulatorio-oleo-gas",
    "imobiliario-infraestrutura",
    "ambiental-esg",
    "propriedade-intelectual",
    "contencioso-civel",
]

NOMES_PADRAO = {
    "trabalhista-empresarial": "Radar Trabalhista Empresarial",
    "direito-tributario": "Radar Tributário",
    "societario-ma": "Radar Societário, Fusões e Aquisições",
    "mercado-capitais-fundos": "Radar Mercado de Capitais e Fundos de Investimento",
    "regulatorio-oleo-gas": "Radar Regulatório e Óleo e Gás",
    "imobiliario-infraestrutura": "Radar Negócios Imobiliários e Infraestrutura",
    "ambiental-esg": "Radar Ambiental e ESG",
    "propriedade-intelectual": (
        "Radar Propriedade Intelectual, Tecnologia e Privacidade"
    ),
    "contencioso-civel": "Radar Solução de Conflitos",
}

MESES_PT = [
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
]

STATUS_APROVADOS = {
    "aprovado",
    "aprovada",
    "aprovar",
    "approved",
    # O portal classifica como "ajustado" o item aprovado cujos Radares foram
    # alterados na curadoria. Continua sendo uma aprovação.
    "ajustado",
    "ajustada",
    "editado",
    "editada",
    "mantido",
    "mantida",
    "incluir",
    "incluido",
    "incluida",
    "publicar",
    "publicado",
    "publicada",
    "sim",
    "true",
    "1",
}

STATUS_REJEITADOS = {
    "rejeitado",
    "rejeitada",
    "rejeitar",
    "reprovado",
    "reprovada",
    "excluir",
    "excluido",
    "excluida",
    "remover",
    "descartado",
    "descartada",
    "não",
    "nao",
    "false",
    "0",
}

CAMPOS_STATUS = [
    "status",
    "decisao",
    "decisão",
    "acao",
    "ação",
    "resultado",
    "aprovado",
    "aprovada",
    "incluir",
    "publicar",
]

CAMPOS_IDENTIFICADOR = [
    "id_consulta_mme",
    "id",
    "item_id",
    "itemId",
    "id_item",
    "hash",
    "chave",
]

CAMPOS_LISTA_DECISOES = [
    "decisoes",
    "decisões",
    "itens",
    "items",
    "revisoes",
    "revisões",
]

# Onde procurar o conteúdo de um item adicionado manualmente no portal.
CAMPOS_ITEM_EMBUTIDO = [
    "noticia",
    "notícia",
    "item",
    "item_manual",
    "conteudo",
    "conteúdo",
]


def escapar(valor):
    if valor is None:
        return ""
    return html.escape(str(valor), quote=True)


def texto_limpo(valor):
    return " ".join(str(valor or "").split()).strip()


def normalizar_texto(valor):
    texto = texto_limpo(valor).lower()
    substituicoes = str.maketrans(
        "áàâãéêíóôõúüç",
        "aaaaeeiooouuc",
    )
    return texto.translate(substituicoes)


def slug_valido(valor):
    return texto_limpo(valor) in SLUGS


def lista_slugs(valor):
    if isinstance(valor, str):
        candidatos = re.split(r"[,;|]", valor)
    elif isinstance(valor, list):
        candidatos = valor
    else:
        candidatos = []

    vistos = set()
    resultado = []

    for candidato in candidatos:
        slug = texto_limpo(candidato)
        if slug in SLUGS and slug not in vistos:
            vistos.add(slug)
            resultado.append(slug)

    return resultado


def url_segura(valor):
    url = texto_limpo(valor)
    if not url:
        return ""

    try:
        analisada = urlparse(url)
    except ValueError:
        return ""

    if analisada.scheme not in {"http", "https"} or not analisada.netloc:
        return ""

    return url


def carregar_json(caminho, nome):
    if not caminho.exists():
        raise SystemExit(f"ERRO: {nome} não encontrado em {caminho}")

    try:
        with caminho.open("r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except json.JSONDecodeError as erro:
        raise SystemExit(f"ERRO: {nome} contém JSON inválido: {erro}") from erro

    return dados


def escrever_texto_atomico(caminho, conteudo):
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(conteudo, encoding="utf-8")
    os.replace(temporario, caminho)


def escrever_bytes_atomico(caminho, dados):
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_bytes(dados)
    os.replace(temporario, caminho)


def escrever_json_atomico(caminho, dados):
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporario, caminho)


def extrair_lista_decisoes(dados):
    if isinstance(dados, list):
        return [item for item in dados if isinstance(item, dict)], {}

    if not isinstance(dados, dict):
        return [], {}

    for campo in CAMPOS_LISTA_DECISOES:
        valor = dados.get(campo)
        if isinstance(valor, list):
            return [item for item in valor if isinstance(item, dict)], dados

    # Compatibilidade com objeto indexado por ID/URL/título.
    candidatos = []
    for chave, valor in dados.items():
        if isinstance(valor, dict):
            copia = dict(valor)
            copia.setdefault("chave", chave)
            candidatos.append(copia)

    return candidatos, dados


def revisao_concluida(metadados, decisoes):
    """
    Bloqueia apenas marcações explícitas de revisão incompleta.

    Isso mantém compatibilidade com a versão antiga do portal, que pode não
    gravar um campo global de conclusão, sem permitir que um arquivo marcado
    como rascunho gere os e-mails finais.
    """
    campos = [
        "revisao_concluida",
        "revisão_concluída",
        "finalizado",
        "finalizada",
        "concluido",
        "concluida",
        "confirmado",
        "confirmada",
        "status_revisao",
        "status",
    ]

    for campo in campos:
        if campo not in metadados:
            continue

        valor = metadados.get(campo)
        if isinstance(valor, bool):
            return valor

        normalizado = normalizar_texto(valor)
        if normalizado in STATUS_APROVADOS | {
            "concluido",
            "concluida",
            "finalizado",
            "finalizada",
        }:
            return True
        if normalizado in STATUS_REJEITADOS | {
            "rascunho",
            "pendente",
            "em revisao",
            "aberto",
        }:
            return False

    return bool(decisoes)


def obter_status(decisao):
    for campo in CAMPOS_STATUS:
        if campo not in decisao:
            continue

        valor = decisao.get(campo)
        if isinstance(valor, bool):
            return "aprovado" if valor else "rejeitado"

        normalizado = normalizar_texto(valor)
        if normalizado in STATUS_APROVADOS:
            return "aprovado"
        if normalizado in STATUS_REJEITADOS:
            return "rejeitado"

    return "indefinido"


_RE_ID_MME = re.compile(r"Consulta P[uú]blica MME n[ºo°]\s*(\d+)\b", re.I)


def identificador_mme(registro):
    """
    Devolve o identificador inteiro oficial de uma consulta MME quando o item
    ou decisao pertence a 'MME | Consultas Públicas' (ou traz 'id_consulta_mme').
    """
    if not isinstance(registro, dict):
        return None
    valor = registro.get("id_consulta_mme")
    if isinstance(valor, int) and not isinstance(valor, bool) and valor > 0:
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        numero = int(valor.strip())
        if numero > 0:
            return numero

    fonte = normalizar_texto(registro.get("fonte") or registro.get("fonte_original"))
    url = url_segura(
        registro.get("url") or registro.get("link") or registro.get("url_original")
    ).lower()
    if fonte != "mme | consultas publicas" and "consultas-publicas.mme.gov.br" not in url:
        return None

    for campo in ("titulo_original", "titulo", "resumo", "descricao"):
        texto = str(registro.get(campo) or "")
        achado = _RE_ID_MME.search(texto)
        if achado:
            return int(achado.group(1))
    return None


def identificador_explicito(registro):
    for campo in CAMPOS_IDENTIFICADOR:
        valor = texto_limpo(registro.get(campo))
        if valor:
            return valor
    return ""


def chaves_item(item):
    chaves = set()

    id_mme = identificador_mme(item)
    if id_mme is not None:
        chaves.add(f"mme:{id_mme}")
        return chaves

    identificador = identificador_explicito(item)
    if identificador:
        chaves.add("id:" + identificador)

    url = url_segura(item.get("url") or item.get("link"))
    if url:
        chaves.add("url:" + url.rstrip("/"))

    fonte = normalizar_texto(item.get("fonte"))
    titulo = normalizar_texto(item.get("titulo"))
    if fonte or titulo:
        chaves.add("fonte_titulo:" + fonte + "||" + titulo)
    if titulo:
        chaves.add("titulo:" + titulo)

    return chaves


def chaves_decisao(decisao):
    chaves = set()

    id_mme = identificador_mme(decisao)
    if id_mme is not None:
        chaves.add(f"mme:{id_mme}")
        return chaves

    identificador = identificador_explicito(decisao)
    if identificador:
        chaves.add("id:" + identificador)

    url = url_segura(
        decisao.get("url")
        or decisao.get("link")
        or decisao.get("url_original")
    )
    if url:
        chaves.add("url:" + url.rstrip("/"))

    fonte = normalizar_texto(
        decisao.get("fonte")
        or decisao.get("fonte_original")
    )
    titulo = normalizar_texto(
        decisao.get("titulo")
        or decisao.get("titulo_original")
    )
    if fonte or titulo:
        chaves.add("fonte_titulo:" + fonte + "||" + titulo)
    if titulo:
        chaves.add("titulo:" + titulo)

    return chaves


def fnv1a_32(texto):
    hash_val = 0x811C9DC5
    for ch in texto:
        hash_val ^= ord(ch)
        hash_val = (hash_val * 0x01000193) & 0xFFFFFFFF
    return f"{hash_val:08x}"


def chave_canonica_portal(url, fonte, titulo):
    url_limpa = (url or "").strip().rstrip("/")
    if re.match(r"^https?://", url_limpa, re.IGNORECASE):
        return "url:" + url_limpa.lower()
    return "fonte_titulo:" + normalizar_texto(fonte) + "||" + normalizar_texto(titulo)


def _desempatar_por_id_esperado(candidatos, id_esperado):
    if len(candidatos) == 1:
        return candidatos[0]
    if len(candidatos) > 1 and id_esperado:
        por_id = [
            d for d in candidatos if texto_limpo(d.get("id")) == id_esperado
        ]
        if len(por_id) == 1:
            return por_id[0]
    return None


def localizar_decisao(item, indice, id_esperado=None, diagnostico=None):
    id_mme = identificador_mme(item)
    if id_mme is not None:
        correspondencias = indice.get(f"mme:{id_mme}", [])
        unicos_mme = []
        vistos_mme = set()
        for candidato in correspondencias:
            marcador = id(candidato)
            if marcador not in vistos_mme:
                vistos_mme.add(marcador)
                unicos_mme.append(candidato)
        return unicos_mme[0] if len(unicos_mme) == 1 else None

    candidatos = []

    for chave in chaves_item(item):
        candidatos.extend(indice.get(chave, []))

    unicos = []
    vistos = set()

    for candidato in candidatos:
        marcador = id(candidato)
        if marcador not in vistos:
            vistos.add(marcador)
            unicos.append(candidato)

    if len(unicos) == 1:
        return unicos[0]

    # Em caso de colisão dupla (mesma URL em atos distintos da mesma página e
    # mesmo título genérico em páginas diferentes), prioriza interseção exata
    # url+fonte+título, depois url+título, depois URL isolada e fonte+título.
    url_item = url_segura(item.get("url") or item.get("link")).rstrip("/")
    fonte = normalizar_texto(item.get("fonte"))
    titulo = normalizar_texto(item.get("titulo"))

    def url_decisao(decisao):
        return url_segura(
            decisao.get("url")
            or decisao.get("link")
            or decisao.get("url_original")
        ).rstrip("/")

    def fonte_decisao(decisao):
        return normalizar_texto(
            decisao.get("fonte") or decisao.get("fonte_original")
        )

    def titulo_decisao(decisao):
        return normalizar_texto(
            decisao.get("titulo") or decisao.get("titulo_original")
        )

    if url_item and titulo:
        correspondencias = [
            decisao
            for decisao in unicos
            if url_decisao(decisao) == url_item
            and fonte_decisao(decisao) == fonte
            and titulo_decisao(decisao) == titulo
        ]
        if correspondencias:
            achado = _desempatar_por_id_esperado(correspondencias, id_esperado)
            if achado is not None:
                return achado
            if len(correspondencias) > 1:
                if diagnostico is not None:
                    ids_cand = [texto_limpo(d.get("id")) or "<sem-id>" for d in correspondencias]
                    diagnostico["motivo"] = (
                        "Ambiguidade real: múltiplos candidatos indistinguíveis "
                        f"(candidatos: {', '.join(ids_cand)})"
                    )
                return None

        correspondencias = [
            decisao
            for decisao in unicos
            if url_decisao(decisao) == url_item
            and titulo_decisao(decisao) == titulo
        ]
        if correspondencias:
            achado = _desempatar_por_id_esperado(correspondencias, id_esperado)
            if achado is not None:
                return achado
            if len(correspondencias) > 1:
                if diagnostico is not None:
                    ids_cand = [texto_limpo(d.get("id")) or "<sem-id>" for d in correspondencias]
                    diagnostico["motivo"] = (
                        "Ambiguidade real: múltiplos candidatos indistinguíveis "
                        f"(candidatos: {', '.join(ids_cand)})"
                    )
                return None

    if url_item:
        correspondencias = [
            decisao
            for decisao in unicos
            if url_decisao(decisao) == url_item
        ]
        if len(correspondencias) == 1:
            return correspondencias[0]

    correspondencias = [
        decisao
        for decisao in unicos
        if fonte_decisao(decisao) == fonte
        and titulo_decisao(decisao) == titulo
    ]

    achado = _desempatar_por_id_esperado(correspondencias, id_esperado)
    if achado is not None:
        return achado
    if len(correspondencias) > 1 and diagnostico is not None:
        ids_cand = [texto_limpo(d.get("id")) or "<sem-id>" for d in correspondencias]
        diagnostico["motivo"] = (
            "Ambiguidade real: múltiplos candidatos indistinguíveis "
            f"(candidatos: {', '.join(ids_cand)})"
        )
    return None


def primeiro_valor(registro, campos):
    for campo in campos:
        valor = registro.get(campo)
        if valor not in (None, "", []):
            return valor
    return None


def aplicar_edicoes(item, decisao):
    atualizado = dict(item)
    titulo_original = texto_limpo(item.get("titulo"))
    resumo_original = texto_limpo(item.get("resumo"))

    mapeamentos = {
        "titulo": ["titulo_editado", "titulo_final", "novo_titulo", "titulo"],
        "resumo": ["resumo_editado", "resumo_final", "novo_resumo", "resumo"],
        "fonte": ["fonte_editada", "fonte_final", "fonte"],
        "url": ["url_editada", "url_final", "link", "url"],
        "data_publicacao": [
            "data_publicacao_editada",
            "data_publicacao_final",
            "data_publicacao",
            "data",
        ],
    }

    titulo_explicitamente_editado = any(
        bool(texto_limpo(decisao.get(campo)))
        for campo in ("titulo_editado", "titulo_final", "novo_titulo")
    )
    resumo_explicitamente_editado = any(
        bool(texto_limpo(decisao.get(campo)))
        for campo in ("resumo_editado", "resumo_final", "novo_resumo")
    )
    for destino, campos in mapeamentos.items():
        valor = primeiro_valor(decisao, campos)
        if valor is None:
            continue

        if destino == "url":
            valor = url_segura(valor)
            if not valor:
                continue
        else:
            valor = texto_limpo(valor)

        atualizado[destino] = valor

    if titulo_explicitamente_editado or (
        atualizado.get("titulo")
        and atualizado.get("titulo") != titulo_original
        and primeiro_valor(decisao, mapeamentos["titulo"]) is not None
    ):
        atualizado["_titulo_editado_humano"] = True

    if resumo_explicitamente_editado or (
        atualizado.get("resumo")
        and atualizado.get("resumo") != resumo_original
        and primeiro_valor(decisao, mapeamentos["resumo"]) is not None
    ):
        atualizado["_resumo_editado_humano"] = True

    radares = primeiro_valor(
        decisao,
        [
            "boletins_finais",
            "radares_finais",
            "boletins",
            "radares",
            "radar_final",
            "boletim_final",
        ],
    )
    radares_normalizados = lista_slugs(radares)

    if radares is not None:
        atualizado["boletins"] = radares_normalizados

    id_mme = identificador_mme(item) or identificador_mme(decisao)
    if id_mme is not None:
        atualizado["id_consulta_mme"] = id_mme

    return atualizado


def extrair_item_embutido(decisao):
    """Devolve o conteúdo do item carregado dentro da própria decisão."""
    for campo in CAMPOS_ITEM_EMBUTIDO:
        valor = decisao.get(campo)
        if isinstance(valor, dict):
            return valor
    return {}


def decisao_e_manual(decisao):
    return normalizar_texto(decisao.get("origem")) == "manual"


def item_de_decisao(decisao):
    """
    Reconstrói um item a partir de uma decisão sem correspondente no
    boletim.json.

    É o caso dos itens que a curadoria adiciona manualmente no portal: eles
    nunca passaram pelo pipeline de coleta, então o texto só existe dentro da
    decisão. Devolve None quando a decisão não carrega conteúdo suficiente.
    """
    base = extrair_item_embutido(decisao)

    if not base and not decisao_e_manual(decisao):
        return None

    titulo = texto_limpo(base.get("titulo") or decisao.get("titulo"))
    if not titulo:
        return None

    return {
        "fonte": texto_limpo(base.get("fonte") or decisao.get("fonte")),
        "categoria": (
            texto_limpo(base.get("categoria") or decisao.get("categoria"))
            or "Adicionado manualmente"
        ),
        "titulo": titulo,
        "resumo": texto_limpo(base.get("resumo") or decisao.get("resumo")),
        "data_publicacao": texto_limpo(
            base.get("data_publicacao") or decisao.get("data_publicacao")
        ),
        "url": url_segura(base.get("url") or decisao.get("url")),
        "boletins": lista_slugs(base.get("boletins")),
        "origem": "manual",
        "_titulo_editado_humano": True,
        "_resumo_editado_humano": True,
    }


def resumo_do_item(item, motivo=None):
    registro = {
        "fonte": item.get("fonte", ""),
        "titulo": item.get("titulo", ""),
        "url": item.get("url", ""),
    }
    if motivo:
        registro["motivo"] = motivo
    return registro


MOTIVO_RETIRADA = "Retirada na revisão."
MOTIVO_SEM_RADAR = "Chegou sem Radar definido e nenhum Radar foi atribuído na revisão."


def fora_do_email(item, decisao):
    """
    Registro de um item que nao vai para o e-mail, com o motivo.

    O portal manda o motivo na decisao; decisao antiga, sem ele, recebe o
    motivo pelo status_portal. Assim o resumo da geracao diz, item a item,
    o que foi retirado por quem revisou e o que so nao tinha Radar.
    """
    status_portal = str(decisao.get("status_portal") or "").strip().lower()
    motivo = texto_limpo(decisao.get("motivo")) or (
        MOTIVO_SEM_RADAR if status_portal == "sem_radar" else MOTIVO_RETIRADA
    )
    registro = resumo_do_item(item, motivo)
    if decisao.get("acao_revisao"):
        registro["acao_revisao"] = texto_limpo(decisao.get("acao_revisao"))
    return registro


def aplicar_decisoes(itens_originais, decisoes):
    indice = defaultdict(list)

    for decisao in decisoes:
        for chave in chaves_decisao(decisao):
            indice[chave].append(decisao)

    aprovados = []
    manuais = 0
    rejeitados = []
    sem_decisao = []
    decisoes_sem_item = set(range(len(decisoes)))
    mapa_indices = {id(decisao): posicao for posicao, decisao in enumerate(decisoes)}

    contagem_portal = defaultdict(int)

    for item in itens_originais:
        chave_portal = chave_canonica_portal(
            item.get("url") or item.get("link") or "",
            item.get("fonte") or "",
            item.get("titulo") or "",
        )
        id_base = f"it-{fnv1a_32(chave_portal)}"
        contagem_portal[id_base] += 1
        ocorrencia = contagem_portal[id_base]
        id_esperado = id_base if ocorrencia == 1 else f"{id_base}-{ocorrencia}"

        diagnostico = {}
        decisao = localizar_decisao(
            item, indice, id_esperado=id_esperado, diagnostico=diagnostico
        )

        if decisao is None:
            sem_decisao.append(resumo_do_item(item, diagnostico.get("motivo")))
            continue

        decisoes_sem_item.discard(mapa_indices[id(decisao)])
        status = obter_status(decisao)

        if status == "rejeitado":
            rejeitados.append(fora_do_email(item, decisao))
            continue

        if status != "aprovado":
            sem_decisao.append(
                resumo_do_item(item, "Decisão sem status reconhecido")
            )
            continue

        atualizado = aplicar_edicoes(item, decisao)
        atualizado["boletins"] = lista_slugs(atualizado.get("boletins", []))

        if not atualizado["boletins"]:
            sem_decisao.append(
                resumo_do_item(atualizado, "Item aprovado sem Radar final")
            )
            continue

        aprovados.append(atualizado)

    # Decisões que sobraram: ou são itens adicionados manualmente no portal
    # (e trazem o próprio conteúdo), ou não têm como ser publicadas.
    decisoes_orfas = []

    for posicao in sorted(decisoes_sem_item):
        decisao = decisoes[posicao]
        status = obter_status(decisao)

        if status == "rejeitado":
            rejeitados.append(fora_do_email(decisao, decisao))
            continue

        item_manual = item_de_decisao(decisao)

        if item_manual is None:
            decisoes_orfas.append(decisao)
            continue

        if status != "aprovado":
            sem_decisao.append(
                resumo_do_item(item_manual, "Decisão sem status reconhecido")
            )
            continue

        atualizado = aplicar_edicoes(item_manual, decisao)
        atualizado["boletins"] = lista_slugs(atualizado.get("boletins", []))

        if not atualizado["boletins"]:
            sem_decisao.append(
                resumo_do_item(atualizado, "Item manual aprovado sem Radar final")
            )
            continue

        aprovados.append(atualizado)
        manuais += 1

    return aprovados, manuais, rejeitados, sem_decisao, decisoes_orfas


def _eh_secao_dou(item):
    fonte = normalizar_texto(item.get("fonte"))
    return fonte.startswith("diario oficial da uniao") or bool(item.get("dou"))


def _assinatura_ato_dou(item):
    resumo = normalizar_texto(item.get("resumo"))
    dou = item.get("dou") if isinstance(item.get("dou"), dict) else {}
    orgao = normalizar_texto(dou.get("orgao"))
    trecho_obj = item.get("trecho_do_ato") if isinstance(item.get("trecho_do_ato"), dict) else {}
    trecho = normalizar_texto(dou.get("trecho") or trecho_obj.get("texto"))
    atos_brutos = dou.get("atos") if isinstance(dou.get("atos"), list) else []
    atos_norm = sorted(
        f"{normalizar_texto(ato.get('titulo'))}|{url_segura(ato.get('url')).rstrip('/')}"
        for ato in atos_brutos
        if isinstance(ato, dict) and (ato.get("titulo") or ato.get("url"))
    )
    partes = [parte for parte in (resumo, orgao, trecho, ";".join(atos_norm)) if parte]
    return "||".join(partes)


def remover_duplicados(itens):
    resultado = []
    vistos = {}

    for item in itens:
        id_mme = identificador_mme(item)
        fonte = normalizar_texto(item.get("fonte"))
        if id_mme is not None:
            chave = f"mme:{id_mme}"
        else:
            url = url_segura(item.get("url")).rstrip("/")
            titulo = normalizar_texto(item.get("titulo"))
            if url and titulo:
                chave = f"url_titulo:{url}||{titulo}"
            elif url:
                chave = f"url:{url}"
            elif fonte or titulo:
                chave = f"fonte_titulo:{fonte}||{titulo}"
            else:
                chave = ""

        if not chave:
            continue

        eh_dou = _eh_secao_dou(item)
        assinatura = _assinatura_ato_dou(item) if eh_dou else ""

        if chave not in vistos:
            vistos[chave] = [(fonte, assinatura)]
            resultado.append(item)
            continue

        anteriores = vistos[chave]
        eh_ato_distinto_dou = (
            chave.startswith("url_titulo:")
            and eh_dou
            and bool(assinatura)
            and all(f_prev == fonte and a_prev for f_prev, a_prev in anteriores)
            and assinatura not in {a_prev for _, a_prev in anteriores}
        )
        if not eh_ato_distinto_dou:
            continue

        anteriores.append((fonte, assinatura))
        resultado.append(item)

    return resultado


def _chave_pagina_dou(url):
    url_limpa = url_segura(url)
    if not url_limpa:
        return ""
    if "pesquisa.in.gov.br" in url_limpa.lower() and "visualiza" in url_limpa.lower():
        m_dt = re.search(r"[?&]data=([^&]+)", url_limpa, re.I)
        m_jr = re.search(r"[?&]jornal=(\d+)", url_limpa, re.I)
        m_pg = re.search(r"[?&]pagina=(\d+)", url_limpa, re.I)
        if m_dt and m_jr and m_pg:
            return f"dou:{m_dt.group(1)}|{m_jr.group(1)}|{int(m_pg.group(1))}"
    return re.sub(r"^https?://", "", url_limpa.rstrip("/").lower())


def _separar_titulo_orgao(titulo):
    t = texto_limpo(titulo)
    m = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", t)
    if m and m.group(1).strip():
        return m.group(1).strip(), m.group(2).strip()
    return t, ""


def _nucleo_titulo_dou(titulo):
    nucleo, _ = _separar_titulo_orgao(titulo)
    nucleo = coleta_dou._normalizar_data_titulo_dou(nucleo)
    norm = normalizar_texto(nucleo)
    norm = re.sub(r"\bn\s+(o|os|a|as)\b", lambda m: "n" + m.group(1), norm)
    return re.sub(r"[^a-z0-9]+", " ", norm).strip()


def _pagina_ato_dou(registro):
    if isinstance(registro, dict):
        pag = registro.get("pagina")
        if isinstance(pag, int) and pag > 0:
            return pag
        if isinstance(pag, str) and pag.strip().isdigit():
            return int(pag.strip())
        dou = registro.get("dou")
        if isinstance(dou, dict) and isinstance(dou.get("pagina"), int) and dou["pagina"] > 0:
            return dou["pagina"]
        url = str(registro.get("url") or "")
        m = re.search(r"[?&]pagina=(\d+)", url, re.I)
        if m:
            return int(m.group(1))
    return 0


def _tipo_e_numero_dou(titulo, tipo_padrao=""):
    nucleo, _ = _separar_titulo_orgao(titulo)
    base_tipo = normalizar_texto(tipo_padrao or (nucleo.split()[0] if nucleo.split() else ""))
    if base_tipo:
        base_tipo = base_tipo.split()[0]
    m = re.search(r"n[ºo°]\s*([\d.]+(?:/\d{4})?)", nucleo, re.I)
    if not m:
        return None
    bruto = m.group(1)
    if "/" in bruto:
        n_p, a_p = bruto.split("/", 1)
        dig_p = re.sub(r"\D", "", n_p)
        num_norm = f"{int(dig_p or 0)}/{a_p.strip()}"
    else:
        num_norm = str(int(re.sub(r"\D", "", bruto) or 0))
    return (base_tipo, num_norm) if base_tipo and num_norm else None


def _subtipo_dou_final(item):
    dou = item.get("dou") if isinstance(item.get("dou"), dict) else {}
    titulo_norm = normalizar_texto(item.get("titulo"))
    tipo_norm = normalizar_texto(dou.get("tipo"))
    if titulo_norm.startswith("retificacao") or "retificacao" in tipo_norm:
        return "retificacao"
    return tipo_norm


def _numero_inteiro_ato(titulo, numero_explicito=""):
    num = texto_limpo(numero_explicito)
    if not num:
        m = re.search(r"n[ºo°]\s*([\d.]+(?:/\d{4})?)", str(titulo or ""), re.I)
        num = m.group(1) if m else ""
    if not num:
        return ""
    return re.sub(r"\D", "", num.split("/")[0])


def _nota_continuacao_inline(partes, pagina_principal=0):
    if not partes:
        return ""
    pag_pai = int(pagina_principal or 0)
    pags = sorted({
        int(p["pagina"])
        for p in partes
        if isinstance(p, dict) and p.get("pagina") and int(p["pagina"]) != pag_pai
    })
    if len(pags) == 1:
        return f"+1 pág. de continuação, p. {pags[0]}"
    if len(pags) >= 2:
        return f"+{len(pags)} págs. de continuação, págs. {pags[0]}–{pags[-1]}"
    qtd = len(partes)
    return f"+{qtd} {'parte' if qtd == 1 else 'partes'} de continuação"


def _atualizar_nota_resumo_dou(resumo, partes, pagina_principal=0):
    base = re.sub(
        r"\s*\(\+\d+\s+(?:p[aá]ginas?|partes?)\s+de\s+continua[cç][aã]o\s+no\s+DOU[^)]*\)",
        "",
        texto_limpo(resumo),
        flags=re.I,
    ).rstrip()
    nota = coleta_dou.nota_continuacao_dou(partes, pagina_principal=pagina_principal)
    return (base + nota).strip() if nota else base


def deduplicar_destaques_dou(itens):
    """Remove de Destaques do D.O.U. atos ja presentes em DOU Secao 1/3 no mesmo Radar (inclusive em grupos)."""
    por_pagina_nucleo = set()
    por_pagina_tipo_num = set()

    for item in itens:
        fonte = normalizar_texto(item.get("fonte"))
        if not fonte.startswith("diario oficial da uniao"):
            continue
        dou = item.get("dou") if isinstance(item.get("dou"), dict) else {}
        tipo_padrao = str(dou.get("tipo") or "")
        pag = _chave_pagina_dou(item.get("url"))
        if pag:
            nuc = _nucleo_titulo_dou(item.get("titulo"))
            if nuc:
                por_pagina_nucleo.add((pag, nuc))
            tn = _tipo_e_numero_dou(item.get("titulo"), tipo_padrao)
            if tn:
                por_pagina_tipo_num.add((pag, tn))
        for sub in item.get("atos_do_grupo") or []:
            if not isinstance(sub, dict):
                continue
            pag_sub = _chave_pagina_dou(sub.get("url"))
            if not pag_sub:
                continue
            nuc_sub = _nucleo_titulo_dou(sub.get("titulo"))
            if nuc_sub:
                por_pagina_nucleo.add((pag_sub, nuc_sub))
            tn_sub = _tipo_e_numero_dou(sub.get("titulo"), tipo_padrao)
            if tn_sub:
                por_pagina_tipo_num.add((pag_sub, tn_sub))

    saida = []
    for item in itens:
        fonte = normalizar_texto(item.get("fonte"))
        if fonte == "destaques do d.o.u.":
            pag = _chave_pagina_dou(item.get("url"))
            nuc = _nucleo_titulo_dou(item.get("titulo"))
            tn = _tipo_e_numero_dou(item.get("titulo"))
            if pag and ((nuc and (pag, nuc) in por_pagina_nucleo) or (tn and (pag, tn) in por_pagina_tipo_num)):
                continue
        saida.append(item)
    return saida


def _copiar_item_dou(item):
    copia = dict(item)
    if isinstance(item.get("dou"), dict):
        dou_c = dict(item["dou"])
        if isinstance(dou_c.get("partes_continuacao"), list):
            dou_c["partes_continuacao"] = [dict(p) for p in dou_c["partes_continuacao"]]
        copia["dou"] = dou_c
    if isinstance(item.get("atos_do_grupo"), list):
        copia["atos_do_grupo"] = [dict(a) if isinstance(a, dict) else a for a in item["atos_do_grupo"]]
    return copia


def _substituir_contagem_grupo_titulo(titulo, nova_qtd, numeros):
    faixa = coleta_dou.formatar_faixa_numeros(numeros)
    t = re.sub(r":\s*\d+\s+", f": {nova_qtd} ", texto_limpo(titulo), count=1)
    t = re.sub(r",\s*n[ºo°]\s*.*$", "", t, flags=re.I).rstrip()
    return t + faixa


def consolidar_itens_dou_radar(itens):
    """Consolida continuacoes/anexos tecnicos no ato principal dentro do mesmo Radar (avulsos e grupos)."""
    normais = []
    tecnicos = []

    for item in itens:
        eh_grupo = isinstance(item.get("atos_do_grupo"), list) and bool(item.get("atos_do_grupo"))
        nucleo, _ = _separar_titulo_orgao(item.get("titulo"))
        if (
            _eh_secao_dou(item)
            and not eh_grupo
            and not item.get("_titulo_editado_humano")
            and item.get("origem") != "manual"
            and _subtipo_dou_final(item) != "retificacao"
            and coleta_dou._eh_nome_arquivo_tecnico(nucleo)
        ):
            tecnicos.append(_copiar_item_dou(item))
        else:
            normais.append(_copiar_item_dou(item))

    # Parte A: consolidar itens avulsos tecnicos no ato pai (mesmo orgao/subtipo e numero ou pagina proxima).
    for ch in tecnicos:
        nucleo_ch, orgao_tit_ch = _separar_titulo_orgao(ch.get("titulo"))
        dou_ch = ch.get("dou") if isinstance(ch.get("dou"), dict) else {}
        fonte_ch = normalizar_texto(ch.get("fonte"))
        orgao_ch = normalizar_texto(dou_ch.get("orgao"))
        orgao_curto_ch = normalizar_texto(orgao_tit_ch)
        sub_ch = _subtipo_dou_final(ch)
        pag_ch = _pagina_ato_dou(ch)
        num_arq = coleta_dou._numero_de_arquivo_tecnico(nucleo_ch)

        pai = None
        if num_arq:
            for cand in normais:
                if not _eh_secao_dou(cand) or normalizar_texto(cand.get("fonte")) != fonte_ch:
                    continue
                if _subtipo_dou_final(cand) != sub_ch:
                    continue
                dou_cand = cand.get("dou") if isinstance(cand.get("dou"), dict) else {}
                _, orgao_tit_cand = _separar_titulo_orgao(cand.get("titulo"))
                mesmo_org = (
                    (orgao_ch and normalizar_texto(dou_cand.get("orgao")) == orgao_ch)
                    or (orgao_curto_ch and normalizar_texto(orgao_tit_cand) == orgao_curto_ch)
                )
                if not mesmo_org:
                    continue
                if _numero_inteiro_ato(cand.get("titulo")) == num_arq:
                    pai = cand
                    break
        else:
            melhor_dist = 31
            for cand in normais:
                if not _eh_secao_dou(cand) or normalizar_texto(cand.get("fonte")) != fonte_ch:
                    continue
                if _subtipo_dou_final(cand) != sub_ch:
                    continue
                dou_cand = cand.get("dou") if isinstance(cand.get("dou"), dict) else {}
                _, orgao_tit_cand = _separar_titulo_orgao(cand.get("titulo"))
                mesmo_org = (
                    (orgao_ch and normalizar_texto(dou_cand.get("orgao")) == orgao_ch)
                    or (orgao_curto_ch and normalizar_texto(orgao_tit_cand) == orgao_curto_ch)
                )
                if not mesmo_org:
                    continue
                pag_cand = _pagina_ato_dou(cand)
                dist = pag_ch - pag_cand
                if pag_cand > 0 and pag_ch > 0 and 0 <= dist < melhor_dist:
                    melhor_dist = dist
                    pai = cand

        if pai is not None:
            dou_pai = pai.setdefault("dou", {})
            partes = dou_pai.setdefault("partes_continuacao", [])
            url_ch = url_segura(ch.get("url"))
            urls_existentes = {url_segura(p.get("url")) for p in partes if isinstance(p, dict)}
            if not url_ch or url_ch not in urls_existentes:
                partes.append({
                    "titulo": coleta_dou.rotulo_ato_grupo(nucleo_ch, tipo=dou_ch.get("tipo", ""), pagina=pag_ch),
                    "url": url_ch,
                    "pagina": pag_ch,
                })
            pag_pai = _pagina_ato_dou(pai)
            dou_pai["paginas_continuacao"] = coleta_dou.paginas_continuacao_dou(partes, pag_pai)
            dou_pai["blocos_continuacao"] = len(partes)
            if not (pai.get("_resumo_editado_humano") or pai.get("origem") == "manual"):
                pai["resumo"] = _atualizar_nota_resumo_dou(pai.get("resumo"), partes, pag_pai)
        else:
            rot_fb = coleta_dou._fallback_rotulo_dou(dou_ch.get("tipo", ""), pag_ch)
            ch["titulo"] = f"{rot_fb} ({orgao_tit_ch})" if orgao_tit_ch else rot_fb
            normais.append(ch)

    # Parte B: consolidar continuacoes tecnicas dentro de atos_do_grupo.
    resultado = []
    for item in normais:
        atos = item.get("atos_do_grupo")
        if not (_eh_secao_dou(item) and isinstance(atos, list) and atos):
            resultado.append(item)
            continue
        dou_meta = item.get("dou") if isinstance(item.get("dou"), dict) else {}
        tipo_padrao = str(dou_meta.get("tipo") or "")
        reais = []
        chunks = []
        for sub in atos:
            if not isinstance(sub, dict):
                continue
            tit_sub = texto_limpo(sub.get("titulo"))
            if coleta_dou._eh_nome_arquivo_tecnico(tit_sub):
                chunks.append(dict(sub))
            else:
                reais.append(dict(sub))

        if not chunks or not reais:
            resultado.append(item)
            continue

        cont_por_real = defaultdict(list)
        orfaos = []
        for ch in chunks:
            tit_ch = texto_limpo(ch.get("titulo"))
            pag_ch = _pagina_ato_dou(ch)
            num_arq = coleta_dou._numero_de_arquivo_tecnico(tit_ch)
            pai_idx = None
            if num_arq:
                for idx_r, r in enumerate(reais):
                    if _numero_inteiro_ato(r.get("titulo"), r.get("numero", "")) == num_arq:
                        pai_idx = idx_r
                        break
            else:
                melhor_dist = 31
                for idx_r, r in enumerate(reais):
                    pag_r = _pagina_ato_dou(r)
                    dist = pag_ch - pag_r
                    if pag_r > 0 and pag_ch > 0 and 0 <= dist < melhor_dist:
                        melhor_dist = dist
                        pai_idx = idx_r
            if pai_idx is not None:
                cont_por_real[pai_idx].append({
                    "titulo": coleta_dou.rotulo_ato_grupo(tit_ch, tipo=tipo_padrao, pagina=pag_ch),
                    "url": url_segura(ch.get("url")),
                    "pagina": pag_ch,
                })
            else:
                ch["titulo"] = coleta_dou.rotulo_ato_grupo(tit_ch, tipo=tipo_padrao, pagina=pag_ch)
                ch["pagina"] = pag_ch
                orfaos.append(ch)

        if orfaos:
            reais.extend(orfaos)

        if len(reais) == 1:
            unico = reais[0]
            partes = cont_por_real.get(0, [])
            pag_u = _pagina_ato_dou(unico) or _pagina_ato_dou(item)
            orgao_curto = texto_limpo(item.get("titulo")).split(":", 1)[0].strip()
            tit_unico = coleta_dou._normalizar_data_titulo_dou(texto_limpo(unico.get("titulo")))
            if not (item.get("_titulo_editado_humano") or item.get("origem") == "manual"):
                item["titulo"] = f"{tit_unico} ({orgao_curto})" if orgao_curto and orgao_curto not in tit_unico else tit_unico
            if url_segura(unico.get("url")):
                item["url"] = url_segura(unico["url"])
            item.pop("atos_do_grupo", None)
            dou_novo = dict(dou_meta)
            dou_novo.pop("grupo", None)
            dou_novo["atos"] = 1
            dou_novo["pagina"] = pag_u
            if partes:
                dou_novo["partes_continuacao"] = partes
                dou_novo["paginas_continuacao"] = coleta_dou.paginas_continuacao_dou(partes, pag_u)
                dou_novo["blocos_continuacao"] = len(partes)
            item["dou"] = dou_novo
            if not (item.get("_resumo_editado_humano") or item.get("origem") == "manual"):
                res_limpo = re.sub(
                    r"^\d+\s+atos\s+[^.]+\.\s*Exemplo(?:\s*\([^)]+\))?:\s*",
                    "",
                    texto_limpo(item.get("resumo")),
                    flags=re.I,
                )
                item["resumo"] = _atualizar_nota_resumo_dou(res_limpo, partes, pag_u)
            resultado.append(item)
            continue

        # >= 2 atos reais no grupo: manter apenas os atos reais e anotar continuacoes inline.
        for idx_r, r in enumerate(reais):
            partes_r = cont_por_real.get(idx_r, [])
            if partes_r:
                pag_r = _pagina_ato_dou(r)
                r["_partes_continuacao"] = partes_r
                r["_nota_continuacao_inline"] = _nota_continuacao_inline(partes_r, pag_r)
        item["atos_do_grupo"] = reais
        dou_novo = dict(dou_meta)
        dou_novo["atos"] = len(reais)
        item["dou"] = dou_novo
        if not (item.get("_titulo_editado_humano") or item.get("origem") == "manual"):
            nums_reais = [texto_limpo(r.get("numero")) for r in reais]
            item["titulo"] = _substituir_contagem_grupo_titulo(item.get("titulo"), len(reais), nums_reais)
        if not (item.get("_resumo_editado_humano") or item.get("origem") == "manual"):
            item["resumo"] = re.sub(r"^\d+\s+atos\b", f"{len(reais)} atos", texto_limpo(item.get("resumo")), count=1)
        resultado.append(item)

    return resultado


def agrupar_por_radar(itens):
    agrupados = {slug: [] for slug in SLUGS}

    for item in itens:
        for slug in lista_slugs(item.get("boletins", [])):
            agrupados[slug].append(item)

    for slug in SLUGS:
        agrupados[slug] = remover_duplicados(agrupados[slug])
        agrupados[slug] = deduplicar_destaques_dou(agrupados[slug])
        agrupados[slug] = consolidar_itens_dou_radar(agrupados[slug])
        agrupados[slug].sort(
            key=lambda item: (
                str(item.get("data_publicacao", "")),
                normalizar_texto(item.get("fonte", "")),
                normalizar_texto(item.get("titulo", "")),
            ),
            reverse=True,
        )

    return agrupados


def formatar_data_curta(valor):
    try:
        data = datetime.date.fromisoformat(str(valor)[:10])
        return data.strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return texto_limpo(valor)


def formatar_data_extenso(valor):
    try:
        data = datetime.date.fromisoformat(str(valor)[:10])
        return f"{data.day} de {MESES_PT[data.month - 1]} de {data.year}"
    except (TypeError, ValueError):
        return texto_limpo(valor)


def carregar_mapeamento():
    """Lê templates/mapeamento_radares.json."""
    dados = carregar_json(MAPEAMENTO_PATH, "mapeamento_radares.json")

    if not isinstance(dados, dict) or not isinstance(dados.get("templates"), dict):
        raise SystemExit(
            "ERRO: mapeamento_radares.json não contém o mapa 'templates'."
        )

    faltando = [slug for slug in SLUGS if slug not in dados["templates"]]
    if faltando:
        raise SystemExit(
            "ERRO: mapeamento_radares.json não mapeia os Radares: "
            + ", ".join(faltando)
        )

    return dados


def resolver_secao(fonte, slug, secoes, aliases):
    """
    Descobre em qual seção do template uma notícia deve entrar.

    O nome da fonte no boletim.json tem a forma "Órgão | Seção". O template
    usa o nome do órgão. A comparação é feita sem acento e sem pontuação, e o
    que não casa sozinho é resolvido pelo 'aliases_fonte' do mapeamento.
    """
    rotulo = texto_limpo(fonte)

    # 1. Alias explícito no mapeamento.
    for chave, destinos in aliases.items():
        if not isinstance(destinos, dict):
            continue
        if templates_radar.normalizar(chave) == templates_radar.normalizar(
            rotulo.split("|")[0]
        ) or templates_radar.normalizar(chave) == templates_radar.normalizar(rotulo):
            ancora = destinos.get(slug)
            if ancora:
                for secao in secoes:
                    if secao.ancora == ancora:
                        return secao

    orgao = templates_radar.normalizar(rotulo.split("|")[0])
    completo = templates_radar.normalizar(rotulo)

    # 2. Nome completo ou nome do órgão igual ao da seção.
    for secao in secoes:
        nome = templates_radar.normalizar(secao.nome)
        if nome and nome in (orgao, completo):
            return secao

    # 3. A seção começa com o nome do órgão, ou o contrário.
    #    Cobre "ANP" x "ANP (inclui consultas públicas...)" e
    #    "Planalto" x "Planalto (Resenha Diária)".
    for secao in secoes:
        nome = templates_radar.normalizar(secao.nome)
        if not nome or not orgao:
            continue
        if nome.startswith(orgao + " ") or orgao.startswith(nome + " "):
            return secao

    return None


def corrigir_conectores_radar_tributario(html_template, slug):
    """Mantém 'da' em minúsculas nos dois títulos do template Tributário."""
    if slug != "direito-tributario":
        return html_template

    for ancora, trecho in (
        ("MinisterioFazenda", "Da Fazenda"),
        ("DiarioOficialUniao", "Da União"),
    ):
        padrao = re.compile(
            r"(<a\b(?=[^>]*\bname=['\"]?" + re.escape(ancora) + r"['\"]?)[^>]*>)"
            r"(.*?)</a>",
            re.I | re.S,
        )
        html_template = padrao.sub(
            lambda m, trecho=trecho: m.group(1) + m.group(2).replace(trecho, trecho[0].lower() + trecho[1:]) + "</a>",
            html_template,
            count=1,
        )
    return html_template


def rotulo_da_fonte(fonte):
    """
    O nome da fonte como ele aparece para quem lê.

    O boletim.json escreve a fonte como "Órgão | Seção" ("ANEEL | Últimas
    Notícias"); para o leitor do Radar, o que identifica a procedência é o
    órgão. Item adicionado à mão traz a fonte digitada, que volta inteira.
    """
    return texto_limpo(str(fonte or "").split("|")[0])


_TAGS_INLINE_DOU = re.compile(r"</?(?:sup|sub|b|strong|i|em|u|small|span)\b[^>]*>", re.I)
_ABREVIACOES_FIM_DOU = re.compile(
    r"(?:\b(?:art|arts|inc|incs|par|pars|al|als|n|nr|nro|pag|pags|pág|págs|p|pp|fl|fls|sec|secc|seç|"
    r"cap|caps|incis|disp|reg|proc|ref|doc|docs|res|port|dec|instr|ed|vol|obs|ex|cf|v|jr|sr|sra|"
    r"dr|dra|min|des|prof|ltda|cia|gov|mun|est|fed|nac|int|adm|op|ind|com)|s\.a|s/a)\.$",
    re.I,
)
_PREAMBULO_GERAL_DOU = re.compile(
    r"\b(?:O|A|OS|AS)\s+(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ-]+\s+){0,2}(?:DIRETOR|DIRETORA|SECRET[AÁ]RI[OA]|MINISTR[OA]|PRESIDENTE|"
    r"SUPERINTENDENTE|COORDENADOR|COORDENADORA|CHEFE|REITOR|REITORA|DELEGAD[OA]|PROCURADOR|PROCURADORA|DIRETORIA|"
    r"CONSELHO|COLEGIADO|PLEN[AÁ]RIO|GERENTE|INSPETOR|INSPETORA|COMANDANTE|AUDITOR|SUBSECRET[AÁ]RI[OA]|INTERVENTOR|"
    r"CORREGEDOR|OUVIDOR|PREFEIT[OA]|GOVERNADOR)\b|no uso d[ae]s? (?:suas )?(?:atribui|compet)"
)
_PREAMBULO_INICIO_DOU = re.compile(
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
_TRANSICAO_COM_DOIS_PONTOS_DOU = re.compile(
    r"(?:\b(?:resolve|decide|determina|delibera|decreta(?:\s+e\s+eu\s+sanciono[^:\n]{0,60})?|"
    r"aprova\s+a\s+seguinte[^:\n]{0,40}|expede\s+a\s+seguinte[^:\n]{0,40}|baixa\s+a\s+seguinte[^:\n]{0,40}|"
    r"torna\s+p[úu]blic[oa]\s+que[^:\n]{0,120}(?:aprovou|deliberou)[^:\n]{0,60})\s*:|"
    r"declara\s+ratificad[oa]s[^:\n]{0,220}:)",
    re.I,
)
_VERBO_OPERATIVO_DIRETO_DOU = re.compile(
    r"\b(?:declara\s+ratificad\w*|torna\s+p[úu]blic[oa]\b|faz\s+saber\b|"
    r"submete\s+[àa](?:o\b|\s+coment[áa]rios\b|\s+consulta\b|\s+aprecia[çc][ãa]o\b|\s+contribui[çc][õo]es\b)|"
    r"ratifica\b|comunica\b|informa\b|notifica\b)",
    re.I,
)
_INDICADOR_PREAMBULO_BUROCRATICO_DOU = re.compile(
    r"\b(?:no\s+uso\s+d[aeo]s?\b|atribui[çc][õo]es|compet[êe]ncia|com\s+fulcro|com\s+amparo|"
    r"tendo\s+em\s+vista|considerando|em\s+conformidade)\b",
    re.I,
)


def _limpar_texto_dou(fragmento):
    sem_inline = _TAGS_INLINE_DOU.sub("", str(fragmento or ""))
    texto = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", sem_inline)).split())
    return re.sub(r"\bn\s+(o|os|a|as)\b", lambda m: "n" + m.group(1), texto)


def _eh_ponto_abreviacao_dou(texto_ate_ponto):
    trecho = texto_ate_ponto.rstrip()
    if _ABREVIACOES_FIM_DOU.search(trecho):
        return True
    if re.search(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ]\.$", trecho):
        return True
    if re.search(r"\d\.$", trecho):
        return True
    return False


def _cortar_texto_dou(texto, tamanho):
    texto = _limpar_texto_dou(texto)
    if len(texto) <= tamanho:
        return texto
    minimo_frase = max(20, tamanho // 2)
    pos = texto.rfind(". ", 0, tamanho)
    while pos > minimo_frase:
        if not _eh_ponto_abreviacao_dou(texto[: pos + 1]):
            return texto[: pos + 1] + " [...]"
        pos = texto.rfind(". ", 0, pos)
    corte = texto.rfind(" ", 0, tamanho)
    if corte <= 0:
        corte = tamanho
    cabeca = texto[:corte].rstrip(" ,;:-(")
    if _ABREVIACOES_FIM_DOU.search(cabeca) and " " in cabeca:
        cand = cabeca.rsplit(" ", 1)[0].rstrip(" ,;:-(")
        if len(cand) >= tamanho // 2:
            cabeca = cand
    return (cabeca or texto[:corte]).rstrip(" ,;:-(") + " [...]"


def _texto_comparacao_dou(texto):
    norm = normalizar_texto(re.sub(r"\[\.{3}\]", " ", str(texto or "")))
    norm = re.sub(r"\bn\s+(o|os|a|as)\b", lambda m: "n" + m.group(1), norm)
    return re.sub(r"[^a-z0-9]+", " ", norm).strip()


def _remover_preambulo_inicio_dou(texto, exigir_operativo=False):
    t = " ".join(str(texto or "").split()).lstrip(".,;: -–—")
    if not t:
        return ""
    if not (_PREAMBULO_INICIO_DOU.match(t) or _PREAMBULO_GERAL_DOU.match(t[:260])):
        return t
    cabeca = t[:850]
    m_art = re.search(r"\bArt\.\s*1[ºo°]?\b", cabeca, re.I)
    m_col = _TRANSICAO_COM_DOIS_PONTOS_DOU.search(cabeca)
    if m_art and (not m_col or m_art.start() <= m_col.end() + 45):
        cand = t[m_art.start():].lstrip(".,;: -–—")
        if len(cand) >= 35:
            return cand
    if m_col:
        resto = t[m_col.end():].lstrip(".,;: -–—")
        if resto and not _PREAMBULO_INICIO_DOU.match(resto) and len(resto) >= 35:
            return resto
        return "" if exigir_operativo else t
    m_verbo = _VERBO_OPERATIVO_DIRETO_DOU.search(cabeca)
    if m_verbo and m_verbo.start() > 0:
        cand = t[m_verbo.start():].lstrip(".,;: -–—")
        if len(cand) >= 35:
            if re.match(r"^declara\s+ratificados\s+os\s+conv[êe]nios\s+icms\s+a\s+seguir\s+identificad", cand, re.I) and len(cand) < 95:
                return "" if exigir_operativo else cand
            return cand
    if exigir_operativo and _INDICADOR_PREAMBULO_BUROCRATICO_DOU.search(cabeca):
        return ""
    return t


def _trecho_duplicado_dou(resumo, candidato):
    comp_resumo = _texto_comparacao_dou(resumo)
    comp_cand = _texto_comparacao_dou(candidato)
    if not comp_resumo or not comp_cand:
        return False
    if comp_cand in comp_resumo or comp_resumo in comp_cand:
        return True
    if len(comp_cand) >= 40 and comp_cand[:40] in comp_resumo:
        return True
    if len(comp_resumo) >= 40 and comp_resumo[:40] in comp_cand:
        return True
    return False


def _extrair_trecho_substantivo_dou(texto, resumo="", tamanho=900):
    limpo = coleta_dou._remover_placeholders_modelo(_limpar_texto_dou(texto).lstrip(".,;: -–—"))
    if not limpo:
        return ""
    candidato = _remover_preambulo_inicio_dou(limpo, exigir_operativo=True)
    if not candidato:
        return ""
    norm_resumo = _texto_comparacao_dou(resumo)
    if norm_resumo and len(norm_resumo) >= 30:
        trecho_cand = _texto_comparacao_dou(candidato)
        if trecho_cand == norm_resumo:
            return ""
        if candidato[:len(resumo)].lower() == str(resumo or "").lower().rstrip("[]. "):
            candidato = candidato[len(resumo):].lstrip(".,;: -–—")
    if not candidato or _trecho_duplicado_dou(resumo, candidato):
        return ""
    candidato = re.sub(r"\.{5,}", "(...)", candidato)
    return _cortar_texto_dou(candidato, tamanho)


def _rotulo_ato_grupo_dou(titulo_raw, tipo="", pagina=0):
    return coleta_dou.rotulo_ato_grupo(_limpar_texto_dou(titulo_raw), tipo=tipo, pagina=pagina)


def _eh_item_dou(item):
    return (
        normalizar_texto(item.get("categoria")) == "diario oficial da uniao"
        or "diario oficial" in normalizar_texto(item.get("fonte"))
        or bool(item.get("dou"))
        or isinstance(item.get("trecho_do_ato"), dict)
    )


def _limpar_resumo_dou(resumo, tem_grupo=False):
    t = coleta_dou._remover_placeholders_modelo(
        re.sub(r"\bn\s+(o|os|a|as)\b", lambda m: "n" + m.group(1), texto_limpo(resumo))
    )
    if not t:
        return ""
    if tem_grupo:
        m_ex = re.match(r"^(\d+\s+atos\s+[^.]+\.)\s*(Exemplo(?:\s*\([^)]+\))?:\s*)(.+)$", t, re.S)
        if m_ex:
            abertura, rot_ex, corpo_ex = m_ex.groups()
            subst = _remover_preambulo_inicio_dou(corpo_ex, exigir_operativo=True)
            if subst != corpo_ex:
                t = f"{abertura} {rot_ex}{subst}".strip() if subst else abertura
    # Limpa finais quebrados em abreviacoes ou "decide: Art. [...]".
    t = re.sub(r"(?:,\s*|\s+)decide:\s*Art\.\s*\[\.\.\.\]$", " [...]", t, flags=re.I)
    t = re.sub(
        r"(?:,\s*e\s+pelo|\s+de\s+que\s+trata\s+o|\s+que\s+perfazem\s+o)?\s*\b(?:art|arts|inc|par|secc?)\.\s*\[\.\.\.\]$",
        " [...]",
        t,
        flags=re.I,
    )
    return texto_limpo(coleta_dou._remover_placeholders_modelo(t))


def _cortar_palavras(texto, limite=45):
    limpo = texto_limpo(texto)
    if len(limpo) <= limite:
        return limpo
    corte = limpo.rfind(" ", 0, limite + 1)
    if corte <= limite // 2:
        corte = limite
    return limpo[:corte].rstrip(" ,;:-(")


_IDENT_FORMAL_DISTINTIVO_RE = (
    re.compile(r"\bParecer\s+(?:[A-Z0-9/-]+\s+)?n[ºo°]\s*[0-9A-Za-z./-]+(?:/[A-Z0-9-]+)*", re.I),
    re.compile(r"\b\d{3,6}/\d{4}/[A-Z0-9-]+(?:/[A-Z0-9-]+)*"),
    re.compile(r"\b\d{5,7}\.\d{6}/\d{4}-\d{2}\b"),
    re.compile(r"\be-MEC\s*(?:n[ºo°])?\s*\d{5,}\b", re.I),
)
_RUIDO_DISTINTIVO_RE = re.compile(
    r"^(?:\d{1,2}\s+(?:\d{1,2}|[a-z]{1,3}|de|da|do)\b"
    r"|COORDENADOR-GERAL\b"
    r"|CREDENCIAMENTOS\b"
    r"|AUTORIZA[ÇC][ÕO]ES\b"
    r"|DIRETOR\s+DIRETORIA\b"
    r"|uso\s+(?:de\s+)?suas\s+atribui"
    r"|combinado\b"
    r"|das\s+monografias\b"
    r"|regulamenta\s+disposto\s+na\s+\d+)",
    re.I,
)


def _limpar_distintivo_bruto(distintivo, limite=45):
    txt = coleta_dou._remover_placeholders_modelo(texto_limpo(distintivo))
    if not txt:
        return ""
    for padrao in _IDENT_FORMAL_DISTINTIVO_RE:
        m = padrao.search(txt)
        if m:
            return _cortar_palavras(m.group(0), max(limite, 38))
    if _RUIDO_DISTINTIVO_RE.match(txt) or re.search(r"\b\d{1,2}\s+\d{1,2}\s+\d{1,2}\b", txt):
        return ""
    txt = re.sub(r"\s+m[êe]s$", "", txt, flags=re.I)
    txt = re.sub(r"\s+\bàs\s+\d{1,2}h.*$", "", txt, flags=re.I)
    txt = re.sub(r"\s+\d{2}\.\d{3}(?:\.\d{3}(?:/\d{4}(?:-\d{1,2})?)?)?$", "", txt)
    cortado = _cortar_palavras(txt, limite)
    tokens = cortado.split()
    while tokens and normalizar_texto(tokens[-1].strip(".,;:()-")) in coleta_dou._STOPWORDS_DISTINTIVO:
        tokens.pop()
    return " ".join(tokens).strip(" .:;,-–—(")


def _extrair_identificador_despacho(distintivo):
    return _limpar_distintivo_bruto(distintivo, limite=38)


def _formatar_distintivo_dou(dist_bruto, numero="", pagina=0, nota_cont=""):
    dist = _limpar_distintivo_bruto(dist_bruto, limite=45)
    pag = int(pagina or 0) if str(pagina or "").isdigit() or isinstance(pagina, int) else 0
    nota = texto_limpo(nota_cont)
    if dist and nota:
        return f"{dist}; {nota}"
    if dist:
        return dist
    if nota:
        return f"p. {pag}; {nota}" if pag > 0 and not texto_limpo(numero) else nota
    if pag > 0 and not texto_limpo(numero):
        return f"p. {pag}"
    return ""


def _chave_ordem_ato_grupo(ato, indice):
    numero = texto_limpo(ato.get("numero"))
    if numero:
        digitos = re.sub(r"\D", "", numero.split("/")[0])
        if digitos:
            return (0, 0, int(digitos), indice)
    titulo = texto_limpo(ato.get("titulo"))
    m_parte = re.search(r"parte\s*(\d+)(?:\s+final)?_(\d{2,4})$", titulo, re.I)
    if m_parte:
        return (1, int(m_parte.group(1)), int(m_parte.group(2)), indice)
    m_num_arq = re.search(r"_(\d{2,4})$", titulo)
    if m_num_arq:
        return (1, 0, int(m_num_arq.group(1)), indice)
    return (2, 0, 0, indice)


_SIGLAS_MAIUSCULAS = {
    # Reguladores, ministérios, tribunais, conselhos e unidades (sem preposições/artigos de 2 letras)
    "RDC", "CVM", "ANP", "MPA", "CFA", "ANTT", "ANTAQ", "ANEEL", "ANATEL",
    "ANM", "ANPD", "ANA", "ANS", "ANAC", "ANCINE", "SUSEP", "PREVIC", "INPI",
    "COAF", "BCB", "BACEN", "CMN", "CNPE", "CCEE", "ONS", "EPE", "MME", "MMA",
    "MF", "MEC", "MDIC", "MAPA", "MCID", "MPOR", "MGI", "MTE", "MS", "MJSP",
    "MPO", "MIDR", "MDA", "MCTI", "MPS", "MD", "MRE", "CGU", "AGU", "PGFN",
    "PGF", "DPU", "RFB", "CARF", "CONFAZ", "COTEPE", "CADE", "SENACON", "STM",
    "STF", "STJ", "TST", "TSE", "TRF", "TRT", "TJSP", "TJRJ", "TJMG", "TJMS",
    "TJDFT", "TJRS", "TJPR", "TJBA", "CNJ", "CNMP", "TCU", "MPU", "MPF", "MPT",
    "OAB", "CFC", "CFM", "CFF", "CONFEA", "CREA", "CAU", "CNE", "CES", "CEB",
    "FNDE", "SERES", "SETEC", "SEB", "SECEX", "GECEX", "CAMEX", "COFIG", "CZPE",
    "DNIT", "DREI", "BNDES", "CEF", "FGTS", "INSS", "SUS", "B3", "IRIB", "CN",
    "CNR", "CCJC", "CCJ", "CRE", "CSP", "CAE", "CAS", "CD", "SG", "GM", "SUPAS",
    "SUROC", "SGTES", "SAES", "SVSA", "SDA", "SPU", "SDIC", "SOF", "STN", "SIT",
    "SPT", "SRT", "SPA", "SRE", "SNHN", "SEDEC", "CGAUT", "CGCCR", "CGIEE",
    "CONJUR", "CDR", "ENAP", "UNIR", "IFMT", "IFTM", "CONAMA", "CNRH",
    "CONTRAN", "CNSP", "CNPC", "IPHAN", "APEX", "CPPI", "CIF", "PPI", "DISIT",
    "SRRF", "CNH", "MEI", "IBGE", "INEP",
    # Tributos, siglas jurídicas e termos técnicos
    "DOU", "IBS", "CBS", "ISS", "ICMS", "IPI", "IRPF", "IRPJ", "IRRF", "CSLL",
    "PIS", "COFINS", "IOF", "ITCMD", "ITBI", "IPTU", "IPVA", "CNPJ", "CPF",
    "CEP", "NUP", "SEI", "OEA", "GATT", "OCDE", "ONU", "EUA", "PL", "PLP",
    "PEC", "MPV", "PDL", "PLN", "LC", "EC", "ADI", "ADC", "ADPF", "RE", "RESP",
    "RG", "LTDA", "S/A", "SA", "EPP", "SPE", "FII", "FIDC", "FIP", "CRI", "CRA",
    "ETF", "BDR", "IPO", "OPA", "M&A", "E&P", "ESG", "IA", "TI", "FAQ", "GRU",
    "TAR", "PRODER", "VAAF", "VAAT", "VAAR", "LDO", "LOA", "LAI", "LDB", "CPC",
    "CLT", "CTN", "CDC", "LGPD", "REIDI", "ZPE", "PAR", "PM", "CGOB", "SIN",
    "TBF", "TR", "SMF", "NR", "UF", "DF", "RJ", "MG", "RS", "SC", "BA", "PE",
    "CE", "RN", "PB", "RO", "AC", "RR",
}

_UFS_AMBIGUAS = {
    "SE", "AL", "PA", "MA", "PI", "GO", "MT", "MS", "PR", "TO", "AP", "AM", "ES", "SP",
}

_SIGLAS_MIXED = {
    "cras": "CRAs",
    "cgobs": "CGOBs",
    "ufs": "UFs",
    "pcd": "PcD",
    "e-mec": "e-MEC",
    "s/a": "S/A",
    "m&a": "M&A",
    "e&p": "E&P",
}

_ACRONIMOS_NOME_PROPRIO = {
    "anvisa": "Anvisa",
    "ibama": "Ibama",
    "icmbio": "ICMBio",
    "inmetro": "Inmetro",
    "incra": "Incra",
    "funai": "Funai",
    "suframa": "Suframa",
    "capes": "Capes",
    "inep": "Inep",
    "fiocruz": "Fiocruz",
    "embrapa": "Embrapa",
    "petrobras": "Petrobras",
    "eletrobras": "Eletrobras",
    "conab": "Conab",
    "sudam": "Sudam",
    "sudene": "Sudene",
    "sudeco": "Sudeco",
    "cosit": "Cosit",
    "coana": "Coana",
    "corat": "Corat",
    "coger": "Coger",
    "fundeb": "Fundeb",
    "fundef": "Fundef",
    "fust": "Fust",
    "prouni": "Prouni",
    "fies": "Fies",
    "sisu": "Sisu",
    "enem": "Enem",
    "mercosul": "Mercosul",
    "pix": "Pix",
    "proadi": "Proadi",
    "serpro": "Serpro",
    "dataprev": "Dataprev",
    "telebras": "Telebras",
    "correios": "Correios",
    "sesu": "SESu",
    "uniregistral": "UNIREGISTRAL",
}

_ROMANOS_SEMPRE = {
    "ii", "iii", "iv", "vii", "viii", "ix", "xi", "xii", "xiii", "xiv",
    "xv", "xvi", "xvii", "xviii", "xix", "xx", "xxi", "xxii", "xxiii", "xxiv", "xxv",
}
_ROMANOS_CONTEXTO = {"i", "v", "vi", "x", "l", "li"}
_PREFIXOS_ROMANO = {
    "anexo", "capitulo", "titulo", "secao", "parte", "livro", "tomo",
    "volume", "inciso", "item", "artigo", "turma", "camara", "regiao",
    "vara", "fase", "etapa", "bloco", "grupo", "nivel", "grau", "diretoria",
}

_PREPOSICOES_MINUSCULAS = {
    "de", "da", "do", "das", "dos", "e", "em", "na", "no", "nas", "nos",
    "para", "por", "pelo", "pela", "pelos", "pelas", "com", "sem", "sob",
    "sobre", "a", "o", "as", "os", "ao", "aos", "à", "às", "ou", "um", "uma",
    "entre", "até", "ate", "como", "que",
}

_PALAVRAS_PROPRIAS_TITULO = {
    "brasil": "Brasil",
    "brasilia": "Brasília",
    "uniao": "União",
    "estado": "Estado",
    "estados": "Estados",
    "municipio": "Município",
    "municipios": "Municípios",
    "distrito": "Distrito",
    "federal": "Federal",
    "tribunal": "Tribunal",
    "justica": "Justiça",
    "supremo": "Supremo",
    "superior": "Superior",
    "congresso": "Congresso",
    "senado": "Senado",
    "camara": "Câmara",
    "deputados": "Deputados",
    "receita": "Receita",
    "banco": "Banco",
    "central": "Central",
    "ministerio": "Ministério",
    "secretaria": "Secretaria",
    "agencia": "Agência",
    "conselho": "Conselho",
    "comite": "Comitê",
    "comissao": "Comissão",
    "nacional": "Nacional",
    "territorios": "Territórios",
    "mato": "Mato",
    "grosso": "Grosso",
    "sul": "Sul",
    "norte": "Norte",
    "paulo": "Paulo",
    "minas": "Minas",
    "gerais": "Gerais",
    "grande": "Grande",
    "espirito": "Espírito",
    "santo": "Santo",
    "santa": "Santa",
    "catarina": "Catarina",
    "bahia": "Bahia",
    "ceara": "Ceará",
    "parana": "Paraná",
    "pernambuco": "Pernambuco",
    "goias": "Goiás",
    "amazonas": "Amazonas",
    "para": "Pará",
    "maranhao": "Maranhão",
    "piaui": "Piauí",
    "rondonia": "Rondônia",
    "roraima": "Roraima",
    "amapa": "Amapá",
    "tocantins": "Tocantins",
    "acre": "Acre",
    "alagoas": "Alagoas",
    "sergipe": "Sergipe",
    "paraiba": "Paraíba",
}

_ABREVIACOES_ORGAOS = {
    "agencia nacional de vigilancia sanitaria": "Anvisa",
    "anvisa": "Anvisa",
    "ministerio da pesca e aquicultura": "MPA",
    "conselho federal de administracao": "CFA",
    "superior tribunal militar": "STM",
    "agencia nacional do petroleo gas natural e biocombustiveis": "ANP",
    "comissao de valores mobiliarios": "CVM",
    "secretaria especial da receita federal do brasil": "RFB",
    "superintendencia da zona franca de manaus": "Suframa",
    "instituto nacional da propriedade industrial": "INPI",
    "instituto brasileiro do meio ambiente e dos recursos naturais renovaveis": "Ibama",
    "instituto chico mendes de conservacao da biodiversidade": "ICMBio",
    "instituto nacional de colonizacao e reforma agraria": "Incra",
    "instituto nacional de metrologia qualidade e tecnologia": "Inmetro",
    "conselho administrativo de defesa economica": "CADE",
    "conselho administrativo de recursos fiscais": "CARF",
    "conselho nacional de educacao": "CNE",
    "conselho nacional de politica fazendaria": "CONFAZ",
    "camara de comercio exterior": "CAMEX",
    "superintendencia de seguros privados": "SUSEP",
    "secretaria de comercio exterior": "SECEX",
    "secretaria de regulacao e supervisao da educacao superior": "SERES/MEC",
    "secretaria de regulacao": "SERES/MEC",
    "secretaria de educacao superior": "SESu/MEC",
    "secretaria de educacao basica": "SEB/MEC",
    "secretaria de educacao profissional e tecnologica": "SETEC/MEC",
    "secretaria de defesa agropecuaria": "SDA/MAPA",
    "secretaria de atencao especializada a saude": "SAES/MS",
    "secretaria do patrimonio da uniao": "SPU/MGI",
    "secretaria de orcamento federal": "SOF",
    "secretaria de desenvolvimento industrial inovacao comercio e servicos": "SDIC/MDIC",
    "secretaria de inspecao do trabalho": "SIT/MTE",
    "secretaria de protecao ao trabalhador": "SPT/MTE",
    "secretaria nacional de hidrovias e navegacao": "SNHN/MPOR",
    "secretaria nacional de protecao e defesa civil": "SEDEC/MIDR",
    "procuradoria geral da fazenda nacional": "PGFN",
    "advocacia geral da uniao": "AGU",
    "fundo nacional de desenvolvimento da educacao": "FNDE",
    "fundacao escola nacional de administracao publica": "ENAP",
    "fundacao universidade federal de rondonia": "UNIR",
    "instituto federal de educacao ciencia e tecnologia de mato grosso": "IFMT",
    "instituto federal de educacao ciencia e tecnologia do triangulo mineiro": "IFTM",
    "atos do congresso nacional": "CN",
    "agencia nacional de mineracao": "ANM",
    "agencia nacional de energia eletrica": "ANEEL",
    "agencia nacional de telecomunicacoes": "ANATEL",
    "agencia nacional de transportes terrestres": "ANTT",
    "agencia nacional de transportes aquaviarios": "ANTAQ",
    "agencia nacional de protecao de dados": "ANPD",
    "agencia nacional de aguas e saneamento basico": "ANA",
    "agencia nacional de saude suplementar": "ANS",
    "agencia nacional de aviacao civil": "ANAC",
    "ministerio da educacao": "MEC",
    "ministerio da fazenda": "MF",
    "ministerio da saude": "MS",
    "ministerio de minas e energia": "MME",
    "ministerio do meio ambiente e mudanca do clima": "MMA",
    "ministerio de portos e aeroportos": "MPOR",
    "ministerio das cidades": "MCID",
    "ministerio da agricultura e pecuaria": "MAPA",
    "ministerio do desenvolvimento industria comercio e servicos": "MDIC",
    "ministerio do trabalho e emprego": "MTE",
    "ministerio da gestao e da inovacao em servicos publicos": "MGI",
    "ministerio dos transportes": "MT",
    "ministerio da justica": "MJSP",
    "ministerio da justica e seguranca publica": "MJSP",
    "casa civil": "Casa Civil",
    "comando da marinha": "Marinha",
    "conselho nacional das zonas de processamento de exportacao": "CZPE",
    "comite interfederativo": "CIF",
    "atos do poder legislativo": "",
    "atos do poder executivo": "",
    "presidencia da republica": "",
    "area de administracao": "",
}

_TIPOS_ATO_DOU = (
    (r"^resolu[çc][ãa]o\s+da\s+diretoria\s+colegiada(?:\s*[-–—]\s*rdc|\s+rdc)?\b", "Resolução RDC"),
    (r"^resolu[çc][ãa]o\s*[-–—]\s*re\b", "Resolução RE"),
    (r"^resolu[çc][ãa]o\s+conjunta\b", "Resolução Conjunta"),
    (r"^resolu[çc][ãa]o\s+normativa\b", "Resolução Normativa"),
    (r"^resolu[çc][ãa]o\s+regimental\b", "Resolução Regimental"),
    (r"^resolu[çc][ãa]o\b", "Resolução"),
    (r"^instru[çc][ãa]o\s+normativa\b", "Instrução Normativa"),
    (r"^portaria\s+interministerial\b", "Portaria Interministerial"),
    (r"^portaria\s+conjunta\b", "Portaria Conjunta"),
    (r"^portaria\s+normativa\b", "Portaria Normativa"),
    (r"^portaria\b", "Portaria"),
    (r"^ato\s+declarat[óo]rio\s+executivo\b", "Ato Declaratório Executivo"),
    (r"^atos\s+declarat[óo]rios\b", "Atos Declaratórios"),
    (r"^ato\s+declarat[óo]rio\b", "Ato Declaratório"),
    (r"^ato\s+normativo\b", "Ato Normativo"),
    (r"^atos\b", "Atos"),
    (r"^ato\b", "Ato"),
    (r"^solu[çc][ãa]o\s+de\s+consulta\b", "Solução de Consulta"),
    (r"^despacho\s+decis[óo]rio\b", "Despacho Decisório"),
    (r"^despacho\b", "Despacho"),
    (r"^decis[ãa]o\b", "Decisão"),
    (r"^delibera[çc][ãa]o\b", "Deliberação"),
    (r"^circular\b", "Circular"),
    (r"^s[úu]mula\s+do\s+parecer\b", "Súmula do Parecer"),
    (r"^s[úu]mula\s+de\s+pareceres\b", "Súmula de Pareceres"),
    (r"^s[úu]mula\b", "Súmula"),
    (r"^edital\b", "Edital"),
    (r"^lei\s+complementar\b", "Lei Complementar"),
    (r"^lei\b", "Lei"),
    (r"^decreto\b", "Decreto"),
    (r"^medida\s+provis[óo]ria\b", "Medida Provisória"),
    (r"^ac[óo]rd[ãa]o\b", "Acórdão"),
    (r"^aviso\b", "Aviso"),
    (r"^retifica[çc][ãa]o\b", "Retificação"),
)

_DATA_EXTENSO_DOU_RE = re.compile(
    r",?\s*\bde\s+\d{1,2}(?:[ºo°])?\s+de\s+"
    r"(?:janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|"
    r"setembro|outubro|novembro|dezembro)\s+de\s+(\d{4})\.?\b",
    re.I,
)
_ANO_SOLTO_DATA_RE = re.compile(r",?\s*\bde\s+(20\d{2})\b", re.I)
_NOTA_CONTINUACAO_EMAIL_RE = re.compile(
    r"\s*\(\+\d+\s+(?:p[aá]ginas?|p[aá]gs?\.?|partes?)\s+de\s+continua[cç][ãa]o"
    r"(?:\s+no\s+DOU)?[^)]*\)",
    re.I,
)
_PREFIXO_EXEMPLO_GRUPO_RE = re.compile(
    r"^\d+\s+atos\s+(?:com\s+o\s+mesmo\s+texto-base|do\s+mesmo\s+[óo]rg[ãa]o\s+e\s+tipo\s+nesta\s+edi[çc][ãa]o)"
    r"\.?\s*(?:Exemplo(?:\s*\([^)]+\))?:\s*)?",
    re.I,
)
_CAUDA_REMISSIVA_RE = re.compile(
    r",?\s*(?:nos\s+termos\s+d[aeo]s?|com\s+fulcro\s+n[ao]s?|conforme|de\s+acordo\s+com|"
    r"tendo\s+em\s+vista|previstos?|aprovad[oa]\s+pel[ao]|promulgad[oa]\s+pel[ao]|"
    r"com\s+altera[çc][ãa]o\s+de\s+denomina[çc][ãa]o)\b[^.]*$",
    re.I,
)
_VERBO_DISTINTIVO_RE = re.compile(
    r"^(?:abre|aprova|altera|disp[õo]e|autoriza|nego|indefiro|defiro|institui|revoga|declara|determina|atualiza|estabelece|submete|homologa|extingue|expede)\b",
    re.I,
)
_CARGO_ISOLADO_RE = re.compile(
    r"^(?:superintendente|diretor|diretora|presidente|secret[áa]rio|secret[áa]ria|coordenador|gerente|ministro|ministra|relator|fase|recurso|acordo|edo|m[ée]tito\s+declaro)$",
    re.I,
)
_PREAMBULO_TRUNCADO_GRUPO_RE = re.compile(
    r"^(?:o|a)\s+(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ][^\s]*\s+){0,8}(?:coordenador|coordenadora|superintendente|diretor|secret[áa]ri[oa]|comit[êe]|conselho|ministro)\b",
    re.I,
)
_SIGLAS_INTERMEDIARIAS_IGNORADAS = {"do", "da", "de", "dos", "das", "no", "na"}


def _chave_orgao_norm(valor):
    return re.sub(r"[^a-z0-9]+", " ", normalizar_texto(valor)).strip()


def _normalizar_sigla_ou_token(token, apos_barra=False, palavra_anterior=""):
    """Normaliza caixa de um único token alfabético preservando siglas, acrônimos-nome e romanos."""
    if not token:
        return token
    low = token.lower()
    norm = normalizar_texto(token)
    if low in _SIGLAS_MIXED:
        return _SIGLAS_MIXED[low]
    if low in _ACRONIMOS_NOME_PROPRIO:
        return _ACRONIMOS_NOME_PROPRIO[low]
    if norm in _ROMANOS_SEMPRE:
        return token.upper()
    if norm in _ROMANOS_CONTEXTO and normalizar_texto(palavra_anterior) in _PREFIXOS_ROMANO:
        return token.upper()
    up = token.upper()
    if up in _SIGLAS_MAIUSCULAS:
        return up
    if apos_barra and up in _UFS_AMBIGUAS:
        return up
    if norm in _PALAVRAS_PROPRIAS_TITULO and low not in _PREPOSICOES_MINUSCULAS:
        return _PALAVRAS_PROPRIAS_TITULO[norm]
    if low == "para" and apos_barra:
        return "PA"
    return low


def _normalizar_sigla_composta(sigla_bruta):
    """Normaliza uma sigla simples ou composta com barras/hífens (ex.: ANVISA -> Anvisa, CGCCR/SUSEP -> CGCCR/SUSEP)."""
    bruto = texto_limpo(sigla_bruta).strip(" -–—/,.;:")
    if not bruto:
        return ""
    partes = re.split(r"([/-])", bruto)
    saida = []
    apos_sep = False
    for p in partes:
        if p in ("/", "-"):
            saida.append(p)
            apos_sep = True
            continue
        low = p.lower()
        up = p.upper()
        if low in _ACRONIMOS_NOME_PROPRIO:
            saida.append(_ACRONIMOS_NOME_PROPRIO[low])
        elif low in _SIGLAS_MIXED:
            saida.append(_SIGLAS_MIXED[low])
        elif up in _SIGLAS_MAIUSCULAS or (apos_sep and up in _UFS_AMBIGUAS):
            saida.append(up)
        elif p.isupper() and len(p) <= 6 and p.isalpha():
            saida.append(up)
        else:
            saida.append(p)
        apos_sep = False
    res = "".join(saida)
    # Remove prefixo de gabinete ministerial (GM/MDIC -> MDIC, GM-MPOR -> MPOR) e sufixo /PR de autarquia.
    res = re.sub(r"^GM[/-]", "", res, flags=re.I)
    res = re.sub(r"/PR$", "", res, flags=re.I)
    return res.strip(" /-")


def _abreviar_orgao_dou(orgao_bruto):
    """Converte nome por extenso do órgão em sigla/nome curto oficial."""
    t = texto_limpo(orgao_bruto)
    if not t:
        return ""
    chave = _chave_orgao_norm(t)
    if chave in _ABREVIACOES_ORGAOS:
        return _ABREVIACOES_ORGAOS[chave]
    # Remove sufixo estadual específico se já mapeado no prefixo.
    sem_estado = re.sub(r"\s+(?:do|da|de)\s+(?:estado\s+d[eo]\s+)?[a-záéíóúâêôãõç\s]+$", "", chave).strip()
    if sem_estado and sem_estado in _ABREVIACOES_ORGAOS and len(sem_estado) > 18:
        return _ABREVIACOES_ORGAOS[sem_estado]
    if len(t) <= 12 and "/" not in t:
        return _normalizar_sigla_composta(t)
    return normalizar_titulo_caixa_alta(t) if _eh_titulo_caixa_alta(t) else t


def _combinar_orgao_dou(sigla_titulo, orgao_parenteses, dou_orgao=""):
    """Combina a sigla extraída do título com o órgão entre parênteses sem duplicação."""
    sig = _normalizar_sigla_composta(sigla_titulo)
    org = _abreviar_orgao_dou(orgao_parenteses)
    if not org and dou_orgao:
        niveis = [texto_limpo(n) for n in str(dou_orgao).split("/") if texto_limpo(n)]
        if len(niveis) >= 2 and not normalizar_texto(niveis[1]).startswith(coleta_dou.GABINETES):
            org = _abreviar_orgao_dou(niveis[1])
        elif niveis:
            org = _abreviar_orgao_dou(niveis[0])
    if not sig:
        return org
    if not org:
        return sig
    sig_n = normalizar_texto(sig)
    org_n = normalizar_texto(org)
    if sig_n == org_n:
        return org
    if "/" in sig:
        partes_sig = [normalizar_texto(x) for x in sig.split("/") if x]
        if org_n in partes_sig:
            return sig
    if "/" in org:
        partes_org = [normalizar_texto(x) for x in org.split("/") if x]
        if sig_n in partes_org:
            return org
    if sig_n in ("rdc", "re"):
        return org
    if org_n in ("cn", "camex", "rfb", "ibama", "icmbio", "incra", "antt", "antaq", "aneel", "anatel", "cvm", "cade", "susep", "mec", "mdic", "mapa", "ms", "mgi", "mpor", "mf", "mme", "mma", "mte", "midr", "mcid", "agu", "pgfn", "anp", "anvisa", "inpi", "inmetro", "suframa"):
        if "/" in sig:
            return sig
        return f"{sig}/{org}"
    return sig


def _eh_titulo_caixa_alta(titulo):
    """Detecta títulos em caixa alta ignorando siglas conhecidas e acrônimos-nome."""
    t = texto_limpo(titulo)
    if not t:
        return False
    # Ignora eventual prefixo "Fonte — " da faixa Outras publicações quando não estiver em caixa alta.
    if " — " in t:
        esq, dir_ = t.split(" — ", 1)
        if not esq.isupper():
            t = dir_
    tokens = re.findall(r"[A-Za-zÀ-ÿ]+", t)
    nao_siglas = []
    for tok in tokens:
        if len(tok) < 2:
            continue
        low = tok.lower()
        up = tok.upper()
        if up in _SIGLAS_MAIUSCULAS or low in _ACRONIMOS_NOME_PROPRIO or low in _SIGLAS_MIXED:
            continue
        nao_siglas.append(tok)
    if not nao_siglas:
        return False
    letras = [c for tok in nao_siglas for c in tok if c.isalpha()]
    tem_palavra_alta = any(len(tok) >= 3 and tok.isupper() for tok in nao_siglas)
    if tem_palavra_alta and letras and (sum(1 for c in letras if c.isupper()) / len(letras)) >= 0.70:
        return True
    return False


def detectar_titulos_caixa_alta_nao_dou(agrupados):
    """Lista títulos em caixa alta de fontes fora do DOU/Destaques sem alterá-los."""
    encontrados = []
    vistos = set()
    ordem = [slug for slug in SLUGS if slug in agrupados]
    for slug in agrupados:
        if slug not in ordem:
            ordem.append(slug)
    for slug in ordem:
        for item in agrupados.get(slug) or []:
            eh_dou_ou_destaque = _eh_item_dou(item) or normalizar_texto(item.get("fonte")).startswith("destaques do d")
            if eh_dou_ou_destaque:
                continue
            titulo = texto_limpo(item.get("titulo"))
            if not _eh_titulo_caixa_alta(titulo):
                continue
            fonte = texto_limpo(item.get("fonte"))
            chave = (fonte, slug, titulo)
            if chave in vistos:
                continue
            vistos.add(chave)
            encontrados.append({"fonte": fonte, "radar": slug, "titulo": titulo})
    return encontrados


def normalizar_titulo_caixa_alta(titulo):
    """Converte título em caixa alta para caixa normal preservando siglas, acrônimos, romanos e nomes próprios."""
    t = texto_limpo(titulo)
    if not t:
        return t
    prefixo_fonte = ""
    if " — " in t:
        esq, dir_ = t.split(" — ", 1)
        if not esq.isupper():
            prefixo_fonte = esq + " — "
            t = dir_

    partes = re.split(r"(\s+|[.,:;!?()\[\]/–—-])", t)
    resultado = []
    inicio_frase = True
    apos_barra = False
    ultima_palavra = ""

    for parte in partes:
        if not parte:
            continue
        if re.fullmatch(r"\s+|[.,:;!?()\[\]/–—-]+", parte):
            resultado.append(parte)
            if any(sep in parte for sep in (".", ":", "!", "?", "–", "—")):
                inicio_frase = True
            apos_barra = "/" in parte or "-" in parte
            continue

        # Preserva tokens mistos específicos (e-MEC, S/A, códigos com dígito como 15.603, PL 2.380).
        low = parte.lower()
        if low in _SIGLAS_MIXED:
            novo = _SIGLAS_MIXED[low]
        elif any(ch.isdigit() for ch in parte):
            novo = parte
        else:
            # Evita confundir "PARÁ" (estado) com preposição "para".
            if parte.upper() == "PARÁ":
                novo = "Pará"
            elif low in _PREPOSICOES_MINUSCULAS and not inicio_frase:
                novo = "PA" if (apos_barra and parte.upper() == "PA") else (
                    parte.upper() if (apos_barra and parte.upper() in _UFS_AMBIGUAS) else low
                )
            elif apos_barra and parte.upper() in _UFS_AMBIGUAS:
                novo = parte.upper()
            else:
                novo = _normalizar_sigla_ou_token(parte, apos_barra=apos_barra, palavra_anterior=ultima_palavra)
                if inicio_frase and novo and novo[0].islower():
                    novo = novo[0].upper() + novo[1:]

        resultado.append(novo)
        ultima_palavra = parte
        inicio_frase = False
        apos_barra = False

    saida = "".join(resultado)
    _ufs_re = r"(?:AC|AL|AM|AP|BA|CE|DF|ES|GO|MA|MG|MS|MT|PA|PB|PE|PI|PR|RJ|RN|RO|RR|RS|SC|SE|SP|TO)"
    _substantivos_uf = {"municipio", "município", "estado", "unidade", "filial", "regional", "seccional", "campus"}
    saida = re.sub(
        r"\b([a-záéíóúâêôãõç]{2,})(/" + _ufs_re + r")\b",
        lambda m: (
            m.group(0)
            if m.group(1).lower() in _substantivos_uf
            else m.group(1)[0].upper() + m.group(1)[1:] + m.group(2)
        ),
        saida,
    )
    saida = re.sub(
        r"\b(santa|santo|são|nova|novo|porto|belo|boa|bom|vila|campo|foz|ponta|ribeirão)\s+([A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]+/" + _ufs_re + r")\b",
        lambda m: m.group(1)[0].upper() + m.group(1)[1:] + " " + m.group(2),
        saida,
        flags=re.I,
    )
    saida = re.sub(r"\brio de janeiro\b", "Rio de Janeiro", saida, flags=re.I)
    saida = re.sub(r"\bs[ãa]o paulo\b", "São Paulo", saida, flags=re.I)
    if prefixo_fonte:
        return prefixo_fonte + saida
    return saida


def formatar_titulo_ato_dou(titulo_raw, item=None):
    """Formata título de ato avulso do DOU/Destaques para '<Tipo> [nº X/AA] – <Órgão>'."""
    item = item if isinstance(item, dict) else {}
    dou = item.get("dou") if isinstance(item.get("dou"), dict) else {}
    bruto = coleta_dou._normalizar_data_titulo_dou(
        coleta_dou._remover_placeholders_modelo(texto_limpo(titulo_raw))
    )
    if not bruto:
        return bruto

    nucleo, orgao_par = _separar_titulo_orgao(bruto)
    tem_marcador_dou = bool(
        orgao_par
        or re.search(r"\(p\.\s*\d+\)", bruto, re.I)
        or re.search(r"\bn[ºo°]\s*\d|[A-Za-zÀ-ÿ]n[ºo°]\s*\d", bruto, re.I)
        or re.search(r"^\d+\s+Port\.?\s*n[Aºo°]\s*\d", bruto, re.I)
        or _DATA_EXTENSO_DOU_RE.search(bruto)
        or _ANO_SOLTO_DATA_RE.search(bruto)
        or _eh_titulo_caixa_alta(bruto)
    )
    if not tem_marcador_dou:
        return bruto
    # Remove "(p. 120)" residual de fallback técnico no e-mail.
    if re.fullmatch(r"p\.\s*\d+", orgao_par, re.I):
        orgao_par = ""
    nucleo = re.sub(r"\s*\(p\.\s*\d+\)\s*", " ", nucleo, flags=re.I).strip()
    # Corrige artefatos conhecidos do INLABS: "RESOLUÇÃONº" e "1 Port. nA 875 - Divulga os resu".
    nucleo = re.sub(r"([A-Za-zÀ-ÿ])(n[ºo°]\s*\d)", r"\1 \2", nucleo, flags=re.I)
    m_port_na = re.match(r"^\d+\s+Port\.?\s*n[Aºo°]\s*([\d.]+)(?:\s*-\s*.*)?$", nucleo, re.I)
    if m_port_na:
        ano_pub = str(item.get("data_publicacao") or "")[:4]
        num_fmt = f"{m_port_na.group(1)}/{ano_pub}" if re.fullmatch(r"20\d{2}", ano_pub) else m_port_na.group(1)
        org = _abreviar_orgao_dou(orgao_par)
        return f"Portaria nº {num_fmt} – {org}" if org else f"Portaria nº {num_fmt}"

    # Extrai e remove data por extenso.
    ano = ""
    m_dt = _DATA_EXTENSO_DOU_RE.search(nucleo)
    if m_dt:
        ano = m_dt.group(1)
        nucleo = (nucleo[: m_dt.start()] + nucleo[m_dt.end() :]).strip()
    else:
        m_ano = _ANO_SOLTO_DATA_RE.search(nucleo)
        if m_ano:
            ano = m_ano.group(1)
            nucleo = (nucleo[: m_ano.start()] + nucleo[m_ano.end() :]).strip()

    # Remove sufixo " - CN" ou pontuação final residual.
    sufixo_orgao = ""
    m_suf = re.search(r"\s*[-–—]\s*([A-Z]{2,8})\s*$", nucleo)
    if m_suf and m_suf.group(1) in _SIGLAS_MAIUSCULAS and m_suf.group(1) != "RE":
        sufixo_orgao = m_suf.group(1)
        nucleo = nucleo[: m_suf.start()].strip()
    nucleo = nucleo.rstrip(".,;: -–—")

    # Identifica o tipo do ato no início do núcleo.
    tipo_fmt = ""
    resto = nucleo
    for padrao, rotulo in _TIPOS_ATO_DOU:
        m_tipo = re.match(padrao, nucleo, re.I)
        if m_tipo:
            tipo_fmt = rotulo
            resto = nucleo[m_tipo.end() :].strip(" ,;:-–—")
            break
    if not tipo_fmt:
        # Fallback genérico para títulos DOU não listados.
        res_base = normalizar_titulo_caixa_alta(nucleo) if _eh_titulo_caixa_alta(nucleo) else nucleo
        org = _abreviar_orgao_dou(orgao_par)
        return f"{res_base} – {org}" if org and normalizar_texto(org) not in normalizar_texto(res_base) else res_base

    # Separa número e eventual sigla entre o tipo e "Nº" (ou após o número).
    sigla_titulo = ""
    numero_fmt = ""
    m_num = re.search(r"\bn[ºo°]\s*([\d.]+(?:/20\d{2})?)(?:[-/]([A-Za-z0-9./-]+))?", resto, re.I)
    if m_num:
        antes_num = resto[: m_num.start()].strip(" ,;:-–—/")
        num_bruto = m_num.group(1)
        suf_num = (m_num.group(2) or "").strip("/")
        if antes_num:
            sigla_titulo = antes_num
        if "/" in num_bruto:
            numero_fmt = num_bruto
        else:
            ano_eff = ano or (str(item.get("data_publicacao") or "")[:4] if re.fullmatch(r"20\d{2}", str(item.get("data_publicacao") or "")[:4]) else "")
            numero_fmt = f"{num_bruto}/{ano_eff}" if ano_eff else num_bruto
        if suf_num:
            partes_suf = [p for p in re.split(r"[/-]", suf_num) if p and p.lower() not in _SIGLAS_INTERMEDIARIAS_IGNORADAS]
            if not sigla_titulo and partes_suf:
                sigla_titulo = partes_suf[-1]
            elif sigla_titulo and len(partes_suf) == 1 and normalizar_texto(partes_suf[0]) not in normalizar_texto(sigla_titulo):
                sigla_titulo = f"{sigla_titulo}/{partes_suf[0]}"
    else:
        limpo_resto = resto.strip(" ,;:-–—/.")
        if limpo_resto and re.fullmatch(r"[A-Za-zÀ-ÿ0-9/&-]+", limpo_resto):
            sigla_titulo = limpo_resto
        elif limpo_resto:
            res_base = normalizar_titulo_caixa_alta(nucleo) if _eh_titulo_caixa_alta(nucleo) else nucleo
            org = _abreviar_orgao_dou(orgao_par)
            return f"{res_base} – {org}" if org and normalizar_texto(org) not in normalizar_texto(res_base) else res_base

    if sufixo_orgao and not sigla_titulo:
        sigla_titulo = sufixo_orgao

    orgao_abrev = _combinar_orgao_dou(sigla_titulo, orgao_par, dou.get("orgao", ""))
    # Limpa duplicações em Súmula/Parecer onde a sigla já é CNE/CES.
    if tipo_fmt == "Súmula do Parecer" and sigla_titulo and "/" in sigla_titulo:
        orgao_abrev = _normalizar_sigla_composta(sigla_titulo)

    partes_tit = [tipo_fmt]
    if numero_fmt:
        partes_tit.append(f"nº {numero_fmt}")
    base = " ".join(partes_tit)
    return f"{base} – {orgao_abrev}" if orgao_abrev else base


def _remover_notas_continuacao(texto):
    if not texto:
        return ""
    return texto_limpo(_NOTA_CONTINUACAO_EMAIL_RE.sub("", str(texto)))


def _eh_fim_frase_completa(trecho):
    """Confirma se o trecho termina em frase completa (. ! ?) e não em abreviação ou marcador numérico."""
    s = str(trecho or "").strip()
    if not s:
        return False
    if s.endswith(("!", "?")):
        return True
    if not s.endswith(".") or s.endswith(".."):
        return False
    if _ABREVIACOES_FIM_DOU.search(s):
        return False
    if re.search(r"\bn[ºo°]\.$", s, re.I):
        return False
    if re.search(r"(?:^|\s)[A-ZÁÉÍÓÚÂÊÔÃÕÇ]\.$", s):
        return False
    if re.search(r"(?:^|\s)\d{1,2}\.$", s):
        return False
    return True


_CABECALHO_TECNICO_FIM_RE = re.compile(
    r"\b(?:Processo|Interessad[oa]s?|Objeto|Assunto|NUP|CNPJ)\s*n?[ºo°:]?[^.!?]*[.!?]$",
    re.I,
)


def _limpar_reticencias_colchetes(texto):
    """
    Remove '[...]' apenas quando o texto anterior termina em frase completa (. ! ?).
    Caso contrário, corta na última frase completa; se não houver, mantém o texto com '…'.
    """
    t = texto_limpo(texto)
    if "[...]" not in t:
        return t
    if not t.endswith("[...]"):
        return texto_limpo(t.replace("[...]", "…"))
    sem = re.sub(r"\s*\[\.\.\.\]\s*$", "", t).strip()
    if "[...]" in sem:
        sem = texto_limpo(sem.replace("[...]", "…"))
    if not sem:
        return ""
    if _eh_fim_frase_completa(sem):
        return sem
    matches = list(re.finditer(r"[.!?](?=\s)", sem))
    for m in reversed(matches):
        ate = sem[: m.end()].strip()
        if len(ate) < 40:
            break
        if _eh_fim_frase_completa(ate) and not _CABECALHO_TECNICO_FIM_RE.search(ate):
            return ate
    return sem.rstrip(" ,;:-–—(") + "…"


def _primeira_frase_completa_trecho(texto_trecho):
    """Extrai a primeira frase completa utilizável do trecho_do_ato do DOU (sem preâmbulo)."""
    limpo = coleta_dou._remover_placeholders_modelo(_limpar_texto_dou(texto_trecho).lstrip(".,;: -–—"))
    if not limpo:
        return ""
    limpo = re.sub(r"\.{5,}", "(...)", limpo)
    limpo = re.sub(r"\s*\[\.\.\.\]\s*$", "", limpo).strip()
    cand = _remover_preambulo_inicio_dou(limpo, exigir_operativo=False)
    cand = re.sub(r"\s*\[\.\.\.\]\s*$", "", cand).strip()
    if not cand:
        return ""
    for m in re.finditer(r"[.!?](?=\s|$)", cand):
        ate = cand[: m.end()].strip()
        if len(ate) >= 25 and _eh_fim_frase_completa(ate):
            return ate
    if len(cand) <= 280:
        return cand if cand.endswith((".", "!", "?")) else cand.rstrip(" ,;:-–—(") + "…"
    corte = cand.rfind(" ", 0, 280)
    if corte <= 120:
        corte = 280
    return cand[:corte].rstrip(" ,;:-–—(") + "…"


def _limpar_resumo_email(
    resumo,
    titulo="",
    tem_grupo=False,
    eh_dou=False,
    trecho_fallback="",
    retornar_meta=False,
    qtd_atos=0,
):
    meta = {"fallback_trecho": False, "fallback_minimo": False}
    t_bruto = _remover_notas_continuacao(texto_limpo(resumo))

    if eh_dou:
        sem_prefixo = t_bruto
        if tem_grupo:
            sem_prefixo = _PREFIXO_EXEMPLO_GRUPO_RE.sub("", sem_prefixo).strip()
            sem_prefixo = _limpar_resumo_dou(sem_prefixo, tem_grupo=True)
            sem_prefixo = _PREFIXO_EXEMPLO_GRUPO_RE.sub("", sem_prefixo).strip()
        else:
            sem_prefixo = _limpar_resumo_dou(sem_prefixo, tem_grupo=False)

        utilizavel = sem_prefixo
        if utilizavel and titulo and normalizar_texto(utilizavel) == normalizar_texto(titulo):
            utilizavel = ""
        if utilizavel and (
            _PREAMBULO_TRUNCADO_GRUPO_RE.match(utilizavel)
            or _PREAMBULO_INICIO_DOU.match(utilizavel)
            or re.match(r"^Considerando\b", utilizavel, re.I)
        ):
            utilizavel = _remover_preambulo_inicio_dou(utilizavel, exigir_operativo=True)

        if utilizavel:
            t = _limpar_reticencias_colchetes(utilizavel)
            t = _remover_notas_continuacao(t)
        else:
            t = ""

        if not t and trecho_fallback:
            fb = _primeira_frase_completa_trecho(trecho_fallback)
            if fb:
                t = fb
                meta["fallback_trecho"] = True

        if not t:
            if sem_prefixo and (not titulo or normalizar_texto(sem_prefixo) != normalizar_texto(titulo)):
                t = _limpar_reticencias_colchetes(sem_prefixo)
                t = _remover_notas_continuacao(t)
            if not t:
                t = (
                    f"{qtd_atos} atos publicados nesta edição do DOU."
                    if tem_grupo and qtd_atos >= 2
                    else "Publicação no Diário Oficial da União."
                )
                meta["fallback_minimo"] = True
    else:
        t = _limpar_reticencias_colchetes(t_bruto)
        t = _remover_notas_continuacao(t)
        if titulo and normalizar_texto(t) == normalizar_texto(titulo):
            t = ""

    resultado = texto_limpo(t)
    if retornar_meta:
        return resultado, meta
    return resultado


def formatar_parenteses_numeros_grupo(numeros):
    """Formata lista de números de um grupo para o título: '(nº X e nº Y)' ou '(nº A a B)'."""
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
        return f" (nº {parsed[0][2]})"
    if len(parsed) == 2:
        return f" (nº {parsed[0][2]} e nº {parsed[1][2]})"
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
            partes.append(f"nº {ini[2]}")
        elif fn[1] == ini[1] + 1:
            partes.append(f"nº {ini[2]}")
            partes.append(f"nº {fn[2]}")
        else:
            partes.append(f"nº {ini[2]} a {fn[2]}")
    if len(partes) > 5:
        return ""
    texto = partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + f" e {partes[-1]}"
    if len(texto) > 60:
        return ""
    return f" ({texto})"


def extrair_assunto_grupo(resumo_limpo, dou=None, titulo_raw=""):
    """
    Extrai sintagma curto de assunto apenas quando há alta confiança:
    grupos de mesmo teor ('serie') com padrão inequívoco. Em lotes heterogêneos
    ('lote'), devolve '' para usar o título genérico sem inferência arriscada.
    """
    eh_serie = (
        isinstance(dou, dict) and str(dou.get("grupo") or "").strip().lower() == "serie"
    ) or ("de mesmo teor" in normalizar_texto(titulo_raw))
    if not eh_serie:
        return ""
    t = texto_limpo(resumo_limpo)
    if not t:
        return ""
    padroes = (
        (r"^abre\s+cr[ée]dito\s+suplementar\b", "de crédito suplementar"),
        (r"^aprova\s+o\s+enquadramento[^.]*?\bREIDI\b", "de enquadramento no REIDI"),
        (r"^atualizar\s+a\s+raz[ãa]o\s+social\b", "de atualização cadastral"),
        (r"^aprova\s+o\s+projeto\s+t[ée]cnico-econ[ôo]mico\b", "de aprovação de projetos"),
        (r"\bProadi-SUS\b", "do Proadi-SUS"),
    )
    for padrao, assunto in padroes:
        if re.search(padrao, t, re.I):
            return assunto
    return ""


def _formatar_titulo_grupo_dou(titulo_raw, membros_dict, resumo_limpo="", dou=None):
    """Monta '<Órgão>: N <tipo_plural> [de <assunto>] [(nº X e nº Y)]' sem 'de mesmo teor'/'na mesma edição'."""
    t = texto_limpo(titulo_raw)
    t = re.sub(r",\s*n[ºo°]\s*[\d./,\sae-]+$", "", t, flags=re.I).rstrip()
    t = re.sub(r"\s+(?:de\s+mesmo\s+teor|na\s+mesma\s+edi[çc][ãa]o)\s*$", "", t, flags=re.I).rstrip()
    assunto = extrair_assunto_grupo(resumo_limpo, dou=dou, titulo_raw=titulo_raw)
    parenteses = formatar_parenteses_numeros_grupo([a.get("numero", "") for a in membros_dict])
    if assunto and assunto.lower() not in t.lower():
        t = f"{t} {assunto}"
    return f"{t}{parenteses}"


def _rotulo_membro_grupo_email(tit_bruto, tipo_grupo="", dist_bruto="", indice=1):
    """Normaliza rótulo de membro de grupo sem número para exibição limpa no e-mail."""
    t = re.sub(r"\s*\(p\.\s*\d+\)\s*", " ", texto_limpo(tit_bruto), flags=re.I).strip()
    t = coleta_dou._normalizar_data_titulo_dou(t)
    # Continuação técnica tipo "PORTARIA GM-MDIC NA 380 - Orcame".
    m_orc = re.search(r"\bNA\s+(\d+)\b", t, re.I)
    if m_orc and "orcame" in t.lower():
        return f"Anexo (nº {m_orc.group(1)})"
    # "ANEXO I", "ANEXO II".
    m_anexo = re.fullmatch(r"ANEXO\s+([IVXLC]+|\d+)", t, re.I)
    if m_anexo:
        return f"Anexo {m_anexo.group(1).upper()}"
    # "Portaria Interministerial (p. 138)" com distintivo iniciando por romano ("V Cronograma").
    m_rom_dist = re.match(r"^([IVX]+)\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ]", texto_limpo(dist_bruto))
    if m_rom_dist and normalizar_texto(t) == normalizar_texto(tipo_grupo):
        return f"Anexo {m_rom_dist.group(1).upper()}"
    # Remove data por extenso de rótulos tipo "DESPACHO DE 28 DE DEZEMBRO DE 2026".
    t_sem_data = _DATA_EXTENSO_DOU_RE.sub("", t).strip(" ,;:-–—")
    if t_sem_data:
        t = t_sem_data
    if _eh_titulo_caixa_alta(t):
        t = normalizar_titulo_caixa_alta(t)
    if normalizar_texto(t) in ("despacho", "ato", "edital", "aviso", "extrato de ajuste", "portaria interministerial"):
        return f"{t} {indice}"
    return t or f"{tipo_grupo or 'Ato'} {indice}"


_DISTINTIVO_RUIDO_CABECALHO_RE = re.compile(
    r"^(?:valor\s+anual\s+por\s+aluno|cronograma|como\s+priorit[áa]rio|as\s+informa[çc][õo]es|"
    r"anexo\s+[ivxlc\d]+|m[ée]tito\s+declaro|edo|fase|recurso|acordo)\b",
    re.I,
)


def _distintivo_util_email(dist_limpo):
    """Aceita apenas identificador formal completo ou nome próprio curto e íntegro."""
    d = texto_limpo(dist_limpo)
    if not d:
        return ""
    for padrao in _IDENT_FORMAL_DISTINTIVO_RE:
        if padrao.search(d):
            return d
    if re.fullmatch(r"(?:Rela[çc][ãa]o\s+)?n[ºo°]\s*\d+/\d{4}", d, re.I):
        return d
    if len(d) < 4 or len(d) > 36:
        return ""
    if not (d[0].isupper() or d[0].isdigit()):
        return ""
    if (
        _VERBO_DISTINTIVO_RE.match(d)
        or _CARGO_ISOLADO_RE.match(d)
        or _DISTINTIVO_RUIDO_CABECALHO_RE.match(d)
        or re.match(r"^\d+\.\s+[A-Z]", d)
        or re.match(r"^[IVX]+\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ]", d)
        or _eh_titulo_caixa_alta(d)
    ):
        return ""
    return d


def agrupar_por_secao(
    itens,
    slug,
    secoes,
    aliases,
    secao_padrao_manual="",
    ancora_generica="",
):
    """
    Distribui as notícias aprovadas de um Radar entre as seções do template.

    Devolve (mapa_por_ancora, sem_secao, encaminhadas).

    A fonte de cada notícia é procurada primeiro entre as faixas do próprio
    template. O que não tem faixa própria vai para a faixa "Outras
    publicações" ('ancora_generica'), que existe nos nove Radares. São três
    os caminhos que levam uma notícia até lá:

    - a matriz do Filtro 1 não liga aquela fonte àquele Radar, então o
      template do Marketing nunca previu a faixa;
    - a pessoa escolheu o Radar à mão no portal, onde qualquer notícia pode
      ir para qualquer Radar;
    - o item foi adicionado à mão, com a fonte digitada em texto livre —
      Latin Lawyer, IRIB, Agência iNFRA e as outras ainda fora do scraper.

    Nenhuma notícia muda de procedência nesse caminho: quem entra na faixa
    genérica é publicado com o nome da própria fonte no começo do título, e
    volta em 'encaminhadas' para ficar registrado no resumo da geração.

    'secao_padrao_manual' continua valendo e tem precedência sobre a faixa
    genérica: é o jeito de mandar os itens manuais de um Radar para uma faixa
    escolhida em vez da genérica.

    Sem faixa genérica declarada e sem padrão manual, a notícia volta em
    'sem_secao' e bloqueia a geração. Descartar em silêncio nunca é opção:
    esconderia uma decisão humana.
    """
    por_ancora = defaultdict(list)
    sem_secao = []
    encaminhadas = []

    def por_ancora_alvo(ancora):
        return next((alvo for alvo in secoes if alvo.ancora == ancora), None)

    for item in itens:
        secao = resolver_secao(item.get("secao_email"), slug, secoes, aliases) if item.get("secao_email") else None
        if secao is None:
            secao = resolver_secao(item.get("fonte"), slug, secoes, aliases)
        generica = False

        if (
            secao is None
            and secao_padrao_manual
            and normalizar_texto(item.get("origem")) == "manual"
        ):
            secao = por_ancora_alvo(secao_padrao_manual)

        if secao is None and ancora_generica:
            secao = por_ancora_alvo(ancora_generica)
            generica = secao is not None

        if secao is None:
            sem_secao.append(
                {
                    "radar": slug,
                    "fonte": item.get("fonte", ""),
                    "titulo": item.get("titulo", ""),
                    "url": item.get("url", ""),
                    "origem": item.get("origem", "scraper"),
                    "motivo": (
                        "O template oficial deste Radar não tem seção para esta "
                        "fonte e a faixa 'Outras publicações' não está "
                        "declarada em templates/ajustes_templates.json "
                        "(secao_outras_publicacoes). Declare a faixa, mapeie a "
                        "fonte para uma seção existente em "
                        "templates/mapeamento_radares.json (aliases_fonte) ou "
                        "acrescente a seção ao template."
                    ),
                }
            )
            continue

        atos_do_grupo = item.get("atos_do_grupo")
        tem_grupo = isinstance(atos_do_grupo, list) and bool(atos_do_grupo)
        membros_dict = [ato for ato in atos_do_grupo if isinstance(ato, dict)] if tem_grupo else []
        editado_titulo = bool(item.get("_titulo_editado_humano") or item.get("origem") == "manual")
        editado_resumo = bool(item.get("_resumo_editado_humano") or item.get("origem") == "manual")
        eh_dou_ou_destaque = _eh_item_dou(item) or normalizar_texto(item.get("fonte")).startswith("destaques do d")

        resumo = texto_limpo(item.get("resumo"))
        dou_meta = item.get("dou") if isinstance(item.get("dou"), dict) else {}
        trecho_item = item.get("trecho_do_ato")
        trecho_texto_fallback = (
            texto_limpo(trecho_item.get("texto"))
            if isinstance(trecho_item, dict) and trecho_item.get("texto")
            else texto_limpo(dou_meta.get("trecho"))
        )
        titulo_bruto = texto_limpo(item.get("titulo")) or "Sem título"
        if not editado_resumo:
            resumo = _limpar_resumo_email(
                resumo,
                titulo=titulo_bruto,
                tem_grupo=tem_grupo,
                eh_dou=eh_dou_ou_destaque,
                trecho_fallback=trecho_texto_fallback,
                qtd_atos=len(membros_dict),
            )

        titulo = titulo_bruto
        if not editado_titulo and eh_dou_ou_destaque:
            if tem_grupo:
                titulo = _formatar_titulo_grupo_dou(titulo, membros_dict, resumo_limpo=resumo, dou=dou_meta)
            else:
                titulo = formatar_titulo_ato_dou(titulo, item=item) or titulo

        if not editado_resumo and not eh_dou_ou_destaque and resumo and normalizar_texto(resumo) == normalizar_texto(titulo):
            resumo = ""

        if generica:
            # A faixa genérica não diz de onde veio a notícia, então o nome da
            # fonte entra no título. Sem isso, o Radar publicaria a notícia sem
            # procedência visível.
            rotulo = rotulo_da_fonte(item.get("fonte"))
            if rotulo:
                titulo = f"{rotulo} — {titulo}"
            encaminhadas.append(
                {
                    "radar": slug,
                    "fonte": item.get("fonte", ""),
                    "titulo": item.get("titulo", ""),
                    "url": item.get("url", ""),
                    "origem": item.get("origem", "scraper"),
                    "publicada_em": secao.ancora,
                }
            )

        noticia = {
            "titulo": titulo,
            "url": url_segura(item.get("url")),
            "resumo": resumo,
        }
        # 'Trecho do ato' não vai para o e-mail final (permanece apenas no boletim.json para o portal).
        if tem_grupo:
            # Grupo do DOU (lote ou serie): preserva todos os links individuais
            # em ordem natural com rotulos legiveis e omite distintivos iguais ou truncados.
            membros_ordenados = [
                ato for _, ato in sorted(enumerate(membros_dict), key=lambda par: _chave_ordem_ato_grupo(par[1], par[0]))
            ]
            muitos = len(membros_ordenados) > 6
            sem_numeros_e_genericos = bool(membros_ordenados) and all(
                not texto_limpo(a.get("numero"))
                and normalizar_texto(texto_limpo(a.get("titulo"))) in ("despacho", "ato", "edital", "aviso", "extrato de ajuste")
                for a in membros_ordenados
            )
            tipo_grupo = str(dou_meta.get("tipo") or "")
            saida_grupo = []
            for idx_ato, ato in enumerate(membros_ordenados, 1):
                num_limpo = texto_limpo(ato.get("numero"))
                tit_bruto = texto_limpo(ato.get("titulo"))
                pagina_ato = _pagina_ato_dou(ato)
                tit_legivel = _rotulo_ato_grupo_dou(tit_bruto, tipo=tipo_grupo, pagina=pagina_ato)
                dist_bruto = texto_limpo(ato.get("distintivo"))
                m_rel_id = re.search(r"\bRela[çc][ãa]o\s+n[ºo°]?\s*(\d+/\d{4})\b", dist_bruto, re.I)
                m_num_id = re.match(r"^n[ºo°]\s*(\d+/\d{4})\b", dist_bruto, re.I)
                eh_tit_generico = normalizar_texto(tit_legivel) in ("despacho", "ato", "edital", "aviso", "extrato de ajuste")
                if sem_numeros_e_genericos:
                    if m_rel_id:
                        ident = f"Relação nº {m_rel_id.group(1)}"
                    elif m_num_id:
                        ident = f"nº {m_num_id.group(1)}"
                    else:
                        ident = _distintivo_util_email(_extrair_identificador_despacho(dist_bruto))
                    if ident:
                        tit_base = tit_legivel.capitalize() if tit_legivel.isupper() else normalizar_titulo_caixa_alta(tit_legivel) if _eh_titulo_caixa_alta(tit_legivel) else tit_legivel
                        tit_legivel = f"{tit_base} — {ident}"
                    else:
                        tit_legivel = _rotulo_membro_grupo_email(tit_legivel, tipo_grupo=tipo_grupo, dist_bruto=dist_bruto, indice=idx_ato)
                    dist_final = ""
                elif not num_limpo:
                    if eh_tit_generico and (m_rel_id or m_num_id):
                        ident = f"Relação nº {m_rel_id.group(1)}" if m_rel_id else f"nº {m_num_id.group(1)}"
                        tit_base = tit_legivel.capitalize() if tit_legivel.isupper() else normalizar_titulo_caixa_alta(tit_legivel) if _eh_titulo_caixa_alta(tit_legivel) else tit_legivel
                        tit_legivel = f"{tit_base} — {ident}"
                        dist_final = ""
                    else:
                        tit_legivel = _rotulo_membro_grupo_email(tit_legivel, tipo_grupo=tipo_grupo, dist_bruto=dist_bruto, indice=idx_ato)
                        dist_final = "" if muitos else _distintivo_util_email(_limpar_distintivo_bruto(dist_bruto, limite=45))
                elif muitos:
                    dist_final = ""
                else:
                    dist_final = _distintivo_util_email(_limpar_distintivo_bruto(dist_bruto, limite=45))
                saida_grupo.append(
                    {
                        "numero": num_limpo,
                        "titulo": tit_legivel,
                        "url": url_segura(ato.get("url")),
                        "distintivo": dist_final,
                    }
                )
            nao_vazios = [a["distintivo"] for a in saida_grupo if a["distintivo"]]
            distintos = {normalizar_texto(d) for d in nao_vazios}
            if nao_vazios and (len(distintos) < len(nao_vazios) or len(distintos) < len(saida_grupo) / 2):
                for a in saida_grupo:
                    a["distintivo"] = ""
            noticia["atos_do_grupo"] = saida_grupo
        por_ancora[secao.ancora].append(noticia)

    return por_ancora, sem_secao, encaminhadas


def gravar_recursos(recursos, destino):
    """
    Grava as imagens do template, byte a byte, para a prévia em HTML.

    Cada Radar tem a própria pasta porque os templates reaproveitam os mesmos
    nomes de arquivo para imagens diferentes: "image006.png", por exemplo, é
    um banner distinto em três Radares. Sem separar por Radar, a prévia de um
    mostraria o cabeçalho de outro. O .eml não tem esse problema, já que cada
    mensagem carrega os próprios anexos.
    """
    destino.mkdir(parents=True, exist_ok=True)
    for recurso in recursos:
        nome = recurso.content_id.split("@")[0] or recurso.nome_arquivo
        (destino / nome).write_bytes(recurso.dados)


def main():
    print("=" * 60)
    print("Gerador dos Radares finais pós-curadoria")
    print("=" * 60)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    boletim = carregar_json(BOLETIM_PATH, "boletim.json")
    decisoes_brutas = carregar_json(DECISOES_PATH, "decisoes_alice.json")

    if not isinstance(boletim, dict) or not isinstance(boletim.get("itens"), list):
        raise SystemExit("ERRO: boletim.json não contém a lista válida de itens.")

    decisoes, metadados = extrair_lista_decisoes(decisoes_brutas)

    if not decisoes:
        raise SystemExit(
            "ERRO: decisoes_alice.json não contém decisões reconhecíveis. "
            "Os e-mails finais foram preservados."
        )

    if not revisao_concluida(metadados, decisoes):
        raise SystemExit(
            "ERRO: a revisão está marcada como pendente ou incompleta. "
            "Os e-mails finais foram preservados."
        )

    aprovados, manuais, rejeitados, sem_decisao, decisoes_orfas = aplicar_decisoes(
        boletim["itens"],
        decisoes,
    )

    if sem_decisao:
        resumo = {
            "status": "bloqueado_por_itens_sem_decisao",
            "total_itens_boletim": len(boletim["itens"]),
            "total_decisoes": len(decisoes),
            "itens_sem_decisao": sem_decisao,
            "decisoes_sem_item_correspondente": decisoes_orfas,
            "arquivos_finais_preservados": True,
        }
        escrever_json_atomico(RESUMO_PATH, resumo)
        raise SystemExit(
            "ERRO: há itens sem decisão final reconhecida. "
            "Consulte output/resumo_geracao_final.json. "
            "Os e-mails finais foram preservados."
        )

    agrupados = agrupar_por_radar(aprovados)

    # Radares que saem só com a mensagem padrão. O portal só conclui a revisão
    # depois que cada um deles recebeu uma publicação ou foi marcado para sair
    # vazio, e manda a lista do que foi marcado. Aqui isso só é registrado: o
    # gerador nunca inclui notícia por conta própria.
    radares_vazios = [slug for slug in SLUGS if not agrupados[slug]]
    vazios_confirmados = lista_slugs(
        metadados.get("radares_sem_conteudo_confirmados")
    )
    vazios_sem_registro = [
        slug for slug in radares_vazios if slug not in vazios_confirmados
    ]
    config = boletim.get("boletins_config", {})
    nomes = config.get("nomes_radares", {}) if isinstance(config, dict) else {}
    nomes = {**NOMES_PADRAO, **nomes}
    data_edicao = boletim.get("data_execucao") or datetime.date.today().isoformat()
    data_extenso = formatar_data_extenso(data_edicao)
    data_curta = formatar_data_curta(data_edicao).replace("/", ".")

    mapeamento = carregar_mapeamento()
    aliases = mapeamento.get("aliases_fonte", {})
    assuntos = mapeamento.get("assuntos", {})
    padroes_manuais = mapeamento.get("secao_padrao_item_manual", {})

    # Carrega os nove templates antes de gravar qualquer coisa: se um deles
    # estiver faltando ou ilegível, nada é sobrescrito.
    config_ajustes = ajustes_templates.carregar_config()
    carregados = {}
    ajustes_aplicados = {}
    for slug in SLUGS:
        caminho_template = TEMPLATES_DIR / mapeamento["templates"][slug]
        if not caminho_template.exists():
            raise SystemExit(
                f"ERRO: template oficial não encontrado: {caminho_template}. "
                "Os e-mails finais foram preservados."
            )
        try:
            template = templates_radar.carregar_template(str(caminho_template))
            # Ajustes autorizados sobre o HTML extraído: a âncora que faz o
            # "VOLTAR AO SUMÁRIO" funcionar e as seções de fonte que o
            # template ainda não tem. O .msg não é alterado.
            template.html, ajustes = ajustes_templates.aplicar(
                template.html, slug, config_ajustes
            )
            estrutura = templates_radar.analisar(template.html)
        except Exception as erro:
            raise SystemExit(
                f"ERRO ao ler o template {caminho_template.name}: {erro} "
                "Os e-mails finais foram preservados."
            ) from erro
        template.html = corrigir_conectores_radar_tributario(template.html, slug)
        estrutura = templates_radar.analisar(template.html)
        carregados[slug] = (template, estrutura)
        ajustes_aplicados[slug] = ajustes

    # Distribui as notícias pelas seções antes de gravar, pelo mesmo motivo.
    ancora_generica = ajustes_templates.ancora_generica(config_ajustes)
    aviso_sem_noticia = ajustes_templates.aviso_sem_noticia(config_ajustes)

    distribuicao = {}
    sem_secao = []
    encaminhadas = []
    for slug in SLUGS:
        _, estrutura = carregados[slug]
        por_ancora, faltantes, genericas = agrupar_por_secao(
            agrupados[slug],
            slug,
            estrutura.secoes,
            aliases,
            texto_limpo(padroes_manuais.get(slug)),
            ancora_generica,
        )
        distribuicao[slug] = por_ancora
        sem_secao.extend(faltantes)
        encaminhadas.extend(genericas)

    if sem_secao:
        resumo = {
            "status": "bloqueado_por_fonte_sem_secao_no_template",
            "total_itens_boletim": len(boletim["itens"]),
            "total_decisoes": len(decisoes),
            "itens_sem_secao_no_template": sem_secao,
            "arquivos_finais_preservados": True,
        }
        escrever_json_atomico(RESUMO_PATH, resumo)
        raise SystemExit(
            "ERRO: há notícias aprovadas cuja fonte não tem seção no template "
            "oficial do Radar. Consulte output/resumo_geracao_final.json. "
            "Os e-mails finais foram preservados."
        )

    recursos_dir = OUTPUT_DIR / RECURSOS_DIRNAME
    arquivos_gerados = []

    for slug in SLUGS:
        template, estrutura = carregados[slug]
        nome_radar = nomes.get(slug, NOMES_PADRAO[slug])
        por_ancora = distribuicao[slug]

        corpo = templates_radar.preencher(
            template.html,
            estrutura,
            data_curta,
            por_ancora,
            # A faixa genérica não é fonte consultada: ou tem notícia, ou
            # não aparece. Toda fonte de verdade fica no sumário, em cinza
            # quando não publicou nada no período.
            ancoras_opcionais=[ancora_generica] if ancora_generica else [],
            aviso=aviso_sem_noticia,
        )

        assunto = f"{assuntos.get(slug, nome_radar)} | {data_extenso}"
        mensagem = templates_radar.montar_eml(
            assunto,
            corpo,
            template.recursos,
            remetente=texto_limpo(mapeamento.get("remetente")),
            destinatario=texto_limpo(mapeamento.get("destinatario")),
        )

        problemas = templates_radar.conferir_eml(mensagem)
        if problemas:
            raise SystemExit(
                f"ERRO na montagem da mensagem de {slug}: "
                + "; ".join(problemas)
                + ". Os e-mails finais foram preservados."
            )

        caminho_eml = OUTPUT_DIR / f"email_{slug}.eml"
        escrever_bytes_atomico(caminho_eml, mensagem.as_bytes())

        gravar_recursos(template.recursos, recursos_dir / slug)
        caminho_html = OUTPUT_DIR / f"email_{slug}.html"
        escrever_texto_atomico(
            caminho_html,
            templates_radar.html_para_previa(corpo, f"{RECURSOS_DIRNAME}/{slug}"),
        )

        arquivos_gerados.append(
            {
                "slug": slug,
                "nome": nome_radar,
                "template": template.caminho.rsplit("/", 1)[-1],
                "arquivo": caminho_eml.name,
                "previa": caminho_html.name,
                "total_itens": len(agrupados[slug]),
                "secoes_publicadas": sorted(por_ancora),
            }
        )
        print(
            f"Gerado: {caminho_eml.name} ({len(agrupados[slug])} itens, "
            f"{len(por_ancora)} seções)"
        )

    publicadas_no_eml = []
    vistas_eml = {}
    for slug in SLUGS:
        for item in agrupados[slug]:
            chave_eml = (
                normalizar_texto(item.get("fonte")),
                url_segura(item.get("url")).rstrip("/").lower(),
                normalizar_texto(item.get("titulo")),
            )
            existente_eml = vistas_eml.get(chave_eml)
            if existente_eml is None:
                registro_eml = {
                    "fonte": texto_limpo(item.get("fonte")),
                    "titulo": texto_limpo(item.get("titulo")),
                    "url": url_segura(item.get("url")),
                    "data_publicacao": str(item.get("data_publicacao") or "")[:10],
                    "radares": [slug],
                }
                vistas_eml[chave_eml] = registro_eml
                publicadas_no_eml.append(registro_eml)
            elif slug not in existente_eml["radares"]:
                existente_eml["radares"].append(slug)

    titulos_caixa_alta_nao_dou = detectar_titulos_caixa_alta_nao_dou(agrupados)
    resumo = {
        "status": "sucesso",
        "data_execucao": datetime.datetime.now().astimezone().isoformat(),
        "data_edicao": data_edicao,
        "total_itens_boletim": len(boletim["itens"]),
        "total_decisoes": len(decisoes),
        "total_aprovados": len(aprovados),
        "total_itens_manuais": manuais,
        "total_rejeitados": len(rejeitados),
        "publicadas_no_eml": publicadas_no_eml,
        "fora_do_email": rejeitados,
        "decisoes_sem_item_correspondente": decisoes_orfas,
        "ajustes_nos_templates": ajustes_aplicados,
        "noticias_em_outras_publicacoes": encaminhadas,
        "titulos_caixa_alta_nao_dou": titulos_caixa_alta_nao_dou,
        "radares_sem_conteudo": {
            "gerados_vazios": radares_vazios,
            "confirmados_no_portal": vazios_confirmados,
            "sem_registro_de_confirmacao": vazios_sem_registro,
        },
        "arquivos_gerados": arquivos_gerados,
    }
    escrever_json_atomico(RESUMO_PATH, resumo)

    if decisoes_orfas:
        print(
            f"Aviso: {len(decisoes_orfas)} decisão(ões) sem item correspondente "
            "no boletim.json foram ignoradas. Ver o resumo."
        )

    print("=" * 60)
    if vazios_sem_registro:
        print(
            f"Aviso: {len(vazios_sem_registro)} Radar(es) saíram sem publicação "
            "e sem registro de confirmação no portal: "
            + ", ".join(vazios_sem_registro)
            + "."
        )

    if encaminhadas:
        print(
            f"Aviso: {len(encaminhadas)} notícia(s) sem faixa própria foram "
            "publicadas em 'Outras publicações', com o nome da fonte no "
            "título. Ver o resumo."
        )

    print(f"Itens aprovados: {len(aprovados)} (dos quais {manuais} manuais)")
    print(
        f"Itens fora do e-mail: {len(rejeitados)} "
        f"({sum(1 for r in rejeitados if r.get('acao_revisao') == 'sem_radar' or r['motivo'] == MOTIVO_SEM_RADAR)} sem Radar definido)"
    )
    print(f"Radares gerados: {len(arquivos_gerados)}")
    print(f"Resumo: {RESUMO_PATH}")
    print("Concluído")


if __name__ == "__main__":
    main()
