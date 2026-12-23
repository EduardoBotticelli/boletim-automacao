"""Governanca do Firecrawl: elegibilidade, duas camadas, disjuntores e cota mensal."""

import contextlib
import datetime
import json
import math
import os
import re
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlparse

try:
    import fcntl
except ImportError:  # pragma: no cover - sistemas sem fcntl
    fcntl = None

COTA_MENSAL_PADRAO = 1000
TETO_DIARIO_NORMAL = 35
TETO_DIARIO_EMERGENCIA = 55
RESERVA_SEGURANCA_MENSAL = 150
LIMITE_QUEDAS_MESMO_HOST = 4
DIAS_COOLDOWN_RECENTE = 2

METODOS_NAO_WEB = {"email", "mme_consultas", "receita", "rss", "wordpress_rss"}

VIABILIDADE_FONTES = {
    # Dinamicas (instanciadas em gerar_boletim.py:fontes_execucao)
    "Planalto | Resenha Diaria": "condicional",
    "Banco Central | Normas": "condicional",
    "CCEE | Noticias": "condicional",
    # DOU (INLABS prioritario; Firecrawl como fallback)
    "Destaques do D.O.U.": "condicional",
    "Diário Oficial da União | Seção 1": "condicional",
    "Diário Oficial da União | Seção 3": "condicional",
    # Web / API configuradas em fontes.json
    "Receita Federal | Normas": "inviavel",
    "Ministério da Fazenda | Notícias": "viavel",
    "ANPD | Notícias": "condicional",
    "CVM | Notícias": "condicional",
    "B3 | Ofícios e Comunicados": "condicional",
    "CGU | Notícias": "viavel",
    "ANP | Notícias": "viavel",
    "ANP | Consultas e Audiências Públicas": "viavel",
    "ANP | Consultas Prévias": "viavel",
    "ANP | Pautas e Atas da Diretoria Colegiada": "condicional",
    "MME | Notícias": "viavel",
    "MME | Consultas Públicas": "inviavel",
    "ONS | Notícias": "condicional",
    "ANEEL | Últimas Notícias": "condicional",
    "Secretaria de Prêmios e Apostas | Notícias": "condicional",
    "Ministério do Meio Ambiente | Notícias": "viavel",
    "Ministério da Agricultura | Notícias": "condicional",
    "ANVISA | Notícias": "condicional",
    "INPI | Notícias": "viavel",
    "SENACON | Notícias": "viavel",
    "COAF | Notícias": "condicional",
    "ANM | Notícias": "viavel",
    "EPE | Notícias": "condicional",
    "ANTAQ | Notícias": "condicional",
    "CNPE | Comunicações": "viavel",
    "Kollemata | Decretos": "condicional",
    "ANATEL | Notícias": "condicional",
    "SUSEP | Notícias": "condicional",
    "ANTT | Notícias - Defeso Eleitoral": "viavel",
    # RSS / WordPress REST API gratuitos (sem fallback para Firecrawl)
    "Câmara dos Deputados | Notícias": "inviavel",
    "Senado Federal | Notícias": "inviavel",
    "Agência Eixos": "inviavel",
    # Newsletters (entrada/emails/itens.json — fora do escopo do Firecrawl)
    "RC Ambiental": "inviavel",
    "Latin Lawyer": "inviavel",
    "Agência iNFRA": "inviavel",
    "iNFRA Energia": "inviavel",
    "IRIB": "inviavel",
    "Kollemata | E-mails": "inviavel",
    "Tributário.com": "inviavel",
    "Portal da Reforma Tributária": "inviavel",
}

PRIORIDADE_FONTES = {
    # P1: nucleo normativo diario e alto impacto nos Radares
    "Planalto | Resenha Diaria": "P1",
    "Banco Central | Normas": "P1",
    "Destaques do D.O.U.": "P1",
    "Diário Oficial da União | Seção 1": "P1",
    "Diário Oficial da União | Seção 3": "P1",
    "CVM | Notícias": "P1",
    # P2: agencias reguladoras, ministerios setoriais e tribunais/autoregs centrais
    "CCEE | Noticias": "P2",
    "Ministério da Fazenda | Notícias": "P2",
    "ANPD | Notícias": "P2",
    "B3 | Ofícios e Comunicados": "P2",
    "ANP | Notícias": "P2",
    "ANP | Consultas e Audiências Públicas": "P2",
    "ANP | Consultas Prévias": "P2",
    "MME | Notícias": "P2",
    "ONS | Notícias": "P2",
    "ANEEL | Últimas Notícias": "P2",
    "Ministério do Meio Ambiente | Notícias": "P2",
    "ANVISA | Notícias": "P2",
    "INPI | Notícias": "P2",
    "SENACON | Notícias": "P2",
    "COAF | Notícias": "P2",
    "ANM | Notícias": "P2",
    "EPE | Notícias": "P2",
    "ANTAQ | Notícias": "P2",
    "CNPE | Comunicações": "P2",
    "Kollemata | Decretos": "P2",
    "ANATEL | Notícias": "P2",
    "SUSEP | Notícias": "P2",
    "ANTT | Notícias - Defeso Eleitoral": "P2",
    "Câmara dos Deputados | Notícias": "P2",
    "Senado Federal | Notícias": "P2",
    "Agência Eixos": "P2",
    # P3: menor prioridade (indices longos, defeso/Filtro 1 vazio, fontes nao prioritarias)
    "CGU | Notícias": "P3",
    "ANP | Pautas e Atas da Diretoria Colegiada": "P3",
    "Secretaria de Prêmios e Apostas | Notícias": "P3",
    "Ministério da Agricultura | Notícias": "P3",
    "Receita Federal | Normas": "P3",
    "MME | Consultas Públicas": "P3",
    # Newsletters
    "RC Ambiental": "P3",
    "Latin Lawyer": "P3",
    "Agência iNFRA": "P3",
    "iNFRA Energia": "P3",
    "IRIB": "P3",
    "Kollemata | E-mails": "P3",
    "Tributário.com": "P3",
    "Portal da Reforma Tributária": "P3",
}


