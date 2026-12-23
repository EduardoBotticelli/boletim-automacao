"""Coleta, complementa, classifica e audita as fontes dos Radares.

Uso:
    python scripts/gerar_boletim.py                 # coleta e classifica
    python scripts/gerar_boletim.py --reprocessar   # classifica de novo o
                                                    # dossier guardado, sem
                                                    # chamar o Firecrawl
"""
import argparse
import datetime
import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from firecrawl import Firecrawl
from google import genai
from google.genai import types

import coleta_direta
import coleta_dou
import controle_firecrawl
import controle_newsletters
import gemini_cascata
import sugestao_sem_ia

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"
FONTES = BASE / "fontes.json"
PROMPT = BASE / "prompt.md"
BOLETIM = OUT / "boletim.json"
LOG = OUT / "log_execucao.json"

SLUGS = ["trabalhista-empresarial", "direito-tributario", "societario-ma", "mercado-capitais-fundos", "regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg", "propriedade-intelectual", "contencioso-civel"]
NOMES = {
    "trabalhista-empresarial": "Radar Trabalhista Empresarial",
    "direito-tributario": "Radar Tributário",
    "societario-ma": "Radar Societário, Fusões e Aquisições",
    "mercado-capitais-fundos": "Radar Mercado de Capitais e Fundos de Investimento",
    "regulatorio-oleo-gas": "Radar Regulatório e Óleo e Gás",
    "imobiliario-infraestrutura": "Radar Negócios Imobiliários e Infraestrutura",
    "ambiental-esg": "Radar Ambiental e ESG",
    "propriedade-intelectual": "Radar Propriedade Intelectual, Tecnologia e Privacidade",
    "contencioso-civel": "Radar Solução de Conflitos",
}
CLUSTERS = {
    "trabalhista-empresarial": ["Amber", "Pink"], "direito-tributario": ["Tributário Consultivo", "Tributário Contencioso"],
    "societario-ma": ["White", "Purple", "Due Diligence"], "mercado-capitais-fundos": ["Financeiro Green", "Fundos"],
    "regulatorio-oleo-gas": ["Regulatório", "Óleo & Gás Blue"], "imobiliario-infraestrutura": ["Imobiliário", "Infraestrutura"],
    "ambiental-esg": ["Ambiental"], "propriedade-intelectual": ["Propriedade Intelectual"],
    "contencioso-civel": ["Contencioso Carbon", "Contencioso Gold"],
}
EMAIL = {
    "trabalhista-empresarial": [], "direito-tributario": [], "societario-ma": [],
    "mercado-capitais-fundos": [], "regulatorio-oleo-gas": [],
    "imobiliario-infraestrutura": [], "ambiental-esg": [],
    "propriedade-intelectual": [], "contencioso-civel": [],
}
MAPA = {
    "Planalto | Resenha Diaria": SLUGS, "Destaques do D.O.U.": ["trabalhista-empresarial", "direito-tributario", "regulatorio-oleo-gas", "contencioso-civel"],
    "Ministerio da Fazenda | Noticias": SLUGS, "CGU | Noticias": ["trabalhista-empresarial", "regulatorio-oleo-gas"],
    "Receita Federal | Normas": ["direito-tributario"], "Banco Central | Normas": ["direito-tributario", "societario-ma", "mercado-capitais-fundos"],
    "COAF | Noticias": ["direito-tributario", "mercado-capitais-fundos"], "CVM | Noticias": ["mercado-capitais-fundos", "regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "B3 | Oficios e Comunicados": ["mercado-capitais-fundos"], "ANP | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANP | Consultas e Audiencias Publicas": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANP | Consultas Previas": ["regulatorio-oleo-gas"], "ANP | Pautas e Atas da Diretoria Colegiada": ["regulatorio-oleo-gas"],
    "ANEEL | Ultimas Noticias": ["societario-ma", "regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANM | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"], "ANVISA | Noticias": ["regulatorio-oleo-gas"],
    "SENACON | Noticias": ["regulatorio-oleo-gas", "propriedade-intelectual", "contencioso-civel"], "Secretaria de Premios e Apostas | Noticias": [],
    "ONS | Noticias": ["imobiliario-infraestrutura", "ambiental-esg"], "CCEE | Noticias": ["imobiliario-infraestrutura", "ambiental-esg"],
    "EPE | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"], "MME | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "MME | Consultas Publicas": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"], "Ministerio do Meio Ambiente | Noticias": ["ambiental-esg"],
    "Ministerio da Agricultura | Noticias": ["imobiliario-infraestrutura", "ambiental-esg"], "INPI | Noticias": ["propriedade-intelectual"],
    "ANPD | Noticias": ["propriedade-intelectual"], "ANTAQ | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "CNPE | Comunicacoes": ["regulatorio-oleo-gas"], "Kollemata | Decretos": ["imobiliario-infraestrutura"],
    "ANATEL | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "SUSEP | Noticias": ["mercado-capitais-fundos", "regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANTT | Noticias - Defeso Eleitoral": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "RC Ambiental": ["ambiental-esg"],
    "Latin Lawyer": ["societario-ma", "mercado-capitais-fundos", "imobiliario-infraestrutura"],
    "Agência iNFRA": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "iNFRA Energia": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "IRIB": ["imobiliario-infraestrutura"],
    "Kollemata | E-mails": ["imobiliario-infraestrutura"],
    "Tributário.com": ["direito-tributario"],
    "Portal da Reforma Tributária": ["direito-tributario"],
    "Câmara dos Deputados | Notícias": ["regulatorio-oleo-gas"],
    "Senado Federal | Notícias": ["regulatorio-oleo-gas"],
    "Agência Eixos": ["regulatorio-oleo-gas"],
}
# As secoes do DOU entram no Filtro 1 com os Radares que o filtro do dou.json
# atende (palavras-chave e orgaos), para a matriz e o filtro nunca divergirem.
MAPA.update({
    secao["fonte"]: [s for s in SLUGS if s in set(secao.get("palavras_chave_nos_radares") or []) | set(secao.get("orgaos") or {})]
    for secao in coleta_dou.carregar_config()["secoes"].values()
})
MAX_CHARS = 30000
MIN_CHARS = 500
# Resultados por busca complementar. O Firecrawl cobra 2 creditos a cada 10;
# com 30 cada busca custava 6.
BUSCA_LIMITE = 10
# Teto do bloco da busca complementar dentro de MAX_CHARS. Garante que a
# pagina continue tendo espaco mesmo quando a busca traz muitos resultados.
LIMITE_BUSCA_CHARS = MAX_CHARS * 2 // 5
# Fontes por chamada ao Gemini. O prompt unico com as trinta passava de 200
# mil tokens e levava a 429 nos modelos melhores.
LOTE_FONTES = 6
# Teto aproximado de caracteres por lote para balancear o volume enviado ao
# Gemini e evitar lotes desproporcionais que estouram cota ou tempo-limite.
MAX_CHARS_LOTE = 45_000
# Intervalo entre lotes. Com 4 segundos, a primeira execucao em lotes ainda
# viu 429 RESOURCE_EXHAUSTED em quatro dos cinco lotes: a cota do Gemini e por
# minuto, e cinco chamadas grandes em um minuto continuam estourando. Dar
# espaco entre elas custa tempo de execucao e nada mais.
INTERVALO_LOTES = 20
# Preenchimento por escassez desativado: o objetivo editorial e preservar
# noticias relevantes, nao atingir uma quantidade minima por Radar.
# Radares com menos de 5 itens ou vazios sao permitidos; candidatos
# descartados pela IA ficam preservados e recuperaveis para revisao humana.
PISO_RESGATE = 0
# Pausa entre chamadas ao Firecrawl, coleta ou busca.
PAUSA_FIRECRAWL = 6.5
# O Firecrawl cobra 2 creditos a cada 10 resultados de busca pedidos.
CREDITOS_POR_BUSCA = 2 * math.ceil(BUSCA_LIMITE / 10)
# Retentativas em 429/503, compartilhadas entre os modelos e lotes da execução.
ESPERAS_SOBRECARGA = gemini_cascata.BACKOFF_SECONDS
# Teto de espera somado entre todos os modelos e lotes da execução.
TETO_ESPERA_SOBRECARGA = 3 * 60
# Tempo-limite de cada chamada ao Gemini. Sem ele a biblioteca espera para
# sempre: em 01/10 a primeira chamada ficou 58 minutos sem resposta e o
# workflow foi cancelado aos 60, sem edicao. Nas execucoes normais cada lote
# volta em menos de um minuto. Passado o limite, a cascata desce na hora.
TEMPO_CHAMADA = 180
# Prazo da etapa da IA, contado do primeiro lote, e prazo do script inteiro,
# para sobrar tempo de gravar a edicao dentro dos 60 minutos do workflow
# mesmo quando a coleta demora. Vale o que vencer primeiro. O que a IA nao
# classificou no prazo segue pelas regras sem IA (sugestao_sem_ia.py). Com 25
# minutos, a execucao #82 levou 29,5; com 15, a coleta diaria fica perto de 20
# no pior caso.
PRAZO_IA = 15 * 60
PRAZO_EXECUCAO = 45 * 60
# Chamada que nao teria nem este tempo antes do prazo nem comeca.
MINIMO_CHAMADA = 30
CODIGO_HTTP = re.compile(r"^\s*(\d{3})\b")
# O dossier guardado: uma pagina por arquivo e um indice.json com o resto.
DOSSIER = OUT / "dossier"
# Quanto de cada pagina fica guardado. O Gemini so ve MAX_CHARS; o dobro
# permite medir depois o que o corte deixou de fora.
LIMITE_PAGINA_GUARDADA = MAX_CHARS * 2


def sem_acento(valor):
    return "".join(c for c in unicodedata.normalize("NFD", str(valor)) if unicodedata.category(c) != "Mn")


def chave_fonte(nome):
    alvo = sem_acento(nome).lower()
    return next((k for k in MAPA if sem_acento(k).lower() == alvo), nome)


def salvar(path, dados):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def erro_resumo(erro, limite=400):
    return " ".join(str(erro).split())[:limite]


def scrape_retry(fc, url, so_conteudo_principal=True):
    """
    Coleta a pagina.

    'so_conteudo_principal' e o only_main_content do Firecrawl. Ele limpa
    menu, rodape e banners, mas em algumas listagens leva junto os links das
    publicacoes: a conferencia de cobertura mostrou as quatro fontes da ANP e
    o CNPE entregando 20 a 35 mil caracteres de texto com ZERO links de
    publicacao no conteudo principal, contra 261 na pagina inteira. Essas
    fontes marcam "pagina_inteira": true no fontes.json.
    """
    for tentativa in range(3):
        try:
            return fc.scrape(url, formats=["markdown"], only_main_content=so_conteudo_principal)
        except Exception as erro:
            if tentativa == 2 or not any(x in str(erro).lower() for x in ["429", "rate limit", "too many"]):
                raise
            time.sleep(65)


def escopo(url):
    p = urlparse(url)
    partes = [x for x in p.path.split("/") if x]
    return p.netloc + ("/" + "/".join(partes[:2]) if p.netloc.endswith("gov.br") and len(partes) >= 2 else "")


def busca_complementar(fc, escopo_busca, inicio, fim, excluir=(), _info=None):
    """
    Publicacoes do escopo dentro da janela, pela busca do Firecrawl.

    Recebe o escopo, e nao a fonte: a busca e feita uma vez por escopo e
    repartida entre as fontes que o dividem (ver coletar). 'excluir' sao as
    URLs das proprias listagens, que a busca tambem devolve.
    """
    consulta = f"site:{escopo_busca} after:{inicio.isoformat()} before:{(fim + datetime.timedelta(days=1)).isoformat()}"
    resultado = fc.search(consulta, limit=BUSCA_LIMITE)
    if isinstance(_info, dict):
        custo_b, medido_b = controle_firecrawl.creditos_resposta_firecrawl(
            resultado,
            padrao=CREDITOS_POR_BUSCA,
            operacao="busca",
            limite_busca=BUSCA_LIMITE,
            opcoes={"limit": BUSCA_LIMITE},
        )
        _info["creditos"] = custo_b
        _info["medido"] = medido_b
    ignorar = {str(u).rstrip("/") for u in excluir}
    registros, vistos = [], set()
    for item in getattr(resultado, "web", None) or []:
        url = str(getattr(item, "url", "") or "").strip()
        titulo = str(getattr(item, "title", "") or "").strip()
        descricao = str(getattr(item, "description", "") or getattr(item, "snippet", "") or "").strip()
        if not url or url in vistos or url.rstrip("/") in ignorar:
            continue
        vistos.add(url)
        registros.append({"titulo": titulo, "url": url, "descricao": descricao})
    return registros


def texto_busca(registros):
    linhas = ["## Publicações individuais descobertas por busca complementar"]
    for x in registros:
        linhas.append(f"- Título: {x['titulo']}\n  URL: {x['url']}\n  Descrição: {x['descricao']}")
    return "\n".join(linhas)


def montar_conteudo(bruto, descobertas):
    """
    Junta a pagina coletada e o que a busca complementar achou, dentro de
    MAX_CHARS.

    O bloco da busca entra primeiro e a pagina ocupa o que sobra. Antes era o
    contrario: concatenava e cortava no fim. Como a busca so dispara quando a
    pagina e grande, e a pagina grande ja preenchia MAX_CHARS sozinha, o bloco
    inteiro caia fora justamente nas fontes que mais dependiam dele.

    Devolve (conteudo, caracteres ocupados pela busca, pagina foi cortada).
    """
    if not descobertas:
        return bruto[:MAX_CHARS], 0, len(bruto) > MAX_CHARS

    bloco = texto_busca(descobertas)[:LIMITE_BUSCA_CHARS]
    espaco = MAX_CHARS - len(bloco) - 2
    if espaco <= 0:
        return bloco[:MAX_CHARS], min(len(bloco), MAX_CHARS), True

    return bruto[:espaco] + "\n\n" + bloco, len(bloco), len(bruto) > espaco


def falha_conteudo(conteudo, url=""):
    return coleta_direta.detectar_falha_conteudo(conteudo, url=url)


def pagina_erro(conteudo):
    categoria, motivo = falha_conteudo(conteudo)
    return motivo if categoria == "erro_conteudo_origem" else ""


def _aparar_navegacao_govbr(bruto):
    """Em pagina inteira do gov.br maior que MAX_CHARS, pula o menu inicial quando ha cabecalho principal."""
    if len(bruto) <= MAX_CHARS:
        return bruto
    topo = bruto[:800].lower()
    if "ir para o" not in topo and "ir para a" not in topo:
        return bruto
    cabecalho = re.search(r"\n#\s+[^\n]{4,}", bruto)
    if cabecalho and len(bruto) - cabecalho.start() >= MIN_CHARS:
        return bruto[cabecalho.start() + 1:]
    return bruto


# ---------------------------------------------------------------------------
# Critérios editoriais determinísticos: matriz EXCLUIR / AMBIGUO / MANTER
#
# Atua somente DEPOIS do Filtro 1 (permitidos & sugeridos): nunca acrescenta
# Radar fora da matriz, nunca apaga o item de boletim.json e nunca usa
# palavras jurídicas isoladas como proteção absoluta.
# ---------------------------------------------------------------------------

_MARCADORES_INSTITUCIONAIS_LEGADO = (
    "aviso de pauta",
    "cumpre agenda",
    "inscricoes para o curso",
    "premio anp de inovacao",
    "programa de formacao",
    "masterclass",
    "na midia",
    "campanha nacional para apresentar",
    "debate competitividade",
    "recebe novos tecnicos",
    "novos servidores",
)

# Sinal B: referência contextual (avaliado apenas no TÍTULO).
_SINAIS_CONTEXTUAIS = (
    (
        "evento",
        "Cobertura de evento ou debate institucional sem ato jurídico concreto.",
        re.compile(
            r"\b(?:seminarios?|palestras?|paineis|painel|conferencias?|"
            r"congressos?(?! nacional)|foruns?|forum|encontros?(?! de contas)|"
            r"webinars?|dialogo regional|cerimonia|solenidade|"
            r"debates? internaciona\w*|"
            r"reune (?:profissionais|liderancas|autoridades|especialistas))\b"
        ),
    ),
    (
        "comemoracao",
        "Comemoração ou aniversário institucional sem ato jurídico concreto.",
        re.compile(r"\b(?:completa \d+ anos|aniversario|\d+ anos d[aeo]s? |celebra(?:cao)? )"),
    ),
    (
        "interno",
        "Concurso, seleção ou organização interna do órgão, sem efeito jurídico externo.",
        re.compile(
            r"\b(?:concursos?(?! de credores| material| formal)|bolsistas?|estagiarios?|"
            r"processo seletivo|equipes? de contratacao|"
            r"comissao de etica .{0,30}registra|registra \d+ manifestacoes)\b"
        ),
    ),
    (
        "sistema",
        "Aviso operacional de manutenção ou indisponibilidade de sistema sem impacto explícito em prazos, obrigações ou protocolos.",
        re.compile(
            r"\b(?:instabilidade|indisponibilidade|interrompe|interrupcao|manutencao|"
            r"suspende servicos)\b.{0,60}\b(?:sistemas?|sei|portal|servicos digitais|ava)\b"
            r"|\binstabilidade no\b"
        ),
    ),
)

# Ajuste A: indisponibilidade de sistema com impacto explícito em prazos,
# obrigações ou protocolos é classificada como AMBIGUO (não excluída).
_IMPACTO_SISTEMA = re.compile(
    r"\b(?:prazos?|obrigac(?:ao|oes)|protocolos?|protocoliz\w*|peticionament\w*|"
    r"entregas? de declarac\w*|venciment\w*|suspensao de prazo|prorrog\w* prazo|"
    r"cumprimento de obrigac\w*)\b"
)

# Sinal A: predicado performativo de ato jurídico concreto (verbo de ato +
# objeto jurídico em até 6 palavras). Palavras jurídicas isoladas ("LGPD",
# "Lei 13.709", "decisão do STF") sem verbo performativo não acionam o sinal.
_VERBO_ATO = (
    r"(?:aprova\w*|edit[aou]\w*|public[aou]\w*|institu\w*|alter[aou]\w*|revog\w*|"
    r"regulament\w*|sancion\w*|promulg\w*|assin\w*|abr[ei]\w*|lanc\w*|prorrog\w*|"
    r"decid\w*|julg\w*|conden\w*|determin\w*|aplic\w*|mant\w*|suspend\w*|cass\w*|"
    r"interdit\w*|homolog\w*|autoriz\w*|outorg\w*|conced\w*|entreg\w*|anunci\w*|"
    r"fix\w*|estabelec\w*|veda\w*|cri[aou]\w*)"
)
_OBJETO_ATO = (
    r"(?:normas?|leis?|decretos?|resolu\w+|portarias?|instruc\w+ normativ\w+|"
    r"regras?|regulamentos?|consultas? publicas?|audiencias? publicas?|"
    r"tomada de subsidios|chamamento publico|multas?|sanc\w+|penalidade\w*|"
    r"outorgas?|concess\w+|autorizac\w+|certificados? de indicac\w+ geografic\w+|"
    r"registros? de (?:marca|patente|indicac\w+)|patentes?|prazos?|aliquotas?|"
    r"tarifas?|reajuste|edital de (?:leilao|licitacao)|acordo de leniencia|"
    r"termo de (?:ajustamento|compromisso)|tac)"
)
_OBJETO_INTERNO = re.compile(
    r"\b(?:concurso|banca|bolsista|estagiario|comissoes? (?:interna|de etica)|"
    r"equipes?|servidores|colegiado)\b"
)
_PREDICADO_ATO = re.compile(r"\b" + _VERBO_ATO + r"\b(?:\W+\w+){0,6}?\W+" + _OBJETO_ATO + r"\b")


def _detectar_ato_concreto(titulo, resumo):
    """Retorna o trecho performativo (verbo + objeto jurídico externo) ou ''."""
    for trecho in (titulo, resumo):
        normalizado = " ".join(sem_acento(trecho or "").lower().split())
        for m in _PREDICADO_ATO.finditer(normalizado):
            janela = normalizado[max(0, m.start() - 20): m.end() + 40]
            if not _OBJETO_INTERNO.search(janela):
                return m.group(0)
    return ""


