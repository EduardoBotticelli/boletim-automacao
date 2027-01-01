"""Testes offline para a restrição de escopo de 'Kollemata | Decretos' à página /decretos/."""

from __future__ import annotations

import datetime
import json
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))

import coleta_direta as cd
import gerar_boletim as gb

URL_DECRETOS = "https://sinoreg-es.org.br/decretos/"
WP_API_DECRETOS = "https://sinoreg-es.org.br/wp-json/wp/v2/posts-diversos?categorias-diversas=32"

HTML_DECRETOS_REAL = """<!DOCTYPE html>
<html lang="pt-BR">
<body class="page-id-358 elementor-page">
<div id="content" class="site-content">
  <h1>Decretos</h1>
  <div class="jet-listing-grid__items">
    <div class="jet-listing-grid__item jet-listing-dynamic-post-12389" data-post-id="12389">
      <div class="e-con-inner">
        <div><h2>Data</h2><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-422-2020/">13/07/2020</a></h2></div>
        <div><h2>Decreto</h2><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-422-2020/">Decreto Federal Nº 10.422/2020</a></h2></div>
        <div><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-422-2020/">Prorroga os prazos para celebrar os acordos de redução proporcional de jornada e de salário e de suspensão temporária do contrato de trabalho e para efetuar o pagamento dos benefícios emergenciais</a></h2></div>
        <div><a class="elementor-icon" href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-422-2020/"><svg></svg></a></div>
      </div>
    </div>
    <div class="jet-listing-grid__item jet-listing-dynamic-post-12399" data-post-id="12399">
      <div class="e-con-inner">
        <div><h2>Data</h2><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-278/">18/03/2020</a></h2></div>
        <div><h2>Decreto</h2><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-278/">Decreto Federal Nº 10.278</a></h2></div>
        <div><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-278/">Regulamenta o disposto no inciso X do caput do art. 3º da Lei nº 13.874, de 20 de setembro de 2019, para estabelecer a técnica e os requisitos para a digitalização de documentos públicos ou privados</a></h2></div>
        <div><a class="elementor-icon" href="https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-278/"><svg></svg></a></div>
      </div>
    </div>
    <div class="jet-listing-grid__item jet-listing-dynamic-post-12409" data-post-id="12409">
      <div class="e-con-inner">
        <div><h2>Data</h2><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-no-74-965-1974/">26/11/1974</a></h2></div>
        <div><h2>Decreto</h2><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-no-74-965-1974/">Decreto nº 74.965/1974</a></h2></div>
        <div><h2><a href="https://sinoreg-es.org.br/posts-diversos/decreto-no-74-965-1974/">Regulamenta a Lei nº 5.709, de 7 de outubro de 1971, que Dispõe sobre a Aquisição de Imóvel Rural por Estrangeiro Residente no País ou Pessoa Jurídica Estrangeira Autorizada a Funcionar no Brasil.</a></h2></div>
        <div><a class="elementor-icon" href="https://sinoreg-es.org.br/posts-diversos/decreto-no-74-965-1974/"><svg></svg></a></div>
      </div>
    </div>
  </div>
</div>
<footer>
  <a href="https://www.instagram.com/sinoreges/">Instagram</a>
  <a href="https://www.facebook.com/sinoregespiritosanto">Facebook</a>
  <a href="https://api.whatsapp.com/send?phone=5527996868140">Whatsapp</a>
  <a href="javascript:void(0);">Fechar</a>
</footer>
</body>
</html>
"""

POSTS_GERAIS_SINOREG = [
    {
        "date": "2026-12-29T13:48:02",
        "link": "https://sinoreg-es.org.br/tabela-de-custas-2027/",
        "title": {"rendered": "Tabela de custas 2027"},
        "excerpt": {"rendered": ""},
    },
    {
        "date": "2026-12-29T12:57:00",
        "link": "https://sinoreg-es.org.br/notas-2027/",
        "title": {"rendered": "Notas 2027"},
        "excerpt": {"rendered": ""},
    },
    {
        "date": "2026-12-03T10:00:00",
        "link": "https://sinoreg-es.org.br/saiba-o-que-resolver-no-cartorio-sem-recorrer-a-justica/",
        "title": {"rendered": "Saiba o que resolver no Cartório sem recorrer à Justiça"},
        "excerpt": {"rendered": ""},
    },
    {
        "date": "2026-12-14T09:00:00",
        "link": "https://sinoreg-es.org.br/tjes-publica-terceira-edicao-de-2026-da-revista-ementario-de-jurisprudencia/",
        "title": {"rendered": "TJES publica terceira edição de 2026 da Revista Ementário de Jurisprudência"},
        "excerpt": {"rendered": ""},
    },
]