def eh_erro_cota_firecrawl(erro):
    """Detecta erros de cota/credito esgotado no Firecrawl (ex.: HTTP 402)."""
    texto = str(erro or "").lower()
    marcadores = (
        "402",
        "payment required",
        "insufficient credits",
        "credit limit",
        "out of credits",
        "quota exceeded",
        "credits exhausted",
    )
    return any(m in texto for m in marcadores)


_CLASSES_ERRO_PRE_API = {
    "ConnectionError",
    "ConnectTimeout",
    "SSLError",
    "ProxyError",
    "InvalidURL",
    "MissingSchema",
    "InvalidSchema",
    "InvalidHeader",
}
_MARCADORES_PRE_API = (
    "bloqueado_sem_credencial",
    "sem_credencial",
    "credencial ausente",
    "missing api key",
    "no api key",
    "api_key ausente",
    "firecrawl não acionado",
    "firecrawl nao acionado",
    "firecrawl bloqueado",
)
_CLASSES_ERRO_API_FIRECRAWL = {
    "FirecrawlError",
    "BadRequestError",
    "UnauthorizedError",
    "PaymentRequiredError",
    "WebsiteNotSupportedError",
    "ProviderTermsRequiredError",
    "RequestTimeoutError",
    "RateLimitError",
    "InternalServerError",
    "DNSResolutionError",
    "TLSError",
}
_REGEX_HTTP_API_ERRO = re.compile(
    r"(?:^\s*|\b(?:http\s*|status(?:\s+code)?\s*:?\s*))(400|401|402|403|404|408|409|410|422|429|500|502|503|504)\b",
    re.I,
)
_MARCADORES_ERRO_API = (
    "bad request:",
    "unauthorized:",
    "payment required:",
    "website not supported:",
    "rate limit exceeded:",
    "internal server error:",
)


def eh_bloqueio_pre_api_firecrawl(erro):
    """Identifica bloqueios ou falhas locais ocorridos antes de enviar requisicao a API Firecrawl."""
    if erro is None:
        return False
    nome_classe = type(erro).__name__
    if isinstance(erro, TimeoutError) or nome_classe in ("ReadTimeout", "CrawlJobTimeoutError"):
        return False
    if isinstance(erro, (ValueError, TypeError, KeyError, ConnectionError)):
        return True
    if nome_classe in _CLASSES_ERRO_PRE_API:
        return True
    texto = str(erro).lower()
    return any(m in texto for m in _MARCADORES_PRE_API)


def eh_erro_api_sem_cobranca_firecrawl(erro):
    """Detecta erros HTTP/API do Firecrawl sem charge_id associado (nao consomem credito)."""
    if erro is None:
        return False
    if getattr(erro, "charge_id", None):
        return False
    if eh_erro_cota_firecrawl(erro):
        return True
    modulo = str(getattr(type(erro), "__module__", "") or "")
    nome_classe = type(erro).__name__
    if modulo.startswith("firecrawl") or nome_classe in _CLASSES_ERRO_API_FIRECRAWL:
        return True
    status_attr = getattr(erro, "status_code", None)
    if status_attr is None:
        resp = getattr(erro, "response", None)
        status_attr = getattr(resp, "status_code", None)
    if isinstance(status_attr, int) and status_attr >= 400:
        return True
    texto = str(erro).lower()
    if _REGEX_HTTP_API_ERRO.search(texto):
        return True
    return any(m in texto for m in _MARCADORES_ERRO_API)


def estimar_custo_operacao_firecrawl(operacao="scrape", padrao=None, limite_busca=None, opcoes=None, metadata=None):
    """
    Estima o custo de uma operacao conforme o modelo de cobranca da API v2 do Firecrawl:
    - saldo/uso_saldo: 0 creditos;
    - search: 2 creditos a cada 10 resultados solicitados (minimo 2);
    - scrape (coleta/fallback/complemento/dou): 1 credito por pagina + 4 stealth + 4 json/extract.
    """
    op = str(operacao or "scrape").strip().lower()
    if op in ("saldo", "uso_saldo"):
        return 0
    if op == "busca":
        if isinstance(limite_busca, int) and not isinstance(limite_busca, bool) and limite_busca > 0:
            calc = max(2, math.ceil(limite_busca / 10) * 2)
        else:
            calc = 2
        if padrao is not None:
            return max(calc, max(0, int(padrao)))
        return calc

    opcoes_dict = opcoes if isinstance(opcoes, dict) else {}
    num_pages = None
    proxy_usado = opcoes_dict.get("proxy")
    if metadata is not None:
        if isinstance(metadata, dict):
            num_pages = metadata.get("num_pages") if metadata.get("num_pages") is not None else metadata.get("numPages")
            proxy_usado = metadata.get("proxy_used") or metadata.get("proxyUsed") or proxy_usado
        else:
            num_pages = getattr(metadata, "num_pages", None)
            if num_pages is None:
                num_pages = getattr(metadata, "numPages", None)
            proxy_usado = getattr(metadata, "proxy_used", None) or getattr(metadata, "proxyUsed", None) or proxy_usado
    paginas = num_pages if isinstance(num_pages, int) and not isinstance(num_pages, bool) and num_pages > 1 else 1
    adicional_stealth = 4 if str(proxy_usado or "").strip().lower() == "stealth" else 0
    formatos = opcoes_dict.get("formats")
    adicional_json = 0
    if isinstance(formatos, (list, tuple, set)):
        for fmt in formatos:
            if isinstance(fmt, dict):
                tipo_fmt = str(fmt.get("type") or "").strip().lower()
                if tipo_fmt in ("json", "extract") or "schema" in fmt:
                    adicional_json = 4
                    break
            elif str(fmt or "").strip().lower() in ("json", "extract"):
                adicional_json = 4
                break
    calc = paginas + adicional_stealth + adicional_json
    if padrao is not None:
        return max(calc, max(0, int(padrao)))
    return calc