def avaliar_criterio_editorial(item, definicao=None):
    """
    Aplica a matriz EXCLUIR / AMBIGUO / MANTER combinando sinais contextuais
    (B1-B5) e predicado de ato jurídico concreto (Sinal A).

    Regras de segurança:
    - Nenhuma palavra jurídica isolada protege ou exclui sozinha.
    - Casos ambíguos nunca são excluídos (mantêm Radar + alerta_editorial).
    - Itens nunca são removidos de boletim.json.
    """
    titulo_raw = item.get("titulo", "") or ""
    resumo_raw = item.get("resumo", "") or ""
    titulo = " ".join(sem_acento(titulo_raw).lower().split())
    resumo = " ".join(sem_acento(resumo_raw).lower().split())

    # 1. Sinal B5: expediente rotineiro configurado na definição da fonte
    regra_exp = (definicao or {}).get("expediente_rotineiro")
    if regra_exp and titulo:
        if any(titulo.startswith(sem_acento(tipo).lower()) for tipo in regra_exp.get("tipos", [])):
            alvo = resumo or titulo
            ato_extra = any(re.search(p, alvo) for p in regra_exp.get("ato_extra", []))
            for amb in regra_exp.get("ambiguos", []):
                if re.search(amb["padrao"], alvo) and not ato_extra:
                    return {
                        "decisao": "AMBIGUO",
                        "motivo": amb["motivo"],
                        "sinal_contexto": "B5:expediente_ambiguo",
                        "sinal_ato": "",
                    }
            if any(re.search(p, alvo) for p in regra_exp.get("modelos_excluir", [])):
                if ato_extra:
                    return {
                        "decisao": "AMBIGUO",
                        "motivo": "Comunicado com padrão operacional acompanhado de possível ato jurídico: caso ambíguo mantido para revisão humana.",
                        "sinal_contexto": "B5:expediente_rotineiro",
                        "sinal_ato": "ato_extra",
                    }
                return {
                    "decisao": "EXCLUIR",
                    "motivo": regra_exp.get("motivo", "Expediente operacional rotineiro da fonte, sem ato normativo."),
                    "sinal_contexto": "B5:expediente_rotineiro",
                    "sinal_ato": "",
                }
            return {"decisao": "MANTER", "motivo": "", "sinal_contexto": "", "sinal_ato": ""}

    if not titulo:
        return {"decisao": "MANTER", "motivo": "", "sinal_contexto": "", "sinal_ato": ""}

    # 2. Sinais B1-B4 (avaliados apenas no título)
    contextos = []
    motivo_ctx = ""
    for nome_ctx, motivo_padrao, padrao in _SINAIS_CONTEXTUAIS:
        if padrao.search(titulo):
            contextos.append(nome_ctx)
            if not motivo_ctx:
                motivo_ctx = motivo_padrao

    if not contextos:
        legado = next((m for m in _MARCADORES_INSTITUCIONAIS_LEGADO if m in titulo), "")
        if legado:
            contextos.append("institucional")
            motivo_ctx = f"Comunicação institucional sem ato jurídico concreto ({legado})."

    if not contextos:
        return {"decisao": "MANTER", "motivo": "", "sinal_contexto": "", "sinal_ato": ""}

    sinal_ctx = "B:" + ",".join(contextos)

    # Ajuste A: indisponibilidade/manutenção de sistema com impacto explícito
    # em prazos, obrigações ou protocolos é AMBIGUO (nunca excluído).
    if "sistema" in contextos:
        texto_completo = f"{titulo} {resumo}".strip()
        m_imp = _IMPACTO_SISTEMA.search(texto_completo)
        if m_imp:
            return {
                "decisao": "AMBIGUO",
                "motivo": (
                    f"Indisponibilidade ou manutenção de sistema com impacto explícito "
                    f"em prazos, obrigações ou protocolos ('{m_imp.group(0)}'): "
                    "caso ambíguo mantido para revisão humana."
                ),
                "sinal_contexto": sinal_ctx,
                "sinal_ato": m_imp.group(0),
            }

    # Sinal A: predicado performativo de ato jurídico concreto (título ou resumo)
    ato = _detectar_ato_concreto(titulo_raw, resumo_raw)
    if ato:
        return {
            "decisao": "AMBIGUO",
            "motivo": (
                f"Referência contextual no título ({', '.join(contextos)}) acompanhada "
                f"de indício de ato jurídico concreto ('{ato}'): caso ambíguo mantido "
                "para revisão humana."
            ),
            "sinal_contexto": sinal_ctx,
            "sinal_ato": ato,
        }

    return {
        "decisao": "EXCLUIR",
        "motivo": motivo_ctx,
        "sinal_contexto": sinal_ctx,
        "sinal_ato": "",
    }


def exclusao_institucional(item, definicao=None):
    """Retorna o motivo quando o item é EXCLUIR pela matriz editorial, ou ''."""
    resultado = avaliar_criterio_editorial(item, definicao=definicao)
    return resultado["motivo"] if resultado["decisao"] == "EXCLUIR" else ""


def aplicar_exclusao_editorial(item, finais, definicao=None):
    """
    Aplica a matriz EXCLUIR / AMBIGUO / MANTER sobre 'finais' (já filtrado
    pelo Filtro 1). Só pode zerar Radares elegíveis, nunca acrescentar.
    - EXCLUIR: grava 'exclusao_editorial_automatica' e
      'radares_elegiveis_antes_da_exclusao'; retorna [].
    - AMBIGUO: mantém 'finais' intactos e grava 'alerta_editorial'.
    - MANTER: retorna 'finais' sem alterações.
    """
    if item.get("exclusao_editorial_automatica"):
        if finais:
            item["radares_elegiveis_antes_da_exclusao"] = list(finais)
        return []

    resultado = avaliar_criterio_editorial(item, definicao=definicao)
    decisao = resultado["decisao"]
    if decisao == "EXCLUIR":
        item["exclusao_editorial_automatica"] = resultado["motivo"]
        if finais:
            item["radares_elegiveis_antes_da_exclusao"] = list(finais)
        return []
    if decisao == "AMBIGUO":
        item["alerta_editorial"] = resultado["motivo"]
        return finais
    return finais


def excluir_avisos_agricultura(itens):
    """Marca licitações e títulos repetidos da fonte MAPA para auditoria."""
    fonte_alvo = " ".join(sem_acento("Ministério da Agricultura | Notícias").lower().split())
    vistos = set()
    excluidos = []
    for item in itens:
        fonte = " ".join(sem_acento(item.get("fonte", "")).lower().split())
        if fonte != fonte_alvo:
            continue

        titulo = " ".join(sem_acento(item.get("titulo", "")).casefold().split())
        if not titulo:
            continue
        chave = (fonte, titulo)
        if re.search(r"\b(?:preg[aã]o|licita[cç][aã]o)\b", titulo, re.I):
            motivo = "Aviso de licitação ou pregão do Ministério da Agricultura."
        elif chave in vistos:
            motivo = "Título repetido na mesma fonte do Ministério da Agricultura."
        else:
            vistos.add(chave)
            continue

        item["exclusao_editorial_automatica"] = motivo
        excluidos.append(
            {"fonte": item.get("fonte", ""), "titulo": item.get("titulo", ""),
             "url": item.get("url", ""), "motivo": motivo}
        )
    return excluidos


def estado(fonte, hoje):
    if not fonte.get("ativo", True):
        return "inativa"
    if fonte.get("suspenso"):
        try:
            if hoje < datetime.date.fromisoformat(fonte.get("reativar_em", "9999-12-31")):
                return "suspensa"
        except ValueError:
            return "suspensa"
    return "ativa"


def fontes_execucao(inicio, agora, hoje):
    fontes = json.loads(FONTES.read_text(encoding="utf-8"))
    di = inicio.strftime("%d/%m/%Y").replace("/", "%2F")
    df = agora.strftime("%d/%m/%Y").replace("/", "%2F")
    meses = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
    dinamicas = [
        # O Novo Portal da Legislacao (portaldalegislacao.presidencia.gov.br) exibe desafio anti-bot/CAPTCHA;
        # a coleta direta usa a API publica Dados Abertos de Legislacao Federal do Senado (0 creditos Firecrawl).
        {"fonte": "Planalto | Resenha Diaria", "categoria": "Legislação Federal", "url": f"https://portaldalegislacao.presidencia.gov.br/pages/resenha/{hoje.year}-{hoje.month:02d}-{meses[hoje.month-1]}.html", "ativo": True, "coleta": "planalto", "generica": True},
        {"fonte": "Banco Central | Normas", "categoria": "Financeiro e Mercado de Capitais", "url": f"https://www.bcb.gov.br/estabilidadefinanceira/buscanormas?dataInicioBusca={di}&dataFimBusca={df}&tipoDocumento=Todos", "ativo": True, "coleta": "api_bcb",
         "radar_predominante": {"radar": "mercado-capitais-fundos", "base": "74 de 74 publicações classificadas de 13/07 a 29/09/2026"},
         # Atos internos (inquerito, pessoal, organizacao) nao recebem Radar sugerido sem IA.
         "sem_sugestao": {
             "motivo": "ato interno do Banco Central (comissão de inquérito, pessoal ou organização interna)",
             "tipos": ["Ato de Diretor", "Ato do Presidente"],
             "assuntos": [r"inquerito", r"sindicancia", r"processo administrativo disciplinar", r"servidor(a|es|as)?",
                          r"lotacao", r"funcao comissionada", r"substitut[oa]s?", r"ferias", r"delega(cao de)? competencia",
                          r"regimento interno", r"estrutura organizacional", r"componente organizacional", r"departamento"],
         },
         # Sinal B5 (lista fechada): comunicados de mesa e expediente rotineiro
         # do BCB (swap, cambio conjugado, compromissadas Ofpub, TBF/TR, UPC,
         # certificados RSFN) ficam sem Radar. Aprovacoes individuais de
         # dirigentes (ex.: 46.416 e 46.402) sao tratadas como AMBIGUO (mantidas
         # com alerta_editorial). IN, Resolucao e Circular nunca entram aqui.
         "expediente_rotineiro": {
             "motivo": "Comunicado operacional rotineiro do Banco Central (mesa de câmbio/swap, operações compromissadas, taxas diárias ou certificados digitais), sem ato normativo.",
             "tipos": ["Comunicado"],
             "modelos_excluir": [
                 r"^(?:divulga|comunica)\b.{0,40}\b(?:"
                 r"(?:resultado|realizacao) de leil(?:ao|oes) de swap|"
                 r"leil(?:ao|oes) de swap cambial|"
                 r"condicoes de oferta publica para a realizacao de operac(?:ao|oes) (?:de swap|compromissadas)|"
                 r"leil(?:ao|oes) de venda conjugad\w+ com leil(?:ao|oes) de compra|"
                 r"taxas basicas financeiras|"
                 r"valor da unidade padrao de capital|"
                 r"ativacao dos certificados digitais)",
             ],
             "ambiguos": [
                 {
                     "padrao": r"^(?:divulga|comunica)\b.{0,40}\bnome(?:s)? aprovados? de pessoas eleitas",
                     "motivo": "Aprovação individual de dirigente em Comunicado do Banco Central: caso ambíguo mantido para revisão humana.",
                 },
             ],
             "ato_extra": [
                 r"\b(?:altera|institui|revoga|disp(?:oe|or)|regulamenta|estabelece|controle|taxa legal|consulta publica|audiencia publica)\b",
             ],
         }},
        # A propria busca da CCEE ja filtra a janela; os resultados sao os links "/-/".
        {"fonte": "CCEE | Noticias", "categoria": "Energia e Recursos", "url": f"https://www.ccee.org.br/busca-ccee?q=&dtIni={di}&dtFim={df}&structure=ccee-noticias&ordenacao=Mais%20recentes", "ativo": True, "coleta": "html", "padrao_link": "/-/"},
    ]
    return dinamicas + fontes


def _caminho(url):
    p = urlparse(url)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return host + p.path.rstrip("/").lower()


def repartir_busca(achados, fontes):
    """
    Reparte o resultado de uma busca entre as fontes que dividem o escopo.

    Cada publicacao vai para a fonte cujo endereco e o prefixo mais longo do
    endereco dela: uma consulta publica da ANP cai em "ANP | Consultas e
    Audiencias Publicas", e nao nas quatro fontes da ANP ao mesmo tempo. O
    que nao casa com nenhuma fica com a primeira, na ordem do fontes.json.

    Devolve uma lista por fonte, na ordem de 'fontes'.
    """
    caminhos = [_caminho(f["url"]) for f in fontes]
    partes = [[] for _ in fontes]
    for achado in achados:
        alvo = _caminho(achado["url"])
        destino, maior = 0, -1
        for posicao, caminho in enumerate(caminhos):
            if (alvo == caminho or alvo.startswith(caminho + "/")) and len(caminho) > maior:
                destino, maior = posicao, len(caminho)
        partes[destino].append(achado)
    return partes


