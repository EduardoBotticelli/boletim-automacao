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

        titulo = texto_limpo(item.get("titulo")) or "Sem título"
        if eh_dou_ou_destaque and not editado_titulo:
            titulo = coleta_dou._normalizar_data_titulo_dou(
                coleta_dou._remover_placeholders_modelo(titulo)
            ) or titulo
            if tem_grupo:
                faixa = coleta_dou.formatar_faixa_numeros([a.get("numero", "") for a in membros_dict])
                titulo_sem_faixa = re.sub(r",\s*n[ºo°]\s*[\d./,\sae-]+$", "", titulo, flags=re.I).rstrip()
                titulo = titulo_sem_faixa + faixa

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

        resumo = texto_limpo(item.get("resumo"))
        if eh_dou_ou_destaque and not editado_resumo:
            resumo = _limpar_resumo_dou(resumo, tem_grupo=tem_grupo)
            dou_meta = item.get("dou")
            if isinstance(dou_meta, dict) and dou_meta.get("partes_continuacao"):
                resumo = _atualizar_nota_resumo_dou(resumo, dou_meta["partes_continuacao"], _pagina_ato_dou(item))
        noticia = {
            "titulo": titulo,
            "url": url_segura(item.get("url")),
            "resumo": resumo,
        }
        trecho = item.get("trecho_do_ato")
        if not tem_grupo and isinstance(trecho, dict):
            texto_trecho = _extrair_trecho_substantivo_dou(
                trecho.get("texto"),
                resumo=resumo,
                tamanho=280,
            )
            if texto_trecho and not _trecho_duplicado_dou(resumo, texto_trecho):
                noticia["trecho"] = {
                    "texto": texto_trecho,
                    "secao": texto_limpo(trecho.get("secao")),
                    "pagina": trecho.get("pagina") or "",
                }
        if tem_grupo:
            # Grupo do DOU (lote ou serie): preserva todos os links individuais
            # em ordem natural com rotulos legiveis, mantendo compactacao em lotes grandes.
            membros_ordenados = [
                ato for _, ato in sorted(enumerate(membros_dict), key=lambda par: _chave_ordem_ato_grupo(par[1], par[0]))
            ]
            muitos = len(membros_ordenados) > 6
            sem_numeros_e_genericos = bool(membros_ordenados) and all(
                not texto_limpo(a.get("numero"))
                and normalizar_texto(texto_limpo(a.get("titulo"))) in ("despacho", "ato", "edital", "aviso")
                for a in membros_ordenados
            )
            tipo_grupo = str((item.get("dou") or {}).get("tipo") or "") if isinstance(item.get("dou"), dict) else ""
            saida_grupo = []
            for ato in membros_ordenados:
                num_limpo = texto_limpo(ato.get("numero"))
                tit_bruto = texto_limpo(ato.get("titulo"))
                pagina_ato = _pagina_ato_dou(ato)
                tit_legivel = _rotulo_ato_grupo_dou(tit_bruto, tipo=tipo_grupo, pagina=pagina_ato)
                dist_bruto = texto_limpo(ato.get("distintivo"))
                nota_cont = texto_limpo(ato.get("_nota_continuacao_inline"))
                if sem_numeros_e_genericos:
                    ident = _extrair_identificador_despacho(dist_bruto)
                    if ident:
                        tit_legivel = f"{tit_legivel.capitalize() if tit_legivel.isupper() else tit_legivel} — {ident}"
                        dist_final = nota_cont
                    else:
                        dist_final = (
                            f"p. {pagina_ato}; {nota_cont}" if pagina_ato > 0 and nota_cont
                            else (nota_cont or (f"p. {pagina_ato}" if pagina_ato > 0 and "(p." not in tit_legivel else ""))
                        )
                elif muitos:
                    dist_final = nota_cont
                else:
                    dist_final = _formatar_distintivo_dou(dist_bruto, numero=num_limpo, pagina=pagina_ato, nota_cont=nota_cont)
                saida_grupo.append(
                    {
                        "numero": num_limpo,
                        "titulo": tit_legivel,
                        "url": url_segura(ato.get("url")),
                        "distintivo": dist_final,
                    }
                )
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
