"""Governanca do Firecrawl: elegibilidade, duas camadas, disjuntores e cota mensal."""

import datetime
import json
import os
from pathlib import Path
from urllib.parse import urlparse

COTA_MENSAL_PADRAO = 1000
TETO_DIARIO_NORMAL = 35
TETO_DIARIO_EMERGENCIA = 55
RESERVA_SEGURANCA_MENSAL = 150
LIMITE_QUEDAS_MESMO_HOST = 4
DIAS_COOLDOWN_RECENTE = 2

METODOS_NAO_WEB = {"email", "mme_consultas", "receita"}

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


def _host_url(url):
    return urlparse(str(url or "")).netloc.lower()


def creditos_resposta_firecrawl(resposta, padrao=1):
    """Extrai credits_used real reportado pelo SDK do Firecrawl, indicando se foi medido ou estimado."""
    if resposta is None:
        return max(0, int(padrao)), False
    candidatos = [resposta]
    meta = getattr(resposta, "metadata", None)
    if meta is None and isinstance(resposta, dict):
        meta = resposta.get("metadata")
    if meta is not None:
        candidatos.insert(0, meta)
    for obj in candidatos:
        for campo in ("credits_used", "creditsUsed"):
            val = obj.get(campo) if isinstance(obj, dict) else getattr(obj, campo, None)
            if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                return int(val), True
    web = getattr(resposta, "web", None)
    if web is None and isinstance(resposta, dict):
        web = resposta.get("web")
    if isinstance(web, list) and web:
        medidos = []
        for item in web:
            for campo in ("credits_used", "creditsUsed"):
                val = item.get(campo) if isinstance(item, dict) else getattr(item, campo, None)
                if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                    medidos.append(int(val))
                    break
        if medidos:
            return sum(medidos), True
    return max(0, int(padrao)), False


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
        self.chamadas_medidas_resposta = 0
        self.chamadas_estimadas_padrao = 0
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
    ):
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
            saldo_pers, plano_pers, periodo_pers = _extrair_saldo_persistido(log_anterior, hoje=hoje)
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
            log_anterior,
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

    def consumo_acumulado_conhecido(self):
        if self.saldo_inicial is None or not isinstance(self.creditos_plano, int):
            return None
        return max(0, self.creditos_plano - self.saldo_inicial)

    def saldo_estimado_restante(self):
        if self.saldo_inicial is None:
            return None
        return max(0, self.saldo_inicial - self.creditos_gastos_execucao)

    def finalizar_execucao(self, saldo_final_api=None):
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

    def _aprovar(self, alvo, operacao, motivo, custo=1):
        self.decisoes.append({"alvo": alvo, "operacao": operacao, "motivo": motivo, "custo": custo, "autorizado": True})
        return True, "ok"

    def _checar_orcamento(self, alvo, operacao, prioridade, custo):
        if self.cota_esgotada_api:
            return False, "cota_api_firecrawl_esgotada"
        restante = self.saldo_estimado_restante()
        if restante is not None and restante < custo:
            return False, "orcamento_mensal_esgotado"
        if restante is not None and restante <= self.reserva_mensal and prioridade != "P1":
            return False, "reserva_mensal_somente_p1"
        teto = self.teto_emergencia if prioridade == "P1" else self.teto_diario
        if self.creditos_gastos_execucao + custo > teto:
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
        if self.cota_esgotada_api:
            return self._recusar(nome, operacao, "cota_api_firecrawl_esgotada", custo)
        if not self.eh_elegivel_fallback(fonte_dict):
            return self._recusar(nome, operacao, "fonte_inelegivel_firecrawl", custo)
        if not forcar_sonda and self._em_cooldown(nome, url):
            return self._recusar(nome, operacao, "cooldown_tentativa_inutil_recente", custo)
        host_alvo = (host or _host_url(url)).lower()
        if eh_fallback and host_alvo and self.quedas_por_host.get(host_alvo, 0) >= self.limite_quedas_host:
            return self._recusar(nome, operacao, "disjuntor_cascata_host", custo)

        prioridade = self.prioridade_fonte(nome)
        permitido, motivo = self._checar_orcamento(nome, operacao, prioridade, custo)
        if not permitido:
            return self._recusar(nome, operacao, motivo, custo)
        return self._aprovar(nome, operacao, motivo_gatilho or operacao, custo)

    def autorizar_busca(self, escopo_alvo, registros_de_pe, custo=2):
        nomes = [r.get("fonte", "") for r in (registros_de_pe or [])]
        alvo = f"busca:{escopo_alvo}"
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
        restante = self.saldo_estimado_restante()
        if restante is not None and restante < custo:
            return self._recusar(alvo, "busca", "orcamento_mensal_esgotado", custo)
        if restante is not None and restante <= self.reserva_mensal:
            return self._recusar(alvo, "busca", "reserva_mensal_somente_p1", custo)
        if self.creditos_gastos_execucao + custo > self.teto_diario:
            return self._recusar(alvo, "busca", "teto_diario_atingido", custo)
        return self._aprovar(alvo, "busca", f"busca_{prioridade_busca}", custo)

    def autorizar_dou(self, operacao, secao="", custo=1):
        alvo = f"dou:{secao or operacao}"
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
    ):
        if eh_erro_cota_firecrawl(erro):
            self.cota_esgotada_api = True
            creditos = 0
        custo = max(0, int(creditos or 0))
        self.creditos_gastos_execucao += custo
        if creditos_medidos:
            self.chamadas_medidas_resposta += 1
            self.creditos_medidos_resposta += custo
        else:
            self.chamadas_estimadas_padrao += 1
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
        consumo_real_api = None
        if (
            self.origem_saldo_inicial == "api_real"
            and isinstance(self.saldo_inicial, int)
            and isinstance(self.saldo_final_real, int)
        ):
            consumo_real_api = max(0, self.saldo_inicial - self.saldo_final_real)
        return {
            "saldo_inicial": self.saldo_inicial,
            "origem_saldo_inicial": self.origem_saldo_inicial,
            "creditos_do_plano": self.creditos_plano,
            "periodo": dict(self.periodo) if isinstance(self.periodo, dict) else None,
            "consumo_acumulado_conhecido": self.consumo_acumulado_conhecido(),
            "saldo_estimado_restante": self.saldo_estimado_restante(),
            "saldo_final_real": self.saldo_final_real,
            "consumo_real_api": consumo_real_api,
            "creditos_gastos_execucao": self.creditos_gastos_execucao,
            "creditos_medidos_resposta": self.creditos_medidos_resposta,
            "chamadas_medidas_resposta": self.chamadas_medidas_resposta,
            "chamadas_estimadas_padrao": self.chamadas_estimadas_padrao,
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