def coletar(fc, ativas, inicio, hoje, pausa=PAUSA_FIRECRAWL, cliente=None, historico=None, coletor=None, edicao_dou=None, controlador=None, contexto_email=None, contexto_planalto=None, contexto_receita=None):
    """
    Coleta as fontes, cada uma pelo metodo que o fontes.json declara.

    Fonte com coleta gratuita (download direto ou API, ver coleta_direta.py)
    traz as publicacoes ja separadas, com titulo, data, link e descricao. Se o
    metodo falhar, a fonte cai para o Firecrawl naquele dia (quando autorizado
    pelo ControladorFirecrawl) e o motivo fica registrado. Conta como falha
    tambem a fonte que listou zero publicacoes quando na execucao anterior
    listava alguma ('historico'), exceto fontes de e-mail ou buscas filtradas
    com ausencia legitima comprovada ('vazio_legitimo').

    A busca complementar so roda nas fontes com "busca": true, e uma vez por
    escopo, repartida entre as fontes que o dividem (quando nao dispensada pela
    integridade da coleta direta). O que a busca acha nunca vai para fonte com
    pagina de erro; se nenhuma do escopo veio de pe, a busca nem e feita, e o
    motivo fica em 'buscas'.

    As secoes do DOU ("coleta": "dou") vem depois das outras, todas de uma
    vez: o teto de atos abertos vale para a soma delas (coletar_dou).

    Devolve (material, buscas). 'material' e uma entrada por fonte: e o que
    montar_dossier transforma no dossier do Gemini e o que salvar_dossier
    guarda em disco.
    """
    cliente = cliente or coleta_direta.novo_cliente()
    historico = historico or {}
    coletor = coletor or coleta_direta.coletar
    ultimo_firecrawl = [None]

    def esperar_firecrawl():
        if ultimo_firecrawl[0] is not None:
            falta = pausa - (time.monotonic() - ultimo_firecrawl[0])
            if falta > 0:
                time.sleep(falta)
        ultimo_firecrawl[0] = time.monotonic()

    def _sincronizar_orcamento_se_necessario():
        if controlador is None or fc is None:
            return
        fn = getattr(fc, "get_credit_usage", None)
        if not callable(fn):
            return
        try:
            controlador.sincronizar_saldo_api(coleta_dou.saldo_firecrawl(fc))
        except Exception:
            pass

    material = []
    for indice, fonte in enumerate(ativas, 1):
        nome = fonte["fonte"]
        metodo = fonte.get("coleta", "firecrawl")
        print(f"[{indice}/{len(ativas)}] {nome} ({metodo})")
        if metodo == "dou":
            continue
        registro = {
            "fonte": nome, "categoria": fonte["categoria"], "url": fonte["url"],
            "tipo_coleta": fonte.get("tipo_coleta", "pagina"),
            "pagina_inteira": bool(fonte.get("pagina_inteira")),
            "metodo": metodo, "metodo_usado": "", "queda_firecrawl": False, "motivo_queda": "",
            "creditos_firecrawl": 0, "creditos_firecrawl_coleta": 0,
            "creditos_firecrawl_reais": 0, "creditos_firecrawl_estimados": 0,
            "requisicoes_diretas": 0, "estruturado": False,
            "publicacoes": [], "publicacoes_listadas": None,
            "status": "ok", "erro": "", "pagina": "", "chars_pagina": 0,
            "busca_pedida": bool(fonte.get("busca")), "busca_executada": False, "descobertas": [],
        }
        if metodo != "firecrawl":
            url_fallback = ""
            pular_firecrawl = False
            try:
                if metodo == "email" and contexto_email is not None and coletor is coleta_direta.coletar:
                    resultado = coletor(cliente, fonte, inicio, hoje, contexto_email=contexto_email)
                elif metodo == "planalto" and contexto_planalto is not None and coletor is coleta_direta.coletar:
                    resultado = coletor(cliente, fonte, inicio, hoje, contexto_planalto=contexto_planalto)
                elif metodo == "receita" and contexto_receita is not None and coletor is coleta_direta.coletar:
                    resultado = coletor(cliente, fonte, inicio, hoje, contexto_receita=contexto_receita)
                else:
                    resultado = coletor(cliente, fonte, inicio, hoje)
                registro["requisicoes_diretas"] = resultado.get("requisicoes", 0)
                registro["paginacao_incompleta"] = bool(resultado.get("paginacao_incompleta"))
                if resultado.get("resumo_newsletters") is not None:
                    registro["resumo_newsletters"] = resultado["resumo_newsletters"]
                anterior = historico.get(nome)
                if resultado.get("vazio_legitimo"):
                    registro.update(
                        aviso_coleta=resultado.get("aviso") or "Ausência de publicações confirmada pela busca filtrada da fonte.",
                        estruturado=True,
                        metodo_usado=metodo,
                        publicacoes=[],
                        publicacoes_listadas=0,
                        pagina=resultado["texto"],
                        chars_pagina=len(resultado["texto"]),
                        excluidas_por_orgao={},
                    )
                else:
                    if metodo not in ("email", "mme_consultas") and resultado["listadas"] == 0 and anterior != 0:
                        raise coleta_direta.FalhaColeta(
                            "zero publicações listadas" + (f" (na execução anterior: {anterior})" if anterior else " e sem histórico da fonte")
                        )
                    if resultado.get("aviso"):
                        print(f"::warning title=Coleta de {nome}::{resultado['aviso']}")
                    excluidas = resultado.get("excluidas_por_orgao") or {}
                    if excluidas:
                        print(f"  {sum(excluidas.values())} ato(s) excluído(s) pelo filtro de órgãos: " + ", ".join(f"{o} {n}" for o, n in excluidas.items()))
                    registro.update(
                        aviso_coleta=resultado.get("aviso", ""), estruturado=True, metodo_usado=metodo, publicacoes=resultado["publicacoes"],
                        publicacoes_listadas=resultado["listadas"], pagina=resultado["texto"],
                        chars_pagina=len(resultado["texto"]), excluidas_por_orgao=excluidas,
                    )
            except Exception as erro:
                motivo = erro_resumo(erro, 240)
                url_fallback = getattr(erro, "url_fallback", "") or ""
                pular_firecrawl = bool(getattr(erro, "pular_firecrawl", False))
                tipo_erro = getattr(erro, "tipo", "erro")
                if pular_firecrawl:
                    registro.update(status=tipo_erro or "erro_conteudo_origem", erro=motivo, aviso_coleta=motivo, metodo_usado=metodo)
                    print(f"::warning title=Coleta de {nome}::{motivo}")
                elif metodo in ("email", "mme_consultas", "rss", "wordpress_rss"):
                    registro.update(status="erro", erro=motivo, aviso_coleta=motivo, metodo_usado=metodo)
                    print(f"::warning title=Coleta de {nome}::{motivo}")
                else:
                    registro.update(queda_firecrawl=True, motivo_queda=motivo)
                    print(f"::warning title=Queda para o Firecrawl::{nome}: {motivo}")
        else:
            url_fallback = ""
            pular_firecrawl = False
            if nome == "Destaques do D.O.U." and all(coleta_dou.credenciais_inlabs()):
                dia_dou = edicao_dou or hoje
                if dia_dou.weekday() >= 5:
                    registro.update(
                        estruturado=True, metodo_usado="inlabs", publicacoes=[], publicacoes_listadas=0,
                        aviso_coleta="Sem edição regular do DOU no fim de semana.",
                    )
                else:
                    try:
                        res_dest = coleta_dou.coletar_destaques_inlabs(dia_dou)
                        if res_dest["publicacoes"]:
                            registro.update(
                                estruturado=True, metodo_usado="inlabs",
                                publicacoes=res_dest["publicacoes"],
                                publicacoes_listadas=res_dest["listadas"],
                                pagina=res_dest["texto"],
                                chars_pagina=len(res_dest["texto"]),
                            )
                    except Exception as erro:
                        registro.update(queda_firecrawl=True, motivo_queda=erro_resumo(erro, 240))
                        print(f"::warning title=Queda do INLABS para Firecrawl::{nome}: {registro['motivo_queda']}")

        if registro["estruturado"] and controlador is not None:
            pubs = registro.get("publicacoes") or []
            metadados_incompletos = (
                len(pubs) >= 3
                and sum(1 for p in pubs if not p.get("data") or not p.get("url")) >= len(pubs) / 2
                and fonte.get("tipo_coleta") != "indice_documentos"
            )
            if registro.get("paginacao_incompleta") or metadados_incompletos:
                motivo_comp = "paginacao_incompleta" if registro.get("paginacao_incompleta") else "metadados_incompletos"
                host_comp = urlparse(fonte["url"]).netloc.lower()
                permitido_comp, _ = controlador.autorizar_coleta(
                    fonte,
                    motivo_gatilho=motivo_comp,
                    custo=1,
                    host=host_comp,
                    eh_fallback=True,
                )
                if permitido_comp:
                    opcoes_comp = {"formats": ["markdown"], "only_main_content": not fonte.get("pagina_inteira")}
                    esperar_firecrawl()
                    try:
                        res_comp = scrape_retry(fc, fonte["url"], not fonte.get("pagina_inteira"))
                        custo_comp, medido_comp = controle_firecrawl.creditos_resposta_firecrawl(
                            res_comp, padrao=1, operacao="complemento", opcoes=opcoes_comp
                        )
                        bruto_comp = res_comp.markdown or ""
                        if fonte.get("pagina_inteira"):
                            bruto_comp = _aparar_navegacao_govbr(bruto_comp)
                        registro["complemento_firecrawl"] = True
                        cat_comp, _ = falha_conteudo(bruto_comp[:MAX_CHARS], url=fonte["url"])
                        if not cat_comp and len(bruto_comp) >= MIN_CHARS:
                            registro["complemento_firecrawl_texto"] = bruto_comp[:LIMITE_BUSCA_CHARS]
                            registro["pagina"] = (
                                (registro["pagina"] + "\n\n## Complemento Firecrawl\n" + bruto_comp).strip()
                                if registro["pagina"] else bruto_comp
                            )
                            registro["chars_pagina"] = len(registro["pagina"])
                        registro["creditos_firecrawl"] += custo_comp
                        registro["creditos_firecrawl_coleta"] += custo_comp
                        if medido_comp:
                            registro["creditos_firecrawl_reais"] += custo_comp
                        elif custo_comp:
                            registro["creditos_firecrawl_estimados"] += custo_comp
                        controlador.registrar_uso(
                            nome, "complemento", custo_comp, sucesso=(not cat_comp), status="ok" if not cat_comp else cat_comp,
                            url=fonte["url"], host=host_comp, eh_fallback=True, creditos_medidos=medido_comp,
                        )
                    except Exception as erro_comp:
                        custo_comp, medido_comp, classif_comp = controle_firecrawl.creditos_erro_firecrawl(
                            erro_comp, operacao="complemento", padrao=1, opcoes=opcoes_comp
                        )
                        if custo_comp:
                            registro["complemento_firecrawl"] = True
                        registro["creditos_firecrawl"] += custo_comp
                        registro["creditos_firecrawl_coleta"] += custo_comp
                        if medido_comp:
                            registro["creditos_firecrawl_reais"] += custo_comp
                        elif custo_comp:
                            registro["creditos_firecrawl_estimados"] += custo_comp
                        controlador.registrar_uso(
                            nome, "complemento", custo_comp, sucesso=False, status="erro",
                            erro=str(erro_comp), url=fonte["url"], host=host_comp, eh_fallback=True,
                            creditos_medidos=medido_comp, classificacao=classif_comp,
                        )

        if not registro["estruturado"] and not pular_firecrawl and metodo not in ("email", "mme_consultas", "rss", "wordpress_rss"):
            url_coleta = url_fallback or fonte["url"]
            eh_fallback = bool(registro["queda_firecrawl"])
            host_coleta = urlparse(url_coleta).netloc.lower()
            if controlador is not None:
                permitido, motivo_fc = controlador.autorizar_coleta(
                    fonte,
                    motivo_gatilho=registro["motivo_queda"] or "coleta_primaria_firecrawl",
                    custo=1,
                    host=host_coleta,
                    eh_fallback=eh_fallback,
                )
                if not permitido:
                    registro["metodo_usado"] = "firecrawl_bloqueado"
                    registro["creditos_firecrawl"] = 0
                    registro["creditos_firecrawl_coleta"] = 0
                    registro["firecrawl_bloqueado_motivo"] = motivo_fc
                    registro["status"] = "erro"
                    registro["erro"] = (
                        f"Firecrawl não acionado ({motivo_fc})"
                        + (f": {registro['motivo_queda']}" if registro["motivo_queda"] else "")
                    )
                    print(f"::warning title=Firecrawl bloqueado ({nome})::{motivo_fc}")
                    material.append(registro)
                    continue

            op_fc = "fallback" if eh_fallback else "coleta"
            opcoes_fc = {"formats": ["markdown"], "only_main_content": not fonte.get("pagina_inteira")}
            registro["metodo_usado"] = "firecrawl"
            registro["creditos_firecrawl"] = 0
            if url_coleta != fonte["url"]:
                registro["url_coletada"] = url_coleta
            esperar_firecrawl()
            try:
                resultado = scrape_retry(fc, url_coleta, not fonte.get("pagina_inteira"))
                custo_fc, medido_fc = controle_firecrawl.creditos_resposta_firecrawl(
                    resultado, padrao=1, operacao=op_fc, opcoes=opcoes_fc
                )
                registro["creditos_firecrawl"] = custo_fc
                registro["creditos_firecrawl_coleta"] = custo_fc
                if medido_fc:
                    registro["creditos_firecrawl_reais"] += custo_fc
                elif custo_fc:
                    registro["creditos_firecrawl_estimados"] += custo_fc
                bruto = resultado.markdown or ""
                if fonte.get("pagina_inteira"):
                    bruto = _aparar_navegacao_govbr(bruto)
                registro.update(pagina=bruto, chars_pagina=len(bruto))
                categoria, motivo_conteudo = falha_conteudo(bruto[:MAX_CHARS], url=url_coleta)
                if categoria:
                    registro.update(status=categoria, erro=motivo_conteudo)
                if controlador is not None:
                    controlador.registrar_uso(
                        nome,
                        op_fc,
                        custo_fc,
                        sucesso=(not categoria),
                        status=registro["status"],
                        erro=registro["erro"],
                        url=url_coleta,
                        host=host_coleta,
                        eh_fallback=eh_fallback,
                        creditos_medidos=medido_fc,
                    )
            except Exception as erro:
                custo_erro, medido_erro, classif_erro = controle_firecrawl.creditos_erro_firecrawl(
                    erro, operacao=op_fc, padrao=1, opcoes=opcoes_fc
                )
                registro["creditos_firecrawl"] = custo_erro
                registro["creditos_firecrawl_coleta"] = custo_erro
                if medido_erro:
                    registro["creditos_firecrawl_reais"] += custo_erro
                elif custo_erro:
                    registro["creditos_firecrawl_estimados"] += custo_erro
                if classif_erro == "bloqueado_antes_da_api":
                    registro["metodo_usado"] = "firecrawl_bloqueado"
                    registro["firecrawl_bloqueado_motivo"] = erro_resumo(erro, 120)
                registro.update(status="erro", erro=erro_resumo(erro, 300))
                if controlador is not None:
                    controlador.registrar_uso(
                        nome,
                        op_fc,
                        custo_erro,
                        sucesso=False,
                        status="erro",
                        erro=str(erro),
                        url=url_coleta,
                        host=host_coleta,
                        eh_fallback=eh_fallback,
                        creditos_medidos=medido_erro,
                        classificacao=classif_erro,
                    )
        material.append(registro)

    _sincronizar_orcamento_se_necessario()
    dou = [f for f in ativas if f.get("coleta") == "dou"]
    if dou:
        material.extend(coletar_dou(fc, dou, edicao_dou or hoje, esperar_firecrawl, controlador=controlador))

    grupos = {}
    for registro in material:
        if registro["busca_pedida"]:
            grupos.setdefault(escopo(registro["url"]), []).append(registro)

    if grupos:
        _sincronizar_orcamento_se_necessario()
    buscas = []
    for alvo, grupo in grupos.items():
        nomes = [r["fonte"] for r in grupo]
        de_pe = [r for r in grupo if r["status"] in ("ok", "conteudo_nao_extraido")]
        busca = {"escopo": alvo, "fontes": nomes, "executada": False, "resultados": 0, "erro": ""}
        buscas.append(busca)
        for registro in grupo:
            registro["escopo_busca"] = alvo
            registro["busca_compartilhada_com"] = [n for n in nomes if n != registro["fonte"]]
        if not de_pe:
            busca["erro"] = "Busca não executada: a página de todas as fontes deste escopo falhou."
            continue
        if controlador is not None:
            permitido_busca, motivo_busca = controlador.autorizar_busca(alvo, de_pe, custo=CREDITOS_POR_BUSCA)
            if not permitido_busca:
                busca["motivo_dispensa"] = motivo_busca
                busca["erro"] = f"Busca dispensada: {motivo_busca}"
                continue
        esperar_firecrawl()
        info_busca = {}
        try:
            achados = busca_complementar(fc, alvo, inicio, hoje, excluir=[r["url"] for r in grupo], _info=info_busca)
        except Exception as erro:
            custo_busca, medido_busca, classif_busca = controle_firecrawl.creditos_erro_firecrawl(
                erro,
                operacao="busca",
                padrao=CREDITOS_POR_BUSCA,
                limite_busca=BUSCA_LIMITE,
                opcoes={"limit": BUSCA_LIMITE},
            )
            if classif_busca == "erro_cota_api":
                busca["erro_cota"] = True
            if custo_busca == 0:
                busca["sem_cobranca"] = True
            if classif_busca == "bloqueado_antes_da_api":
                busca["bloqueado_pre_api"] = True
            busca["creditos_firecrawl"] = custo_busca
            busca["creditos_medidos"] = medido_busca
            de_pe[0]["creditos_firecrawl"] += custo_busca
            if medido_busca:
                de_pe[0]["creditos_firecrawl_reais"] += custo_busca
            elif custo_busca:
                de_pe[0]["creditos_firecrawl_estimados"] += custo_busca
            if controlador is not None:
                controlador.registrar_uso(
                    de_pe[0]["fonte"],
                    "busca",
                    custo_busca,
                    sucesso=False,
                    status="erro",
                    erro=str(erro),
                    url=alvo,
                    creditos_medidos=medido_busca,
                    classificacao=classif_busca,
                )
            busca["erro"] = "Busca complementar falhou: " + erro_resumo(erro, 180)
            print(busca["erro"])
            continue
        custo_busca = info_busca.get("creditos", CREDITOS_POR_BUSCA)
        medido_busca = bool(info_busca.get("medido"))
        de_pe[0]["creditos_firecrawl"] += custo_busca
        if medido_busca:
            de_pe[0]["creditos_firecrawl_reais"] += custo_busca
        elif custo_busca:
            de_pe[0]["creditos_firecrawl_estimados"] += custo_busca
        if controlador is not None:
            controlador.registrar_uso(
                de_pe[0]["fonte"], "busca", custo_busca, sucesso=True, status="ok", url=alvo, creditos_medidos=medido_busca
            )
        busca.update(executada=True, resultados=len(achados), creditos_firecrawl=custo_busca, creditos_medidos=medido_busca)
        for registro, parte in zip(de_pe, repartir_busca(achados, de_pe)):
            registro.update(descobertas=parte, busca_executada=True)
        if len(grupo) > 1:
            print(f"Busca em {alvo}: {len(achados)} resultado(s) repartido(s) entre {len(grupo)} fontes.")
    return material, buscas


def texto_dos_atos(atos):
    """Os atos do DOU que passaram no filtro, legiveis no dossier guardado."""
    linhas = []
    for ato in atos:
        aberto = "aberto" if ato.get("aberto") else f"não aberto ({ato.get('nao_aberto', '')})"
        grupo = ato.get("grupo") or {}
        no_grupo = f" | {grupo['tipo']} {grupo['id']} ({grupo['tamanho']} atos)" if grupo.get("tipo") in ("lote", "serie") else ""
        linhas.append(
            f"- {ato['titulo']}\n  Órgão: {ato['orgao']}\n  Tipo: {ato['tipo']} | Página {ato['pagina']} | {aberto}{no_grupo}\n"
            f"  Radares: {', '.join(ato['radares'])} ({'; '.join(ato.get('regras', {}).values())})\n  URL: {ato['url']}\n"
            f"  Resumo: {ato.get('resumo', '')}\n  Trecho: {ato.get('trecho', '')}"
        )
    return "\n".join(linhas)


def coletar_dou(fc, fontes, edicao, esperar, controlador=None):
    """
    As secoes do DOU da edicao de 'edicao', pela leitura do jornal
    (coleta_dou.py). Uma entrada de 'material' por secao, como as outras
    fontes, marcada com "dou": os atos ja chegam com os Radares do filtro por
    orgao e nao vao ao Gemini. Secao que falha fica com erro registrado.
    """
    registros = {}
    for fonte in fontes:
        registros[fonte["secao"]] = {
            "fonte": fonte["fonte"], "categoria": fonte["categoria"], "url": fonte["url"], "tipo_coleta": "dou",
            "pagina_inteira": False, "metodo": "dou", "metodo_usado": "dou", "queda_firecrawl": False, "motivo_queda": "",
            "creditos_firecrawl": 0, "requisicoes_diretas": 0, "estruturado": True, "dou": True, "dou_edicao": edicao.isoformat(),
            "publicacoes": [], "publicacoes_listadas": 0, "status": "ok", "erro": "", "pagina": "", "chars_pagina": 0,
            "busca_pedida": False, "busca_executada": False, "descobertas": [],
        }
    if edicao.weekday() >= 5:
        for registro in registros.values():
            registro["aviso_coleta"] = "Sem edição regular do DOU no fim de semana."
        print(f"DOU: {edicao:%d/%m/%Y} é fim de semana, sem edição regular; nada coletado.")
        return list(registros.values())
    print(f"DOU de {edicao:%d/%m/%Y}: " + ", ".join(registros))
    try:
        resultado = coleta_dou.coletar(fc, list(registros), edicao, esperar=esperar, controlador_firecrawl=controlador)
    except Exception as erro:  # dou.json ilegivel, por exemplo: as secoes ficam com erro
        for registro in registros.values():
            registro.update(status="erro", erro="Coleta do DOU falhou: " + erro_resumo(erro, 240))
        print(f"::warning title=DOU::{erro_resumo(erro, 240)}")
        return list(registros.values())
    for secao, registro in registros.items():
        parte = resultado["secoes"][secao]
        registro.update(
            publicacoes=parte["atos"], publicacoes_listadas=parte["listados"], creditos_firecrawl=parte["creditos"],
            dou_abertos=parte["abertos"], dou_limite_atos_abertos=resultado["limite_atos_abertos"], dou_excluidos=parte.get("excluidos") or {},
            pagina=texto_dos_atos(parte["atos"]),
        )
        registro["chars_pagina"] = len(registro["pagina"])
        if parte["erro"]:
            registro.update(status="erro", erro="Leitura do jornal do DOU falhou: " + parte["erro"])
            print(f"::warning title=DOU::{registro['fonte']}: {parte['erro']}")
        elif parte.get("aviso"):
            registro["aviso_coleta"] = parte["aviso"]
            print(f"::warning title=DOU::{registro['fonte']}: {parte['aviso']}")
        excluidos = sum((parte.get("excluidos") or {}).values())
        print(f"  {registro['fonte']}: {parte['listados']} ato(s) na edição, {excluidos} excluído(s) antes do filtro, "
              f"{parte['selecionados']} no filtro, {parte['abertos']} aberto(s), {parte['creditos']} crédito(s)")
    return list(registros.values())


def itens_do_dou(material):
    """Os itens do boletim.json para os atos do DOU, com os Radares do filtro por orgao."""
    return [item for registro in material if registro.get("dou") for item in coleta_dou.itens(registro.get("publicacoes") or [], registro["fonte"])]


def creditos_da_execucao(creditos, saldo, saldo_inicial=None, resumo_controle=None):
    """Os creditos do Firecrawl desta execucao, coleta e DOU separados, e o saldo informado pela API."""
    dou = creditos.get("dou", 0)
    saida = {"coleta": creditos["total"] - dou, "dou": dou, "total": creditos["total"], **saldo}
    if (
        isinstance(saldo_inicial, dict)
        and isinstance(saldo_inicial.get("saldo_restante"), int)
        and not isinstance(saldo_inicial.get("saldo_restante"), bool)
        and isinstance(saldo.get("saldo_restante"), int)
        and not isinstance(saldo.get("saldo_restante"), bool)
    ):
        saida["consumo_real_api"] = max(0, int(saldo_inicial["saldo_restante"]) - int(saldo["saldo_restante"]))
    if isinstance(resumo_controle, dict):
        saida["creditos_reais_medidos"] = resumo_controle.get("creditos_medidos_resposta", 0)
        saida["creditos_estimados_nao_medidos"] = resumo_controle.get("creditos_estimados_nao_medidos", 0)
        saida["chamadas_bloqueadas_pre_api"] = resumo_controle.get("chamadas_bloqueadas_pre_api", 0)
        saida["chamadas_erro_api_sem_cobranca"] = resumo_controle.get("chamadas_erro_api_sem_cobranca", 0)
        if saida.get("consumo_real_api") is None and resumo_controle.get("consumo_real_api") is not None:
            saida["consumo_real_api"] = resumo_controle["consumo_real_api"]
    return saida


def resumo_dou(material):
    """O que o DOU custou e trouxe, para o log."""
    secoes = [m for m in material if m.get("dou")]
    if not secoes:
        return {}
    atos = [a for m in secoes for a in m.get("publicacoes") or []]
    contagens = coleta_dou.resumo_para_o_log(atos)
    return {
        "edicao": secoes[0].get("dou_edicao", ""),
        "creditos_firecrawl": sum(m.get("creditos_firecrawl", 0) for m in secoes),
        "limite_atos_abertos": secoes[0].get("dou_limite_atos_abertos"),
        "atos_abertos": sum(1 for a in atos if a.get("aberto")),
        "atos_nao_abertos": sum(1 for a in atos if not a.get("aberto")),
        "por_secao": {m["fonte"]: {"status": m["status"], "erro": m.get("erro", ""), "aviso": m.get("aviso_coleta", ""),
                                   "atos_na_edicao": m.get("publicacoes_listadas", 0), "excluidos_antes_do_filtro": m.get("dou_excluidos") or {},
                                   "no_filtro": len(m.get("publicacoes") or []),
                                   "abertos": m.get("dou_abertos", 0), "creditos_firecrawl": m.get("creditos_firecrawl", 0)} for m in secoes},
        **contagens,
    }


def _bloco_publicacao_estruturada(p):
    data = f"{p['data']} {p.get('hora', '')}".strip() if p.get("data") else "não informada na listagem"
    return f"- Título: {p['titulo']}\n  Data: {data}\n  URL: {p['url']}\n  Descrição: {p.get('descricao', '')}"


def texto_estruturado(publicacoes):
    """As publicacoes de uma fonte coletada sem Firecrawl, no formato do dossier."""
    cabecalho = "## Publicações coletadas direto da fonte (título, data, link e descrição informados por ela)"
    return "\n".join([cabecalho] + [_bloco_publicacao_estruturada(p) for p in publicacoes])


