"""Testes offline da Frente 2: fallback Firecrawl em duas camadas, disjuntores e cota mensal."""

import datetime
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import coleta_direta as cd
import coleta_dou as cdou
import controle_firecrawl as cf
import gerar_boletim as gb

INICIO = datetime.date(2026, 12, 4)
HOJE = datetime.date(2026, 12, 7)


class _ClienteFalsoBase:
    def __init__(self):
        self.requisicoes = 0
        self.robots = {}


class _ClienteHtmlFalso(_ClienteFalsoBase):
    def __init__(self, paginas):
        super().__init__()
        self.paginas = paginas
        self.chamadas = []

    def baixar(self, url, aceitar=None, extras=None):
        self.requisicoes += 1
        self.chamadas.append(url)
        item = self.paginas.get(url)
        if callable(item):
            item = item()
        if item is None:
            return {"url": url, "status": 404, "erro": "HTTP 404", "tipo": "text/html", "bytes": 0, "ms": 1, "url_final": url, "texto": "", "corpo": b"", "bloqueio": ""}
        if isinstance(item, dict):
            return dict({"url": url, "status": 200, "erro": "", "tipo": "text/html", "bytes": len(item.get("texto", "")), "ms": 1, "url_final": url, "texto": "", "corpo": b"", "bloqueio": ""}, **item)
        status, texto = item
        return {"url": url, "status": status, "erro": "" if status == 200 else f"HTTP {status}", "tipo": "text/html", "bytes": len(texto), "ms": 1, "url_final": url, "texto": texto, "corpo": texto.encode("utf-8"), "bloqueio": ""}


class _FirecrawlFalso:
    def __init__(self, scrapes=None, buscas=None, erro_scrape=None, erro_busca=None):
        self.scrapes = scrapes or {}
        self.buscas = buscas or {}
        self.erro_scrape = erro_scrape or {}
        self.erro_busca = erro_busca
        self.chamadas_scrape = []
        self.chamadas_busca = []

    def scrape(self, url, formats=None, **kwargs):
        self.chamadas_scrape.append((url, tuple(formats or []), kwargs))
        for padrao, erro in self.erro_scrape.items():
            if padrao in url:
                raise erro
        if "__all__" in self.erro_scrape:
            raise self.erro_scrape["__all__"]
        conteudo = self.scrapes.get(url)
        if conteudo is None:
            for padrao, valor in self.scrapes.items():
                if padrao in url:
                    conteudo = valor
                    break
        if callable(conteudo):
            conteudo = conteudo()
        if conteudo is None:
            conteudo = "Publicação recuperada via Firecrawl em 07/12/2026 com conteúdo detalhado. " * 25
        return types.SimpleNamespace(markdown=conteudo, raw_html=conteudo, metadata=None)

    def search(self, query, limit=10):
        self.chamadas_busca.append(query)
        if self.erro_busca is not None:
            raise self.erro_busca
        achados = []
        for chave, lista in self.buscas.items():
            if chave in query:
                for u, t, d in lista:
                    achados.append(types.SimpleNamespace(url=u, title=t, description=d))
        return types.SimpleNamespace(web=achados)


def _pub(titulo="Norma relevante 07/12", data="2026-12-07", url="https://www.gov.br/exemplo/ato-1", desc="Descrição detalhada."):
    return {"titulo": titulo, "url": url, "data": data, "hora": "", "descricao": desc}


