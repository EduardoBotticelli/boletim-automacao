"""Testes offline dos coletores e correcoes de cobertura (Frentes 1, 2, 3 e 5).

Nao consome Gemini nem Firecrawl e nao realiza chamadas de rede.
"""

import datetime
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))

import coleta_direta as cd  # noqa: E402
import controle_firecrawl as cf  # noqa: E402
import gerar_boletim as gb  # noqa: E402


class ClienteFalso:
    """Cliente HTTP em memoria para testes determinísticos de coleta."""

    def __init__(self, rotas=None, post_fn=None):
        self.rotas = rotas or {}
        self.post_fn = post_fn
        self.requisicoes = 0
        self.gets = []
        self.posts = []

    def _montar(self, url, entrada):
        if isinstance(entrada, Exception):
            return {
                "url": url,
                "url_final": url,
                "status": None,
                "erro": str(entrada),
                "tipo": "",
                "bytes": 0,
                "ms": 0,
                "texto": "",
                "corpo": b"",
                "bloqueio": "",
            }
        status, corpo = entrada
        texto = json.dumps(corpo, ensure_ascii=False) if isinstance(corpo, (dict, list)) else str(corpo)
        bloqueio = cd._bloqueio(status, texto) if isinstance(status, int) else ""
        return {
            "url": url,
            "url_final": url,
            "status": status,
            "erro": f"HTTP {status}" if isinstance(status, int) and status != 200 else "",
            "tipo": "application/json" if isinstance(corpo, (dict, list)) else "text/html; charset=utf-8",
            "bytes": len(texto.encode("utf-8")),
            "ms": 1,
            "texto": texto,
            "corpo": texto.encode("utf-8"),
            "bloqueio": bloqueio,
        }

    def baixar(self, url, aceitar=None, extras=None):
        self.requisicoes += 1
        self.gets.append(url)
        entrada = self.rotas.get(url)
        if entrada is None and callable(self.rotas):
            entrada = self.rotas(url)
        if entrada is None:
            return self._montar(url, (404, "Not Found"))
        return self._montar(url, entrada)

    def post_json(self, url, payload, extras=None):
        self.requisicoes += 1
        self.posts.append((url, payload))
        if self.post_fn is None:
            return self._montar(url, (500, "No post_fn"))
        return self._montar(url, self.post_fn(url, payload))


class FirecrawlZero:
    def __init__(self):
        self.chamadas = 0

    def scrape(self, *args, **kwargs):
        self.chamadas += 1
        raise AssertionError("Firecrawl não deveria ser consumido neste teste")


class TestFrente1RSS(unittest.TestCase):
    def test_camara_rfc2822_gmt_converte_brasilia_e_canonica_url(self):
        xml_camara = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel>
            <title>Agência Câmara de Notícias</title>
            <item>
              <title>Câmara aprova diretrizes de segurança energética &amp; transição</title>
              <link>https://www.camara.leg.br/noticias/1332212-retrospectiva-2026/?utm_source=rss&amp;fbclid=abc#topo</link>
              <guid isPermaLink="false">camara-1332212</guid>
              <pubDate>Tue, 22 Dec 2026 01:30:00 GMT</pubDate>
              <description><![CDATA[<p>Resumo oficial da matéria na Câmara.</p>]]></description>
            </item>
            <item>
              <title>Câmara aprova diretrizes de segurança energética &amp; transição</title>
              <link>https://www.camara.leg.br/noticias/1332212-retrospectiva-2026/?utm_medium=feed</link>
              <pubDate>Tue, 22 Dec 2026 01:30:00 GMT</pubDate>
              <description>Duplicata com UTM diferente.</description>
            </item>
          </channel>
        </rss>"""
        url = "https://www.camara.leg.br/noticias/rss/ultimas-noticias"
        cli = ClienteFalso({url: (200, xml_camara)})
        fonte = {"fonte": "Câmara dos Deputados | Notícias", "url": url, "coleta": "rss"}
        # Janela de segunda-feira (sexta 18/12 a segunda 21/12) captura 22/12 01:30 GMT (= 21/12 22:30 BRT).
        res = cd.coletar(cli, fonte, datetime.date(2026, 12, 18), datetime.date(2026, 12, 21))
        self.assertEqual(res["listadas"], 1)
        self.assertEqual(len(res["publicacoes"]), 1)
        pub = res["publicacoes"][0]
        self.assertEqual(pub["data"], "2026-12-21")
        self.assertEqual(pub["hora"], "22:30")
        self.assertEqual(pub["titulo"], "Câmara aprova diretrizes de segurança energética & transição")
        self.assertEqual(pub["url"], "https://www.camara.leg.br/noticias/1332212-retrospectiva-2026/")
        self.assertTrue(pub["na_janela"])
        self.assertTrue(pub["enviar"])
        self.assertFalse(res["vazio_legitimo"])

    def test_senado_iso8601_utc_e_atom_prioriza_published_sobre_updated(self):
        xml_senado = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>Agência Senado</title>
            <item>
              <title>Senado amplia instrumentos regulatórios em 2026</title>
              <link>https://www12.senado.leg.br/noticias/materias/2026/12/22/senado-amplia</link>
              <pubDate>2026-12-22T02:15:00Z</pubDate>
              <updated>2026-12-22T18:00:00Z</updated>
              <description>Matéria publicada em 21/12 à noite em Brasília.</description>
            </item>
            <item>
              <title>Áudio: debate sobre regulação de gás</title>
              <link>https://www12.senado.leg.br/noticias/audios/2026/12/debate-gas</link>
              <pubDate>2026-12-19T15:00:00Z</pubDate>
              <description>Publicado no sábado (dentro da janela de segunda).</description>
            </item>
          </channel>
        </rss>"""
        url_sen = "https://www12.senado.leg.br/noticias/feed/todasnoticias/RSS"
        cli = ClienteFalso({url_sen: (200, xml_senado)})
        res = cd.coletar(cli, {"fonte": "Senado Federal | Notícias", "url": url_sen, "coleta": "rss"}, datetime.date(2026, 12, 19), datetime.date(2026, 12, 21))
        self.assertEqual(res["listadas"], 2)
        por_url = {p["url"]: p for p in res["publicacoes"]}
        self.assertEqual(por_url["https://www12.senado.leg.br/noticias/materias/2026/12/22/senado-amplia"]["data"], "2026-12-21")
        self.assertEqual(por_url["https://www12.senado.leg.br/noticias/materias/2026/12/22/senado-amplia"]["hora"], "23:15")
        self.assertTrue(por_url["https://www12.senado.leg.br/noticias/audios/2026/12/debate-gas"]["na_janela"])

        xml_atom = """<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Feed Atom</title>
          <entry>
            <title>Post antigo atualizado hoje</title>
            <link rel="alternate" href="https://exemplo.org/antigo?utm_campaign=x"/>
            <published>2026-12-01T12:00:00Z</published>
            <updated>2026-12-22T15:00:00Z</updated>
            <summary>Resumo Atom.</summary>
          </entry>
        </feed>"""
        itens = cd.ler_feed_rss(xml_atom)
        self.assertEqual(len(itens), 1)
        self.assertEqual(itens[0]["data"], "2026-12-01")
        self.assertEqual(itens[0]["url"], "https://exemplo.org/antigo")

    def test_rss_vazio_erros_http_timeout_e_xml_invalido(self):
        url = "https://exemplo.org/rss"
        fonte = {"fonte": "Teste RSS", "url": url, "coleta": "rss"}
        vazio_xml = "<rss version='2.0'><channel><title>Vazio</title></channel></rss>"
        res = cd.coletar(ClienteFalso({url: (200, vazio_xml)}), fonte, datetime.date(2026, 12, 21), datetime.date(2026, 12, 22))
        self.assertTrue(res["vazio_legitimo"])
        self.assertEqual(res["listadas"], 0)

        for resposta in ((503, "erro"), (403, "forbidden"), TimeoutError("timed out"), (200, "<html>nao e xml</html>"), (200, "<rss><quebrado")):
            with self.assertRaises(cd.FalhaColeta):
                cd.coletar(ClienteFalso({url: resposta}), fonte, datetime.date(2026, 12, 21), datetime.date(2026, 12, 22))