def fatiar_publicacoes_estruturadas(publicacoes, limite_chars=MAX_CHARS):
    """
    Divide publicacoes estruturadas em fatias completas (sem cortar nenhum item
    ao meio) quando o total excede 'limite_chars'.
    """
    if not publicacoes:
        return []
    cabecalho = "## Publicações coletadas direto da fonte (título, data, link e descrição informados por ela)"
    fatias, atual, tamanho_atual = [], [], len(cabecalho)
    for pub in publicacoes:
        bloco = _bloco_publicacao_estruturada(pub)
        custo = 1 + len(bloco)
        if atual and tamanho_atual + custo > limite_chars:
            fatias.append(atual)
            atual = [pub]
            tamanho_atual = len(cabecalho) + custo
        else:
            atual.append(pub)
            tamanho_atual += custo
    if atual:
        fatias.append(atual)
    return fatias


def montar_dossier(material):
    """
    O dossier que vai ao Gemini, a partir do que a coleta trouxe.

    Serve a coleta e o reprocessamento: o dossier de uma execucao pode ser
    refeito do que ficou guardado em disco, sem chamar o Firecrawl.

    Devolve (dossier, processadas).
    """
    dossier, processadas = [], []
    for registro in material:
        nome = registro["fonte"]
        base = {"fonte": nome, "categoria": registro["categoria"], "url": registro["url"]}
        descobertas = registro.get("descobertas") or []
        origem = {k: registro.get(k) for k in ("metodo", "metodo_usado", "queda_firecrawl", "motivo_queda", "creditos_firecrawl", "requisicoes_diretas") if k in registro}
        if registro.get("dou"):
            # O DOU chega com os Radares do filtro por orgao e nao vai ao Gemini.
            if registro["status"] != "ok":
                processadas.append(dict({"fonte": nome, "status": "erro", "erro": registro["erro"]}, **origem))
                continue
            atos = registro.get("publicacoes") or []
            processada = dict({"fonte": nome, "status": "ok", "tamanho_chars": 0, "publicacoes_listadas": registro.get("publicacoes_listadas"),
                               "publicacoes_localizadas": len(atos), "dou_atos_abertos": sum(1 for a in atos if a.get("aberto"))}, **origem)
            if not atos:
                processada["sem_publicacao_na_janela"] = True
                processada["motivo_sem_publicacao"] = registro.get("aviso_coleta") or (
                    f"A edição do DOU trouxe {registro.get('publicacoes_listadas', 0)} ato(s); nenhum passou no filtro de palavras-chave e órgãos.")
            processadas.append(processada)
            continue
        if registro["status"] == "erro":
            dossier.append(dict(base, conteudo="", erro_tecnico=registro["erro"]))
            processadas.append(dict({"fonte": nome, "status": "erro", "erro": registro["erro"]}, **origem))
            continue
        if registro["status"] == "erro_conteudo_origem":
            dossier.append(dict(base, conteudo="", erro_tecnico=registro["erro"]))
            processadas.append(dict({"fonte": nome, "status": "erro_conteudo_origem", "tamanho_chars": registro.get("chars_pagina", 0), "erro": registro["erro"]}, **origem))
            continue
        if registro["status"] == "conteudo_nao_extraido":
            if not descobertas:
                processadas.append(dict({"fonte": nome, "status": "conteudo_nao_extraido", "tamanho_chars": registro.get("chars_pagina", 0), "erro": registro["erro"]}, **origem))
                continue
            conteudo, chars_busca, truncado = montar_conteudo("", descobertas)
            dossier.append(dict(base, tipo_coleta=registro.get("tipo_coleta", "pagina"), publicacoes_localizadas=len(descobertas), conteudo=conteudo))
            processada = {**origem, "fonte": nome, "status": "ok", "tamanho_chars": len(conteudo), "publicacoes_localizadas": len(descobertas), "busca_complementar_executada": registro.get("busca_executada", False), "chars_busca_complementar": chars_busca, "conteudo_truncado": truncado, "pagina_inteira": registro.get("pagina_inteira", False), "conteudo_da_busca_complementar": True}
            if registro.get("escopo_busca"):
                processada["escopo_busca"] = registro["escopo_busca"]
            if registro.get("busca_compartilhada_com"):
                processada["busca_compartilhada_com"] = registro["busca_compartilhada_com"]
            processadas.append(processada)
            continue
        if registro.get("estruturado"):
            publicacoes = registro.get("publicacoes") or []
            enviar = [p for p in publicacoes if p.get("enviar")]
            complemento_txt = (registro.get("complemento_firecrawl_texto") or "").strip()
            contagem = {"publicacoes_listadas": registro.get("publicacoes_listadas"), "publicacoes_na_janela": sum(1 for p in publicacoes if p.get("na_janela")), "publicacoes_enviadas": len(enviar)}
            if registro.get("aviso_coleta"):
                contagem["aviso_coleta"] = registro["aviso_coleta"]
            if registro.get("excluidas_por_orgao"):
                # Os atos continuam no dossier guardado, com 'enviar' falso e o motivo.
                contagem["excluidas_pelo_filtro_de_orgao"] = sum(registro["excluidas_por_orgao"].values())
                contagem["orgaos_excluidos"] = registro["excluidas_por_orgao"]
            if registro.get("resumo_newsletters") is not None:
                contagem["resumo_newsletters"] = registro["resumo_newsletters"]
            if not enviar and not descobertas and not complemento_txt:
                # Nada na janela: a fonte nao vai ao Gemini, e o registro diz por que.
                proc_vazio = dict({"fonte": nome, "status": "ok", "sem_publicacao_na_janela": True, "tamanho_chars": 0, "publicacoes_localizadas": 0, "busca_complementar_executada": registro.get("busca_executada", False)}, **origem, **contagem)
                if (registro.get("resumo_newsletters") or {}).get("suprimidas_ja_publicadas", 0) > 0:
                    proc_vazio["motivo_sem_publicacao"] = (
                        f"A fonte listou {registro.get('publicacoes_listadas', 0)} publicação(ões); "
                        "as elegíveis já foram publicadas em edição anterior."
                    )
                processadas.append(proc_vazio)
                continue
            bloco_busca_len = len(texto_busca(descobertas)[:LIMITE_BUSCA_CHARS]) + 2 if descobertas else 0
            orcamento_primeira = max(MIN_CHARS, MAX_CHARS - bloco_busca_len)
            texto_completo = texto_estruturado(enviar)
            if enviar and len(texto_completo) > orcamento_primeira:
                fatias_prim = fatiar_publicacoes_estruturadas(enviar, limite_chars=orcamento_primeira)
                primeira_fatia = fatias_prim[0]
                restante_pubs = [p for fatia in fatias_prim[1:] for p in fatia]
                fatias_restantes = fatiar_publicacoes_estruturadas(restante_pubs, limite_chars=MAX_CHARS) if restante_pubs else []
                todas_fatias = [primeira_fatia] + fatias_restantes
                total_chars_env = 0
                chars_busca_total = 0
                truncado_qualquer = False
                for idx_f, fatia in enumerate(todas_fatias):
                    desc_f = descobertas if idx_f == 0 else []
                    cont_f, cb_f, tr_f = montar_conteudo(texto_estruturado(fatia), desc_f)
                    dossier.append(dict(
                        base,
                        tipo_coleta=registro.get("tipo_coleta", "pagina"),
                        publicacoes_localizadas=len(fatia) + len(desc_f),
                        conteudo=cont_f,
                    ))
                    total_chars_env += len(cont_f)
                    chars_busca_total += cb_f
                    truncado_qualquer = truncado_qualquer or tr_f
                processada = dict(
                    {
                        "fonte": nome, "status": "ok", "tamanho_chars": total_chars_env,
                        "publicacoes_localizadas": len(enviar) + len(descobertas),
                        "fatias_estruturadas": len(todas_fatias),
                        "busca_complementar_executada": registro.get("busca_executada", False),
                        "chars_busca_complementar": chars_busca_total,
                        "conteudo_truncado": truncado_qualquer,
                    },
                    **origem, **contagem,
                )
            else:
                conteudo, chars_busca, truncado = montar_conteudo(texto_completo, descobertas)
                if conteudo or not complemento_txt:
                    dossier.append(dict(base, tipo_coleta=registro.get("tipo_coleta", "pagina"), publicacoes_localizadas=len(enviar) + len(descobertas), conteudo=conteudo))
                processada = dict({"fonte": nome, "status": "ok", "tamanho_chars": len(conteudo), "publicacoes_localizadas": len(enviar) + len(descobertas), "busca_complementar_executada": registro.get("busca_executada", False), "chars_busca_complementar": chars_busca, "conteudo_truncado": truncado}, **origem, **contagem)
            if complemento_txt:
                bloco_comp = ("## Complemento Firecrawl (camada 2)\n" + complemento_txt)[:MAX_CHARS]
                dossier.append(dict(
                    base,
                    tipo_coleta=registro.get("tipo_coleta", "pagina"),
                    publicacoes_localizadas=0,
                    conteudo=bloco_comp,
                ))
                processada["complemento_firecrawl"] = True
                processada["tamanho_chars"] += len(bloco_comp)
            if registro.get("escopo_busca"):
                processada["escopo_busca"] = registro["escopo_busca"]
            processadas.append(processada)
            continue
        conteudo, chars_busca, truncado = montar_conteudo(registro.get("pagina", ""), descobertas)
        if not descobertas:
            cat_pag, mot_pag = falha_conteudo(conteudo, url=registro.get("url", ""))
            if cat_pag == "erro_conteudo_origem":
                dossier.append(dict(base, conteudo="", erro_tecnico=mot_pag))
                processadas.append(dict({"fonte": nome, "status": "erro_conteudo_origem", "tamanho_chars": len(conteudo), "erro": mot_pag}, **origem))
                continue
            if cat_pag == "conteudo_nao_extraido":
                processadas.append(dict({"fonte": nome, "status": "conteudo_nao_extraido", "tamanho_chars": len(conteudo), "erro": mot_pag}, **origem))
                continue
        if len(conteudo) < MIN_CHARS and not descobertas:
            motivo = f"Conteúdo insuficiente ({len(conteudo)} caracteres)."
            dossier.append(dict(base, conteudo="", erro_tecnico=motivo))
            processadas.append(dict({"fonte": nome, "status": "erro_tecnico", "tamanho_chars": len(conteudo), "erro": motivo}, **origem))
            continue
        dossier.append(dict(base, tipo_coleta=registro.get("tipo_coleta", "pagina"), publicacoes_localizadas=len(descobertas), conteudo=conteudo))
        processada = {**origem, "fonte": nome, "status": "ok", "tamanho_chars": len(conteudo), "publicacoes_localizadas": len(descobertas), "busca_complementar_executada": registro.get("busca_executada", False), "chars_busca_complementar": chars_busca, "conteudo_truncado": truncado, "pagina_inteira": registro.get("pagina_inteira", False)}
        if registro.get("escopo_busca"):
            processada["escopo_busca"] = registro["escopo_busca"]
        if registro.get("busca_compartilhada_com"):
            processada["busca_compartilhada_com"] = registro["busca_compartilhada_com"]
        processadas.append(processada)
    return dossier, processadas


def creditos_estimados(material, buscas):
    """Estimativa conservadora: apenas chamadas Firecrawl efetivamente executadas ou cobradas contam."""
    buscas_validas = [
        b for b in buscas
        if b.get("executada")
        or (
            b.get("erro", "").startswith("Busca complementar falhou")
            and not b.get("erro_cota")
            and not b.get("sem_cobranca")
            and not b.get("bloqueado_pre_api")
            and b.get("creditos_firecrawl", CREDITOS_POR_BUSCA) > 0
        )
    ]
    tentadas = len(buscas_validas)
    creditos_buscas = sum(b.get("creditos_firecrawl", CREDITOS_POR_BUSCA) for b in buscas_validas)
    coletas = 0
    creditos_coletas = 0
    for m in material:
        if m.get("dou"):
            continue
        custo_col = m.get("creditos_firecrawl_coleta")
        if custo_col is None:
            custo_col = m.get("creditos_firecrawl", 1 if m.get("metodo_usado", "firecrawl") == "firecrawl" else 0)
        custo_col = max(0, int(custo_col or 0))
        if (m.get("metodo_usado", "firecrawl") == "firecrawl" and custo_col > 0) or (
            m.get("complemento_firecrawl") and custo_col > 0
        ):
            coletas += 1
            creditos_coletas += custo_col
    dou = sum(m.get("creditos_firecrawl", 0) for m in material if m.get("dou"))
    return {
        "coletas": coletas,
        "creditos_coletas": creditos_coletas,
        "coletas_sem_firecrawl": len(material) - coletas,
        "buscas": tentadas,
        "creditos_buscas": creditos_buscas,
        "creditos_por_busca": CREDITOS_POR_BUSCA,
        "dou": dou,
        "total": creditos_coletas + creditos_buscas + dou,
        "quedas_para_firecrawl": sum(1 for m in material if m.get("queda_firecrawl")),
    }


def historico_de_listagem(pasta=None):
    """Quantas publicacoes cada fonte listou na execucao anterior."""
    indice_path = (pasta or DOSSIER) / "indice.json"
    try:
        indice = json.loads(indice_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {f["fonte"]: f.get("publicacoes_listadas") for f in indice.get("fontes") or [] if f.get("fonte")}


def nome_de_arquivo(fonte):
    return re.sub(r"[^a-z0-9]+", "-", sem_acento(fonte).lower()).strip("-")[:80] or "fonte"


def salvar_dossier(material, meta, pasta=None):
    """
    Guarda o que a coleta trouxe, para reprocessar sem o Firecrawl.

    Uma pagina por arquivo .md, como o Firecrawl entregou (ate
    LIMITE_PAGINA_GUARDADA caracteres), e um indice.json com o resto: o
    estado de cada fonte, o que a busca complementar achou para ela e a
    janela da execucao. Um arquivo por fonte deixa o historico do git
    comparar cada pagina com a do dia anterior.
    """
    pasta = pasta or DOSSIER
    pasta.mkdir(parents=True, exist_ok=True)
    fontes, usados = [], set()
    for registro in material:
        arquivo = nome_de_arquivo(registro["fonte"])
        sufixo = 2
        while arquivo + ".md" in usados:
            arquivo = f"{nome_de_arquivo(registro['fonte'])}-{sufixo}"
            sufixo += 1
        arquivo += ".md"
        usados.add(arquivo)
        (pasta / arquivo).write_text(registro.get("pagina", "")[:LIMITE_PAGINA_GUARDADA], encoding="utf-8")
        fontes.append(dict({k: v for k, v in registro.items() if k != "pagina"}, arquivo=arquivo))
    for antigo in pasta.glob("*.md"):
        if antigo.name not in usados:
            antigo.unlink()
    salvar(pasta / "indice.json", dict(meta, fontes=fontes))


def carregar_dossier(pasta=None):
    """O inverso de salvar_dossier: devolve (indice, material)."""
    pasta = pasta or DOSSIER
    indice_path = pasta / "indice.json"
    if not indice_path.exists():
        raise SystemExit(f"Nao ha dossier guardado em {indice_path}.")
    indice = json.loads(indice_path.read_text(encoding="utf-8"))
    material = []
    for registro in indice.get("fontes") or []:
        arquivo = pasta / registro.get("arquivo", "")
        pagina = arquivo.read_text(encoding="utf-8") if registro.get("arquivo") and arquivo.exists() else ""
        material.append(dict(registro, pagina=pagina))
    return indice, material


def tipo_de_erro(erro):
    """
    'inexistente' para 404/NOT_FOUND, 'tempo' para timeout/504 (repetir pode travar
    de novo), 'cota' para 429, 'sobrecarga' para 5xx (o modelo esta cheio
    agora; costuma passar) e 'outro' para o resto (JSON invalido, resposta
    sem itens). Cota e sobrecarga usam o mesmo backoff limitado.
    """
    if gemini_cascata._is_missing_model(erro):
        return "inexistente"
    codigo = getattr(erro, "code", None)
    if not isinstance(codigo, int):
        achado = CODIGO_HTTP.match(str(erro))
        codigo = int(achado.group(1)) if achado else None
    texto = str(erro).upper()
    # O 504 tambem: o pedido ja gastou o tempo dele, e repetir o mesmo lote
    # no mesmo modelo tende a esbarrar no mesmo limite.
    if codigo == 504 or isinstance(erro, TimeoutError) or "TIMEOUT" in type(erro).__name__.upper() or "DEADLINE_EXCEEDED" in texto or "TIMED OUT" in texto:
        return "tempo"
    if codigo == 429 or "RESOURCE_EXHAUSTED" in texto:
        return "cota"
    if codigo in (500, 502, 503) or "UNAVAILABLE" in texto or "OVERLOADED" in texto:
        return "sobrecarga"
    return "outro"


class SemResposta(TimeoutError):
    """A chamada ao Gemini passou do tempo-limite sem responder."""


def chamar_com_limite(funcao, segundos):
    """
    Roda 'funcao' com tempo-limite de relogio. O tempo-limite do HTTP, posto
    no cliente (cliente_gemini), ja derruba a conexao parada; este e a
    garantia para quando ele nao derrubar. A thread que estoura fica para
    tras como daemon e nao segura o fim do script.
    """
    resultado = {}

    def executar():
        try:
            resultado["valor"] = funcao()
        except BaseException as erro:  # vai para quem chamou
            resultado["erro"] = erro

    linha = threading.Thread(target=executar, daemon=True)
    linha.start()
    linha.join(segundos)
    if linha.is_alive():
        raise SemResposta(f"Sem resposta em {segundos:.0f} s (tempo-limite da chamada).")
    if "erro" in resultado:
        raise resultado["erro"]
    return resultado["valor"]


def cliente_gemini():
    """O cliente do Gemini, com o tempo-limite de cada chamada (em ms)."""
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=types.HttpOptions(timeout=TEMPO_CHAMADA * 1000))


def duracao_legivel(segundos):
    return f"{segundos / 60:.0f} min" if segundos >= 120 else f"{segundos:.0f} s"


def restante(orcamento):
    """Segundos ate o prazo da etapa da IA; infinito se nao ha prazo."""
    limite = orcamento.get("limite")
    return math.inf if limite is None else limite - time.monotonic()


ROTULO_ERRO = {
    "inexistente": "modelo indisponível ou inexistente (404)",
    "tempo": "sem resposta no tempo-limite",
    "cota": "cota esgotada (429)",
    "sobrecarga": "sobrecarga",
    "outro": "resposta inválida ou erro",
}


_MOTIVOS_TRUNCADOS_GEMINI = {"MAX_TOKENS", "LENGTH"}
_MOTIVOS_BLOQUEIO_GEMINI = {"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST"}


def gemini(cliente, prompt, orcamento=None):
    """Gera e valida um lote usando a cascata compartilhada de modelos."""
    if orcamento is None:
        orcamento = {"espera": 0}

    def ler_json(resposta):
        fr = gemini_cascata._finish_reason(resposta)
        fr_upper = fr.upper()
        if fr_upper in _MOTIVOS_BLOQUEIO_GEMINI:
            raise gemini_cascata.GeminiResponseValidationError("bloqueio_seguranca", finish_reason=fr)
        texto = getattr(resposta, "text", None)
        if not isinstance(texto, str) or not texto.strip():
            motivo = "resposta_truncada" if fr_upper in _MOTIVOS_TRUNCADOS_GEMINI else "resposta_vazia"
            raise gemini_cascata.GeminiResponseValidationError(motivo, finish_reason=fr)
        try:
            dados = json.loads(texto)
        except (json.JSONDecodeError, TypeError, ValueError):
            motivo = "resposta_truncada" if fr_upper in _MOTIVOS_TRUNCADOS_GEMINI else "json_invalido"
            raise gemini_cascata.GeminiResponseValidationError(motivo, finish_reason=fr) from None
        if not isinstance(dados, dict) or not isinstance(dados.get("itens"), list):
            raise gemini_cascata.GeminiResponseValidationError("estrutura_incompativel", finish_reason=fr)
        if fr_upper in _MOTIVOS_TRUNCADOS_GEMINI:
            raise gemini_cascata.GeminiResponseValidationError("resposta_truncada", finish_reason=fr)
        if any(not isinstance(it, dict) for it in dados["itens"]):
            raise gemini_cascata.GeminiResponseValidationError("item_invalido", finish_reason=fr)
        return dados

    try:
        dados, modelo, logs = gemini_cascata.generate_with_fallback(
            cliente,
            prompt,
            types.GenerateContentConfig(temperature=0.15, response_mime_type="application/json"),
            ler_json,
            state=orcamento,
            preferred_model=orcamento.get("modelo_que_respondeu"),
            deadline=orcamento.get("limite"),
            max_call_seconds=TEMPO_CHAMADA,
            min_call_seconds=MINIMO_CHAMADA,
            max_backoff_seconds=TETO_ESPERA_SOBRECARGA,
            max_call_backoff_seconds=orcamento.get("teto_espera_lote"),
            call_with_timeout=chamar_com_limite,
            classify_error=tipo_de_erro,
        )
    except gemini_cascata.NoAvailableGeminiModel as erro:
        print(str(erro))
        return None, "", []

    for tentativa in logs:
        if tentativa["status"] == "sucesso":
            print(f"  {tentativa['modelo']}: respondeu em {tentativa['duracao_s']} s")
        else:
            espera = tentativa.get("espera_antes_da_proxima_s", 0)
            proximo = f"nova tentativa em {espera} s" if espera else "passa ao próximo candidato"
            rotulo = ROTULO_ERRO.get(tentativa["tipo_erro"], "resposta inválida ou erro")
            detalhe = f" ({tentativa['motivo_rejeicao']})" if tentativa.get("motivo_rejeicao") else ""
            print(f"  Gemini: {rotulo}{detalhe}; {proximo}")
    if orcamento.get("esgotado"):
        print("  prazo da etapa da IA esgotado")
    orcamento["modelo_que_respondeu"] = modelo or orcamento.get("modelo_que_respondeu", "")
    return dados, modelo, logs