def _host_url(url):
    return urlparse(str(url or "")).netloc.lower()


def _extrair_credits_used_obj(obj):
    if obj is None:
        return None
    for campo in ("credits_used", "creditsUsed"):
        val = obj.get(campo) if isinstance(obj, dict) else getattr(obj, campo, None)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            return int(val)
    return None


def creditos_resposta_firecrawl(resposta, padrao=1, operacao="scrape", limite_busca=None, opcoes=None):
    """Extrai credits_used real reportado pelo SDK do Firecrawl, indicando se foi medido ou estimado."""
    if resposta is None:
        return estimar_custo_operacao_firecrawl(operacao=operacao, padrao=padrao, limite_busca=limite_busca, opcoes=opcoes), False
    meta = getattr(resposta, "metadata", None)
    if meta is None and isinstance(resposta, dict):
        meta = resposta.get("metadata")
    for obj in (meta, resposta):
        med = _extrair_credits_used_obj(obj)
        if med is not None:
            return med, True

    for bucket in ("web", "news", "images"):
        itens = getattr(resposta, bucket, None)
        if itens is None and isinstance(resposta, dict):
            itens = resposta.get(bucket)
        if isinstance(itens, list) and itens:
            medidos = []
            for item in itens:
                med = _extrair_credits_used_obj(item)
                if med is None:
                    sub_meta = item.get("metadata") if isinstance(item, dict) else getattr(item, "metadata", None)
                    med = _extrair_credits_used_obj(sub_meta)
                if med is not None:
                    medidos.append(med)
            if medidos:
                return sum(medidos), True
    return estimar_custo_operacao_firecrawl(
        operacao=operacao, padrao=padrao, limite_busca=limite_busca, opcoes=opcoes, metadata=meta
    ), False


def creditos_erro_firecrawl(erro, operacao="scrape", padrao=1, limite_busca=None, opcoes=None):
    """
    Determina (custo, creditos_medidos, classificacao) para excecoes em chamadas Firecrawl:
    - bloqueios pre-API e erros de cota/API sem charge_id nao geram consumo ficticio;
    - erros explicitamente anotados (ex.: FalhaDou HTTP>=400 com metadata.credits_used) preservam o valor;
    - timeouts incertos em voo aplicam estimativa conservadora.
    """
    if eh_erro_cota_firecrawl(erro):
        return 0, False, "erro_cota_api"

    explicito = getattr(erro, "creditos", None)
    if isinstance(explicito, int) and not isinstance(explicito, bool):
        custo = max(0, int(explicito))
        if custo == 0:
            cls = "bloqueado_antes_da_api" if eh_bloqueio_pre_api_firecrawl(erro) else "erro_sem_cobranca"
            return 0, False, cls
        med = bool(getattr(erro, "creditos_medidos", False))
        return custo, med, "resposta_com_erro_origem"

    if eh_bloqueio_pre_api_firecrawl(erro):
        return 0, False, "bloqueado_antes_da_api"

    if eh_erro_api_sem_cobranca_firecrawl(erro):
        return 0, False, "erro_api_sem_cobranca"

    custo_est = estimar_custo_operacao_firecrawl(
        operacao=operacao, padrao=padrao, limite_busca=limite_busca, opcoes=opcoes
    )
    cls = "erro_api_com_charge_id" if getattr(erro, "charge_id", None) else "timeout_incerto_estimado"
    return custo_est, False, cls