class TestFrente1WordPressRSS(unittest.TestCase):
    def test_eixos_wp_json_usa_date_nao_modified_e_pagina(self):
        fonte = {
            "fonte": "Agência Eixos",
            "url": "https://eixos.com.br/",
            "rss_url": "https://eixos.com.br/feed/",
            "coleta": "wordpress_rss",
        }
        ini = datetime.date(2026, 12, 19)
        fim = datetime.date(2026, 12, 22)
        p1 = [
            {
                "id": 101,
                "date": "2026-12-22T17:07:06",
                "modified": "2026-12-22T17:16:24",
                "link": "https://eixos.com.br/energia/post-101/?utm_source=wp",
                "title": {"rendered": "ANEEL discute &#8216;tarifas&#8217; de transmissão"},
                "excerpt": {"rendered": "<p>Resumo <strong>do post</strong> 101.</p>"},
            },
            {
                "id": 100,
                "date": "2026-12-20T09:15:00",
                "link": "https://eixos.com.br/gas-natural/post-100/",
                "title": {"rendered": "Gás natural bate recorde no fim de semana"},
                "excerpt": {"rendered": "<p>Publicado no domingo.</p>"},
            },
        ]
        p2 = [
            {
                "id": 101,
                "date": "2026-12-22T17:07:06",
                "link": "https://eixos.com.br/energia/post-101/",
                "title": {"rendered": "ANEEL discute ‘tarifas’ de transmissão"},
                "excerpt": {"rendered": "Duplicado entre páginas."},
            },
            {
                "id": 99,
                "date": "2026-12-01T10:00:00",
                "modified": "2026-12-22T16:00:00",
                "link": "https://eixos.com.br/petroleo/post-antigo-atualizado/",
                "title": {"rendered": "Post antigo apenas atualizado"},
                "excerpt": {"rendered": "<p>Não deve entrar na janela.</p>"},
            },
        ]
        u1 = cd._url_wp_posts("https://eixos.com.br/", per_page=2, pagina=1, after_iso="2026-12-19T00:00:00")
        u2 = cd._url_wp_posts("https://eixos.com.br/", per_page=2, pagina=2, after_iso="2026-12-19T00:00:00")
        cli = ClienteFalso({u1: (200, p1), u2: (200, p2)})
        res = cd.coleta_wordpress_rss(cli, fonte, ini, fim, per_page=2, max_paginas=3)
        self.assertEqual(res["listadas"], 3)
        self.assertEqual(res["aviso"], "")
        por_id = {p["url"]: p for p in res["publicacoes"]}
        self.assertEqual(por_id["https://eixos.com.br/petroleo/post-antigo-atualizado/"]["data"], "2026-12-01")
        self.assertEqual(por_id["https://eixos.com.br/energia/post-101/"]["hora"], "17:07")
        self.assertEqual(por_id["https://eixos.com.br/energia/post-101/"]["url"], "https://eixos.com.br/energia/post-101/")
        self.assertEqual(por_id["https://eixos.com.br/gas-natural/post-100/"]["data"], "2026-12-20")

    def test_eixos_wp_vazio_com_sonda_e_fallback_rss_gratuito(self):
        fonte = {
            "fonte": "Agência Eixos",
            "url": "https://eixos.com.br/",
            "rss_url": "https://eixos.com.br/feed/",
            "coleta": "wordpress_rss",
        }
        ini = datetime.date(2026, 12, 21)
        fim = datetime.date(2026, 12, 22)
        u_after = cd._url_wp_posts("https://eixos.com.br/", per_page=50, pagina=1, after_iso="2026-12-21T00:00:00")
        u_sonda = cd._url_wp_posts("https://eixos.com.br/", per_page=1, pagina=1, after_iso="")
        cli_vazio = ClienteFalso({u_after: (200, []), u_sonda: (200, [{"id": 1, "date": "2026-12-18T10:00:00"}])})
        res_vazio = cd.coletar(cli_vazio, fonte, ini, fim)
        self.assertTrue(res_vazio["vazio_legitimo"])
        self.assertEqual(res_vazio["listadas"], 1)
        self.assertNotIn("https://eixos.com.br/feed/", cli_vazio.gets)

        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>eixos</title>
          <item>
            <title>Eixos via fallback gratuito RSS</title>
            <link>https://eixos.com.br/energia/fallback-rss/</link>
            <pubDate>Tue, 22 Dec 2026 20:07:06 +0000</pubDate>
            <description>Recuperado sem Firecrawl.</description>
          </item>
        </channel></rss>"""
        cli_fb = ClienteFalso({u_after: (503, "indisponivel"), "https://eixos.com.br/feed/": (200, rss_xml)})
        res_fb = cd.coletar(cli_fb, fonte, ini, fim)
        self.assertEqual(res_fb["listadas"], 1)
        self.assertEqual(res_fb["publicacoes"][0]["data"], "2026-12-22")
        self.assertEqual(res_fb["publicacoes"][0]["hora"], "17:07")
        self.assertIn("Fallback gratuito RSS", res_fb["aviso"])

        # Se ambos falharem, propaga FalhaColeta.
        cli_off = ClienteFalso({u_after: (500, "err"), "https://eixos.com.br/feed/": TimeoutError("timeout")})
        with self.assertRaises(cd.FalhaColeta):
            cd.coletar(cli_off, fonte, ini, fim)


class TestFrente2CNPE(unittest.TestCase):
    def test_cnpe_multi_pagina_resolveuid_typo_cancelada_e_virada_2027(self):
        base = "https://www.gov.br/mme/pt-br/assuntos/conselhos-e-comites/cnpe"
        url_com = f"{base}/comunicacoes"
        url_idx = f"{base}/resolucoes-do-cnpe"
        url_2026 = f"{url_idx}/2026"
        url_2027 = f"{url_idx}/2027"

        html_com = f"""<html><body><div id="content-core">
          <article class="tileItem">
            <h2><a href="{base}/comunicacoes/nota-antiga">CNPE aprova elevação do teor de etanol</a></h2>
            <span class="summary-view-icon">24/07/2026</span>
          </article>
        </div></body></html>"""
        html_idx = f"""<html><body>
          <a href="https://www.gov.br/mme/pt-br/assuntos/acordos-de-cooperacao-tecnica/2025">2025</a>
          <div id="content-core">
            <a href="{url_idx}/2026">2026</a>
            <a href="{url_idx}/2025">2025</a>
            <a href="{url_idx}/resolucoes-2021">2021</a>
          </div>
        </body></html>"""
        html_2026 = f"""<html><body><div id="content-core">
          <table>
            <tr><th>Resolução</th><th>Ementa</th><th></th></tr>
            <tr>
              <td>Resolução nº 2, de 2026</td>
              <td>CANCELADA</td>
              <td></td>
            </tr>
            <tr>
              <td>Resolução nº 10, d e 14/07/2026</td>
              <td>Define diretrizes (altera <a href="{url_2026}/errada-8.pdf">Resolução 8</a>).</td>
              <td><a href="{url_2026}/resolucao-10-dou.pdf" data-mce-href="resolveuid/abc123">DOWNLOAD</a></td>
            </tr>
            <tr>
              <td>Resolução nº 19, de 06/11/2026</td>
              <td>Aguardando publicação</td>
              <td></td>
            </tr>
            <tr>
              <td>Resolução nº 21, de 07/11/2026</td>
              <td>Institui o Grupo de Trabalho de Valorização Energética.</td>
              <td><a href="resolveuid/somente-uid">UID</a> <a href="{url_2026}/resolucao-cnpe-no-21-publicada.pdf" data-mce-href="resolveuid/xyz">DOWNLOAD</a></td>
            </tr>
          </table>
          <table>
            <tr><td>3ª REUNIÃO EXTRAORDINÁRIA DO CNPE</td></tr>
            <tr><td>Apresentação da Reunião</td><td><a href="{url_2026}/apres.pdf">DOWNLOAD</a></td></tr>
          </table>
        </div></body></html>"""
        html_root = f"""<html><body><div id="content-core">
          <table>
            <tr><td>Lei nº 9.478/1997, Lei do Petróleo</td><td><a href="https://www.planalto.gov.br/ccivil_03/leis/l9478.htm">IR PARA URL</a></td></tr>
            <tr><td>Portaria nº 1/CNPE, de 15/12/2026, Designa o Secretário-Executivo do CNPE</td><td><a data-mce-href="resolveuid/5d80" href="{base}/PORTCNPE1.pdf">IR PARA URL</a></td></tr>
          </table>
        </div></body></html>"""

        cli = ClienteFalso({
            url_com: (200, html_com),
            url_idx: (200, html_idx),
            url_2026: (200, html_2026),
            url_2027: (404, "Not Found"),
            base: (200, html_root),
        })
        fonte = {"fonte": "CNPE | Comunicações", "url": url_com, "coleta": "cnpe", "categoria": "Energia e Recursos"}
        res = cd.coletar(cli, fonte, datetime.date(2026, 12, 15), datetime.date(2027, 1, 2))
        self.assertEqual(res["listadas"], 4)  # 1 comunicado + 2 resolucoes (10 e 21) + 1 portaria raiz
        self.assertEqual(res["aviso"], "")
        titulos = [p["titulo"] for p in res["publicacoes"]]
        self.assertIn("Portaria nº 1/CNPE, de 15/12/2026", titulos)
        self.assertIn("Resolução CNPE nº 10, de 14/07/2026", titulos)
        self.assertIn("Resolução CNPE nº 21, de 07/11/2026", titulos)
        self.assertFalse(any("resolveuid" in p["url"] for p in res["publicacoes"]))
        por_tit = {p["titulo"]: p for p in res["publicacoes"]}
        self.assertEqual(por_tit["Resolução CNPE nº 10, de 14/07/2026"]["url"], f"{url_2026}/resolucao-10-dou.pdf")
        self.assertEqual(por_tit["Portaria nº 1/CNPE, de 15/12/2026"]["data"], "2026-12-15")
        self.assertTrue(por_tit["Portaria nº 1/CNPE, de 15/12/2026"]["na_janela"])
        self.assertEqual(por_tit["Portaria nº 1/CNPE, de 15/12/2026"]["descricao"], "Designa o Secretário-Executivo do CNPE")
        self.assertNotIn("acordos-de-cooperacao-tecnica/2025", cli.gets)


class TestFrente3WAFEDedupPortalDOU(unittest.TestCase):
    def test_detecta_f5_tspd_e_restricao_govbr(self):
        script_grande = "window['bobcmn'] = '/TSPD/08a1b2'; " + ("x" * 52000)
        html_tspd = f"<html><head><script>{script_grande}</script></head><body></body></html>"
        self.assertIn(cd._bloqueio(200, html_tspd), ("/tspd/", "bobcmn"))

        html_restrito = "<html><body><h1>Conexão Temporariamente Restrita</h1><p>Tente novamente.</p></body></html>"
        self.assertEqual(cd._bloqueio(200, html_restrito), "conexão temporariamente restrita")
        cat, _ = cd.detectar_falha_conteudo(html_restrito, publicacoes=[])
        self.assertEqual(cat, "erro_conteudo_origem")

    def test_identificar_duplicatas_portal_dou_preserva_atos_oficiais(self):
        itens_portal = [
            {
                "fonte": "CADE | Notícias",
                "titulo": "CADE publica Resolução nº 42/2026 sobre atos de concentração",
                "url": "https://www.gov.br/cade/pt-br/assuntos/noticias/resolucao-42",
                "data_publicacao": "2026-12-18",
            },
            {
                "fonte": "MDIC | Notícias",
                "titulo": "MDIC lança balanço anual do comércio exterior brasileiro",
                "url": "https://www.gov.br/mdic/pt-br/assuntos/noticias/balanco-2026",
                "data_publicacao": "2026-12-18",
            },
        ]
        itens_dou = [
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "RESOLUÇÃO CADE Nº 42/2026",
                "url": "https://www.in.gov.br/web/dou/-/resolucao-cade-n-42",
                "data_publicacao": "2026-12-18",
            },
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "PORTARIA GM/MDIC Nº 370/2026",
                "url": "https://www.in.gov.br/web/dou/-/portaria-gm-mdic-370",
                "data_publicacao": "2026-12-21",
            },
        ]
        out = cd.identificar_duplicatas_portal_dou(itens_portal, itens_dou)
        self.assertEqual(out["itens_dou_preservados"], 2)
        self.assertEqual(len(out["duplicatas"]), 1)
        self.assertTrue(out["itens_portal"][0]["duplicata_dou"])
        self.assertEqual(out["itens_portal"][0]["referencia_dou"]["motivo"], "ato_normativo")
        self.assertFalse(out["itens_portal"][1]["duplicata_dou"])


class TestFrente5ReceitaIndexacaoTardia(unittest.TestCase):
    def test_recupera_4_atos_rfb_de_16dez_sem_reenviar_vistos_nem_liberar_mf_drf(self):
        fonte = {
            "fonte": "Receita Federal | Normas",
            "categoria": "Tributário",
            "url": "https://normas.receita.fazenda.gov.br/pesquisa",
            "coleta": "receita",
            "orgaos": ["RFB", "Cosit", "Corat", "Subsecretaria de Tributação e Contencioso", "Suara", "Sufis"],
        }
        atos_api = [
            {"idAto": 155220, "tipoAto": {"nomeTipoAto": "Portaria"}, "numeroAto": "780", "orgaos": [{"siglaOrgao": "RFB"}], "dataPublicacao": "18/12/2026", "ementa": "Ato do dia 18."},
            {"idAto": 155214, "tipoAto": {"nomeTipoAto": "Instrução Normativa"}, "numeroAto": "2356", "orgaos": [{"siglaOrgao": "RFB"}], "dataPublicacao": "16/12/2026", "ementa": "Indexação tardia 1."},
            {"idAto": 155209, "tipoAto": {"nomeTipoAto": "Ato Declaratório Interpretativo"}, "numeroAto": "7", "orgaos": [{"siglaOrgao": "RFB"}], "dataPublicacao": "16/12/2026", "ementa": "Indexação tardia 2."},
            {"idAto": 155208, "tipoAto": {"nomeTipoAto": "Portaria"}, "numeroAto": "769", "orgaos": [{"siglaOrgao": "RFB"}], "dataPublicacao": "16/12/2026", "ementa": "Indexação tardia 3."},
            {"idAto": 155207, "tipoAto": {"nomeTipoAto": "Portaria"}, "numeroAto": "765", "orgaos": [{"siglaOrgao": "RFB"}], "dataPublicacao": "16/12/2026", "ementa": "Indexação tardia 4."},
            {"idAto": 155160, "tipoAto": {"nomeTipoAto": "Portaria"}, "numeroAto": "750", "orgaos": [{"siglaOrgao": "RFB"}], "dataPublicacao": "16/12/2026", "ementa": "Já visto em 16/12."},
            {"idAto": 155206, "tipoAto": {"nomeTipoAto": "Portaria"}, "numeroAto": "3564", "orgaos": [{"siglaOrgao": "MF"}], "dataPublicacao": "16/12/2026", "ementa": "Fora do filtro de órgãos."},
            {"idAto": 155205, "tipoAto": {"nomeTipoAto": "Ato Declaratório Executivo"}, "numeroAto": "99", "orgaos": [{"siglaOrgao": "DRF/SPO"}], "dataPublicacao": "16/12/2026", "ementa": "Unidade local."},
        ]
        # Bootstrap historico a partir de indice_anterior (formato legado com hash-route preservado).
        indice_anterior = {
            "data_execucao": "2026-12-17",
            "fontes": [{
                "fonte": "Receita Federal | Normas",
                "publicacoes": [{
                    "titulo": "Portaria RFB nº 750",
                    "url": "https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/155160",
                    "data": "2026-12-16",
                    "na_janela": True,
                    "enviar": True,
                }],
            }],
        }
        hist = gb.atualizar_historico_receita(None, indice_anterior=indice_anterior, hoje=datetime.date(2026, 12, 18))
        self.assertIn("https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/155160", hist["urls"])
        ctx = {"vistos": {"urls": list(hist["urls"].keys()), "titulos": list(hist["titulos"].keys())}}

        cli = ClienteFalso(post_fn=lambda _u, _p: (200, {"atos": atos_api, "quantidadePaginas": 1, "quantidadeTotal": len(atos_api)}))
        ini, fim = datetime.date(2026, 12, 17), datetime.date(2026, 12, 18)
        res = cd.coletar(cli, fonte, ini, fim, contexto_receita=ctx)

        self.assertEqual(cli.posts[0][1]["dataInicio"], "13/12/2026")
        self.assertEqual(cli.posts[0][1]["dataFim"], "18/12/2026")
        enviados = [p for p in res["publicacoes"] if p["enviar"]]
        titulos_enviados = sorted(p["titulo"] for p in enviados)
        self.assertEqual(titulos_enviados, [
            "Ato Declaratório Interpretativo RFB nº 7",
            "Instrução Normativa RFB nº 2356",
            "Portaria RFB nº 765",
            "Portaria RFB nº 769",
            "Portaria RFB nº 780",
        ])
        self.assertEqual(res["excluidas_por_orgao"], {"MF": 1, "DRF": 1})
        tardios = [p for p in enviados if p.get("elegivel_atrasada")]
        self.assertEqual(len(tardios), 4)
        self.assertTrue(all(p.get("motivo_elegibilidade") == "indexacao_tardia_receita" for p in tardios))

        # Pipeline de janela e resgate preserva os 4 atos tardios com flag indexacao_tardia_receita.
        material = [{"fonte": fonte["fonte"], "categoria": fonte["categoria"], "metodo": "receita", "metodo_usado": "receita", "estruturado": True, "dou": False, "publicacoes": res["publicacoes"]}]
        filtrados = gb.filtrar_itens_janela_e_newsletters(
            [{"fonte": fonte["fonte"], "titulo": p["titulo"], "url": p["url"], "data_publicacao": p["data"], "resumo": p["descricao"]} for p in enviados],
            material,
            ini,
            fim,
        )
        self.assertEqual(len(filtrados), 5)
        self.assertEqual(sum(1 for i in filtrados if i.get("indexacao_tardia_receita")), 4)

        nao_dev, _ = gb.publicacoes_nao_devolvidas(material, [], "modelo-falso")
        self.assertEqual(sum(1 for i in nao_dev if i.get("indexacao_tardia_receita")), 4)

        # Dia seguinte: atos ja registrados nao voltam como elegivel_atrasada.
        hist2 = gb.registrar_vistos_receita(hist, material, filtrados, "2026-12-18")
        ctx2 = {"vistos": {"urls": list(hist2["urls"].keys()), "titulos": list(hist2["titulos"].keys())}}
        res2 = cd.coletar(cli, fonte, datetime.date(2026, 12, 18), datetime.date(2026, 12, 19), contexto_receita=ctx2)
        self.assertFalse(any(p.get("elegivel_atrasada") for p in res2["publicacoes"]))


class TestIntegridadeFiltro1EPipeline(unittest.TestCase):
    def test_invariantes_filtro1_fontes_json_e_viabilidade_intactos(self):
        fontes_json = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
        self.assertEqual(len(fontes_json), 43)
        por_nome = {f["fonte"]: f for f in fontes_json}
        self.assertEqual(por_nome["CNPE | Comunicações"]["coleta"], "cnpe")
        self.assertEqual(
            por_nome["Receita Federal | Normas"]["orgaos"],
            [
                "RFB", "SRF", "Sutri", "Suara", "Sufis", "Suari", "Cosit",
                "Coana", "Corat", "Codac", "Cofis", "Cocad", "Cocaj", "Cetad",
            ],
        )
        self.assertEqual(len(gb.MAPA), 46)
        self.assertEqual(len(gb.SLUGS), 9)
        self.assertEqual(len(cf.VIABILIDADE_FONTES), 46)
        # Fontes CNPE passam ponta a ponta por coletar -> montar_dossier -> Filtro 1.
        base = "https://www.gov.br/mme/pt-br/assuntos/conselhos-e-comites/cnpe"
        cli = ClienteFalso({
            f"{base}/comunicacoes": (200, "<div id='content-core'></div>"),
            f"{base}/resolucoes-do-cnpe": (200, f"<div id='content-core'><a href='{base}/resolucoes-do-cnpe/2026'>2026</a></div>"),
            f"{base}/resolucoes-do-cnpe/2026": (200, "<table></table>"),
            base: (200, f"<table><tr><td>Portaria nº 1/CNPE, de 15/12/2026, Designa o Secretário-Executivo do CNPE</td><td><a href='{base}/PORTCNPE1.pdf'>IR PARA URL</a></td></tr></table>"),
        })
        fc = FirecrawlZero()
        material, _ = gb.coletar(fc, [por_nome["CNPE | Comunicações"]], datetime.date(2026, 12, 15), datetime.date(2026, 12, 22), pausa=0, cliente=cli, historico={"CNPE | Comunicações": 6}, coletor=cd.coletar)
        self.assertEqual(fc.chamadas, 0)
        self.assertEqual(material[0]["metodo_usado"], "cnpe")
        dossier, proc = gb.montar_dossier(material)
        self.assertEqual(proc[0]["status"], "ok")
        self.assertTrue(any("Portaria nº 1/CNPE" in str(d) for d in dossier))
        self.assertEqual(gb.MAPA["CNPE | Comunicacoes"], ["regulatorio-oleo-gas"])


MAPA_ORIGINAL_43 = {
    "Planalto | Resenha Diaria": list(gb.SLUGS),
    "Destaques do D.O.U.": ["trabalhista-empresarial", "direito-tributario", "regulatorio-oleo-gas", "contencioso-civel"],
    "Ministerio da Fazenda | Noticias": list(gb.SLUGS),
    "CGU | Noticias": ["trabalhista-empresarial", "regulatorio-oleo-gas"],
    "Receita Federal | Normas": ["direito-tributario"],
    "Banco Central | Normas": ["direito-tributario", "societario-ma", "mercado-capitais-fundos"],
    "COAF | Noticias": ["direito-tributario", "mercado-capitais-fundos"],
    "CVM | Noticias": ["mercado-capitais-fundos", "regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "B3 | Oficios e Comunicados": ["mercado-capitais-fundos"],
    "ANP | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANP | Consultas e Audiencias Publicas": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANP | Consultas Previas": ["regulatorio-oleo-gas"],
    "ANP | Pautas e Atas da Diretoria Colegiada": ["regulatorio-oleo-gas"],
    "ANEEL | Ultimas Noticias": ["societario-ma", "regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANM | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "ANVISA | Noticias": ["regulatorio-oleo-gas"],
    "SENACON | Noticias": ["regulatorio-oleo-gas", "propriedade-intelectual", "contencioso-civel"],
    "Secretaria de Premios e Apostas | Noticias": [],
    "ONS | Noticias": ["imobiliario-infraestrutura", "ambiental-esg"],
    "CCEE | Noticias": ["imobiliario-infraestrutura", "ambiental-esg"],
    "EPE | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "MME | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "MME | Consultas Publicas": ["regulatorio-oleo-gas", "imobiliario-infraestrutura", "ambiental-esg"],
    "Ministerio do Meio Ambiente | Noticias": ["ambiental-esg"],
    "Ministerio da Agricultura | Noticias": ["imobiliario-infraestrutura", "ambiental-esg"],
    "INPI | Noticias": ["propriedade-intelectual"],
    "ANPD | Noticias": ["propriedade-intelectual"],
    "ANTAQ | Noticias": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
    "CNPE | Comunicacoes": ["regulatorio-oleo-gas"],
    "Kollemata | Decretos": ["imobiliario-infraestrutura"],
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
    "Diário Oficial da União | Seção 1": list(gb.SLUGS),
    "Diário Oficial da União | Seção 3": ["regulatorio-oleo-gas"],
}

TRES_FONTES_ATIVADAS = (
    "Câmara dos Deputados | Notícias",
    "Senado Federal | Notícias",
    "Agência Eixos",
)


class TestAtivacaoCamaraSenadoEixos(unittest.TestCase):
    def _carregar_tres_fontes(self):
        brutas = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
        por_nome = {f["fonte"]: f for f in brutas}
        return [por_nome[nome] for nome in TRES_FONTES_ATIVADAS], por_nome

    def test_tres_fontes_ativas_mapa_preserva_43_antigas_e_nao_ativa_grupo_c(self):
        tres, por_nome = self._carregar_tres_fontes()
        self.assertEqual(len(por_nome), 43)
        self.assertEqual(por_nome["Câmara dos Deputados | Notícias"]["coleta"], "rss")
        self.assertEqual(por_nome["Câmara dos Deputados | Notícias"]["url"], "https://www.camara.leg.br/noticias/rss/ultimas-noticias")
        self.assertEqual(por_nome["Senado Federal | Notícias"]["coleta"], "rss")
        self.assertEqual(por_nome["Senado Federal | Notícias"]["url"], "https://www12.senado.leg.br/noticias/feed/todasnoticias/RSS")
        self.assertEqual(por_nome["Agência Eixos"]["coleta"], "wordpress_rss")
        self.assertEqual(por_nome["Agência Eixos"]["url"], "https://eixos.com.br/")
        self.assertEqual(por_nome["Agência Eixos"]["wp_api_url"], "https://eixos.com.br/wp-json/wp/v2/posts")
        self.assertEqual(por_nome["Agência Eixos"]["rss_url"], "https://eixos.com.br/feed/")
        self.assertTrue(all(f["ativo"] is True for f in tres))

        # Sem rota duplicada de e-mail para Agência Eixos e pendencia removida.
        self.assertEqual(sum(1 for f in por_nome.values() if f["fonte"] == "Agência Eixos"), 1)
        self.assertEqual(gb.EMAIL["regulatorio-oleo-gas"], [])

        # CADE, MEC e MDIC portais gov.br permanecem inativos/fora do MAPA.
        for bloqueada in ("CADE | Notícias", "MEC | Notícias", "MDIC | Notícias"):
            self.assertNotIn(bloqueada, por_nome)
            self.assertNotIn(bloqueada, gb.MAPA)
            self.assertNotIn(bloqueada, cf.VIABILIDADE_FONTES)

        # Controle Firecrawl: sem fallback pago em falha temporaria.
        self.assertIn("rss", cf.METODOS_NAO_WEB)
        self.assertIn("wordpress_rss", cf.METODOS_NAO_WEB)
        for nome in TRES_FONTES_ATIVADAS:
            self.assertEqual(cf.VIABILIDADE_FONTES[nome], "inviavel")
            self.assertEqual(cf.PRIORIDADE_FONTES[nome], "P2")
            self.assertEqual(gb.MAPA[gb.chave_fonte(nome)], ["regulatorio-oleo-gas"])

        # Todas as 43 chaves originais permanecem com destinos identicos.
        for chave, esperado in MAPA_ORIGINAL_43.items():
            self.assertIn(chave, gb.MAPA)
            self.assertEqual(gb.MAPA[chave], esperado, f"Destino alterado em MAPA[{chave!r}]")
        novas_chaves = set(gb.MAPA) - set(MAPA_ORIGINAL_43)
        self.assertEqual(novas_chaves, set(TRES_FONTES_ATIVADAS))

        # fontes_execucao() expoe 46 fontes ativas.
        hoje = datetime.date(2026, 12, 23)
        agora = datetime.datetime(2026, 12, 23, 12, 0, tzinfo=cd.FUSO)
        execucao = gb.fontes_execucao(agora - datetime.timedelta(days=1), agora, hoje)
        self.assertEqual(len(execucao), 46)
        self.assertEqual(len([f for f in execucao if gb.estado(f, hoje) == "ativa"]), 46)

    def test_falhas_temporarias_nao_consomem_firecrawl_nem_travam_outras_fontes(self):
        tres, por_nome = self._carregar_tres_fontes()
        cnpe = por_nome["CNPE | Comunicações"]
        base_cnpe = "https://www.gov.br/mme/pt-br/assuntos/conselhos-e-comites/cnpe"
        eixos_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>eixos</title>
          <item>
            <title>Eixos via fallback gratuito após 503</title>
            <link>https://eixos.com.br/energia/fallback-gratis/</link>
            <pubDate>Wed, 23 Dec 2026 12:00:00 +0000</pubDate>
            <description>Recuperado sem Firecrawl.</description>
          </item>
        </channel></rss>"""
        u_wp = cd._url_wp_posts("https://eixos.com.br/wp-json/wp/v2/posts", per_page=50, pagina=1, after_iso="2026-12-22T00:00:00")
        cli = ClienteFalso({
            "https://www.camara.leg.br/noticias/rss/ultimas-noticias": (503, "erro temporario"),
            "https://www12.senado.leg.br/noticias/feed/todasnoticias/RSS": TimeoutError("timed out"),
            u_wp: (503, "wp indisponivel"),
            "https://eixos.com.br/feed/": (200, eixos_rss),
            f"{base_cnpe}/comunicacoes": (200, "<div id='content-core'></div>"),
            f"{base_cnpe}/resolucoes-do-cnpe": (200, f"<div id='content-core'><a href='{base_cnpe}/resolucoes-do-cnpe/2026'>2026</a></div>"),
            f"{base_cnpe}/resolucoes-do-cnpe/2026": (200, "<table></table>"),
            base_cnpe: (200, f"<table><tr><td>Portaria nº 2/CNPE, de 23/12/2026, Ato de teste</td><td><a href='{base_cnpe}/PORTCNPE2.pdf'>IR PARA URL</a></td></tr></table>"),
        })
        fc = FirecrawlZero()
        ctrl = cf.ControladorFirecrawl(hoje=datetime.date(2026, 12, 23), saldo_inicial=1000)
        material, _ = gb.coletar(
            fc,
            tres + [cnpe],
            datetime.date(2026, 12, 22),
            datetime.date(2026, 12, 23),
            pausa=0,
            cliente=cli,
            historico={f["fonte"]: 5 for f in tres + [cnpe]},
            coletor=cd.coletar,
            controlador=ctrl,
        )
        self.assertEqual(fc.chamadas, 0)
        por_mat = {m["fonte"]: m for m in material}
        self.assertEqual(por_mat["Câmara dos Deputados | Notícias"]["status"], "erro")
        self.assertIn("503", por_mat["Câmara dos Deputados | Notícias"]["erro"])
        self.assertFalse(por_mat["Câmara dos Deputados | Notícias"]["queda_firecrawl"])
        self.assertEqual(por_mat["Senado Federal | Notícias"]["status"], "erro")
        self.assertIn("timed out", por_mat["Senado Federal | Notícias"]["erro"])
        self.assertFalse(por_mat["Senado Federal | Notícias"]["queda_firecrawl"])
        self.assertEqual(por_mat["Agência Eixos"]["status"], "ok")
        self.assertEqual(len(por_mat["Agência Eixos"]["publicacoes"]), 1)
        self.assertIn("Fallback gratuito RSS", por_mat["Agência Eixos"]["aviso_coleta"])
        self.assertEqual(por_mat["CNPE | Comunicações"]["status"], "ok")
        self.assertEqual(len(por_mat["CNPE | Comunicações"]["publicacoes"]), 1)

        # Sem controlador e com ambos WP-JSON e RSS da Eixos falhando: erro registrado, zero Firecrawl.
        cli_off = ClienteFalso({
            u_wp: (500, "erro wp"),
            "https://eixos.com.br/feed/": (503, "erro rss"),
        })
        mat_off, _ = gb.coletar(
            fc,
            [por_nome["Agência Eixos"]],
            datetime.date(2026, 12, 22),
            datetime.date(2026, 12, 23),
            pausa=0,
            cliente=cli_off,
            historico={"Agência Eixos": 5},
            coletor=cd.coletar,
        )
        self.assertEqual(fc.chamadas, 0)
        self.assertEqual(mat_off[0]["status"], "erro")
        self.assertFalse(mat_off[0]["queda_firecrawl"])
        self.assertIn("WordPress API falhou", mat_off[0]["erro"])

    def test_ponta_a_ponta_filtro1_e_emls_exclusivo_regulatorio(self):
        tres, _ = self._carregar_tres_fontes()
        ini = datetime.date(2026, 12, 19)  # segunda-feira (sab 19/12 a seg 21/12)
        fim = datetime.date(2026, 12, 21)

        xml_camara = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Câmara</title>
          <item>
            <title>Câmara debate marco legal de combustíveis sustentáveis</title>
            <link>https://www.camara.leg.br/noticias/9001-marco-combustiveis?utm_source=rss</link>
            <pubDate>Mon, 21 Dec 2026 15:00:00 GMT</pubDate>
            <description>Resumo da matéria da Câmara.</description>
          </item>
          <item>
            <title>Matéria antiga da Câmara fora da janela</title>
            <link>https://www.camara.leg.br/noticias/8000-antiga</link>
            <pubDate>Fri, 11 Dec 2026 15:00:00 GMT</pubDate>
            <description>Não deve entrar.</description>
          </item>
        </channel></rss>"""
        xml_senado = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Senado</title>
          <item>
            <title>Senado aprova regra regulatória para energia elétrica</title>
            <link>https://www12.senado.leg.br/noticias/materias/2026/12/20/regra-energia</link>
            <pubDate>2026-12-20T14:30:00Z</pubDate>
            <description>Resumo da Agência Senado.</description>
          </item>
        </channel></rss>"""
        u_wp = cd._url_wp_posts("https://eixos.com.br/wp-json/wp/v2/posts", per_page=50, pagina=1, after_iso="2026-12-19T00:00:00")
        wp_eixos = [
            {
                "id": 701,
                "date": "2026-12-21T08:10:00",
                "modified": "2026-12-21T08:15:00",
                "link": "https://eixos.com.br/gas-natural/eixos-701/?utm_medium=feed",
                "title": {"rendered": "Eixos: novas tarifas de transporte de gás natural"},
                "excerpt": {"rendered": "<p>Resumo da Agência Eixos.</p>"},
            },
            {
                "id": 500,
                "date": "2026-12-01T10:00:00",
                "modified": "2026-12-21T09:00:00",
                "link": "https://eixos.com.br/petroleo/eixos-antigo-atualizado/",
                "title": {"rendered": "Post antigo atualizado não reaparece"},
                "excerpt": {"rendered": "<p>Não deve entrar.</p>"},
            },
        ]
        cli = ClienteFalso({
            "https://www.camara.leg.br/noticias/rss/ultimas-noticias": (200, xml_camara),
            "https://www12.senado.leg.br/noticias/feed/todasnoticias/RSS": (200, xml_senado),
            u_wp: (200, wp_eixos),
        })
        fc = FirecrawlZero()
        material, _ = gb.coletar(fc, tres, ini, fim, pausa=0, cliente=cli, historico={f["fonte"]: 5 for f in tres}, coletor=cd.coletar)
        self.assertEqual(fc.chamadas, 0)
        dossier, proc = gb.montar_dossier(material)
        self.assertEqual(len(dossier), 3)
        self.assertTrue(all(p["status"] == "ok" for p in proc))

        # Simula classificacao tentando enviar as 3 noticias para TODOS os 9 Radares; Filtro 1 deve restringir a regulatorio-oleo-gas.
        itens_brutos = []
        for m in material:
            for pub in m["publicacoes"]:
                if pub["enviar"]:
                    itens_brutos.append({
                        "fonte": m["fonte"],
                        "categoria": m["categoria"],
                        "titulo": pub["titulo"],
                        "url": pub["url"],
                        "data_publicacao": pub["data"],
                        "resumo": pub["descricao"],
                        "boletins_confirmados": list(gb.SLUGS),
                        "boletins_rejeitados": [],
                        "palavras_chave_detectadas": [],
                        "motivo_filtragem": "Simulação offline.",
                    })
        itens_filtrados = gb.filtrar_itens_janela_e_newsletters(itens_brutos, material, ini, fim)
        self.assertEqual(len(itens_filtrados), 3)
        for item in itens_filtrados:
            permitidos = set(gb.MAPA.get(gb.chave_fonte(item["fonte"]), []))
            self.assertEqual(permitidos, {"regulatorio-oleo-gas"})
            finais = [s for s in gb.SLUGS if s in permitidos & set(item["boletins_confirmados"])]
            self.assertEqual(finais, ["regulatorio-oleo-gas"])
            item["boletins"] = finais
            item["boletins_confirmados"] = finais

        boletim = {
            "data_execucao": fim.isoformat(),
            "itens": itens_filtrados,
            "boletins_config": {
                "boletins_disponiveis": gb.SLUGS,
                "fontes_email_pendentes": gb.EMAIL,
                "fontes_pendentes_integracao": {"regulatorio-oleo-gas": []},
                "mapeamento_fonte_boletim": gb.MAPA,
            },
        }
        decisoes = {
            "versao_formato": 2,
            "revisao_concluida": True,
            "origem": "portal-curadoria",
            "confirmado_em": "2026-12-21T18:00:00.000Z",
            "data_execucao": fim.isoformat(),
            "total_itens": len(itens_filtrados),
            "decisoes": [
                {
                    "id": f"it-ativ-{idx}",
                    "status": "aprovado",
                    "status_portal": "aprovado",
                    "origem": "scraper",
                    "url": it["url"],
                    "fonte": it["fonte"],
                    "titulo": it["titulo"],
                    "radares_finais": ["regulatorio-oleo-gas"],
                    "boletins": ["regulatorio-oleo-gas"],
                }
                for idx, it in enumerate(itens_filtrados, 1)
            ],
        }

        with tempfile.TemporaryDirectory() as raiz:
            raiz = Path(raiz)
            (raiz / "scripts").mkdir()
            saida_dir = raiz / "output"
            saida_dir.mkdir()
            for nome_script in ("gerar_boletim_final.py", "templates_radar.py", "ajustes_templates.py", "coleta_dou.py"):
                shutil.copy2(BASE / "scripts" / nome_script, raiz / "scripts" / nome_script)
            (raiz / "templates").symlink_to(BASE / "templates", target_is_directory=True)
            (saida_dir / "boletim.json").write_text(json.dumps(boletim, ensure_ascii=False), encoding="utf-8")
            (saida_dir / "decisoes_alice.json").write_text(json.dumps(decisoes, ensure_ascii=False), encoding="utf-8")

            proc_final = subprocess.run(
                [sys.executable, str(raiz / "scripts" / "gerar_boletim_final.py")],
                cwd=raiz,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc_final.returncode, 0, proc_final.stdout + proc_final.stderr)
            resumo = json.loads((saida_dir / "resumo_geracao_final.json").read_text(encoding="utf-8"))
            arq_reg = next(a for a in resumo["arquivos_gerados"] if a["slug"] == "regulatorio-oleo-gas")
            self.assertEqual(
                set(arq_reg["secoes_publicadas"]),
                {"CamaraDeputados", "SenadoFederal", "AgenciaEixos"},
            )
            html_reg = (saida_dir / "email_regulatorio-oleo-gas.html").read_text(encoding="utf-8")
            for it in itens_filtrados:
                self.assertIn(it["titulo"], html_reg)
                self.assertIn(it["url"], html_reg)
            # Zero vazamento nos outros 8 Radares.
            for slug in gb.SLUGS:
                if slug == "regulatorio-oleo-gas":
                    continue
                arq_outro = next(a for a in resumo["arquivos_gerados"] if a["slug"] == slug)
                self.assertEqual(arq_outro["total_itens"], 0, f"Vazamento em {slug}")
                html_outro = (saida_dir / f"email_{slug}.html").read_text(encoding="utf-8")
                for it in itens_filtrados:
                    self.assertNotIn(it["titulo"], html_outro, f"Título vazou em {slug}")
                    self.assertNotIn(it["url"], html_outro, f"URL vazou em {slug}")


if __name__ == "__main__":
    unittest.main()