def _tamanho_item_dossier(entrada):
    """Tamanho aproximado em caracteres de uma fonte serializada no lote."""
    return len(json.dumps(entrada, ensure_ascii=False))


def lotes_de(dossier, tamanho, max_chars=MAX_CHARS_LOTE):
    """
    Agrupa as fontes em lotes balanceados por volume de caracteres,
    respeitando o limite maximo de fontes ('tamanho') e de caracteres
    ('max_chars') por lote.

    Quando todas as fontes sao pequenas e cabem com folga em 'max_chars',
    mantem a quantidade minima de lotes ceil(len(dossier) / tamanho).
    Uma fonte isolada maior que 'max_chars' segue em lote proprio.
    """
    if not dossier:
        return []
    tamanho = max(1, int(tamanho))
    max_chars = max(1, int(max_chars)) if max_chars else math.inf
    medidos = [(idx, _tamanho_item_dossier(item), item) for idx, item in enumerate(dossier)]

    # Se o fatiamento sequencial ja cabe dentro de 'max_chars' em todos os lotes,
    # preserva a ordem natural das fontes sem reordenar desnecessariamente.
    sequenciais = [dossier[i : i + tamanho] for i in range(0, len(dossier), tamanho)]
    if all(sum(_tamanho_item_dossier(x) for x in bloco) <= max_chars for bloco in sequenciais):
        return sequenciais

    # First-Fit Decreasing: aloca primeiro as fontes maiores no lote mais leve
    # que ainda respeita 'tamanho' e 'max_chars'.
    bins = []  # lista de [peso_chars, [(idx, item), ...]]
    for idx, tam, item in sorted(medidos, key=lambda x: (-x[1], x[0])):
        candidato = None
        for b in bins:
            if len(b[1]) >= tamanho:
                continue
            if b[0] + tam <= max_chars:
                if candidato is None or b[0] < candidato[0]:
                    candidato = b
        if candidato is None:
            bins.append([tam, [(idx, item)]])
        else:
            candidato[0] += tam
            candidato[1].append((idx, item))

    # Restaura a ordem original das fontes dentro de cada lote e ordena os lotes
    # pelo menor indice original, mantendo comportamento deterministico.
    lotes = []
    for _, pares in bins:
        pares.sort(key=lambda x: x[0])
        lotes.append((pares[0][0], [item for _, item in pares]))
    lotes.sort(key=lambda x: x[0])
    return [itens_lote for _, itens_lote in lotes]