@contextlib.contextmanager
def trava_orcamento_local(caminho=None):
    """Serializa processos locais no mesmo host ao ler/atualizar saldo e falhas Firecrawl."""
    if fcntl is None:
        yield
        return
    alvo = Path(caminho or (Path(tempfile.gettempdir()) / "boletim_firecrawl_orcamento.lock"))
    arq = None
    try:
        alvo.parent.mkdir(parents=True, exist_ok=True)
        arq = alvo.open("a+", encoding="utf-8")
        fcntl.flock(arq.fileno(), fcntl.LOCK_EX)
    except OSError:
        if arq is not None:
            try:
                arq.close()
            except OSError:
                pass
            arq = None
    try:
        yield
    finally:
        if arq is not None:
            try:
                fcntl.flock(arq.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                arq.close()
            except OSError:
                pass


def _parse_ts_ordem(doc):
    if not isinstance(doc, dict):
        return None
    for chave in ("executado_em", "data_execucao"):
        bruto = str(doc.get(chave) or "").strip()
        if not bruto:
            continue
        try:
            if len(bruto) == 10:
                return datetime.datetime.combine(datetime.date.fromisoformat(bruto), datetime.time.min)
            dt = datetime.datetime.fromisoformat(bruto)
            if dt.tzinfo is not None:
                dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            return dt
        except ValueError:
            continue
    return None


def _escolher_fonte_persistencia(log_anterior, indice_dossier=None):
    """Usa controle/creditos de dossier/indice.json quando for mais recente que log_execucao.json."""
    base = dict(log_anterior) if isinstance(log_anterior, dict) else {}
    if not isinstance(indice_dossier, dict):
        return base
    tem_estado_indice = isinstance(indice_dossier.get("controle_firecrawl"), dict) or isinstance(
        indice_dossier.get("creditos_firecrawl"), dict
    )
    if not tem_estado_indice:
        return base
    ts_log = _parse_ts_ordem(base)
    ts_idx = _parse_ts_ordem(indice_dossier)
    if ts_idx is not None and (ts_log is None or ts_idx > ts_log):
        if indice_dossier.get("data_execucao"):
            base["data_execucao"] = indice_dossier["data_execucao"]
        if indice_dossier.get("executado_em"):
            base["executado_em"] = indice_dossier["executado_em"]
        if isinstance(indice_dossier.get("controle_firecrawl"), dict):
            base["controle_firecrawl"] = dict(indice_dossier["controle_firecrawl"])
        if isinstance(indice_dossier.get("creditos_firecrawl"), dict):
            base["creditos_firecrawl"] = dict(indice_dossier["creditos_firecrawl"])
    return base


def _extrair_saldo_persistido(log_anterior, hoje=None):
    """Recupera o saldo conhecido e o periodo de cobranca do ultimo log_execucao.json."""
    if not isinstance(log_anterior, dict):
        return None, COTA_MENSAL_PADRAO, None
    ctrl = log_anterior.get("controle_firecrawl") if isinstance(log_anterior.get("controle_firecrawl"), dict) else {}
    cred = log_anterior.get("creditos_firecrawl") if isinstance(log_anterior.get("creditos_firecrawl"), dict) else {}
    periodo = ctrl.get("periodo") if isinstance(ctrl.get("periodo"), dict) else (
        cred.get("periodo") if isinstance(cred.get("periodo"), dict) else None
    )
    plano = ctrl.get("creditos_do_plano") or cred.get("creditos_do_plano") or COTA_MENSAL_PADRAO
    if not isinstance(plano, int) or isinstance(plano, bool) or plano <= 0:
        plano = COTA_MENSAL_PADRAO
    if hoje is not None and isinstance(periodo, dict) and periodo.get("fim"):
        try:
            fim_ciclo = datetime.date.fromisoformat(str(periodo["fim"])[:10])
            if hoje > fim_ciclo:
                return None, COTA_MENSAL_PADRAO, None
        except ValueError:
            pass
    for candidato in (
        ctrl.get("saldo_final_real"),
        cred.get("saldo_restante"),
        ctrl.get("saldo_estimado_restante"),
    ):
        if isinstance(candidato, int) and not isinstance(candidato, bool) and candidato >= 0:
            return int(candidato), int(plano), periodo
    return None, int(plano), periodo


def _extrair_historico_falhas(log_anterior, urls_por_fonte=None, hoje=None, dias_cooldown=DIAS_COOLDOWN_RECENTE):
    if not isinstance(log_anterior, dict):
        return {}
    urls_por_fonte = urls_por_fonte or {}
    if "fontes_processadas" not in log_anterior and "controle_firecrawl" not in log_anterior:
        saida = {}
        for fonte, info in log_anterior.items():
            if isinstance(info, dict) and info.get("data"):
                saida[fonte] = {
                    "data": str(info["data"])[:10],
                    "url": str(info.get("url") or ""),
                    "status": str(info.get("status") or ""),
                    "erro": str(info.get("erro") or ""),
                }
        return saida

    falhas = {}
    ctrl = log_anterior.get("controle_firecrawl") if isinstance(log_anterior.get("controle_firecrawl"), dict) else {}
    for fonte, info in (ctrl.get("historico_falhas") or {}).items():
        if not isinstance(info, dict) or not info.get("data"):
            continue
        data_txt = str(info["data"])[:10]
        if hoje is not None:
            try:
                dias = (hoje - datetime.date.fromisoformat(data_txt)).days
                if dias < 0 or dias > dias_cooldown:
                    continue
            except ValueError:
                continue
        falhas[fonte] = {
            "data": data_txt,
            "url": str(info.get("url") or urls_por_fonte.get(fonte) or ""),
            "status": str(info.get("status") or ""),
            "erro": str(info.get("erro") or ""),
        }

    data_exec = str(log_anterior.get("data_execucao") or "")[:10]
    if not data_exec:
        return falhas
    for x in log_anterior.get("fontes_processadas") or []:
        if not isinstance(x, dict):
            continue
        nome = x.get("fonte") or ""
        if not nome:
            continue
        if (
            x.get("metodo_usado") == "firecrawl"
            and (x.get("creditos_firecrawl") or 0) > 0
            and x.get("status") in ("erro", "erro_conteudo_origem")
            and (x.get("publicacoes_localizadas") or 0) == 0
        ):
            falhas[nome] = {
                "data": data_exec,
                "url": str(x.get("url_coletada") or x.get("url") or urls_por_fonte.get(nome) or ""),
                "status": str(x.get("status") or ""),
                "erro": str(x.get("erro") or ""),
            }
    return falhas


class ControladorFirecrawl:
    """Controlador central de acionamento em duas camadas e orçamento mensal do Firecrawl."""

    def __init__(
        self,
        hoje=None,
        saldo_inicial=None,
        creditos_plano=COTA_MENSAL_PADRAO,
        historico_falhas=None,
        teto_diario=TETO_DIARIO_NORMAL,
        teto_emergencia=TETO_DIARIO_EMERGENCIA,
        reserva_mensal=RESERVA_SEGURANCA_MENSAL,
        limite_quedas_host=LIMITE_QUEDAS_MESMO_HOST,
        dias_cooldown=DIAS_COOLDOWN_RECENTE,
        origem_saldo_inicial=None,
        periodo=None,
    ):
        self._lock = threading.RLock()
        self.hoje = hoje or datetime.date.today()
        self.saldo_inicial = saldo_inicial if isinstance(saldo_inicial, int) and not isinstance(saldo_inicial, bool) else None
        self.creditos_plano = creditos_plano if isinstance(creditos_plano, int) and not isinstance(creditos_plano, bool) else COTA_MENSAL_PADRAO
        self.historico_falhas = dict(historico_falhas or {})
        self.teto_diario = int(teto_diario)
        self.teto_emergencia = int(teto_emergencia)
        self.reserva_mensal = int(reserva_mensal)
        self.limite_quedas_host = int(limite_quedas_host)
        self.dias_cooldown = int(dias_cooldown)
        self.origem_saldo_inicial = origem_saldo_inicial or ("saldo_explicito" if self.saldo_inicial is not None else "indisponivel")
        self.periodo = dict(periodo) if isinstance(periodo, dict) else None

        self.creditos_gastos_execucao = 0
        self.saldo_final_real = None
        self.cota_esgotada_api = False
        self.creditos_por_fonte = {}
        self.creditos_por_categoria = {"coleta": 0, "fallback": 0, "complemento": 0, "busca": 0, "dou": 0}
        self.creditos_medidos_resposta = 0
        self.creditos_estimados_nao_medidos = 0
        self.chamadas_medidas_resposta = 0
        self.chamadas_estimadas_padrao = 0
        self.chamadas_bloqueadas_pre_api = 0
        self.chamadas_erro_api_sem_cobranca = 0
        self._reservas_em_voo = []
        self.consumo_externo_detectado = 0
        self._saldo_sincronizado_api = None
        self.quedas_por_host = {}
        self.bloqueios = []
        self.buscas_dispensadas = []
        self.decisoes = []

    @classmethod
    def para_execucao(
        cls,
        hoje,
        saldo_api=None,
        log_anterior=None,
        urls_por_fonte=None,
        teto_diario=TETO_DIARIO_NORMAL,
        teto_emergencia=TETO_DIARIO_EMERGENCIA,
        reserva_mensal=RESERVA_SEGURANCA_MENSAL,
        limite_quedas_host=LIMITE_QUEDAS_MESMO_HOST,
        dias_cooldown=DIAS_COOLDOWN_RECENTE,
        indice_dossier=None,
    ):
        fonte_persistida = _escolher_fonte_persistencia(log_anterior, indice_dossier)
        saldo_inicial = None
        creditos_plano = COTA_MENSAL_PADRAO
        origem_saldo = "indisponivel"
        periodo = None
        if isinstance(saldo_api, dict):
            if isinstance(saldo_api.get("saldo_restante"), int) and not isinstance(saldo_api.get("saldo_restante"), bool):
                saldo_inicial = int(saldo_api["saldo_restante"])
                origem_saldo = "api_real"
            if isinstance(saldo_api.get("creditos_do_plano"), int) and not isinstance(saldo_api.get("creditos_do_plano"), bool):
                creditos_plano = int(saldo_api["creditos_do_plano"])
            if isinstance(saldo_api.get("periodo"), dict):
                periodo = dict(saldo_api["periodo"])
        elif isinstance(saldo_api, int) and not isinstance(saldo_api, bool):
            saldo_inicial = int(saldo_api)
            origem_saldo = "api_real"

        if saldo_inicial is None:
            saldo_pers, plano_pers, periodo_pers = _extrair_saldo_persistido(fonte_persistida, hoje=hoje)
            if saldo_pers is not None:
                saldo_inicial = saldo_pers
                creditos_plano = plano_pers
                origem_saldo = "persistido_log_anterior"
            if periodo is None and isinstance(periodo_pers, dict):
                periodo = dict(periodo_pers)

        teto_exec = str(os.getenv("FIRECRAWL_TETO_EXECUCAO", "")).strip()
        if teto_exec.isdigit():
            limite_env = int(teto_exec)
            teto_diario = min(int(teto_diario), limite_env)
            teto_emergencia = min(int(teto_emergencia), limite_env)

        historico_falhas = _extrair_historico_falhas(
            fonte_persistida,
            urls_por_fonte=urls_por_fonte,
            hoje=hoje,
            dias_cooldown=dias_cooldown,
        )
        return cls(
            hoje=hoje,
            saldo_inicial=saldo_inicial,
            creditos_plano=creditos_plano,
            historico_falhas=historico_falhas,
            teto_diario=teto_diario,
            teto_emergencia=teto_emergencia,
            reserva_mensal=reserva_mensal,
            limite_quedas_host=limite_quedas_host,
            dias_cooldown=dias_cooldown,
            origem_saldo_inicial=origem_saldo,
            periodo=periodo,
        )

    @property
    def creditos_reservados_em_voo(self):
        with self._lock:
            return sum(r["custo"] for r in self._reservas_em_voo)

    def _creditos_comprometidos(self):
        return self.creditos_gastos_execucao + sum(r["custo"] for r in self._reservas_em_voo)

    def consumo_acumulado_conhecido(self):
        with self._lock:
            if self.saldo_inicial is None or not isinstance(self.creditos_plano, int):
                return None
            return max(0, self.creditos_plano - self.saldo_inicial)

    def saldo_estimado_restante(self):
        with self._lock:
            if self.saldo_inicial is None and self._saldo_sincronizado_api is None:
                return None
            base = None if self.saldo_inicial is None else max(0, self.saldo_inicial - self.creditos_gastos_execucao)
            if self._saldo_sincronizado_api is not None:
                base = self._saldo_sincronizado_api if base is None else min(base, self._saldo_sincronizado_api)
            return base

    def _saldo_comprometido_restante(self):
        est = self.saldo_estimado_restante()
        if est is None:
            return None
        return max(0, est - sum(r["custo"] for r in self._reservas_em_voo))

    def sincronizar_saldo_api(self, saldo_api):
        """Sincroniza o orçamento local caso chamadas concorrentes externas tenham reduzido o saldo na API."""
        valor = None
        if isinstance(saldo_api, dict):
            candidato = saldo_api.get("saldo_restante")
            if isinstance(candidato, int) and not isinstance(candidato, bool) and candidato >= 0:
                valor = int(candidato)
        elif isinstance(saldo_api, int) and not isinstance(saldo_api, bool) and saldo_api >= 0:
            valor = int(saldo_api)
        if valor is None:
            return
        with self._lock:
            if isinstance(saldo_api, dict):
                if isinstance(saldo_api.get("creditos_do_plano"), int) and not isinstance(saldo_api.get("creditos_do_plano"), bool):
                    self.creditos_plano = int(saldo_api["creditos_do_plano"])
                if self.periodo is None and isinstance(saldo_api.get("periodo"), dict):
                    self.periodo = dict(saldo_api["periodo"])
            if self.saldo_inicial is None:
                self.saldo_inicial = valor + self.creditos_gastos_execucao
                self.origem_saldo_inicial = "api_real"
                self._saldo_sincronizado_api = valor
                return
            est_atual = max(0, self.saldo_inicial - self.creditos_gastos_execucao)
            if valor < est_atual:
                self.consumo_externo_detectado = max(self.consumo_externo_detectado, est_atual - valor)
                self._saldo_sincronizado_api = valor if self._saldo_sincronizado_api is None else min(self._saldo_sincronizado_api, valor)

    def finalizar_execucao(self, saldo_final_api=None):
        with self._lock:
            if isinstance(saldo_final_api, dict):
                valor = saldo_final_api.get("saldo_restante")
                if isinstance(valor, int) and not isinstance(valor, bool):
                    self.saldo_final_real = int(valor)
                if self.periodo is None and isinstance(saldo_final_api.get("periodo"), dict):
                    self.periodo = dict(saldo_final_api["periodo"])
            elif isinstance(saldo_final_api, int) and not isinstance(saldo_final_api, bool):
                self.saldo_final_real = int(saldo_final_api)

    def prioridade_fonte(self, nome):
        return PRIORIDADE_FONTES.get(nome, "P2")

    def eh_elegivel_fallback(self, fonte_dict):
        if not isinstance(fonte_dict, dict):
            return False
        if not fonte_dict.get("ativo", True):
            return False
        if fonte_dict.get("suspenso"):
            reativar = str(fonte_dict.get("reativar_em") or "")
            try:
                if not reativar or self.hoje < datetime.date.fromisoformat(reativar):
                    return False
            except ValueError:
                return False
        metodo = str(fonte_dict.get("coleta") or "firecrawl").strip().lower()
        if metodo in METODOS_NAO_WEB:
            return False
        nome = fonte_dict.get("fonte", "")
        if VIABILIDADE_FONTES.get(nome) == "inviavel":
            return False
        return True

    def _em_cooldown(self, nome, url):
        registro = self.historico_falhas.get(nome)
        if not registro:
            return False
        try:
            data_falha = datetime.date.fromisoformat(str(registro.get("data") or "")[:10])
        except ValueError:
            return False
        diferenca = (self.hoje - data_falha).days
        if diferenca < 0 or diferenca > self.dias_cooldown:
            return False
        url_anterior = str(registro.get("url") or "").strip().rstrip("/")
        url_atual = str(url or "").strip().rstrip("/")
        if url_anterior and url_atual and url_anterior != url_atual:
            return False
        return True

    def _recusar(self, alvo, operacao, motivo, custo=0):
        item = {"alvo": alvo, "operacao": operacao, "motivo": motivo, "custo": custo, "autorizado": False}
        self.bloqueios.append(item)
        self.decisoes.append(item)
        return False, motivo

    def _aprovar(self, alvo, operacao, motivo, custo=1, host="", eh_fallback=False):
        custo_norm = max(0, int(custo or 0))
        if custo_norm > 0:
            self._reservas_em_voo.append(
                {
                    "alvo": str(alvo or ""),
                    "operacao": str(operacao or ""),
                    "custo": custo_norm,
                    "host": str(host or "").lower(),
                    "eh_fallback": bool(eh_fallback),
                }
            )
        self.decisoes.append({"alvo": alvo, "operacao": operacao, "motivo": motivo, "custo": custo_norm, "autorizado": True})
        return True, "ok"

    def cancelar_reserva(self, alvo, operacao=""):
        with self._lock:
            return self._consumir_reserva(alvo, operacao)

    def _consumir_reserva(self, fonte, operacao, url=""):
        alvo_norm = str(fonte or "")
        op_norm = str(operacao or "")
        alvo_busca = f"busca:{url}" if url else ""
        preferencias = [
            lambda r: r["alvo"] == alvo_norm and r["operacao"] == op_norm,
            lambda r: op_norm == "complemento" and r["alvo"] == alvo_norm and r["operacao"] == "fallback",
            lambda r: op_norm == "busca" and alvo_busca and r["alvo"] == alvo_busca and r["operacao"] == "busca",
            lambda r: op_norm == "busca" and r["operacao"] == "busca",
            lambda r: op_norm == "dou" and r["operacao"] == "dou",
            lambda r: r["alvo"] == alvo_norm,
        ]
        for pred in preferencias:
            for idx, r in enumerate(self._reservas_em_voo):
                if pred(r):
                    self._reservas_em_voo.pop(idx)
                    return True
        return False

    def _checar_orcamento(self, alvo, operacao, prioridade, custo):
        if self.cota_esgotada_api:
            return False, "cota_api_firecrawl_esgotada"
        restante = self._saldo_comprometido_restante()
        if restante is not None and restante < custo:
            return False, "orcamento_mensal_esgotado"
        if restante is not None and restante <= self.reserva_mensal and prioridade != "P1":
            return False, "reserva_mensal_somente_p1"
        teto = self.teto_emergencia if prioridade == "P1" else self.teto_diario
        if self._creditos_comprometidos() + custo > teto:
            return False, "teto_diario_atingido"
        return True, "ok"

    def autorizar_coleta(
        self,
        fonte_dict,
        motivo_gatilho="",
        custo=1,
        host="",
        eh_fallback=False,
        forcar_sonda=False,
    ):
        nome = (fonte_dict or {}).get("fonte", "")
        url = (fonte_dict or {}).get("url", "")
        operacao = "fallback" if eh_fallback else "coleta"
        host_alvo = (host or _host_url(url)).lower()
        with self._lock:
            if self.cota_esgotada_api:
                return self._recusar(nome, operacao, "cota_api_firecrawl_esgotada", custo)
            if not self.eh_elegivel_fallback(fonte_dict):
                return self._recusar(nome, operacao, "fonte_inelegivel_firecrawl", custo)
            if not forcar_sonda and self._em_cooldown(nome, url):
                return self._recusar(nome, operacao, "cooldown_tentativa_inutil_recente", custo)
            quedas_em_voo = sum(
                1 for r in self._reservas_em_voo if r["eh_fallback"] and r["host"] == host_alvo
            ) if host_alvo else 0
            if eh_fallback and host_alvo and (self.quedas_por_host.get(host_alvo, 0) + quedas_em_voo) >= self.limite_quedas_host:
                return self._recusar(nome, operacao, "disjuntor_cascata_host", custo)

            prioridade = self.prioridade_fonte(nome)
            permitido, motivo = self._checar_orcamento(nome, operacao, prioridade, custo)
            if not permitido:
                return self._recusar(nome, operacao, motivo, custo)
            return self._aprovar(nome, operacao, motivo_gatilho or operacao, custo, host=host_alvo, eh_fallback=eh_fallback)

    def autorizar_busca(self, escopo_alvo, registros_de_pe, custo=2):
        nomes = [r.get("fonte", "") for r in (registros_de_pe or [])]
        alvo = f"busca:{escopo_alvo}"
        with self._lock:
            if self.cota_esgotada_api:
                return self._recusar(alvo, "busca", "cota_api_firecrawl_esgotada", custo)

            de_pe = [r for r in (registros_de_pe or []) if r.get("status") in ("ok", "conteudo_nao_extraido")]
            if de_pe and all(
                r.get("estruturado")
                and r.get("status") == "ok"
                and not r.get("paginacao_incompleta")
                and (r.get("metodo_usado") == "volto" or (r.get("publicacoes_listadas") or 0) >= 10)
                for r in de_pe
            ):
                self.buscas_dispensadas.append({"escopo": escopo_alvo, "fontes": nomes, "motivo": "coleta_direta_integra_busca_dispensada"})
                return self._recusar(alvo, "busca", "coleta_direta_integra_busca_dispensada", custo)

            prioridades = [self.prioridade_fonte(n) for n in nomes]
            prioridade_busca = "P2" if "P1" in prioridades or "P2" in prioridades else "P3"
            # Busca complementar nunca consome a reserva exclusiva de emergencia P1.
            restante = self._saldo_comprometido_restante()
            if restante is not None and restante < custo:
                return self._recusar(alvo, "busca", "orcamento_mensal_esgotado", custo)
            if restante is not None and restante <= self.reserva_mensal:
                return self._recusar(alvo, "busca", "reserva_mensal_somente_p1", custo)
            if self._creditos_comprometidos() + custo > self.teto_diario:
                return self._recusar(alvo, "busca", "teto_diario_atingido", custo)
            return self._aprovar(alvo, "busca", f"busca_{prioridade_busca}", custo)

    def autorizar_dou(self, operacao, secao="", custo=1):
        alvo = f"dou:{secao or operacao}"
        with self._lock:
            permitido, motivo = self._checar_orcamento(alvo, "dou", "P1", custo)
            if not permitido:
                return self._recusar(alvo, "dou", motivo, custo)
            return self._aprovar(alvo, "dou", operacao, custo)

    def registrar_uso(
        self,
        fonte,
        operacao,
        creditos,
        sucesso=True,
        status="",
        erro="",
        url="",
        host="",
        eh_fallback=False,
        creditos_medidos=False,
        classificacao="",
    ):
        with self._lock:
            self._consumir_reserva(fonte, operacao, url=url)
            if eh_erro_cota_firecrawl(erro) or classificacao == "erro_cota_api":
                self.cota_esgotada_api = True
                creditos = 0
                classificacao = classificacao or "erro_cota_api"
            custo = max(0, int(creditos or 0))
            self.creditos_gastos_execucao += custo
            if self._saldo_sincronizado_api is not None and custo > 0:
                self._saldo_sincronizado_api = max(0, self._saldo_sincronizado_api - custo)

            if classificacao == "bloqueado_antes_da_api":
                self.chamadas_bloqueadas_pre_api += 1
            elif custo == 0 and not sucesso:
                self.chamadas_erro_api_sem_cobranca += 1
            elif creditos_medidos:
                self.chamadas_medidas_resposta += 1
                self.creditos_medidos_resposta += custo
            elif custo > 0:
                self.chamadas_estimadas_padrao += 1
                self.creditos_estimados_nao_medidos += custo

            if fonte:
                self.creditos_por_fonte[fonte] = self.creditos_por_fonte.get(fonte, 0) + custo
                if sucesso and status == "ok":
                    self.historico_falhas.pop(fonte, None)
                elif custo > 0 and fonte != "DOU" and (not sucesso or status in ("erro", "erro_conteudo_origem")):
                    self.historico_falhas[fonte] = {
                        "data": self.hoje.isoformat(),
                        "url": str(url or ""),
                        "status": str(status or "erro"),
                        "erro": str(erro or "")[:240],
                    }
            cat = operacao if operacao in self.creditos_por_categoria else "coleta"
            self.creditos_por_categoria[cat] += custo
            host_alvo = (host or _host_url(url)).lower()
            if eh_fallback and host_alvo and custo > 0:
                self.quedas_por_host[host_alvo] = self.quedas_por_host.get(host_alvo, 0) + 1

    def resumo(self):
        with self._lock:
            consumo_real_api = None
            if (
                self.origem_saldo_inicial == "api_real"
                and isinstance(self.saldo_inicial, int)
                and isinstance(self.saldo_final_real, int)
            ):
                consumo_real_api = max(0, self.saldo_inicial - self.saldo_final_real)
            est_rest = None
            if self.saldo_inicial is not None or self._saldo_sincronizado_api is not None:
                est_rest = None if self.saldo_inicial is None else max(0, self.saldo_inicial - self.creditos_gastos_execucao)
                if self._saldo_sincronizado_api is not None:
                    est_rest = self._saldo_sincronizado_api if est_rest is None else min(est_rest, self._saldo_sincronizado_api)
            consumo_acum = (
                max(0, self.creditos_plano - self.saldo_inicial)
                if self.saldo_inicial is not None and isinstance(self.creditos_plano, int)
                else None
            )
            return {
                "saldo_inicial": self.saldo_inicial,
                "origem_saldo_inicial": self.origem_saldo_inicial,
                "creditos_do_plano": self.creditos_plano,
                "periodo": dict(self.periodo) if isinstance(self.periodo, dict) else None,
                "consumo_acumulado_conhecido": consumo_acum,
                "saldo_estimado_restante": est_rest,
                "saldo_final_real": self.saldo_final_real,
                "consumo_real_api": consumo_real_api,
                "creditos_gastos_execucao": self.creditos_gastos_execucao,
                "creditos_medidos_resposta": self.creditos_medidos_resposta,
                "creditos_estimados_nao_medidos": self.creditos_estimados_nao_medidos,
                "creditos_reservados_em_voo": sum(r["custo"] for r in self._reservas_em_voo),
                "chamadas_medidas_resposta": self.chamadas_medidas_resposta,
                "chamadas_estimadas_padrao": self.chamadas_estimadas_padrao,
                "chamadas_bloqueadas_pre_api": self.chamadas_bloqueadas_pre_api,
                "chamadas_erro_api_sem_cobranca": self.chamadas_erro_api_sem_cobranca,
                "consumo_externo_detectado": self.consumo_externo_detectado,
                "consumo_real": {
                    "api_delta": consumo_real_api,
                    "medido_respostas": self.creditos_medidos_resposta,
                    "chamadas_medidas": self.chamadas_medidas_resposta,
                },
                "consumo_estimado": {
                    "nao_medido": self.creditos_estimados_nao_medidos,
                    "total_conservador": self.creditos_gastos_execucao,
                    "chamadas_estimadas": self.chamadas_estimadas_padrao,
                },
                "teto_diario": self.teto_diario,
                "teto_emergencia": self.teto_emergencia,
                "reserva_mensal": self.reserva_mensal,
                "cota_esgotada_api": self.cota_esgotada_api,
                "por_categoria": dict(self.creditos_por_categoria),
                "quedas_por_host": dict(self.quedas_por_host),
                "historico_falhas": dict(self.historico_falhas),
                "bloqueios": list(self.bloqueios),
                "buscas_dispensadas": list(self.buscas_dispensadas),
                "decisoes": list(self.decisoes),
            }