class _ClienteFalso:
    def __init__(self, rotas):
        self.rotas = rotas
        self.urls = []
        self.requisicoes = 0

    def baixar(self, url, aceitar=None, extras=None):
        self.urls.append(url)
        self.requisicoes += 1
        if url in self.rotas:
            status, texto = self.rotas[url]
        else:
            status, texto = 404, ""
            for prefixo, resposta in self.rotas.items():
                if url.startswith(prefixo):
                    status, texto = resposta
                    break
        return {
            "url": url,
            "status": status,
            "erro": "",
            "tipo": "text/html" if status == 200 else "",
            "bytes": len(texto),
            "ms": 0,
            "url_final": url,
            "texto": texto,
            "corpo": b"",
            "bloqueio": "",
        }


class TestKollemataDecretos(unittest.TestCase):
    def _fonte_kollemata(self):
        fontes = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
        return next(f for f in fontes if f["fonte"] == "Kollemata | Decretos")

    def test_extracao_jet_listing_preserva_titulo_descricao_data_e_ignora_rodape(self):
        pubs = cd.publicacoes_jet_listing(
            HTML_DECRETOS_REAL,
            URL_DECRETOS,
            datetime.date(2026, 12, 29),
            datetime.date(2026, 12, 30),
        )
        self.assertEqual(len(pubs), 3)
        self.assertEqual([p["titulo"] for p in pubs], [
            "Decreto Federal Nº 10.422/2020",
            "Decreto Federal Nº 10.278",
            "Decreto nº 74.965/1974",
        ])
        self.assertEqual([p["data"] for p in pubs], [
            "2020-07-13",
            "2020-03-18",
            "1974-11-26",
        ])
        self.assertTrue(pubs[0]["descricao"].startswith("Prorroga os prazos para celebrar os acordos"))
        self.assertTrue(pubs[1]["descricao"].startswith("Regulamenta o disposto no inciso X"))
        self.assertTrue(pubs[2]["descricao"].startswith("Regulamenta a Lei nº 5.709"))
        for pub in pubs:
            self.assertIn("/posts-diversos/", pub["url"])
            self.assertFalse(pub["na_janela"])

    def test_descarta_postagens_gerais_sinoreg_e_nao_consulta_wp_posts(self):
        fonte = self._fonte_kollemata()
        cli = _ClienteFalso({
            URL_DECRETOS: (200, HTML_DECRETOS_REAL),
            "https://sinoreg-es.org.br/wp-json/wp/v2/posts-diversos?per_page=50&categorias-diversas=32": (200, "[]"),
            "https://sinoreg-es.org.br/wp-json/wp/v2/posts?": (200, json.dumps(POSTS_GERAIS_SINOREG)),
        })
        res = cd.coletar(cli, fonte, datetime.date(2026, 12, 29), datetime.date(2026, 12, 30))

        self.assertEqual(res["listadas"], 3)
        self.assertEqual([p for p in res["publicacoes"] if p["enviar"]], [])
        self.assertFalse(any("/wp-json/wp/v2/posts?" in u for u in cli.urls), cli.urls)
        self.assertTrue(
            any("/wp-json/wp/v2/posts-diversos?" in u and "categorias-diversas=32" in u for u in cli.urls),
            cli.urls,
        )
        titulos = {p["titulo"] for p in res["publicacoes"]}
        for indevido in (
            "Tabela de custas 2027",
            "Notas 2027",
            "Saiba o que resolver no Cartório sem recorrer à Justiça",
            "TJES publica terceira edição de 2026 da Revista Ementário de Jurisprudência",
        ):
            self.assertNotIn(indevido, titulos)

        # Mesmo sem wp_api_url, páginas JetEngine não consultam /wp-json/wp/v2/posts.
        cli_sem_api = _ClienteFalso({
            URL_DECRETOS: (200, HTML_DECRETOS_REAL),
            "https://sinoreg-es.org.br/wp-json/wp/v2/posts?": (200, json.dumps(POSTS_GERAIS_SINOREG)),
        })
        res_sem_api = cd.wordpress(
            cli_sem_api,
            {"fonte": "Kollemata | Decretos", "url": URL_DECRETOS},
            datetime.date(2026, 12, 29),
            datetime.date(2026, 12, 30),
        )
        self.assertEqual(res_sem_api["listadas"], 3)
        self.assertEqual(cli_sem_api.urls, [URL_DECRETOS])

    def test_mantem_decreto_novo_com_defasagem_curta_e_bloqueia_backfill_historico(self):
        fonte = self._fonte_kollemata()

        # Caso real: Decreto 10.422/2020 (data na página 13/07/2020, publicado no WP em 14/07/2020).
        api_10422 = [{
            "date": "2020-07-14T16:04:50",
            "link": "https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-422-2020/",
            "title": {"rendered": "Decreto Federal Nº 10.422/2020"},
            "excerpt": {"rendered": ""},
        }]
        cli_novo = _ClienteFalso({
            URL_DECRETOS: (200, HTML_DECRETOS_REAL),
            "https://sinoreg-es.org.br/wp-json/wp/v2/posts-diversos?per_page=50&categorias-diversas=32": (
                200, json.dumps(api_10422)
            ),
        })
        res_novo = cd.coletar(cli_novo, fonte, datetime.date(2020, 7, 14), datetime.date(2020, 7, 15))
        enviados = [p for p in res_novo["publicacoes"] if p["enviar"]]
        self.assertEqual(len(enviados), 1)
        self.assertEqual(enviados[0]["titulo"], "Decreto Federal Nº 10.422/2020")
        self.assertEqual(enviados[0]["data"], "2020-07-14")
        self.assertEqual(
            enviados[0]["url"],
            "https://sinoreg-es.org.br/posts-diversos/decreto-federal-no-10-422-2020/",
        )
        self.assertTrue(enviados[0]["descricao"].startswith("Prorroga os prazos para celebrar os acordos"))

        # Backfill histórico: decreto de 1974 com date recente na API não entra na janela.
        api_backfill = [{
            "date": "2026-12-30T10:00:00",
            "link": "https://sinoreg-es.org.br/posts-diversos/decreto-no-74-965-1974/",
            "title": {"rendered": "Decreto nº 74.965/1974"},
            "excerpt": {"rendered": ""},
        }]
        cli_backfill = _ClienteFalso({
            URL_DECRETOS: (200, HTML_DECRETOS_REAL),
            "https://sinoreg-es.org.br/wp-json/wp/v2/posts-diversos?per_page=50&categorias-diversas=32": (
                200, json.dumps(api_backfill)
            ),
        })
        res_backfill = cd.coletar(cli_backfill, fonte, datetime.date(2026, 12, 29), datetime.date(2026, 12, 30))
        dec_1974 = next(p for p in res_backfill["publicacoes"] if "74-965" in p["url"])
        self.assertEqual(dec_1974["data"], "1974-11-26")
        self.assertFalse(dec_1974["enviar"])

    def test_invariantes_configuracao_e_kollemata_emails_intacto(self):
        fontes = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
        self.assertEqual(len(fontes), 43)
        por_nome = {f["fonte"]: f for f in fontes}

        decretos = por_nome["Kollemata | Decretos"]
        self.assertEqual(decretos["url"], URL_DECRETOS)
        self.assertEqual(decretos["coleta"], "wordpress")
        self.assertEqual(decretos["wp_api_url"], WP_API_DECRETOS)
        self.assertTrue(decretos["ativo"])

        emails = por_nome["Kollemata | E-mails"]
        self.assertEqual(emails["categoria"], "Registros e Cartórios")
        self.assertEqual(emails["url"], "")
        self.assertEqual(emails["coleta"], "email")
        self.assertTrue(emails["ativo"])
        self.assertNotIn("wp_api_url", emails)

        self.assertEqual(gb.MAPA["Kollemata | Decretos"], ["imobiliario-infraestrutura"])
        self.assertEqual(gb.MAPA["Kollemata | E-mails"], ["imobiliario-infraestrutura"])
        self.assertEqual(len(gb.MAPA), 46)
        self.assertEqual(len(gb.SLUGS), 9)


if __name__ == "__main__":
    unittest.main()