def classificar(cliente, base, contexto, dossier, limite=None, recuperar_falhos=True):
    """
    Classifica o dossier em lotes de fontes, um lote por chamada.

    O prompt unico com as trinta fontes chegava a 200 mil tokens e provocava
    429 RESOURCE_EXHAUSTED nos modelos melhores; a cascata entregava entao o
    trabalho ao mais fraco, que extrai menos. Em lotes, cada chamada cabe no
    orcamento e o primeiro modelo volta a ser usado.

    A cascata continua valendo dentro de cada lote. Um lote que falha por
    inteiro nao derruba os outros: se um lote posterior comprovar um modelo
    funcional ainda dentro de PRAZO_IA, ha uma unica passagem de retomada
    limitada pelo mesmo orcamento global. O que permanecer sem resposta volta
    em 'falharam' e segue pelas regras sem IA, sem perda silenciosa.

    'limite' e o prazo da etapa (time.monotonic). O lote que ja nao cabe no
    prazo nem e enviado; o registro dele diz 'fora_do_prazo' e as fontes
    voltam em 'falharam' do mesmo jeito.

    Devolve (boletim unido, modelos usados, registro por lote, fontes falhas).
    """
    itens, sem_publicacao, sem_resultado, com_erro = [], [], [], []
    modelos, registro, falharam = [], [], []
    # Fontes que ja falharam na coleta (erro_tecnico) nao tem conteudo para a IA:
    # evita gastar lotes e retentativas com paginas de erro vazias.
    enviaveis = [d for d in dossier if not d.get("erro_tecnico")]
    if not enviaveis:
        return {"itens": [], "fontes_sem_publicacao_hoje": [], "fontes_sem_resultado": [], "fontes_com_erro_tecnico": []}, [], [], []
    lotes = list(lotes_de(enviaveis, LOTE_FONTES))
    total = len(lotes)
    orcamento = {"espera": 0, "limite": limite}
    lotes_recuperaveis = []

    for numero, lote in enumerate(lotes, 1):
        nomes = list(dict.fromkeys(d.get("fonte", "") for d in lote))
        lote_json = json.dumps(lote, ensure_ascii=False)
        lote_chars = len(lote_json)
        if orcamento.get("esgotado") or restante(orcamento) < MINIMO_CHAMADA:
            orcamento["esgotado"] = True
            print(f"Lote {numero}/{total} da IA: fora do prazo, segue pelas regras sem IA")
            registro.append({"lote": numero, "fontes": nomes, "tamanho_chars": lote_chars, "modelo": "", "situacao": "fora_do_prazo", "tentativas": [], "espera_por_sobrecarga_s": 0, "duracao_s": 0})
            falharam.extend(nomes)
            continue
        folga = restante(orcamento)
        print(f"Lote {numero}/{total} da IA: {len(lote)} fonte(s), {lote_chars} chars" + (f", {duracao_legivel(folga)} até o prazo" if folga != math.inf else ""))
        prompt = base + contexto + lote_json
        lotes_restantes = total - numero + 1
        disponivel = max(0, TETO_ESPERA_SOBRECARGA - orcamento["espera"])
        minimo_retry = ESPERAS_SOBRECARGA[0] if ESPERAS_SOBRECARGA else 15
        orcamento["teto_espera_lote"] = (
            disponivel
            if lotes_restantes <= 1
            else (max(minimo_retry, disponivel // lotes_restantes) if disponivel >= minimo_retry else 0)
        )
        antes = orcamento["espera"]
        comeco = time.monotonic()
        dados, modelo, tentativas = gemini(cliente, prompt, orcamento)
        situacao = "classificado" if dados is not None else "fora_do_prazo" if orcamento.get("esgotado") else "falhou"
        indice_reg = len(registro)
        registro.append({"lote": numero, "fontes": nomes, "tamanho_chars": lote_chars, "modelo": modelo, "situacao": situacao, "tentativas": tentativas, "espera_por_sobrecarga_s": orcamento["espera"] - antes, "duracao_s": round(time.monotonic() - comeco), "modelos_indisponiveis": dict(orcamento.get("modelos_indisponiveis") or {})})
        if dados is None:
            print(f"  lote {numero} " + ("ficou fora do prazo; segue pelas regras sem IA" if situacao == "fora_do_prazo" else "falhou em todos os modelos"))
            falharam.extend(nomes)
            if situacao == "falhou":
                lotes_recuperaveis.append((indice_reg, numero, nomes, prompt))
        else:
            modelos.append(modelo)
            itens.extend(x for x in dados.get("itens", []) if isinstance(x, dict))
            sem_publicacao.extend(dados.get("fontes_sem_publicacao_hoje") or [])
            sem_resultado.extend(dados.get("fontes_sem_resultado") or [])
            com_erro.extend(dados.get("fontes_com_erro_tecnico") or [])

        if numero < total and restante(orcamento) >= INTERVALO_LOTES + MINIMO_CHAMADA:
            time.sleep(INTERVALO_LOTES)

    if (
        recuperar_falhos
        and modelos
        and lotes_recuperaveis
        and not orcamento.get("esgotado")
        and restante(orcamento) >= MINIMO_CHAMADA
    ):
        for indice_rec, (idx_reg, numero, nomes, prompt) in enumerate(lotes_recuperaveis):
            if orcamento.get("esgotado") or restante(orcamento) < MINIMO_CHAMADA:
                break
            if restante(orcamento) >= INTERVALO_LOTES + MINIMO_CHAMADA:
                time.sleep(INTERVALO_LOTES)
            lotes_ret_restantes = len(lotes_recuperaveis) - indice_rec
            disponivel = max(0, TETO_ESPERA_SOBRECARGA - orcamento["espera"])
            minimo_retry = ESPERAS_SOBRECARGA[0] if ESPERAS_SOBRECARGA else 15
            orcamento["teto_espera_lote"] = (
                disponivel
                if lotes_ret_restantes <= 1
                else (max(minimo_retry, disponivel // lotes_ret_restantes) if disponivel >= minimo_retry else 0)
            )
            antes = orcamento["espera"]
            comeco = time.monotonic()
            print(f"Retomando lote {numero}/{total} da IA ({orcamento.get('modelo_que_respondeu') or 'catálogo'})")
            dados_rec, modelo_rec, tent_rec = gemini(cliente, prompt, orcamento)
            reg_anterior = registro[idx_reg]
            reg_anterior["tentativas"] = list(reg_anterior["tentativas"]) + list(tent_rec)
            reg_anterior["espera_por_sobrecarga_s"] += orcamento["espera"] - antes
            reg_anterior["duracao_s"] += round(time.monotonic() - comeco)
            reg_anterior["modelos_indisponiveis"] = dict(orcamento.get("modelos_indisponiveis") or {})
            if dados_rec is not None:
                reg_anterior["modelo"] = modelo_rec
                reg_anterior["situacao"] = "classificado"
                reg_anterior["recuperado"] = True
                modelos.append(modelo_rec)
                itens.extend(x for x in dados_rec.get("itens", []) if isinstance(x, dict))
                sem_publicacao.extend(dados_rec.get("fontes_sem_publicacao_hoje") or [])
                sem_resultado.extend(dados_rec.get("fontes_sem_resultado") or [])
                com_erro.extend(dados_rec.get("fontes_com_erro_tecnico") or [])
                for nome_ok in nomes:
                    if nome_ok in falharam:
                        falharam.remove(nome_ok)
            elif orcamento.get("esgotado"):
                reg_anterior["situacao"] = "fora_do_prazo"

    if not modelos:
        return None, [], registro, falharam

    unido = {
        "itens": itens,
        "fontes_sem_publicacao_hoje": sem_publicacao,
        "fontes_sem_resultado": sem_resultado,
        "fontes_com_erro_tecnico": com_erro,
    }
    return unido, modelos, registro, falharam


def resumo_cascata(lotes):
    """Resume apenas os modelos que efetivamente atenderam a um lote."""
    modelos = list(dict.fromkeys(r["modelo"] for r in lotes if r.get("modelo")))
    sem_modelo = sum(not r.get("modelo") for r in lotes)
    indisponiveis = {}
    for r in lotes:
        indisponiveis.update(r.get("modelos_indisponiveis") or {})
        if r.get("modelo"):
            indisponiveis.pop(r["modelo"], None)
    resumo = {
        "modelos_utilizados": modelos,
        "lotes": [
            {
                "lote": r["lote"],
                "modelo": r.get("modelo") or ("fora do prazo" if r.get("situacao") == "fora_do_prazo" else "falhou"),
                "fontes": r.get("fontes", []),
                "tamanho_chars": r.get("tamanho_chars", 0),
                "espera_por_sobrecarga_s": r.get("espera_por_sobrecarga_s", 0),
            }
            for r in lotes
        ],
        "lotes_sem_modelo": sem_modelo,
        "espera_por_sobrecarga_s": sum(r.get("espera_por_sobrecarga_s", 0) for r in lotes),
        "aviso": f"{sem_modelo} lote(s) sem modelo Gemini utilizado." if sem_modelo else "",
    }
    if indisponiveis:
        resumo["modelos_indisponiveis"] = indisponiveis
    return resumo


RELEVANCIAS_EDITORIAIS = ("alta", "media", "baixa")
NATUREZAS_ATO = (
    "norma_ou_regulacao",
    "consulta_ou_audiencia_publica",
    "decisao_ou_jurisprudencia",
    "sancao_ou_fiscalizacao",
    "orientacao_ou_nota_tecnica",
    "noticia_setorial",
    "comunicacao_institucional",
)

_PADROES_NATUREZA = (
    (
        "consulta_ou_audiencia_publica",
        "alta",
        re.compile(r"\b(consulta publica|audiencia publica|tomada de subsidios|chamamento publico)\b"),
    ),
    (
        "norma_ou_regulacao",
        "alta",
        re.compile(
            r"\b(lei n|medida provisoria|decreto n|resolucao|portaria|instrucao normativa|"
            r"circular n|ato declaratorio|ato normativo|regulamento|altera a resolucao|edita norma|"
            r"regulamenta|regulamentacao|estabelece regras|define (novas )?regras|fixa (o )?marco|fixa prazo|"
            r"autoriza credito|veda|restringe|exige|convenio icms|ajuste sinief|cotepe|lei complementar)\b"
        ),
    ),
    (
        "decisao_ou_jurisprudencia",
        "alta",
        re.compile(
            r"\b(acordao|julgamento|sumula|decisao colegiada|plenario decide|turma decide|"
            r"tribunal decide|stf|stj|tst|carf|despacho decisorio|precedente|repercussao geral)\b"
        ),
    ),
    (
        "sancao_ou_fiscalizacao",
        "alta",
        re.compile(
            r"\b(multa|sancao|penalidade|auto de infracao|processo sancionador|"
            r"termo de compromisso|interdicao|cassacao|autuacao|fiscalizacao)\b"
        ),
    ),
    (
        "orientacao_ou_nota_tecnica",
        "media",
        re.compile(r"\b(nota tecnica|parecer|oficio-circular|oficio circular|orientacao|manual|guia|comunicado tecnico|solucao de consulta|esclarece)\b"),
    ),
)


def _normalizar_relevancia(valor):
    texto = sem_acento(str(valor or "")).strip().lower()
    if texto in RELEVANCIAS_EDITORIAIS:
        return texto
    return ""


def _normalizar_natureza(valor):
    texto = sem_acento(str(valor or "")).strip().lower().replace(" ", "_")
    if texto in NATUREZAS_ATO:
        return texto
    return ""


def classificar_relevancia_informativa(item):
    """
    Normaliza ou infere metadados estritamente INFORMATIVOS de relevancia
    editorial ('alta', 'media', 'baixa') e natureza do ato ('natureza_ato').

    IMPORTANTE: esta funcao nunca exclui noticias nem altera 'boletins' ou
    'boletins_rejeitados'. Serve apenas como sinalizacao editorial para apoio
    a curadoria humana.
    """
    rel_ia = _normalizar_relevancia(item.get("relevancia_editorial"))
    nat_ia = _normalizar_natureza(item.get("natureza_ato"))
    motivo_ia = str(item.get("motivo_relevancia") or "").strip()

    if rel_ia and nat_ia:
        item["relevancia_editorial"] = rel_ia
        item["natureza_ato"] = nat_ia
        item["motivo_relevancia"] = motivo_ia
        item["relevancia_origem"] = "ia"
        return item

    # Heuristica informativa offline quando a IA nao preencheu os campos
    # (ex.: atos do DOU, itens recuperados sem IA ou respostas parciais).
    if item.get("exclusao_editorial_automatica"):
        nat_inf, rel_inf = "comunicacao_institucional", "baixa"
        motivo_inf = motivo_ia or "Sinalizado como comunicação institucional sem alteração normativa."
    else:
        texto = sem_acento(
            f"{item.get('titulo', '')} {item.get('resumo', '')} {item.get('fonte', '')}"
        ).lower()
        nat_inf, rel_inf, motivo_inf = "noticia_setorial", "media", motivo_ia
        for natureza, relevancia, padrao in _PADROES_NATUREZA:
            if padrao.search(texto):
                nat_inf, rel_inf = natureza, relevancia
                break

    item["relevancia_editorial"] = rel_ia or rel_inf
    item["natureza_ato"] = nat_ia or nat_inf
    item["motivo_relevancia"] = motivo_inf
    item["relevancia_origem"] = "ia" if (rel_ia and not nat_ia) else "heuristica"
    return item


def resumo_relevancia_editorial(itens):
    """Agrega distribuicao informativa de relevancia editorial e natureza."""
    por_rel = Counter(i.get("relevancia_editorial", "media") for i in itens if isinstance(i, dict))
    por_nat = Counter(i.get("natureza_ato", "noticia_setorial") for i in itens if isinstance(i, dict))
    return {
        "relevancia": {k: por_rel.get(k, 0) for k in RELEVANCIAS_EDITORIAIS},
        "natureza": dict(por_nat.most_common()),
    }


def separar_falhas_coleta_e_classificacao(processadas, etapa_ia, lotes_falhos):
    """
    Separa explicitamente falhas tecnicas de coleta (HTTP, WAF, pagina de erro)
    de falhas na etapa de classificacao (lotes Gemini que falharam ou passaram
    do prazo), evitando atribuir falhas da IA a defeito da fonte coletada.
    """
    erros_coleta = [
        {"fonte": x.get("fonte"), "motivo": x.get("erro", "Erro técnico")}
        for x in processadas
        if x.get("status") in ("erro", "erro_conteudo_origem", "erro_tecnico")
    ]
    nomes_erro_coleta = {e["fonte"] for e in erros_coleta}
    falhas_classificacao = []
    vistas_ia = set()
    nao_classificadas = (etapa_ia or {}).get("fontes_nao_classificadas") or {}
    for nome in lotes_falhos or []:
        if not nome or nome in nomes_erro_coleta or nome in vistas_ia:
            continue
        vistas_ia.add(nome)
        registro = nao_classificadas.get(nome) or {
            "situacao": "falhou",
            "publicacoes_seguem_pelas_regras": False,
        }
        falhas_classificacao.append(
            {
                "fonte": nome,
                "situacao": registro.get("situacao", "falhou"),
                "motivo": motivo_fonte_nao_classificada(registro),
            }
        )
    return erros_coleta, falhas_classificacao


def identificar_candidatos_revisao(itens):
    """
    Identifica e preserva candidatos descartados pela IA que continuam
    elegiveis pela matriz (Filtro 1) e nao foram excluidos por regra
    institucional, deixando-os recuperaveis para revisao humana sem
    alterar a selecao automatica de 'boletins'.

    Nenhum item e excluido da lista e 'boletins_rejeitados' permanece
    intacto. Devolve a lista consolidada de candidatos recuperaveis para
    a auditoria.
    """
    candidatos = []
    for item in itens:
        item.pop("candidatos_revisao", None)
        if item.get("exclusao_editorial_automatica"):
            continue
        permitidos = set(MAPA.get(chave_fonte(item.get("fonte", "")), []))
        selecionados = set(item.get("boletins") or [])
        por_slug = {}
        for recusa in item.get("boletins_rejeitados") or []:
            if not isinstance(recusa, dict):
                continue
            slug = recusa.get("boletim")
            if slug not in SLUGS or slug in selecionados or slug not in permitidos:
                continue
            if str(recusa.get("motivo", "")).startswith("Filtro 1:"):
                continue
            por_slug.setdefault(slug, recusa.get("motivo", ""))
        if not por_slug:
            continue
        lista_item = []
        for slug in SLUGS:
            if slug not in por_slug:
                continue
            motivo = por_slug[slug]
            lista_item.append(
                {
                    "boletim": slug,
                    "nome_radar": NOMES.get(slug, slug),
                    "motivo_da_recusa": motivo,
                }
            )
            candidatos.append(
                {
                    "boletim": slug,
                    "fonte": item.get("fonte", ""),
                    "titulo": item.get("titulo", ""),
                    "url": item.get("url", ""),
                    "motivo_da_recusa": motivo,
                }
            )
        item["candidatos_revisao"] = lista_item
    return candidatos


def resgatar_por_escassez(itens, piso=PISO_RESGATE):
    """
    Mantida por compatibilidade, sem promocao artificial por quantidade.

    O objetivo editorial nao e preencher Radares ate um piso minimo:
    Radares com menos de 5 noticias ou vazios permanecem com sua selecao
    legitima. Em vez de promover itens descartados para atingir uma cota,
    esta etapa marca os candidatos elegiveis descartados pela IA como
    recuperaveis para revisao humana (em 'candidatos_revisao'), mantendo
    'boletins', 'boletins_rejeitados' e 'motivo_filtragem' intactos.

    Devolve sempre [] (nenhuma promocao artificial por escassez).
    """
    identificar_candidatos_revisao(itens)
    return []


def _chave_url(url):
    return str(url or "").strip().lower().rstrip("/")


def _chave_titulo(titulo):
    return " ".join(sem_acento(titulo).lower().split())[:80]


def _extrair_id_consulta_mme(registro):
    """Extrai o identificador inteiro oficial de uma consulta MME, ou None."""
    if not isinstance(registro, dict):
        return None
    valor = registro.get("id_consulta_mme")
    if isinstance(valor, int) and not isinstance(valor, bool) and valor > 0:
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        numero = int(valor.strip())
        if numero > 0:
            return numero
    for campo in ("titulo", "resumo", "descricao"):
        texto = str(registro.get(campo) or "")
        encontrado = re.search(r"Consulta P[uú]blica MME n[ºo°]\s*(\d+)\b", texto, re.I)
        if encontrado:
            return int(encontrado.group(1))
    return None


def preservar_e_deduplicar_mme(itens):
    """
    Garante que todo item de 'MME | Consultas Públicas' preserve o campo
    inteiro 'id_consulta_mme' (inclusive os devolvidos pela IA) e remove
    eventuais duplicatas do mesmo ID sem misturar consultas distintas que
    compartilham a URL do portal.
    """
    saida = []
    ids_mme_vistos = set()
    for item in itens:
        if not isinstance(item, dict):
            continue
        if item.get("fonte") == "MME | Consultas Públicas":
            identificador = _extrair_id_consulta_mme(item)
            if identificador is not None:
                if identificador in ids_mme_vistos:
                    continue
                ids_mme_vistos.add(identificador)
                item["id_consulta_mme"] = identificador
        saida.append(item)
    return saida


def reconciliar_metadados_estruturados(material, itens):
    """
    Restaura URL canonica e titulo integral de publicacoes estruturadas quando
    a IA truncou o titulo ou trocou/cortou a URL (ex.: itens com links longos
    de rastreamento em newsletters).
    """
    por_fonte = {}
    for fonte in material:
        if not fonte.get("estruturado") or fonte.get("dou") or fonte.get("fonte") == "MME | Consultas Públicas":
            continue
        enviadas = [p for p in (fonte.get("publicacoes") or []) if p.get("enviar")]
        if enviadas:
            por_fonte[fonte["fonte"]] = enviadas

    reconciliados = 0
    for item in itens:
        nome = item.get("fonte", "")
        candidatas = por_fonte.get(nome)
        if not candidatas:
            continue
        titulo_ia = " ".join(sem_acento(item.get("titulo", "")).lower().split())
        url_ia = _chave_url(item.get("url"))
        if not titulo_ia:
            continue
        # Se a URL ja bate com uma unica publicacao cujo titulo tambem casa, nada a corrigir.
        exatas_url = [p for p in candidatas if _chave_url(p.get("url")) == url_ia]
        if len(exatas_url) == 1:
            t_col = " ".join(sem_acento(exatas_url[0].get("titulo", "")).lower().split())
            if t_col == titulo_ia or t_col.startswith(titulo_ia):
                if len(exatas_url[0].get("titulo", "")) > len(item.get("titulo", "")) and t_col.startswith(titulo_ia):
                    item["titulo"] = exatas_url[0]["titulo"]
                    reconciliados += 1
                continue
        # Busca casamentos univocos por igualdade ou prefixo de titulo (>= 30 chars).
        casadas = [
            p for p in candidatas
            if (t_c := " ".join(sem_acento(p.get("titulo", "")).lower().split())) == titulo_ia
            or (len(titulo_ia) >= 30 and t_c.startswith(titulo_ia))
        ]
        if len(casadas) == 1:
            alvo = casadas[0]
            mudou = False
            if alvo.get("url") and _chave_url(alvo.get("url")) != url_ia:
                item["url"] = alvo["url"]
                mudou = True
            t_alvo = " ".join(sem_acento(alvo.get("titulo", "")).lower().split())
            if len(alvo.get("titulo", "")) > len(item.get("titulo", "")) and t_alvo.startswith(titulo_ia):
                item["titulo"] = alvo["titulo"]
                mudou = True
            if mudou:
                reconciliados += 1
    return reconciliados


def publicacoes_nao_devolvidas(material, itens, modelo):
    """
    Publicacoes que a coleta separou e mandou ao Gemini, mas que nao voltaram.

    O modelo mais fraco da cascata devolve poucas publicacoes: em 30/09, com os
    outros em 503, ele devolveu 1 de 24 atos da Receita e 1 de 12 normativos
    do Banco Central. Como a coleta ja traz titulo, data, link e descricao,
    nada disso precisa sumir: a publicacao vai ao portal, com o motivo
    escrito, e a pessoa decide. O Radar sugerido sem IA, quando ha, sai
    depois, em distribuir_sem_ia. Vale tambem para lote que falhou inteiro.

    So entra o que esta na janela ou nao tem data. A publicacao com data
    futura (as consultas da ANP mostram a data da audiencia) fica so no
    registro, para nao reaparecer todo dia.

    Quando multiplas publicacoes coletadas da mesma fonte compartilham a mesma
    URL (ex.: linhas de tabela sem link individual ou edicao unica de boletim),
    a comparacao exige tambem o titulo para nao descartar publicacoes irmas.

    Devolve (itens novos, registro por fonte).
    """
    urls = {_chave_url(i.get("url")) for i in itens if _chave_url(i.get("url"))}
    titulos = {_chave_titulo(i.get("titulo")) for i in itens if _chave_titulo(i.get("titulo"))}
    novos, registro = [], {}
    for fonte in material:
        if not fonte.get("estruturado") or fonte.get("dou"):
            continue
        enviadas_fonte = [p for p in (fonte.get("publicacoes") or []) if p.get("enviar")]
        contagem_url_fonte = {}
        for p in enviadas_fonte:
            cu = _chave_url(p.get("url"))
            if cu:
                contagem_url_fonte[cu] = contagem_url_fonte.get(cu, 0) + 1
        for publicacao in enviadas_fonte:
            # MME usa uma URL geral para consultas distintas. Identificar por
            # numero oficial, sem alterar a deduplicacao das outras fontes.
            if fonte.get("fonte") == "MME | Consultas Públicas":
                identificador = publicacao.get("id_consulta_mme")
                if isinstance(identificador, bool):
                    identificador = None
                elif isinstance(identificador, str) and identificador.strip().isdigit():
                    identificador = int(identificador.strip())
                if identificador is None:
                    encontrado = re.search(r"Consulta P[uú]blica MME n[ºo°]\s*(\d+)\b", publicacao.get("titulo", ""), re.I)
                    identificador = int(encontrado.group(1)) if encontrado else None
                if identificador is None:
                    # Sem identificador confiavel, nao relaxar a deduplicacao.
                    continue
                mesmo_id = any(
                    item.get("fonte") == "MME | Consultas Públicas" and (
                        item.get("id_consulta_mme") == identificador or
                        bool(re.search(r"Consulta P[uú]blica MME n[ºo°]\s*" + str(identificador) + r"\b", item.get("titulo", ""), re.I))
                    ) for item in itens + novos
                )
                if mesmo_id:
                    continue
            else:
                ch_u = _chave_url(publicacao.get("url"))
                ch_t = _chave_titulo(publicacao.get("titulo"))
                url_compartilhada = ch_u and contagem_url_fonte.get(ch_u, 0) > 1
                if url_compartilhada:
                    if ch_t and ch_t in titulos:
                        continue
                elif (ch_u and ch_u in urls) or (ch_t and ch_t in titulos):
                    continue
            anotacao = registro.setdefault(fonte["fonte"], {"ao_portal": 0, "so_registradas": 0, "titulos": []})
            anotacao["titulos"].append(publicacao.get("titulo", ""))
            if publicacao.get("data") and not (publicacao.get("na_janela") or publicacao.get("elegivel_atrasada")):
                anotacao["so_registradas"] += 1
                continue
            anotacao["ao_portal"] += 1
            if _chave_titulo(publicacao.get("titulo")):
                titulos.add(_chave_titulo(publicacao.get("titulo")))
            item_nao_dev = {
                "fonte": fonte["fonte"], "categoria": fonte.get("categoria", ""), "titulo": publicacao.get("titulo", ""), "url": publicacao.get("url", ""),
                "data_publicacao": publicacao.get("data", ""), "resumo": publicacao.get("descricao", ""),
                **({"id_consulta_mme": identificador} if fonte.get("fonte") == "MME | Consultas Públicas" else {}),
                "boletins_confirmados": [], "boletins_rejeitados": [], "palavras_chave_detectadas": [],
                "motivo_filtragem": (
                    f"[Não classificada pela IA] A publicação foi coletada da fonte, mas o modelo "
                    f"({modelo or 'nenhum'}) não a devolveu. Escolha o Radar ou rejeite."
                ),
                "nao_classificada_pela_ia": True,
            }
            if publicacao.get("disponibilizado_em"):
                item_nao_dev["disponibilizado_em"] = publicacao["disponibilizado_em"]
            if publicacao.get("elegivel_atrasada"):
                if (
                    fonte.get("metodo") == "planalto"
                    or fonte.get("metodo_usado") == "planalto"
                    or publicacao.get("motivo_elegibilidade") == "indexacao_tardia_senado"
                ):
                    item_nao_dev["indexacao_tardia_senado"] = True
                elif (
                    fonte.get("metodo") == "receita"
                    or fonte.get("metodo_usado") == "receita"
                    or publicacao.get("motivo_elegibilidade") == "indexacao_tardia_receita"
                ):
                    item_nao_dev["indexacao_tardia_receita"] = True
                else:
                    item_nao_dev["newsletter_atrasada"] = True
            novos.append(item_nao_dev)
    return novos, registro


def atualizar_historico_planalto(
    historico_anterior,
    *,
    indice_anterior=None,
    boletim_anterior=None,
    hoje=None,
    retencao_dias=30,
):
    """Mantem URLs e titulos do Planalto ja enviados para evitar reenvio apos indexacao tardia."""
    ref = hoje if isinstance(hoje, datetime.date) else datetime.date.today()
    corte = (ref - datetime.timedelta(days=retencao_dias)).isoformat()

    def _podar(mapa):
        limpo = {}
        if isinstance(mapa, dict):
            for chave, dt_str in mapa.items():
                ds = str(dt_str or "")[:10]
                if chave and ds >= corte:
                    limpo[str(chave)] = ds
        return limpo

    urls = _podar(historico_anterior.get("urls") if isinstance(historico_anterior, dict) else None)
    titulos = _podar(historico_anterior.get("titulos") if isinstance(historico_anterior, dict) else None)

    def _adicionar(url, titulo, data_reg):
        ds = str(data_reg or ref.isoformat())[:10]
        if ds < corte:
            return
        cu = coleta_direta._chave_url_planalto(url)
        ct = coleta_direta._chave_titulo_planalto(titulo)
        if cu and (cu not in urls or ds > urls[cu]):
            urls[cu] = ds
        if ct and (ct not in titulos or ds > titulos[ct]):
            titulos[ct] = ds

    if isinstance(boletim_anterior, dict):
        dt_bol = str(boletim_anterior.get("data_execucao") or ref.isoformat())[:10]
        for item in boletim_anterior.get("itens") or []:
            if isinstance(item, dict) and item.get("fonte") == "Planalto | Resenha Diaria":
                _adicionar(item.get("url"), item.get("titulo"), dt_bol)

    if isinstance(indice_anterior, dict):
        dt_idx = str(indice_anterior.get("data_execucao") or ref.isoformat())[:10]
        for fonte in indice_anterior.get("fontes") or []:
            if not isinstance(fonte, dict) or fonte.get("fonte") != "Planalto | Resenha Diaria":
                continue
            for pub in fonte.get("publicacoes") or []:
                if not isinstance(pub, dict):
                    continue
                # Bootstrap conservador: nao marcar itens fora da janela/nao enviados como ja vistos.
                if pub.get("na_janela") or pub.get("enviar") or pub.get("elegivel_atrasada"):
                    _adicionar(pub.get("url"), pub.get("titulo"), dt_idx)

    return {"urls": urls, "titulos": titulos}


def registrar_vistos_planalto(historico, material, itens, data_edicao):
    """Registra atos do Planalto enviados/incluidos nesta edicao."""
    urls = dict((historico or {}).get("urls") or {})
    titulos = dict((historico or {}).get("titulos") or {})
    ds = str(data_edicao or "")[:10]

    def _marcar(url, titulo):
        cu = coleta_direta._chave_url_planalto(url)
        ct = coleta_direta._chave_titulo_planalto(titulo)
        if cu:
            urls[cu] = ds
        if ct:
            titulos[ct] = ds

    for fonte in material or []:
        if not isinstance(fonte, dict):
            continue
        if fonte.get("fonte") != "Planalto | Resenha Diaria" and fonte.get("metodo_usado") != "planalto" and fonte.get("metodo") != "planalto":
            continue
        for pub in fonte.get("publicacoes") or []:
            if isinstance(pub, dict) and (pub.get("enviar") or pub.get("na_janela") or pub.get("elegivel_atrasada")):
                _marcar(pub.get("url"), pub.get("titulo"))

    for item in itens or []:
        if isinstance(item, dict) and item.get("fonte") == "Planalto | Resenha Diaria":
            _marcar(item.get("url"), item.get("titulo"))

    return {"urls": urls, "titulos": titulos}


def atualizar_historico_receita(
    historico_anterior,
    *,
    indice_anterior=None,
    boletim_anterior=None,
    hoje=None,
    retencao_dias=30,
):
    """Mantem URLs (com hash-route) e titulos da Receita Federal ja vistos para recuperar indexacao tardia."""
    ref = hoje if isinstance(hoje, datetime.date) else datetime.date.today()
    corte = (ref - datetime.timedelta(days=retencao_dias)).isoformat()

    def _podar(mapa):
        limpo = {}
        if isinstance(mapa, dict):
            for chave, dt_str in mapa.items():
                ds = str(dt_str or "")[:10]
                if chave and ds >= corte:
                    limpo[str(chave)] = ds
        return limpo

    urls = _podar(historico_anterior.get("urls") if isinstance(historico_anterior, dict) else None)
    titulos = _podar(historico_anterior.get("titulos") if isinstance(historico_anterior, dict) else None)

    def _adicionar(url, titulo, data_reg):
        ds = str(data_reg or ref.isoformat())[:10]
        if ds < corte:
            return
        cu = coleta_direta._chave_url_receita(url)
        ct = coleta_direta._chave_titulo_receita(titulo)
        if cu and (cu not in urls or ds > urls[cu]):
            urls[cu] = ds
        if ct and (ct not in titulos or ds > titulos[ct]):
            titulos[ct] = ds

    if isinstance(boletim_anterior, dict):
        dt_bol = str(boletim_anterior.get("data_execucao") or ref.isoformat())[:10]
        for item in boletim_anterior.get("itens") or []:
            if isinstance(item, dict) and item.get("fonte") == "Receita Federal | Normas":
                _adicionar(item.get("url"), item.get("titulo"), dt_bol)

    if isinstance(indice_anterior, dict):
        dt_idx = str(indice_anterior.get("data_execucao") or ref.isoformat())[:10]
        for fonte in indice_anterior.get("fontes") or []:
            if not isinstance(fonte, dict) or fonte.get("fonte") != "Receita Federal | Normas":
                continue
            for pub in fonte.get("publicacoes") or []:
                if not isinstance(pub, dict):
                    continue
                if pub.get("na_janela") or pub.get("enviar") or pub.get("elegivel_atrasada"):
                    _adicionar(pub.get("url"), pub.get("titulo"), dt_idx)

    return {"urls": urls, "titulos": titulos}


def registrar_vistos_receita(historico, material, itens, data_edicao):
    """Registra atos da Receita Federal ja vistos/incluidos nesta edicao."""
    urls = dict((historico or {}).get("urls") or {})
    titulos = dict((historico or {}).get("titulos") or {})
    ds = str(data_edicao or "")[:10]

    def _marcar(url, titulo):
        cu = coleta_direta._chave_url_receita(url)
        ct = coleta_direta._chave_titulo_receita(titulo)
        if cu:
            urls[cu] = ds
        if ct:
            titulos[ct] = ds

    for fonte in material or []:
        if not isinstance(fonte, dict):
            continue
        if fonte.get("fonte") != "Receita Federal | Normas" and fonte.get("metodo_usado") != "receita" and fonte.get("metodo") != "receita":
            continue
        for pub in fonte.get("publicacoes") or []:
            if isinstance(pub, dict) and (pub.get("enviar") or pub.get("na_janela") or pub.get("elegivel_atrasada")):
                _marcar(pub.get("url"), pub.get("titulo"))

    for item in itens or []:
        if isinstance(item, dict) and item.get("fonte") == "Receita Federal | Normas":
            _marcar(item.get("url"), item.get("titulo"))

    return {"urls": urls, "titulos": titulos}


def filtrar_itens_janela_e_newsletters(itens_brutos, material, inicio, hoje):
    """
    Filtra itens fora da janela temporal, preservando noticias de newsletter
    disponibilizadas tardiamente e atos do Planalto/Receita indexados tardiamente,
    e suprimindo itens de e-mail ja publicados.
    """
    atrasadas_exatas = {}
    atrasadas_por_url = {}
    urls_compartilhadas = set()
    suprimidas_exatas = set()
    suprimidas_por_url = set()

    for reg in material or []:
        if reg.get("metodo_usado") not in ("email", "planalto", "receita") and reg.get("metodo") not in ("email", "planalto", "receita"):
            continue
        fonte_nome = str(reg.get("fonte") or "")
        pubs = reg.get("publicacoes") or []
        titulos_por_url = {}
        for pub in pubs:
            u = _chave_url(pub.get("url"))
            t = _chave_titulo(pub.get("titulo"))
            if u:
                titulos_por_url.setdefault(u, set()).add(t)
        for u, tits in titulos_por_url.items():
            if len(tits) > 1:
                urls_compartilhadas.add((fonte_nome, u))
        for pub in pubs:
            u = _chave_url(pub.get("url"))
            t = _chave_titulo(pub.get("titulo"))
            if pub.get("suprimida_ja_publicada"):
                suprimidas_exatas.add((fonte_nome, u, t))
                if (fonte_nome, u) not in urls_compartilhadas and u:
                    suprimidas_por_url.add((fonte_nome, u))
            elif pub.get("elegivel_atrasada") and pub.get("enviar"):
                meta = {
                    "disponibilizado_em": pub.get("disponibilizado_em", ""),
                    "motivo_elegibilidade": pub.get("motivo_elegibilidade", ""),
                }
                atrasadas_exatas[(fonte_nome, u, t)] = meta
                if (fonte_nome, u) not in urls_compartilhadas and u:
                    atrasadas_por_url[(fonte_nome, u)] = meta

    itens = []
    for item in itens_brutos or []:
        if not isinstance(item, dict):
            continue
        fonte_item = str(item.get("fonte") or "")
        u = _chave_url(item.get("url"))
        t = _chave_titulo(item.get("titulo"))
        if (fonte_item, u, t) in suprimidas_exatas or ((fonte_item, u) not in urls_compartilhadas and (fonte_item, u) in suprimidas_por_url):
            continue
        meta_atrasada = atrasadas_exatas.get((fonte_item, u, t))
        if meta_atrasada is None and (fonte_item, u) not in urls_compartilhadas:
            meta_atrasada = atrasadas_por_url.get((fonte_item, u))

        ds = str(item.get("data_publicacao", ""))[:10]
        try:
            dentro = not ds or (inicio <= datetime.date.fromisoformat(ds) <= hoje)
        except ValueError:
            item["data_publicacao"] = ""
            dentro = True

        if not dentro:
            if meta_atrasada is None:
                continue
            if meta_atrasada.get("motivo_elegibilidade") == "indexacao_tardia_senado":
                item["indexacao_tardia_senado"] = True
            elif meta_atrasada.get("motivo_elegibilidade") == "indexacao_tardia_receita":
                item["indexacao_tardia_receita"] = True
            else:
                item["newsletter_atrasada"] = True
            if meta_atrasada.get("disponibilizado_em"):
                item["disponibilizado_em"] = meta_atrasada["disponibilizado_em"]
        elif meta_atrasada is not None and meta_atrasada.get("disponibilizado_em"):
            item.setdefault("disponibilizado_em", meta_atrasada["disponibilizado_em"])
        itens.append(item)
    return itens


def montar_sugestor(fontes):
    """
    O sugestor de Radar sem IA (sugestao_sem_ia.py), com o Filtro 1, as
    palavras-chave do prompt.md e as secoes dos templates. Se os templates
    nao puderem ser lidos, nao ha como respeitar as secoes: devolve None e o
    motivo, e os itens seguem sem Radar.
    """
    try:
        com_secao = sugestao_sem_ia.secoes_dos_templates(list(MAPA), SLUGS)
        termos = sugestao_sem_ia.termos_do_prompt(PROMPT.read_text(encoding="utf-8"))
    except (Exception, SystemExit) as erro:
        return None, erro_resumo(erro, 200)
    if not any(termos.values()):
        return None, "nenhuma palavra-chave de Radar encontrada no prompt.md"
    return sugestao_sem_ia.Sugestor(termos, MAPA, com_secao, {f["fonte"]: f for f in fontes}, NOMES), ""


def distribuir_sem_ia(itens, fontes, modelo, sugestor=None):
    """
    Da um Radar, sem IA, a publicacao que o Gemini nao devolveu. O Radar
    vai para 'boletins' e o item chega ao portal incluido, como os da IA;
    o metodo e a evidencia ficam em 'sugestao_sem_ia', para o log e a
    auditoria. Devolve o resumo para o log.
    """
    if not any(i.get("nao_classificada_pela_ia") for i in itens):
        return sugestao_sem_ia.distribuir([], None, modelo, NOMES)
    falha = ""
    if sugestor is None:
        sugestor, falha = montar_sugestor(fontes)
    resumo = sugestao_sem_ia.distribuir(itens, sugestor, modelo, NOMES)
    if falha:
        resumo["sugestao_indisponivel"] = falha
        print(f"::warning title=Sugestão sem IA indisponível::{falha}")
    metodos = ", ".join(f"{sugestao_sem_ia.ROTULOS[m]} {n}" for m, n in resumo["por_metodo"].items() if n)
    print(
        f"::warning title=Publicações não devolvidas pela IA::{resumo['itens']} publicação(ões) coletada(s) voltaram ao portal para decisão humana: "
        f"{resumo['com_radar_sugerido']} com Radar sugerido sem IA ({metodos or 'nenhum'}) e {resumo['sem_radar']} sem Radar."
    )
    return resumo


def resumo_etapa_ia(lotes, prazo, duracao, material):
    """
    Como terminou a etapa da IA: 'completa', 'parcial' (algum lote ficou
    fora do prazo ou falhou em todos os modelos) ou 'sem_ia' (nenhum lote
    classificado). Diz tambem, por fonte nao classificada, se as publicacoes
    dela seguiram pelas regras sem IA (coleta estruturada) ou se a pagina
    ficou sem leitura (coleta pelo Firecrawl).
    """
    estruturadas = {f["fonte"] for f in material if f.get("estruturado")}
    por_situacao = Counter(r.get("situacao", "classificado" if r.get("modelo") else "falhou") for r in lotes)
    classificados = por_situacao.get("classificado", 0)
    situacao = "completa" if classificados == len(lotes) else "sem_ia" if not classificados else "parcial"
    fontes = {}
    for r in lotes:
        if r.get("situacao") in ("fora_do_prazo", "falhou"):
            for nome in r.get("fontes", []):
                fontes[nome] = {"situacao": r["situacao"], "lote": r["lote"], "publicacoes_seguem_pelas_regras": nome in estruturadas}
    return {
        "situacao": situacao,
        "prazo_s": round(prazo),
        "duracao_s": round(duracao),
        "tempo_limite_por_chamada_s": TEMPO_CHAMADA,
        "lotes": len(lotes),
        "lotes_classificados": classificados,
        "lotes_fora_do_prazo": por_situacao.get("fora_do_prazo", 0),
        "lotes_que_falharam": por_situacao.get("falhou", 0),
        "chamadas_sem_resposta": sum(t.get("tipo_erro") == "tempo" for r in lotes for t in r.get("tentativas", [])),
        "fontes_nao_classificadas": fontes,
    }


def motivo_fonte_nao_classificada(registro):
    """O motivo, no log e na auditoria, da fonte que a IA nao classificou."""
    causa = "A etapa da IA passou do prazo antes de classificar esta fonte" if registro["situacao"] == "fora_do_prazo" else "A classificação deste lote falhou em todos os modelos da cascata"
    destino = "as publicações coletadas seguiram pelas regras sem IA." if registro["publicacoes_seguem_pelas_regras"] else "a página coletada não foi lida."
    return f"{causa}; {destino}"


ESTADOS_COBERTURA = ("funcionando", "sem_novidades", "falha_tecnica", "conteudo_nao_extraido", "suspensa")


def filtrar_orgaos_fallback(itens, fontes, processadas):
    """Aplica o filtro de orgaos centrais quando uma fonte com 'orgaos' caiu para Firecrawl."""
    orgaos_por_fonte = {f["fonte"]: f["orgaos"] for f in fontes if f.get("orgaos")}
    estruturadas = {x["fonte"] for x in processadas if x.get("metodo_usado") != "firecrawl" and not x.get("queda_firecrawl")}
    excluidos = {}
    for item in itens:
        fonte = item.get("fonte", "")
        if fonte not in orgaos_por_fonte or fonte in estruturadas:
            continue
        titulo = str(item.get("titulo") or "")
        achado = re.search(r"(?:\s+-\s+|\bn[ºo°]\s*[\d./-]+\s*-\s*)([A-Za-zÀ-ÿ0-9/]+)\s*$", titulo)
        if not achado:
            continue
        orgao = achado.group(1).strip()
        raiz = orgao.split("/")[0].strip()
        aceitos = {sem_acento(o).strip().lower() for o in orgaos_por_fonte[fonte] if str(o).strip()}
        if raiz and sem_acento(raiz).lower() not in aceitos:
            item["exclusao_editorial_automatica"] = f"Órgão {orgao} fora da lista de órgãos da fonte."
            cont = excluidos.setdefault(fonte, Counter())
            cont[raiz] += 1
    return {f: dict(c.most_common()) for f, c in excluidos.items()}


def montar_cobertura_fontes(ativas, suspensas, processadas, itens, etapa_ia, sr, sp):
    """Relatorio canonico de cobertura diferenciando os cinco estados."""
    por_fonte_total = Counter(i.get("fonte", "") for i in itens)
    por_fonte_aprovadas = Counter(i.get("fonte", "") for i in itens if i.get("boletins"))
    proc_por_fonte = {x.get("fonte", ""): x for x in processadas}
    nao_classificadas = (etapa_ia or {}).get("fontes_nao_classificadas") or {}
    registros = []

    for f in ativas:
        nome = f["fonte"]
        x = proc_por_fonte.get(nome, {"fonte": nome, "status": "ok"})
        extraidas = por_fonte_total.get(nome, 0)
        aprovadas = por_fonte_aprovadas.get(nome, 0)
        ia_info = nao_classificadas.get(nome)
        status_proc = x.get("status", "ok")
        if x.get("metodo") == "dou":
            status_ia = "nao_aplicavel_dou"
        elif ia_info:
            status_ia = ia_info.get("situacao", "falhou")
        elif x.get("sem_publicacao_na_janela") or status_proc != "ok":
            status_ia = "sem_itens_para_ia"
        else:
            status_ia = "classificado"

        if status_proc in ("erro", "erro_conteudo_origem", "erro_tecnico"):
            estado_cov = "falha_tecnica"
            motivo_cov = x.get("erro") or "Falha técnica na coleta."
        elif status_proc == "conteudo_nao_extraido":
            estado_cov = "conteudo_nao_extraido"
            motivo_cov = x.get("erro") or "Conteúdo não extraído da página."
        elif extraidas > 0 or (x.get("publicacoes_enviadas") or 0) > 0:
            estado_cov = "funcionando"
            if ia_info:
                qtd = extraidas or x.get("publicacoes_enviadas", 0)
                motivo_cov = f"Coleta obteve {qtd} publicação(ões); IA não classificou o lote ({ia_info.get('situacao')})."
            else:
                motivo_cov = f"{extraidas} publicação(ões) extraída(s), {aprovadas} aprovada(s) em Radar(es)."
        elif x.get("sem_publicacao_na_janela") or nome in sp:
            estado_cov = "sem_novidades"
            motivo_cov = x.get("motivo_sem_publicacao") or "Fonte acessível, sem publicações dentro da janela."
        else:
            estado_cov = "conteudo_nao_extraido"
            if ia_info:
                motivo_cov = motivo_fonte_nao_classificada(ia_info)
            elif x.get("conteudo_truncado"):
                motivo_cov = "Página truncada no limite de caracteres sem publicações extraídas."
            else:
                motivo_cov = "Página coletada sem erro HTTP, mas nenhuma publicação individual foi extraída."

        registros.append({
            "fonte": nome,
            "categoria": f.get("categoria", ""),
            "coleta_configurada": f.get("coleta", "firecrawl"),
            "metodo_usado": x.get("metodo_usado", f.get("coleta", "firecrawl")),
            "queda_firecrawl": bool(x.get("queda_firecrawl")),
            "estado_cobertura": estado_cov,
            "motivo_cobertura": motivo_cov,
            "status_cobertura_interno": status_proc,
            "status_ia": status_ia,
            "publicacoes_listadas": x.get("publicacoes_listadas"),
            "publicacoes_na_janela": x.get("publicacoes_na_janela"),
            "publicacoes_enviadas": x.get("publicacoes_enviadas"),
            "publicacoes_extraidas": extraidas,
            "publicacoes_aprovadas": aprovadas,
            "tamanho_chars": x.get("tamanho_chars", 0),
            "conteudo_truncado": bool(x.get("conteudo_truncado", False)),
            "reativada_com_erro": bool(f.get("suspenso") and f.get("reativar_em") and estado_cov in ("falha_tecnica", "conteudo_nao_extraido")),
        })

    for f in suspensas:
        reativar = f.get("reativar_em", "")
        motivo = f.get("motivo_suspensao", "Suspensão temporária")
        if reativar:
            motivo = f"{motivo} (retomada prevista: {reativar})"
        registros.append({
            "fonte": f["fonte"],
            "categoria": f.get("categoria", ""),
            "coleta_configurada": f.get("coleta", "firecrawl"),
            "metodo_usado": "suspensa",
            "queda_firecrawl": False,
            "estado_cobertura": "suspensa",
            "motivo_cobertura": motivo,
            "status_cobertura_interno": "suspensa",
            "status_ia": "nao_aplicavel",
            "publicacoes_listadas": None,
            "publicacoes_na_janela": None,
            "publicacoes_enviadas": None,
            "publicacoes_extraidas": 0,
            "publicacoes_aprovadas": 0,
            "tamanho_chars": 0,
            "conteudo_truncado": False,
            "reativar_em": reativar,
            "reativada_com_erro": False,
        })

    resumo = {estado_cov: sum(1 for r in registros if r["estado_cobertura"] == estado_cov) for estado_cov in ESTADOS_COBERTURA}
    resumo["total"] = len(registros)
    return {"resumo": resumo, "fontes": registros}


def fontes_reativadas_com_erro(ativas, processadas, hoje):
    """
    Fonte que estava suspensa com data de retomada, ja voltou e continua com
    erro. E o caso do COAF, suspenso no defeso eleitoral: se depois de
    26/10 a pagina continuar restrita, o log precisa dizer.
    """
    por_nome = {x["fonte"]: x for x in processadas}
    avisos = []
    for fonte in ativas:
        if not (fonte.get("suspenso") and fonte.get("reativar_em")):
            continue
        processada = por_nome.get(fonte["fonte"]) or {}
        if processada.get("status", "ok") != "ok":
            avisos.append({"fonte": fonte["fonte"], "reativada_em": fonte["reativar_em"], "motivo_da_suspensao": fonte.get("motivo_suspensao", ""), "erro": processada.get("erro", "")})
    return avisos


def argumentos():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reprocessar", action="store_true", help="classifica de novo o dossier guardado em output/dossier, sem chamar o Firecrawl")
    return parser.parse_args()


def main():
    # O log do workflow mostra o andamento linha a linha, e nao tudo no fim.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    comeco_execucao = time.monotonic()
    args = argumentos()
    if not os.getenv("GEMINI_API_KEY") or (not args.reprocessar and not os.getenv("FIRECRAWL_API_KEY")):
        raise SystemExit("GEMINI_API_KEY é obrigatória, e FIRECRAWL_API_KEY também, exceto com --reprocessar.")
    OUT.mkdir(exist_ok=True)
    if args.reprocessar:
        indice, material = carregar_dossier()
        agora = datetime.datetime.fromisoformat(indice["executado_em"])
        hoje = datetime.date.fromisoformat(indice["data_execucao"])
        inicio = datetime.date.fromisoformat(indice["janela"]["inicio"][:10])
        buscas = indice.get("buscas_complementares") or []
        creditos = {"coletas": 0, "buscas": 0, "creditos_por_busca": CREDITOS_POR_BUSCA, "dou": 0, "total": 0}
        saldo = {"saldo_restante": None, "saldo_nao_informado": "reprocessamento, sem Firecrawl"}
        print(f"Reprocessando o dossier de {hoje.isoformat()}: {len(material)} fonte(s), sem Firecrawl.")
    else:
        agora = datetime.datetime.now(ZoneInfo("America/Sao_Paulo"))
        hoje = agora.date()
        inicio = hoje - datetime.timedelta(days=3 if hoje.weekday() == 0 else 1)
    fontes = fontes_execucao(datetime.datetime.combine(inicio, datetime.time(), tzinfo=agora.tzinfo), agora, hoje)
    ativas = [f for f in fontes if estado(f, hoje) == "ativa"]
    suspensas = [f for f in fontes if estado(f, hoje) == "suspensa"]
    inativas = [f for f in fontes if estado(f, hoje) == "inativa"]
    def _ler_json_seguro(caminho):
        try:
            if caminho.exists():
                dados = json.loads(caminho.read_text(encoding="utf-8"))
                return dados if isinstance(dados, dict) else {}
        except (OSError, ValueError):
            pass
        return {}

    log_anterior = _ler_json_seguro(LOG)
    boletim_anterior = _ler_json_seguro(BOLETIM)
    decisoes_anteriores = _ler_json_seguro(BOLETIM.parent / "decisoes_alice.json")
    resumo_final_anterior = _ler_json_seguro(BOLETIM.parent / "resumo_geracao_final.json")
    indice_anterior = _ler_json_seguro(DOSSIER / "indice.json")
    fontes_email = [
        f["fonte"]
        for f in fontes
        if isinstance(f, dict) and f.get("coleta") == "email" and f.get("fonte")
    ]
    historico_newsletters = controle_newsletters.atualizar_historico_newsletters(
        log_anterior.get("historico_newsletters"),
        boletim_anterior=boletim_anterior,
        decisoes_anteriores=decisoes_anteriores,
        resumo_final_anterior=resumo_final_anterior,
        fontes_email=fontes_email,
        hoje=hoje,
    )
    historico_planalto = atualizar_historico_planalto(
        log_anterior.get("historico_planalto"),
        indice_anterior=indice_anterior,
        boletim_anterior=boletim_anterior,
        hoje=hoje,
    )
    historico_receita = atualizar_historico_receita(
        log_anterior.get("historico_receita"),
        indice_anterior=indice_anterior,
        boletim_anterior=boletim_anterior,
        hoje=hoje,
    )
    ultima_coleta_em = (
        log_anterior.get("executado_em")
        or boletim_anterior.get("gerado_em")
        or log_anterior.get("data_execucao")
        or boletim_anterior.get("data_execucao")
    )
    contexto_email = {
        "ultima_coleta_em": ultima_coleta_em,
        "historico": historico_newsletters,
    }
    contexto_planalto = {
        "vistos": {
            "urls": list(historico_planalto["urls"].keys()),
            "titulos": list(historico_planalto["titulos"].keys()),
        }
    }
    contexto_receita = {
        "vistos": {
            "urls": list(historico_receita["urls"].keys()),
            "titulos": list(historico_receita["titulos"].keys()),
        }
    }
    controlador = None
    saldo_inicial = None
    if not args.reprocessar:
        fc = Firecrawl(api_key=os.environ["FIRECRAWL_API_KEY"])
        # Lido antes de coletar: a coleta de hoje sobrescreve o dossier.
        historico = historico_de_listagem()
        with controle_firecrawl.trava_orcamento_local():
            saldo_inicial = coleta_dou.saldo_firecrawl(fc)
            controlador = controle_firecrawl.ControladorFirecrawl.para_execucao(
                hoje=hoje,
                saldo_api=saldo_inicial,
                log_anterior=log_anterior,
                urls_por_fonte={f["fonte"]: f.get("url", "") for f in ativas},
                indice_dossier=indice_anterior,
            )
            # DOU_EDICAO (DD-MM-AAAA) troca a edicao do DOU, para ensaio; sem ela, e a de hoje.
            edicao_dou = datetime.datetime.strptime(os.environ["DOU_EDICAO"], "%d-%m-%Y").date() if os.getenv("DOU_EDICAO") else hoje
            material, buscas = coletar(
                fc,
                ativas,
                inicio,
                hoje,
                historico=historico,
                edicao_dou=edicao_dou,
                controlador=controlador,
                contexto_email=contexto_email,
                contexto_planalto=contexto_planalto,
                contexto_receita=contexto_receita,
            )
            creditos = creditos_estimados(material, buscas)
            saldo = coleta_dou.saldo_firecrawl(fc)
            if controlador is not None:
                controlador.finalizar_execucao(saldo)
            resumo_ctrl = controlador.resumo() if controlador is not None else None
            salvar_dossier(
                material,
                {
                    "data_execucao": hoje.isoformat(),
                    "executado_em": agora.isoformat(),
                    "janela": {"inicio": f"{inicio.isoformat()}T00:00", "fim": agora.strftime("%Y-%m-%dT%H:%M")},
                    "buscas_complementares": buscas,
                    "creditos_firecrawl_estimados": creditos,
                    "creditos_firecrawl": creditos_da_execucao(
                        creditos, saldo, saldo_inicial=saldo_inicial, resumo_controle=resumo_ctrl
                    ),
                    "controle_firecrawl": resumo_ctrl,
                },
            )
        restante = f"; saldo restante: {saldo['saldo_restante']}" + (f" de {saldo['creditos_do_plano']}" if saldo.get("creditos_do_plano") else "") if saldo.get("saldo_restante") is not None else "; saldo não informado pela API"
        print(f"Firecrawl: {creditos['total'] - creditos.get('dou', 0)} crédito(s) na coleta e {creditos.get('dou', 0)} no DOU{restante}.")
    dossier, processadas = montar_dossier(material)
    inicio_iso = f"{inicio.isoformat()}T00:00"
    fim_iso = agora.strftime("%Y-%m-%dT%H:%M")
    contexto = f"\n\n## Contexto\ndata_execucao: {hoje.isoformat()}\njanela_inicio: {inicio_iso}\njanela_fim: {fim_iso}\n\n## Dossier\n"
    vazio = {"itens": [], "fontes_sem_publicacao_hoje": [], "fontes_sem_resultado": [], "fontes_com_erro_tecnico": []}
    prazo = max(0, min(PRAZO_IA, PRAZO_EXECUCAO - (time.monotonic() - comeco_execucao)))
    comeco_ia = time.monotonic()
    if dossier:
        print(f"Etapa da IA: {len(dossier)} fonte(s) em lotes de {LOTE_FONTES}; prazo de {duracao_legivel(prazo)}, até {TEMPO_CHAMADA} s por chamada.")
        client = cliente_gemini()
        try:
            boletim, modelos, lotes_gemini, lotes_falhos = classificar(client, PROMPT.read_text(encoding="utf-8"), contexto, dossier, limite=comeco_ia + prazo)
        finally:
            # Uma chamada abandonada pelo tempo-limite pode ainda segurar o
            # cliente; o fechamento tambem tem limite para nao travar o fim.
            try:
                chamar_com_limite(client.close, 10)
            except Exception:
                pass
    else:
        # Nenhuma fonte com publicacao na janela: nao ha o que mandar ao Gemini.
        boletim, modelos, lotes_gemini, lotes_falhos = dict(vazio), [], [], []
    etapa_ia = resumo_etapa_ia(lotes_gemini, prazo, time.monotonic() - comeco_ia, material)
    if boletim is None:
        # Nenhum lote classificado. A edicao sai assim mesmo: as publicacoes
        # que a coleta separou seguem pelas regras sem IA, e as fontes lidas
        # so como pagina ficam registradas como erro tecnico.
        boletim = dict(vazio)
    if etapa_ia["situacao"] != "completa":
        regras = sum(r["publicacoes_seguem_pelas_regras"] for r in etapa_ia["fontes_nao_classificadas"].values())
        print(
            f"::warning title=Etapa da IA incompleta::{etapa_ia['lotes'] - etapa_ia['lotes_classificados']} de {etapa_ia['lotes']} lote(s) sem classificação pela IA "
            f"({etapa_ia['lotes_fora_do_prazo']} fora do prazo, {etapa_ia['lotes_que_falharam']} com falha em todos os modelos). "
            f"De {len(etapa_ia['fontes_nao_classificadas'])} fonte(s), {regras} seguiram pelas regras sem IA; as demais ficam como erro técnico. A edição sai assim mesmo."
        )
    modelo = ", ".join(dict.fromkeys(modelos))
    tentativas = [dict(t, lote=r["lote"]) for r in lotes_gemini for t in r["tentativas"]]
    cascata = resumo_cascata(lotes_gemini)
    if cascata["aviso"]:
        print("::warning title=Cascata do Gemini::" + cascata["aviso"])
    quedas = [{"fonte": x["fonte"], "metodo": x.get("metodo"), "motivo": x.get("motivo_queda")} for x in processadas if x.get("queda_firecrawl")]
    filtro_de_orgaos = {x["fonte"]: {"excluidas": x["excluidas_pelo_filtro_de_orgao"], "por_orgao": x.get("orgaos_excluidos", {}), "enviadas": x.get("publicacoes_enviadas", 0)} for x in processadas if x.get("excluidas_pelo_filtro_de_orgao")}
    reativadas_com_erro = fontes_reativadas_com_erro(ativas, processadas, hoje)
    for aviso in reativadas_com_erro:
        print(f"::warning title=Fonte reativada com erro::{aviso['fonte']} voltou em {aviso['reativada_em']} e continua com erro: {aviso['erro']}")
    resumo_ctrl_log = controlador.resumo() if controlador is not None else None
    log = {"data_execucao": hoje.isoformat(), "executado_em": agora.isoformat(), "janela": {"inicio": inicio_iso, "fim": fim_iso}, "creditos_firecrawl": creditos_da_execucao(creditos, saldo, saldo_inicial=saldo_inicial, resumo_controle=resumo_ctrl_log), "creditos_firecrawl_estimados": creditos, "controle_firecrawl": resumo_ctrl_log, "fontes_com_queda_para_firecrawl": quedas, "filtro_de_orgaos": filtro_de_orgaos, "fontes_reativadas_com_erro": reativadas_com_erro, "buscas_complementares": buscas, "cascata_gemini": cascata, "fontes_processadas": processadas, "fontes_suspensas": [{"fonte": f["fonte"], "motivo": f.get("motivo_suspensao", "Suspensão temporária"), "reativar_em": f.get("reativar_em", "")} for f in suspensas], "fontes_inativas": [{"fonte": f["fonte"]} for f in inativas], "tentativas_gemini": tentativas, "lotes_gemini": lotes_gemini}
    if args.reprocessar:
        log["reprocessado_em"] = datetime.datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat()
        log["origem_da_coleta"] = "dossier guardado em output/dossier"
    log["etapa_ia"] = etapa_ia
    # Fonte coletada sem Firecrawl e sem nada na janela nao foi ao Gemini; o
    # registro de "sem publicacao" sai daqui, e nao da resposta dele.
    boletim.setdefault("fontes_sem_publicacao_hoje", [])
    for x in processadas:
        if x.get("sem_publicacao_na_janela"):
            boletim["fontes_sem_publicacao_hoje"].append({"fonte": x["fonte"], "motivo": x.get("motivo_sem_publicacao") or f"A fonte listou {x.get('publicacoes_listadas')} publicação(ões), nenhuma dentro da janela."})
    itens_brutos = [i for i in boletim.get("itens", []) if isinstance(i, dict)]
    reconciliados_ia = reconciliar_metadados_estruturados(material, itens_brutos)
    if reconciliados_ia:
        log["metadados_estruturados_reconciliados"] = reconciliados_ia
    itens = filtrar_itens_janela_e_newsletters(
        itens_brutos,
        material,
        inicio,
        hoje,
    )
    itens = preservar_e_deduplicar_mme(itens)
    nao_devolvidas, registro_nao_devolvidas = publicacoes_nao_devolvidas(material, itens, modelo)
    itens.extend(nao_devolvidas)
    itens = preservar_e_deduplicar_mme(itens)
    # Os atos do DOU entram depois da IA, com os Radares do filtro por orgao;
    # o Filtro 1 e a limpeza do resumo, abaixo, valem para eles como para os outros.
    itens.extend(itens_do_dou(material))
    exclusoes_agricultura = excluir_avisos_agricultura(itens)
    excluidos_orgaos_fallback = filtrar_orgaos_fallback(itens, ativas, processadas)
    for fonte_org, por_org in excluidos_orgaos_fallback.items():
        total_exc = sum(por_org.values())
        filtro_de_orgaos.setdefault(fonte_org, {"excluidas": 0, "por_orgao": {}, "enviadas": 0})
        filtro_de_orgaos[fonte_org]["excluidas"] += total_exc
        for org, qtd in por_org.items():
            filtro_de_orgaos[fonte_org]["por_orgao"][org] = filtro_de_orgaos[fonte_org]["por_orgao"].get(org, 0) + qtd
        log["filtro_de_orgaos"] = filtro_de_orgaos
    log["dou"] = resumo_dou(material)
    if log["dou"] and args.reprocessar:
        # Os atos vem do dossier guardado: o credito foi gasto na coleta, nao agora.
        log["dou"]["creditos_firecrawl_na_coleta"] = log["dou"]["creditos_firecrawl"]
        log["dou"]["creditos_firecrawl"] = 0
    if log["dou"]:
        print(f"DOU: {sum(s['no_filtro'] for s in log['dou']['por_secao'].values())} ato(s) no filtro, "
              f"{log['dou']['atos_abertos']} aberto(s), {log['dou']['creditos_firecrawl']} crédito(s) do Firecrawl.")
    log["publicacoes_nao_devolvidas_pela_ia"] = {
        "ao_portal": len(nao_devolvidas),
        "so_registradas_data_futura": sum(r["so_registradas"] for r in registro_nao_devolvidas.values()),
        "por_fonte": registro_nao_devolvidas,
    }
    bloqueios, rejeicoes, palavras = {}, Counter(), Counter()
    resumos_limpos = {"alterados": 0, "esvaziados": 0}
    definicoes = {" ".join(sem_acento(f.get("fonte", "")).lower().split()): f for f in ativas}
    exclusoes_editoriais = []
    alertas_editoriais = []
    for item in itens:
        # Restos da pagina da fonte ("Loading...", menu, tags) nao chegam ao
        # portal nem ao e-mail, venha o resumo da coleta ou da IA.
        resumo = item.get("resumo") or ""
        limpo = coleta_direta.limpar_resumo(resumo)
        if limpo != " ".join(resumo.split()):
            resumos_limpos["alterados"] += 1
            resumos_limpos["esvaziados"] += not limpo and bool(resumo.strip())
        item["resumo"] = limpo
        fonte = item.get("fonte", "")
        permitidos = set(MAPA.get(chave_fonte(fonte), []))
        sugeridos = {s for s in item.get("boletins_confirmados", []) if s in SLUGS}
        finais = [s for s in SLUGS if s in permitidos & sugeridos]
        impedidos = sugeridos - permitidos
        # Matriz editorial atua somente dentro do Filtro 1: recebe 'finais'
        # (ja interseccionado com a matriz) e nunca acrescenta Radar.
        definicao = definicoes.get(" ".join(sem_acento(fonte).lower().split()))
        ja_excluido = bool(item.get("exclusao_editorial_automatica"))
        finais = aplicar_exclusao_editorial(item, finais, definicao=definicao)
        if item.get("exclusao_editorial_automatica") and not ja_excluido:
            exclusoes_editoriais.append({
                "fonte": fonte, "titulo": item.get("titulo", ""), "url": item.get("url", ""),
                "motivo": item["exclusao_editorial_automatica"],
                "radares_elegiveis_antes_da_exclusao": item.get("radares_elegiveis_antes_da_exclusao", []),
            })
        elif item.get("alerta_editorial"):
            alertas_editoriais.append({
                "fonte": fonte, "titulo": item.get("titulo", ""), "url": item.get("url", ""),
                "motivo": item["alerta_editorial"],
                "boletins": list(finais),
            })
        rejs = [x for x in item.get("boletins_rejeitados", []) if isinstance(x, dict)]
        for slug in impedidos:
            bloqueios.setdefault(slug, []).append(item.get("titulo", ""))
            if slug not in {x.get("boletim") for x in rejs}:
                rejs.append({"boletim": slug, "motivo": f"Filtro 1: fonte '{fonte}' não está mapeada para este Radar"})
        item["boletins_rejeitados"] = rejs
        item["boletins"] = finais
        for p in item.get("palavras_chave_detectadas", []):
            if isinstance(p, str) and p.strip():
                palavras[p.lower().strip()] += 1
        for r in rejs:
            if r.get("boletim"):
                rejeicoes[r["boletim"]] += 1
    log["resumos_limpos"] = resumos_limpos
    log["exclusoes_editoriais_agricultura"] = exclusoes_agricultura
    log["exclusoes_editoriais"] = {"total": len(exclusoes_editoriais), "itens": exclusoes_editoriais}
    log["alertas_editoriais"] = {"total": len(alertas_editoriais), "itens": alertas_editoriais}
    if exclusoes_editoriais:
        print(f"Exclusão editorial: {len(exclusoes_editoriais)} item(ns) sem Radar, preservado(s) no boletim para a curadoria.")
    if alertas_editoriais:
        print(f"Alerta editorial (ambíguos): {len(alertas_editoriais)} item(ns) mantido(s) com Radar para revisão humana.")
    distribuicao = distribuir_sem_ia(itens, ativas, modelo)
    log["distribuicao_sem_ia"] = distribuicao
    resgates = resgatar_por_escassez(itens, PISO_RESGATE)
    candidatos_revisao = identificar_candidatos_revisao(itens)
    for item in itens:
        classificar_relevancia_informativa(item)
    resumo_relevancia = resumo_relevancia_editorial(itens)
    if candidatos_revisao:
        print(
            f"Revisão humana: {len(candidatos_revisao)} candidato(s) "
            "descartado(s) pela IA preservado(s) para possível recuperação."
        )

    erros, falhas_classificacao = separar_falhas_coleta_e_classificacao(processadas, etapa_ia, lotes_falhos)
    nomes_erro = {x["fonte"] for x in erros}
    nomes_falha_ia = {x["fonte"] for x in falhas_classificacao}
    nao_extraidas = {x.get("fonte"): x.get("erro", "Conteúdo não extraído.") for x in processadas if x.get("status") == "conteudo_nao_extraido"}
    def lista(chave, padrao):
        resultado = []
        for x in boletim.get(chave, []):
            fonte = x.get("fonte", "") if isinstance(x, dict) else str(x)
            motivo = x.get("motivo", padrao) if isinstance(x, dict) else padrao
            if fonte and fonte not in nomes_erro and fonte not in nomes_falha_ia:
                resultado.append({"fonte": fonte, "motivo": motivo})
        return resultado
    sem_resultado = lista("fontes_sem_resultado", "A página foi coletada, mas nenhuma publicação individual utilizável foi extraída.")
    vistos_sr = {x["fonte"] for x in sem_resultado}
    for fonte_ne, motivo_ne in nao_extraidas.items():
        if fonte_ne and fonte_ne not in vistos_sr and fonte_ne not in nomes_erro:
            sem_resultado.append({"fonte": fonte_ne, "motivo": motivo_ne})
            vistos_sr.add(fonte_ne)
    sem_publicacao = lista("fontes_sem_publicacao_hoje", "Nenhuma publicação foi identificada dentro da janela.")
    por_fonte = Counter(i.get("fonte", "") for i in itens)
    sr, sp = {x["fonte"] for x in sem_resultado}, {x["fonte"] for x in sem_publicacao}
    cobertura_fontes = montar_cobertura_fontes(ativas, suspensas, processadas, itens, etapa_ia, sr, sp)
    cov_por_fonte = {r["fonte"]: r for r in cobertura_fontes["fontes"]}
    validacao = []
    for x in processadas:
        fonte = x.get("fonte"); aprovadas = por_fonte.get(fonte, 0)
        cov = cov_por_fonte.get(fonte, {})
        localizadas = max(x.get("publicacoes_localizadas", 0), aprovadas)
        situacao = (
            "erro_tecnico" if x.get("status") in ("erro", "erro_conteudo_origem", "erro_tecnico")
            else "sem_publicacao_individual_extraida" if x.get("status") == "conteudo_nao_extraido" or (fonte in sr and not aprovadas)
            else "itens_incluidos" if aprovadas
            else "falha_classificacao_ia" if fonte in nomes_falha_ia
            else "sem_publicacao_na_janela" if fonte in sp
            else "publicacoes_sem_aderencia_editorial"
        )
        validacao.append({
            "fonte": fonte, "status_coleta": x.get("status"), "publicacoes_localizadas": localizadas,
            "publicacoes_aprovadas": aprovadas, "status_editorial": situacao,
            "estado_cobertura": cov.get("estado_cobertura", ""), "motivo_cobertura": cov.get("motivo_cobertura", ""),
            "status_ia": cov.get("status_ia", ""),
            "busca_complementar_executada": x.get("busca_complementar_executada", False),
            "conteudo_truncado": x.get("conteudo_truncado", False),
        })
    stats = {s: {"nome": NOMES[s], "clusters": CLUSTERS[s], "total": sum(s in i.get("boletins", []) for i in itens)} for s in SLUGS}
    boletim.update({"data_execucao": hoje.isoformat(), "janela_aplicada": {"inicio": inicio_iso, "fim": fim_iso}, "modelo_gemini_utilizado": modelo, "itens": itens, "fontes_sem_resultado": sem_resultado, "fontes_sem_publicacao_hoje": sem_publicacao, "fontes_com_erro_tecnico": erros, "fontes_com_falha_classificacao": falhas_classificacao, "validacao_fontes": validacao, "cobertura_fontes": cobertura_fontes, "estatisticas_por_boletim": stats})
    boletim["boletins_config"] = {"descricao": "Informativo com atualizações legislativas, regulamentações, consultas públicas e publicações de órgãos reguladores.", "boletins_disponiveis": SLUGS, "nomes_radares": NOMES, "clusters_por_boletim": CLUSTERS, "fontes_email_pendentes": EMAIL, "fontes_pendentes_integracao": {"regulatorio-oleo-gas": []}, "mapeamento_fonte_boletim": MAPA, "fontes_em_defeso": log["fontes_suspensas"]}
    boletim["auditoria"] = {"total_itens": len(itens), "itens_com_alguma_rejeicao": sum(bool(i.get("boletins_rejeitados")) for i in itens), "itens_com_bloqueio_f1": len(
        {
            titulo
            for titulos in bloqueios.values()
            for titulo in titulos
            if titulo
        }
    ), "rejeicoes_por_boletim": dict(rejeicoes), "resgates_por_escassez": resgates, "candidatos_revisao_humana": candidatos_revisao, "relevancia_editorial_distribuicao": resumo_relevancia, "cascata_gemini": cascata, "nao_classificadas_pela_ia": len(nao_devolvidas), "sugestoes_sem_ia": {k: distribuicao[k] for k in ("com_radar_sugerido", "por_metodo", "sem_radar")}, "top_palavras_chave_detectadas": [{"palavra": p, "ocorrencias": c} for p, c in palavras.most_common(20)]}
    log["cobertura_fontes"] = cobertura_fontes
    log["resultado"] = {"status": "sucesso", "etapa_ia": etapa_ia["situacao"], "modelo_gemini_utilizado": modelo, "itens_aceitos": len(itens), "fontes_ativas": len(material), "fontes_suspensas": len(suspensas), "fontes_inativas": len(inativas), "fontes_sem_resultado": len(sem_resultado), "fontes_sem_publicacao_hoje": len(sem_publicacao), "fontes_com_erro_tecnico": len(erros), "fontes_com_falha_classificacao": len(falhas_classificacao), "cobertura_resumo": cobertura_fontes["resumo"], "itens_por_boletim": stats, "filtro1_bloqueios": {s: len(v) for s, v in bloqueios.items()}, "auditoria": boletim["auditoria"]}
    resumo_cov = cobertura_fontes["resumo"]
    print(
        "Cobertura: "
        f"{resumo_cov['funcionando']} funcionando, "
        f"{resumo_cov['sem_novidades']} sem novidades, "
        f"{resumo_cov['falha_tecnica']} falha técnica, "
        f"{resumo_cov['conteudo_nao_extraido']} conteúdo não extraído, "
        f"{resumo_cov['suspensa']} suspensa(s)."
    )
    if bloqueios:
        log["filtro1_bloqueios_detalhe"] = bloqueios
    resumos_newsletters = {}
    for origem_nl in (material, processadas):
        for reg_nl in origem_nl or []:
            if (
                isinstance(reg_nl, dict)
                and reg_nl.get("fonte")
                and isinstance(reg_nl.get("resumo_newsletters"), dict)
            ):
                resumos_newsletters.setdefault(reg_nl["fonte"], reg_nl["resumo_newsletters"])
    resumo_nl_totais = {
        chave: sum(int(r.get(chave) or 0) for r in resumos_newsletters.values())
        for chave in (
            "total_lidas",
            "janela_normal",
            "atrasadas_elegiveis",
            "suprimidas_ja_publicadas",
            "rejeitadas_nao_publicadas",
            "reavaliadas_rejeitadas",
            "fora_da_janela",
        )
    }
    log["controle_newsletters"] = {
        "ultima_coleta_anterior": ultima_coleta_em or "",
        "totais": resumo_nl_totais,
        "por_fonte": resumos_newsletters,
    }
    log["historico_newsletters"] = controle_newsletters.registrar_coleta_edicao(
        historico_newsletters,
        itens,
        hoje.isoformat(),
        fontes_email=fontes_email,
    )
    log["historico_planalto"] = registrar_vistos_planalto(
        historico_planalto,
        material,
        itens,
        hoje.isoformat(),
    )
    log["historico_receita"] = registrar_vistos_receita(
        historico_receita,
        material,
        itens,
        hoje.isoformat(),
    )
    salvar(BOLETIM, boletim)
    salvar(LOG, log)
    print(f"Concluído: {len(itens)} itens; modelo {modelo or 'nenhum'}; etapa da IA {etapa_ia['situacao']}.")

if __name__ == "__main__":
    main()