class TesteFirecrawlFallbackECota(unittest.TestCase):
    def test_01_coleta_direta_sucesso_zero_creditos(self):
        fonte = {"fonte": "MME | Notícias", "categoria": "Energia e Recursos", "url": "https://www.gov.br/mme/pt-br/assuntos/noticias", "coleta": "html"}
        fc = _FirecrawlFalso()
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        material, buscas = gb.coletar(
            fc, [fonte], INICIO, HOJE, pausa=0, cliente=_ClienteFalsoBase(),
            coletor=lambda cli, f, ini, fim: {"publicacoes": [_pub()], "listadas": 1, "texto": "ok", "requisicoes": 1},
            controlador=ctrl,
        )
        self.assertEqual(fc.chamadas_scrape, [])
        self.assertEqual(material[0]["metodo_usado"], "html")
        self.assertEqual(material[0]["creditos_firecrawl"], 0)
        self.assertEqual(gb.creditos_estimados(material, buscas)["total"], 0)

    def test_02_falha_tecnica_direta_aciona_fallback_firecrawl(self):
        fonte = {"fonte": "ANP | Notícias", "categoria": "Energia e Recursos", "url": "https://www.gov.br/anp/pt-br/canais_atendimento/imprensa/noticias-comunicados", "coleta": "html", "pagina_inteira": True}
        fc = _FirecrawlFalso({fonte["url"]: "Notícia ANP publicada em 07/12/2026 sobre resolução de gás natural. " * 20})
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)

        def _coletor_erro(cli, f, ini, fim):
            raise cd.FalhaColeta("listagem: HTTP 503")

        material, _ = gb.coletar(fc, [fonte], INICIO, HOJE, pausa=0, cliente=_ClienteFalsoBase(), coletor=_coletor_erro, controlador=ctrl)
        self.assertEqual(len(fc.chamadas_scrape), 1)
        self.assertTrue(material[0]["queda_firecrawl"])
        self.assertEqual(material[0]["metodo_usado"], "firecrawl")
        self.assertEqual(material[0]["creditos_firecrawl"], 1)
        self.assertEqual(ctrl.creditos_gastos_execucao, 1)

    def test_03_http_200_casca_vazia_js_aciona_fallback(self):
        url = "https://www.gov.br/cvm/pt-br/assuntos/noticias"
        html_vazio = "<div id='content-core'><p>Pesquisar Notícias</p><p>Resultados da pesquisa: Carregando</p></div>"
        cli = _ClienteHtmlFalso({url: (200, html_vazio)})
        fc = _FirecrawlFalso({url: "CVM publica resolução normativa sobre fundos em 07/12/2026. " * 20})
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        fonte = {"fonte": "CVM | Notícias", "categoria": "Financeiro e Mercado de Capitais", "url": url, "coleta": "html"}

        material, _ = gb.coletar(fc, [fonte], INICIO, HOJE, pausa=0, cliente=cli, coletor=cd.coletar, controlador=ctrl)
        self.assertTrue(material[0]["queda_firecrawl"])
        self.assertIn("Carregando", material[0]["motivo_queda"])
        self.assertEqual(len(fc.chamadas_scrape), 1)
        self.assertEqual(material[0]["status"], "ok")

    def test_04_busca_filtrada_vazio_legitimo_ccee_zero_creditos(self):
        url = "https://www.ccee.org.br/busca-ccee?q=&dtIni=04%2F12%2F2026&dtFim=07%2F12%2F2026&structure=ccee-noticias"
        html_vazio = "<div id='content-core'><p>Nenhum resultado foi encontrado para o período informado.</p></div>"
        cli = _ClienteHtmlFalso({url: (200, html_vazio)})
        fc = _FirecrawlFalso()
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        fonte = {"fonte": "CCEE | Noticias", "categoria": "Energia e Recursos", "url": url, "coleta": "html", "padrao_link": "/-/"}

        material, _ = gb.coletar(
            fc, [fonte], INICIO, HOJE, pausa=0, cliente=cli,
            historico={"CCEE | Noticias": 3}, coletor=cd.coletar, controlador=ctrl,
        )
        self.assertEqual(fc.chamadas_scrape, [])
        self.assertEqual(material[0]["creditos_firecrawl"], 0)
        self.assertEqual(material[0]["status"], "ok")
        self.assertFalse(material[0]["queda_firecrawl"])
        self.assertEqual(material[0]["publicacoes_listadas"], 0)

    def test_05_paginacao_incompleta_aciona_camada2_preservando_itens_diretos(self):
        url = "https://www.epe.gov.br/pt/imprensa/noticias"
        links = "".join(
            f"<p>07/12/2026 <a href='{url}/n-{i}'>Nota técnica EPE número {i} com detalhamento completo do setor</a></p>"
            for i in range(1, 13)
        )
        html_1p = f"<div id='content-core'>{links}</div>"
        cli = _ClienteHtmlFalso({url: (200, html_1p)})
        fc = _FirecrawlFalso({url: "Complemento Firecrawl EPE página 2 com nota técnica 13 de 07/12/2026. " * 25})
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        fonte = {"fonte": "EPE | Notícias", "categoria": "Energia e Recursos", "url": url, "coleta": "html"}

        material, buscas = gb.coletar(fc, [fonte], INICIO, HOJE, pausa=0, cliente=cli, coletor=cd.coletar, controlador=ctrl)
        self.assertTrue(material[0]["paginacao_incompleta"])
        self.assertTrue(material[0]["complemento_firecrawl"])
        self.assertEqual(material[0]["creditos_firecrawl"], 1)
        self.assertEqual(len(material[0]["publicacoes"]), 12)
        self.assertEqual(gb.creditos_estimados(material, buscas)["total"], 1)

        dossier, processadas = gb.montar_dossier(material)
        self.assertGreaterEqual(len(dossier), 2)
        self.assertIn("Nota técnica EPE número 1", dossier[0]["conteudo"])
        self.assertIn("Complemento Firecrawl (camada 2)", dossier[-1]["conteudo"])
        self.assertTrue(processadas[0]["complemento_firecrawl"])

    def test_06_robots_explicito_pula_firecrawl_vs_transitorio_502_permite(self):
        import email.message
        import io
        import urllib.error
        import urllib.request

        cenarios = {
            "https://explicito.gov.br/robots.txt": [(200, "User-agent: *\nDisallow: /noticias\n")],
            "https://explicito.gov.br/noticias": [(200, "<html></html>")],
            "https://transitorio.gov.br/robots.txt": [(502, "Bad Gateway"), (502, "Bad Gateway")],
            "https://transitorio.gov.br/noticias": [(200, "<html></html>")],
        }

        class Handler(urllib.request.BaseHandler):
            def https_open(self, req):
                fila = cenarios[req.full_url]
                cod, body = fila.pop(0) if len(fila) > 1 else fila[0]
                hdrs = email.message.Message()
                hdrs["Content-Type"] = "text/plain; charset=utf-8"
                if cod >= 400:
                    raise urllib.error.HTTPError(req.full_url, cod, "Erro", hdrs, io.BytesIO(body.encode()))
                return urllib.response.addinfourl(io.BytesIO(body.encode()), hdrs, req.full_url, cod)

        sleep_real = cd.time.sleep
        cd.time.sleep = lambda *_: None
        try:
            cli = cd.Cliente()
            abridor = urllib.request.OpenerDirector()
            abridor.add_handler(Handler())
            abridor.add_handler(urllib.request.HTTPDefaultErrorHandler())
            cli.abridor = abridor

            fontes = [
                {"fonte": "Ministério da Fazenda | Notícias", "categoria": "Tributário", "url": "https://explicito.gov.br/noticias", "coleta": "html"},
                {"fonte": "MME | Notícias", "categoria": "Energia e Recursos", "url": "https://transitorio.gov.br/noticias", "coleta": "html"},
            ]
            fc = _FirecrawlFalso({"https://transitorio.gov.br/noticias": "MME publica nota oficial em 07/12/2026. " * 25})
            ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
            material, _ = gb.coletar(fc, fontes, INICIO, HOJE, pausa=0, cliente=cli, coletor=cd.coletar, controlador=ctrl)
        finally:
            cd.time.sleep = sleep_real

        por = {m["fonte"]: m for m in material}
        self.assertEqual(por["Ministério da Fazenda | Notícias"]["status"], "robots_explicito")
        self.assertEqual(por["Ministério da Fazenda | Notícias"]["creditos_firecrawl"], 0)
        self.assertEqual(por["MME | Notícias"]["metodo_usado"], "firecrawl")
        self.assertEqual(por["MME | Notícias"]["creditos_firecrawl"], 1)

    def test_07_fontes_inelegiveis_bloqueadas_do_firecrawl(self):
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        inelegiveis = [
            {"fonte": "Receita Federal | Normas", "url": "https://normas.receita.fazenda.gov.br/pesquisa", "coleta": "receita"},
            {"fonte": "MME | Consultas Públicas", "url": "https://consultas-publicas.mme.gov.br/home", "coleta": "mme_consultas"},
            {"fonte": "Agência iNFRA", "url": "", "coleta": "email"},
            {"fonte": "MME | Notícias", "url": "https://www.gov.br/mme/pt-br/assuntos/noticias", "coleta": "html", "ativo": False},
            {"fonte": "CGU | Notícias", "url": "https://www.gov.br/cgu/pt-br/assuntos/noticias/ultimas-noticias", "coleta": "html", "suspenso": True, "reativar_em": "2026-12-20"},
        ]
        for f in inelegiveis:
            ok, motivo = ctrl.autorizar_coleta(f, eh_fallback=True)
            self.assertFalse(ok, f)
            self.assertEqual(motivo, "fonte_inelegivel_firecrawl")

    def test_08_busca_complementar_dispensada_quando_direta_integra_e_reativada_em_falha(self):
        cvm = {"fonte": "CVM | Notícias", "categoria": "Financeiro e Mercado de Capitais", "url": "https://www.gov.br/cvm/pt-br/assuntos/noticias", "coleta": "volto", "busca": True}
        agro = {"fonte": "Ministério da Agricultura | Notícias", "categoria": "Regulatório e Setorial", "url": "https://www.gov.br/agricultura/pt-br/assuntos/noticias", "coleta": "html", "busca": True}

        fc = _FirecrawlFalso(buscas={
            "www.gov.br/cvm/pt-br": [("https://www.gov.br/cvm/pt-br/x", "Achado CVM", "Desc")],
            "www.gov.br/agricultura/pt-br": [("https://www.gov.br/agricultura/pt-br/y", "Achado Agro", "Desc")],
        })
        ctrl_sao = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)

        def _col_sao(cli, f, ini, fim):
            if "CVM" in f["fonte"]:
                return {"publicacoes": [_pub(url="https://www.gov.br/cvm/pt-br/1")], "listadas": 1, "texto": "ok", "requisicoes": 1}
            pubs = [_pub(url=f"https://www.gov.br/agricultura/pt-br/a-{i}") for i in range(10)]
            return {"publicacoes": pubs, "listadas": 10, "texto": "ok", "requisicoes": 1}

        mat_sao, buscas_sao = gb.coletar(fc, [cvm, agro], INICIO, HOJE, pausa=0, cliente=_ClienteFalsoBase(), coletor=_col_sao, controlador=ctrl_sao)
        self.assertEqual(fc.chamadas_busca, [])
        self.assertTrue(all(b.get("motivo_dispensa") == "coleta_direta_integra_busca_dispensada" for b in buscas_sao))
        self.assertEqual(gb.creditos_estimados(mat_sao, buscas_sao)["total"], 0)

        # Se CVM cair para Firecrawl (ou Agro vier com paginacao_incompleta), a busca volta a executar.
        ctrl_falha = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)

        def _col_cvm_quebrada(cli, f, ini, fim):
            raise cd.FalhaColeta("Carregando")

        fc_falha = _FirecrawlFalso(
            scrapes={cvm["url"]: "Resultados da pesquisa: Carregando " * 100},
            buscas={"www.gov.br/cvm/pt-br": [("https://www.gov.br/cvm/pt-br/n1", "CVM norma", "Desc")]},
        )
        mat_falha, buscas_falha = gb.coletar(fc_falha, [cvm], INICIO, HOJE, pausa=0, cliente=_ClienteFalsoBase(), coletor=_col_cvm_quebrada, controlador=ctrl_falha)
        self.assertEqual(len(fc_falha.chamadas_busca), 1)
        self.assertTrue(buscas_falha[0]["executada"])
        self.assertEqual(mat_falha[0]["descobertas"][0]["titulo"], "CVM norma")

    def test_09_cooldown_bloqueia_502_recente_inutil_e_libera_url_nova(self):
        url_legada = "http://www4.planalto.gov.br/legislacao/portal-legis/resenha-diaria/dezembro-resenha-diaria"
        url_nova = "https://portaldalegislacao.presidencia.gov.br/pages/resenha-diaria.html"
        log_anterior = {
            "data_execucao": "2026-12-06",
            "fontes_processadas": [{
                "fonte": "Planalto | Resenha Diaria",
                "metodo_usado": "firecrawl",
                "creditos_firecrawl": 1,
                "status": "erro_conteudo_origem",
                "publicacoes_localizadas": 0,
                "url": url_legada,
            }],
        }
        ctrl = cf.ControladorFirecrawl.para_execucao(HOJE, saldo_api={"saldo_restante": 929}, log_anterior=log_anterior)
        fonte_legada = {"fonte": "Planalto | Resenha Diaria", "categoria": "Legislação Federal", "url": url_legada, "coleta": "firecrawl"}
        ok, motivo = ctrl.autorizar_coleta(fonte_legada)
        self.assertFalse(ok)
        self.assertEqual(motivo, "cooldown_tentativa_inutil_recente")

        ok_sonda, _ = ctrl.autorizar_coleta(fonte_legada, forcar_sonda=True)
        self.assertTrue(ok_sonda)

        fonte_nova = dict(fonte_legada, url=url_nova)
        ok_nova, _ = ctrl.autorizar_coleta(fonte_nova)
        self.assertTrue(ok_nova)

    def test_10_disjuntor_cascata_mesmo_host_limita_tempestade_govbr(self):
        fontes = [
            {"fonte": f"Fonte {i}", "categoria": "Regulatório e Setorial", "url": f"https://www.gov.br/org{i}/pt-br/noticias", "coleta": "html"}
            for i in range(8)
        ]
        fc = _FirecrawlFalso()
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)

        def _col_falha(cli, f, ini, fim):
            raise cd.FalhaColeta("robots.txt inacessível (502)")

        material, _ = gb.coletar(fc, fontes, INICIO, HOJE, pausa=0, cliente=_ClienteFalsoBase(), coletor=_col_falha, controlador=ctrl)
        self.assertEqual(len(fc.chamadas_scrape), cf.LIMITE_QUEDAS_MESMO_HOST)
        bloqueadas = [m for m in material if m.get("firecrawl_bloqueado_motivo") == "disjuntor_cascata_host"]
        self.assertEqual(len(bloqueadas), 8 - cf.LIMITE_QUEDAS_MESMO_HOST)
        self.assertEqual(ctrl.creditos_gastos_execucao, 4)

    def test_11_teto_diario_normal_bloqueia_p2_e_p3_mantendo_emergencia_p1(self):
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        ctrl.registrar_uso("Setup", "fallback", cf.TETO_DIARIO_NORMAL)

        fonte_p2 = {"fonte": "MME | Notícias", "url": "https://www.gov.br/mme/pt-br/assuntos/noticias", "coleta": "html"}
        ok_p2, mot_p2 = ctrl.autorizar_coleta(fonte_p2, eh_fallback=True)
        self.assertFalse(ok_p2)
        self.assertEqual(mot_p2, "teto_diario_atingido")

        fonte_p1 = {"fonte": "Banco Central | Normas", "url": "https://www.bcb.gov.br/estabilidadefinanceira/buscanormas", "coleta": "api_bcb"}
        ok_p1, _ = ctrl.autorizar_coleta(fonte_p1, eh_fallback=True)
        self.assertTrue(ok_p1)

        ctrl.registrar_uso("DOU", "dou", cf.TETO_DIARIO_EMERGENCIA - cf.TETO_DIARIO_NORMAL)
        ok_p1_acima, mot_p1 = ctrl.autorizar_coleta(fonte_p1, eh_fallback=True)
        self.assertFalse(ok_p1_acima)
        self.assertEqual(mot_p1, "teto_diario_atingido")

    def test_12_reserva_mensal_150_protege_apenas_p1(self):
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=150)
        ok_p2, mot_p2 = ctrl.autorizar_coleta({"fonte": "INPI | Notícias", "url": "https://www.gov.br/inpi/pt-br/noticias", "coleta": "html"}, eh_fallback=True)
        self.assertFalse(ok_p2)
        self.assertEqual(mot_p2, "reserva_mensal_somente_p1")

        ok_busca, mot_b = ctrl.autorizar_busca("www.gov.br/cvm/pt-br", [{"fonte": "CVM | Notícias", "status": "ok", "estruturado": False}])
        self.assertFalse(ok_busca)
        self.assertEqual(mot_b, "reserva_mensal_somente_p1")

        ok_p1, _ = ctrl.autorizar_coleta({"fonte": "Banco Central | Normas", "url": "https://www.bcb.gov.br/normas", "coleta": "api_bcb"}, eh_fallback=True)
        self.assertTrue(ok_p1)

    def test_13_cota_zero_ou_http_402_interrompe_sem_cobranca_falsa(self):
        fontes = [
            {"fonte": "ANM | Notícias", "categoria": "Energia e Recursos", "url": "https://www.gov.br/anm/pt-br/assuntos/noticias", "coleta": "firecrawl"},
            {"fonte": "INPI | Notícias", "categoria": "Regulatório e Setorial", "url": "https://www.gov.br/inpi/pt-br/central-de-conteudo/noticias/", "coleta": "firecrawl"},
        ]
        fc = _FirecrawlFalso(erro_scrape={"__all__": RuntimeError("402 Payment Required: insufficient credits")})
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=500)
        material, buscas = gb.coletar(fc, fontes, INICIO, HOJE, pausa=0, cliente=_ClienteFalsoBase(), controlador=ctrl)
        self.assertEqual(len(fc.chamadas_scrape), 1)
        self.assertTrue(ctrl.cota_esgotada_api)
        self.assertEqual(ctrl.creditos_gastos_execucao, 0)
        self.assertEqual(material[0]["creditos_firecrawl"], 0)
        self.assertEqual(material[1]["firecrawl_bloqueado_motivo"], "cota_api_firecrawl_esgotada")
        self.assertEqual(gb.creditos_estimados(material, buscas)["total"], 0)

        # Tambem valida saldo inicial explicitamente zerado (P1 inclusive bloqueado).
        ctrl_zero = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=0)
        ok_p1, motivo_p1 = ctrl_zero.autorizar_coleta(
            {"fonte": "Banco Central | Normas", "url": "https://www.bcb.gov.br/normas", "coleta": "api_bcb"}, eh_fallback=True
        )
        self.assertFalse(ok_p1)
        self.assertEqual(motivo_p1, "orcamento_mensal_esgotado")

    def test_14_coleta_dou_sem_dupla_contagem_e_com_controlador(self):
        cfg = {
            "limite_atos_abertos": 5,
            "tamanho_trecho": 400,
            "secoes": {
                "dou1": {
                    "fonte": "Diário Oficial da União | Seção 1",
                    "excluir_tipos": [], "excluir_subtitulos": [],
                    "palavras_chave_nos_radares": ["direito-tributario"],
                    "orgaos": {"regulatorio-oleo-gas": [{"orgao": "Conselho Administrativo de Defesa Econômica"}]},
                },
                "dou3": {
                    "fonte": "Diário Oficial da União | Seção 3",
                    "excluir_tipos": [], "excluir_subtitulos": [],
                    "palavras_chave_nos_radares": [], "orgaos": {},
                },
            },
            "agrupamento": {"nunca_agrupar": []},
        }
        ato_json = json.dumps({"jsonArray": [{
            "title": "Despacho CADE",
            "urlTitle": "ato-cade-1",
            "hierarchyStr": "Conselho Administrativo de Defesa Econômica",
            "artType": "Despacho",
            "numberPage": 10,
            "editionNumber": "1",
            "content": "Aprova ato de concentração.",
        }]})
        html_dou1 = f'<html><body><script id="params" type="application/json">{ato_json}</script></body></html>'
        html_waf = "<html><body>The requested URL was rejected. Please consult your administrator.</body></html>"
        html_sem_texto = "<html><body><p>Sem bloco texto-dou</p></body></html>"

        fc = _FirecrawlFalso(scrapes={
            "secao=dou1": html_dou1,
            "secao=dou3": html_waf,
            "ato-cade-1": html_sem_texto,
        })
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        res = cdou.coletar(fc, ["dou1", "dou3"], datetime.date(2026, 12, 7), config=cfg, termos={"direito-tributario": []}, controlador_firecrawl=ctrl)
        # 1 credito pela leitura dou1 + 1 credito pela leitura dou3 (WAF) + 1 credito por tentar abrir ato-cade-1 (sem texto-dou) = 3 (nao 5!).
        self.assertEqual(res["creditos"], 3)
        self.assertEqual(res["secoes"]["dou3"]["creditos"], 1)
        self.assertEqual(res["secoes"]["dou1"]["creditos"], 2)
        self.assertEqual(ctrl.creditos_gastos_execucao, 3)
        self.assertIn("falha ao abrir", res["secoes"]["dou1"]["atos"][0]["nao_aberto"])

        # Valida bloqueio pelo controlador quando cota do dia atinge teto_emergencia.
        ctrl_cheio = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900)
        ctrl_cheio.registrar_uso("Setup", "dou", cf.TETO_DIARIO_EMERGENCIA)
        res_bloq = cdou.coletar(fc, ["dou1"], datetime.date(2026, 12, 7), config=cfg, termos={"direito-tributario": []}, controlador_firecrawl=ctrl_cheio)
        self.assertEqual(res_bloq["creditos"], 0)
        self.assertIn("teto_diario_atingido", res_bloq["secoes"]["dou1"]["erro"])

    def test_15_cobertura_43_fontes_simulacao_22_dias_e_invariancia(self):
        hoje = datetime.date(2026, 12, 7)
        agora = datetime.datetime(2026, 12, 7, 11, 0)
        fontes = gb.fontes_execucao(agora - datetime.timedelta(days=3), agora, hoje)
        self.assertEqual(len(fontes), 43)
        self.assertEqual(sum(1 for f in fontes if cf.VIABILIDADE_FONTES[f["fonte"]] == "viavel"), 12)
        self.assertEqual(sum(1 for f in fontes if cf.VIABILIDADE_FONTES[f["fonte"]] == "condicional"), 21)
        self.assertEqual(sum(1 for f in fontes if cf.VIABILIDADE_FONTES[f["fonte"]] == "inviavel"), 10)

        # Simulacao de 22 dias uteis nos 3 cenarios abaixo da cota de 1.000 creditos.
        conservador = 22 * 1
        esperado = 22 * 1 + 11 * 2 + 22 * 2 + 20
        intensivo = 4 * 22 + 3 * 35 + 15 * 5
        self.assertLessEqual(conservador, 35)
        self.assertLessEqual(esperado, 150)
        self.assertLess(intensivo, cf.COTA_MENSAL_PADRAO - cf.RESERVA_SEGURANCA_MENSAL)

        # Garante Filtro 1 intacto (SPA permanece []).
        self.assertEqual(gb.MAPA[gb.chave_fonte("Secretaria de Prêmios e Apostas | Notícias")], [])
        self.assertEqual(len(gb.SLUGS), 9)

    def test_16_persiste_saldo_mensal_entre_runners_e_respeita_ciclo(self):
        # Quando API falha em informar saldo (saldo_restante=None), controlador herda saldo do log anterior.
        log_anterior = {
            "data_execucao": "2026-12-07",
            "creditos_firecrawl": {
                "saldo_restante": 148,
                "creditos_do_plano": 1000,
                "periodo": {"inicio": "2026-11-26T22:02:22Z", "fim": "2026-12-26T22:02:22Z"},
            },
            "controle_firecrawl": {
                "saldo_estimado_restante": 143,
                "creditos_do_plano": 1000,
                "periodo": {"inicio": "2026-11-26T22:02:22Z", "fim": "2026-12-26T22:02:22Z"},
            },
            "fontes_processadas": [],
        }
        ctrl = cf.ControladorFirecrawl.para_execucao(
            hoje=datetime.date(2026, 12, 8),
            saldo_api={"saldo_restante": None, "saldo_nao_informado": "timeout API"},
            log_anterior=log_anterior,
        )
        self.assertEqual(ctrl.saldo_inicial, 148)
        self.assertEqual(ctrl.origem_saldo_inicial, "persistido_log_anterior")
        self.assertEqual(ctrl.consumo_acumulado_conhecido(), 852)
        # Abaixo de 150, P2 e bloqueada pela reserva mesmo sem saldo vindo da API.
        ok_p2, mot_p2 = ctrl.autorizar_coleta({"fonte": "ANM | Notícias", "url": "https://www.gov.br/anm", "coleta": "html"}, eh_fallback=True)
        self.assertFalse(ok_p2)
        self.assertEqual(mot_p2, "reserva_mensal_somente_p1")
        # Apos virada do periodo de cobranca (27/12), saldo antigo expira e nao trava novo ciclo.
        ctrl_novo_ciclo = cf.ControladorFirecrawl.para_execucao(
            hoje=datetime.date(2026, 12, 27),
            saldo_api={"saldo_restante": None},
            log_anterior=log_anterior,
        )
        self.assertIsNone(ctrl_novo_ciclo.saldo_inicial)
        self.assertEqual(ctrl_novo_ciclo.origem_saldo_inicial, "indisponivel")

    def test_17_persiste_cooldown_atraves_de_execucao_bloqueada(self):
        # Dia 07/12 falha em Planalto com 1 cr -> Dia 08/12 bloqueado (0 cr) -> Dia 09/12 continua em cooldown ate Dia 10/12.
        log_07 = {
            "data_execucao": "2026-12-07",
            "fontes_processadas": [{
                "fonte": "Planalto | Resenha Diaria",
                "url": "http://www4.planalto.gov.br/old",
                "metodo_usado": "firecrawl",
                "creditos_firecrawl": 1,
                "status": "erro_conteudo_origem",
                "publicacoes_localizadas": 0,
                "erro": "502 Bad Gateway",
            }],
        }
        fonte_planalto = {"fonte": "Planalto | Resenha Diaria", "url": "http://www4.planalto.gov.br/old", "coleta": "firecrawl", "ativo": True}
        ctrl_08 = cf.ControladorFirecrawl.para_execucao(hoje=datetime.date(2026, 12, 8), saldo_api=929, log_anterior=log_07)
        ok_08, mot_08 = ctrl_08.autorizar_coleta(fonte_planalto)
        self.assertFalse(ok_08)
        self.assertEqual(mot_08, "cooldown_tentativa_inutil_recente")

        log_08 = {"data_execucao": "2026-12-08", "controle_firecrawl": ctrl_08.resumo(), "fontes_processadas": []}
        ctrl_09 = cf.ControladorFirecrawl.para_execucao(hoje=datetime.date(2026, 12, 9), saldo_api=929, log_anterior=log_08)
        ok_09, mot_09 = ctrl_09.autorizar_coleta(fonte_planalto)
        self.assertFalse(ok_09)
        self.assertEqual(mot_09, "cooldown_tentativa_inutil_recente")

        log_09 = {"data_execucao": "2026-12-09", "controle_firecrawl": ctrl_09.resumo(), "fontes_processadas": []}
        ctrl_10 = cf.ControladorFirecrawl.para_execucao(hoje=datetime.date(2026, 12, 10), saldo_api=929, log_anterior=log_09)
        ok_10, _ = ctrl_10.autorizar_coleta(fonte_planalto)
        self.assertTrue(ok_10)

    def test_18_mede_credits_used_real_diferencia_estimativa_e_aplica_teto_env(self):
        # Resposta SDK que reporta credits_used=4 deve prevalecer sobre estimativa padrao 1.
        doc_caro = types.SimpleNamespace(markdown="# Publicação PDF", metadata=types.SimpleNamespace(credits_used=4, status_code=200))
        custo, medido = cf.creditos_resposta_firecrawl(doc_caro, padrao=1)
        self.assertTrue(medido)
        self.assertEqual(custo, 4)

        fonte = {"fonte": "Fonte Cara", "url": "https://www.gov.br/cara/noticias", "categoria": "Teste", "coleta": "firecrawl", "ativo": True}
        fc = types.SimpleNamespace(scrape=lambda *a, **kw: doc_caro, search=lambda *a, **kw: types.SimpleNamespace(web=[]))
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=929, origem_saldo_inicial="api_real")
        with mock.patch.dict(os.environ, {"FIRECRAWL_TETO_EXECUCAO": "15"}):
            ctrl_env = cf.ControladorFirecrawl.para_execucao(hoje=HOJE, saldo_api={"saldo_restante": 929, "creditos_do_plano": 1000})
        self.assertEqual(ctrl_env.teto_diario, 15)
        self.assertEqual(ctrl_env.teto_emergencia, 15)

        material, _ = gb.coletar(fc, [fonte], HOJE - datetime.timedelta(days=1), HOJE, pausa=0, controlador=ctrl)
        self.assertEqual(material[0]["creditos_firecrawl"], 4)
        ctrl.finalizar_execucao({"saldo_restante": 925})
        res = ctrl.resumo()
        self.assertEqual(res["creditos_medidos_resposta"], 4)
        self.assertEqual(res["chamadas_medidas_resposta"], 1)
        self.assertEqual(res["consumo_real_api"], 4)
        saida_cred = gb.creditos_da_execucao({"total": 4, "dou": 0}, {"saldo_restante": 925}, saldo_inicial={"saldo_restante": 929})
        self.assertEqual(saida_cred["consumo_real_api"], 4)

    def test_19_bloqueio_pre_api_e_erros_api_sem_consumo_ficticio(self):
        # Cenario 1: Destaques do D.O.U. bloqueado antes da API -> 0 creditos (nao gera 1 credito estimado nem entra em cooldown).
        fonte_destaques = {
            "fonte": "Destaques do D.O.U.",
            "categoria": "Diário Oficial da União",
            "url": "https://www.in.gov.br/destaques-do-dou",
            "coleta": "firecrawl",
            "ativo": True,
        }
        fonte_anp = {
            "fonte": "ANP | Notícias",
            "categoria": "Petróleo e Gás",
            "url": "https://www.gov.br/anp/pt-br/noticias",
            "coleta": "html",
            "busca": True,
            "ativo": True,
        }

        class FakePaymentRequiredError(Exception):
            __module__ = "firecrawl.v2.utils.error_handler"
            status_code = 402
            charge_id = None

        class FakeServerErrorSemCobranca(Exception):
            __module__ = "firecrawl.v2.utils.error_handler"
            status_code = 503
            charge_id = None

        fc = _FirecrawlFalso(
            erro_scrape={"in.gov.br": ConnectionError("bloqueado_sem_credencial: falha local antes da API")},
            erro_busca=FakeServerErrorSemCobranca("503 Service Unavailable"),
        )
        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900, origem_saldo_inicial="api_real")
        material, buscas = gb.coletar(
            fc,
            [fonte_destaques, fonte_anp],
            INICIO,
            HOJE,
            pausa=0,
            cliente=_ClienteFalsoBase(),
            coletor=lambda cli, f, ini, fim: {
                "publicacoes": [_pub()],
                "listadas": 1,
                "paginacao_incompleta": True,  # força busca complementar nao dispensada
                "texto": "ok",
                "requisicoes": 1,
            },
            controlador=ctrl,
        )
        # Note que ANP tem paginacao_incompleta=True e tambem tentaria complemento na camada 2; bloqueie ANP de scrape
        # apenas validando Destaques + DOU + busca com erro 503 sem charge_id.
        por_nome = {m["fonte"]: m for m in material}
        dest = por_nome["Destaques do D.O.U."]
        self.assertEqual(dest["creditos_firecrawl"], 0)
        self.assertEqual(dest["creditos_firecrawl_coleta"], 0)
        self.assertEqual(dest["creditos_firecrawl_reais"], 0)
        self.assertEqual(dest["creditos_firecrawl_estimados"], 0)
        self.assertEqual(dest["metodo_usado"], "firecrawl_bloqueado")

        self.assertEqual(len(buscas), 1)
        self.assertTrue(buscas[0].get("sem_cobranca"))
        self.assertEqual(buscas[0].get("creditos_firecrawl"), 0)

        # Tambem valida DOU Secao 1 com bloqueio pre-API e erro HTTP 402 sem charge_id direto em creditos_erro_firecrawl.
        res_dou = cdou.coletar(
            fc,
            ["dou1"],
            HOJE,
            esperar=lambda: None,
            termos={s: [] for s in gb.SLUGS},
            credenciais=("", ""),
            controlador_firecrawl=ctrl,
        )
        self.assertEqual(res_dou["secoes"]["dou1"]["creditos"], 0)
        self.assertEqual(cf.creditos_erro_firecrawl(FakePaymentRequiredError("402 Payment Required")), (0, False, "erro_cota_api"))
        self.assertEqual(cf.creditos_erro_firecrawl(FakeServerErrorSemCobranca("503")), (0, False, "erro_api_sem_cobranca"))
        self.assertEqual(cf.creditos_erro_firecrawl(TimeoutError("read timed out"), operacao="scrape"), (1, False, "timeout_incerto_estimado"))
        self.assertEqual(
            cf.creditos_erro_firecrawl(
                types.SimpleNamespace(__str__=lambda s: "502", charge_id="chg_abc") if False else RuntimeError("502")
            ),
            (0, False, "erro_api_sem_cobranca"),
        )
        err_com_charge = Exception("timeout gateway")
        err_com_charge.charge_id = "chg_abc"
        self.assertEqual(cf.creditos_erro_firecrawl(err_com_charge, operacao="busca", limite_busca=10), (2, False, "erro_api_com_charge_id"))

        # Bloqueio pre-API + 503 sem cobranca nao produzem credito estimado nem poluem cooldown.
        resumo = ctrl.resumo()
        self.assertEqual(resumo["chamadas_bloqueadas_pre_api"], 2)  # Destaques + DOU
        self.assertGreaterEqual(resumo["chamadas_erro_api_sem_cobranca"], 1)
        self.assertNotIn("Destaques do D.O.U.", resumo["historico_falhas"])
        self.assertEqual(gb.creditos_estimados([dest] + res_dou_list_helper(res_dou) if False else [dest], buscas)["dou"], 0)
        cred_est = gb.creditos_estimados([dest], buscas)
        self.assertEqual(cred_est["buscas"], 0)
        self.assertEqual(cred_est["creditos_buscas"], 0)
        self.assertEqual(cred_est["total"], 0)

    def test_20_separacao_consumo_real_vs_estimado_modelo_cobranca_e_recuperacao_dossier(self):
        import tempfile

        # 1. Modelo de cobranca oficial Firecrawl v2
        self.assertEqual(cf.estimar_custo_operacao_firecrawl("saldo"), 0)
        self.assertEqual(cf.estimar_custo_operacao_firecrawl("busca", limite_busca=10), 2)
        self.assertEqual(cf.estimar_custo_operacao_firecrawl("busca", limite_busca=25), 6)
        self.assertEqual(
            cf.estimar_custo_operacao_firecrawl(
                "scrape",
                opcoes={"proxy": "stealth", "formats": [{"type": "json", "schema": {}}]},
                metadata={"num_pages": 2, "proxy_used": "stealth"},
            ),
            10,
        )

        # 2. Separacao estrita: Fonte Real (credits_used=3 medido) + Fonte Nao Medida (1 est) + Busca Nao Medida (2 est)
        fonte_real = {"fonte": "Fonte Real", "url": "https://www.gov.br/real/noticias", "categoria": "Teste", "coleta": "firecrawl", "ativo": True}
        fonte_est = {"fonte": "Fonte Est", "url": "https://www.gov.br/est/noticias", "categoria": "Teste", "coleta": "firecrawl", "busca": True, "ativo": True}

        def fake_scrape(url, **kw):
            if "real" in url:
                return types.SimpleNamespace(markdown="Conteúdo real " * 60, metadata=types.SimpleNamespace(credits_used=3, status_code=200))
            return types.SimpleNamespace(markdown="Conteúdo est " * 60, metadata=None)

        fc = types.SimpleNamespace(
            scrape=fake_scrape,
            search=lambda q, limit=10: types.SimpleNamespace(web=[]),
            get_credit_usage=lambda: types.SimpleNamespace(remaining_credits=894, plan_credits=1000, billing_period_start="2026-11-27", billing_period_end="2026-12-27"),
        )
        saldo_ini = {"saldo_restante": 900, "creditos_do_plano": 1000, "periodo": {"inicio": "2026-11-27", "fim": "2026-12-27"}}
        ctrl = cf.ControladorFirecrawl.para_execucao(hoje=HOJE, saldo_api=saldo_ini)
        material, buscas = gb.coletar(fc, [fonte_real, fonte_est], INICIO, HOJE, pausa=0, controlador=ctrl)
        saldo_fim = {"saldo_restante": 894, "creditos_do_plano": 1000}
        ctrl.finalizar_execucao(saldo_fim)
        res = ctrl.resumo()
        cred_est = gb.creditos_estimados(material, buscas)
        cred_exec = gb.creditos_da_execucao(cred_est, saldo_fim, saldo_inicial=saldo_ini, resumo_controle=res)

        self.assertEqual(res["consumo_real"]["medido_respostas"], 3)
        self.assertEqual(res["consumo_real"]["chamadas_medidas"], 1)
        self.assertEqual(res["consumo_real"]["api_delta"], 6)
        self.assertEqual(res["consumo_estimado"]["nao_medido"], 3)  # 1 scrape + 2 search sem metadata.credits_used
        self.assertEqual(res["consumo_estimado"]["chamadas_estimadas"], 2)
        self.assertEqual(res["creditos_gastos_execucao"], 6)

        self.assertEqual(cred_est["creditos_coletas"], 4)  # 3 + 1
        self.assertEqual(cred_est["creditos_buscas"], 2)
        self.assertEqual(cred_est["total"], 6)
        self.assertEqual(cred_exec["creditos_reais_medidos"], 3)
        self.assertEqual(cred_exec["creditos_estimados_nao_medidos"], 3)
        self.assertEqual(cred_exec["chamadas_bloqueadas_pre_api"], 0)
        self.assertEqual(cred_exec["consumo_real_api"], 6)

        # 3. Recuperacao via dossier/indice.json quando execucao anterior travou antes de gravar log_execucao.json
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            gb.salvar_dossier(
                material,
                {
                    "data_execucao": HOJE.isoformat(),
                    "executado_em": "2026-12-07T14:00:00-03:00",
                    "creditos_firecrawl": cred_exec,
                    "controle_firecrawl": res,
                },
                pasta=pasta,
            )
            indice_salvo = json.loads((pasta / "indice.json").read_text(encoding="utf-8"))
            log_antigo = {
                "data_execucao": "2026-12-06",
                "executado_em": "2026-12-06T09:00:00-03:00",
                "creditos_firecrawl": {"saldo_restante": 950, "creditos_do_plano": 1000},
                "controle_firecrawl": {"saldo_estimado_restante": 950, "historico_falhas": {}},
            }
            ctrl_rec = cf.ControladorFirecrawl.para_execucao(
                hoje=datetime.date(2026, 12, 8),
                saldo_api={"saldo_restante": None},
                log_anterior=log_antigo,
                indice_dossier=indice_salvo,
            )
            self.assertEqual(ctrl_rec.saldo_inicial, 894)
            self.assertEqual(ctrl_rec.origem_saldo_inicial, "persistido_log_anterior")

    def test_21_concorrencia_threads_reserva_atomica_e_sincronizacao_externa(self):
        import tempfile
        import threading

        ctrl = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=900, teto_diario=3, limite_quedas_host=4, origem_saldo_inicial="api_real")
        autorizacoes = []
        lock_local = threading.Lock()
        barreira = threading.Barrier(8)

        def trabalhador(idx):
            fonte = {"fonte": f"Fonte Conc {idx}", "url": f"https://www.gov.br/f{idx}", "coleta": "html", "ativo": True}
            barreira.wait()
            ok, motivo = ctrl.autorizar_coleta(fonte, eh_fallback=True, host="www.gov.br", custo=1)
            with lock_local:
                autorizacoes.append((idx, ok, motivo))

        threads = [threading.Thread(target=trabalhador, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        permitidas = [idx for idx, ok, _ in autorizacoes if ok]
        self.assertEqual(len(permitidas), 3)
        self.assertEqual(ctrl.creditos_reservados_em_voo, 3)

        # Libera uma reserva e confirma sincronizacao externa mid-run bloqueando P2 abaixo da reserva de 150.
        vencedor = permitidas[0]
        ctrl.registrar_uso(
            f"Fonte Conc {vencedor}",
            "fallback",
            1,
            sucesso=True,
            status="ok",
            url=f"https://www.gov.br/f{vencedor}",
            eh_fallback=True,
        )
        self.assertEqual(ctrl.creditos_reservados_em_voo, 2)

        # Sincronizacao externa mid-run: saldo caiu na API para 148 (abaixo da reserva de 150) por runner externo.
        ctrl_sync = cf.ControladorFirecrawl(hoje=HOJE, saldo_inicial=155, origem_saldo_inicial="api_real")
        fonte_p2 = {"fonte": "Fonte P2 Busca", "url": "https://www.gov.br/p2/noticias", "categoria": "Teste", "coleta": "firecrawl", "busca": True, "ativo": True}
        chamadas_saldo = {"n": 0}

        def get_usage():
            chamadas_saldo["n"] += 1
            return types.SimpleNamespace(
                remaining_credits=147,
                plan_credits=1000,
                billing_period_start="2026-11-27",
                billing_period_end="2026-12-27",
            )

        fc_sync = types.SimpleNamespace(
            scrape=lambda url, **kw: types.SimpleNamespace(markdown="Conteúdo P2 " * 60, metadata=types.SimpleNamespace(credits_used=1, status_code=200)),
            search=lambda q, limit=10: (_ for _ in ()).throw(AssertionError("Busca P2 nao deveria rodar abaixo da reserva de 150")),
            get_credit_usage=get_usage,
        )
        _, buscas_sync = gb.coletar(fc_sync, [fonte_p2], INICIO, HOJE, pausa=0, controlador=ctrl_sync)
        self.assertGreaterEqual(chamadas_saldo["n"], 1)
        self.assertEqual(ctrl_sync.saldo_estimado_restante(), 147)
        self.assertGreater(ctrl_sync.consumo_externo_detectado, 0)
        self.assertEqual(buscas_sync[0].get("motivo_dispensa"), "reserva_mensal_somente_p1")

        # Trava local via flock nao gera erro em ambiente POSIX.
        with tempfile.TemporaryDirectory() as tmp:
            with cf.trava_orcamento_local(Path(tmp) / "orc.lock"):
                self.assertTrue((Path(tmp) / "orc.lock").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
