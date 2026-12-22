"""Testes offline da recuperacao de atos do Planalto indexados tardiamente na API do Senado."""

import datetime
import json
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import coleta_direta as cd
import gerar_boletim as gb


class ClienteSenadoFalso:
    """Simula a API Dados Abertos do Senado Federal sem chamadas de rede."""

    def __init__(self, listas_por_tipo, detalhes_por_id):
        self.listas_por_tipo = listas_por_tipo
        self.detalhes_por_id = detalhes_por_id
        self.requisicoes = 0

    def baixar_api_publica(self, url, aceitar="application/json"):
        self.requisicoes += 1
        if "legislacao/lista?" in url:
            tipo = url.split("tipo=")[1].split("&")[0]
            docs = self.listas_por_tipo.get(tipo, [])
            corpo = {"ListaDocumento": {"documentos": {"documento": docs}}}
            return {"status": 200, "url_final": url, "texto": json.dumps(corpo), "bloqueio": "", "erro": ""}
        if "/dadosabertos/legislacao/" in url:
            doc_id = url.rstrip("/").split("/")[-1]
            det = self.detalhes_por_id.get(doc_id)
            if det is None:
                return {"status": 404, "url_final": url, "texto": "{}", "bloqueio": "", "erro": ""}
            corpo = {"DetalheDocumento": {"documentos": {"documento": [det]}}}
            return {"status": 200, "url_final": url, "texto": json.dumps(corpo), "bloqueio": "", "erro": ""}
        return {"status": 404, "url_final": url, "texto": "", "bloqueio": "", "erro": ""}

    baixar = baixar_api_publica


def _doc_lista(doc_id, numero, nome, dt_ass, ementa):
    return {
        "id": doc_id,
        "numero": numero,
        "normaNome": nome,
        "dataassinatura": dt_ass,
        "ementa": ementa,
    }


def _detalhe(nome, url_doc, dt_dou, ementa):
    return {
        "identificacao": {"normaNome": nome, "urlDocumento": url_doc},
        "ementa": ementa,
        "publicacoes": {
            "publicacao": [
                {"siglaFonte": "DOU", "fonte": "Diário Oficial da União", "tipo": "PUB", "data": dt_dou}
            ]
        },
    }


class TestePlanaltoIndexacaoTardia(unittest.TestCase):
    def setUp(self):
        self.fonte = {
            "fonte": "Planalto | Resenha Diaria",
            "categoria": "Legislação Federal",
            "url": "https://legis.senado.leg.br/legislacao/",
            "coleta": "planalto",
        }
        self.listas = {
            "LEI": [
                _doc_lista("1001", "15589", "Lei nº 15.589 de 17/12/2026", "17/12/2026", "Institui a FN-SUS."),
            ],
            "LCP": [
                _doc_lista("1002", "242", "Lei Complementar nº 242 de 18/12/2026", "18/12/2026", "Altera tributos federais."),
            ],
            "DEC": [
                _doc_lista("1003", "13209", "Decreto nº 13.209 de 17/12/2026", "17/12/2026", "Regulamenta programa A."),
                _doc_lista("1004", "13210", "Decreto nº 13.210 de 18/12/2026", "18/12/2026", "Regulamenta programa B."),
            ],
            "MPV": [
                _doc_lista("1005", "1408", "Medida Provisória nº 1.408 de 19/12/2026", "19/12/2026", "Regime jurídico transitório."),
            ],
        }
        self.detalhes = {
            "1001": _detalhe("Lei nº 15.589 de 17/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:lei:2026-12-17;15589", "18/12/2026", "Institui a FN-SUS."),
            "1002": _detalhe("Lei Complementar nº 242 de 18/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:lei.complementar:2026-12-18;242", "18/12/2026", "Altera tributos federais."),
            "1003": _detalhe("Decreto nº 13.209 de 17/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-17;13209", "18/12/2026", "Regulamenta programa A."),
            "1004": _detalhe("Decreto nº 13.210 de 18/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-18;13210", "18/12/2026", "Regulamenta programa B."),
            "1005": _detalhe("Medida Provisória nº 1.408 de 19/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:medida.provisoria:2026-12-19;1408", "19/12/2026", "Regime jurídico transitório."),
        }

    def test_recupera_indexacao_tardia_sem_reenviar_vistos_e_deduplica_dia_seguinte(self):
        # Historico da edicao de segunda (21/12): apenas Lei 15.589 e Decreto 13.209 foram vistos.
        hist_21 = {
            "urls": {
                "https://normas.leg.br/?urn=urn:lex:br:federal:lei:2026-12-17;15589": "2026-12-21",
                "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-17;13209": "2026-12-21",
            },
            "titulos": {
                cd._chave_titulo_planalto("Lei nº 15.589 de 17/12/2026"): "2026-12-21",
                cd._chave_titulo_planalto("Decreto nº 13.209 de 17/12/2026"): "2026-12-21",
            },
        }
        ctx_22 = {
            "vistos": {
                "urls": list(hist_21["urls"].keys()),
                "titulos": list(hist_21["titulos"].keys()),
            }
        }
        cli = ClienteSenadoFalso(self.listas, self.detalhes)
        inicio_22 = datetime.date(2026, 12, 21)
        fim_22 = datetime.date(2026, 12, 22)
        res_22 = cd.coletar(cli, self.fonte, inicio_22, fim_22, contexto_planalto=ctx_22)
        por_titulo = {p["titulo"]: p for p in res_22["publicacoes"]}

        for tardio in (
            "Lei Complementar nº 242 de 18/12/2026",
            "Decreto nº 13.210 de 18/12/2026",
            "Medida Provisória nº 1.408 de 19/12/2026",
        ):
            self.assertTrue(por_titulo[tardio].get("elegivel_atrasada"), tardio)
            self.assertEqual(por_titulo[tardio].get("motivo_elegibilidade"), "indexacao_tardia_senado")
            self.assertTrue(por_titulo[tardio].get("enviar"), tardio)
            self.assertIn(tardio, res_22["texto"])

        for ja_enviado in ("Lei nº 15.589 de 17/12/2026", "Decreto nº 13.209 de 17/12/2026"):
            self.assertFalse(por_titulo[ja_enviado].get("elegivel_atrasada"), ja_enviado)
            self.assertFalse(por_titulo[ja_enviado].get("na_janela"), ja_enviado)
            self.assertFalse(por_titulo[ja_enviado].get("enviar"), ja_enviado)

        material_22 = [
            {
                "fonte": "Planalto | Resenha Diaria",
                "categoria": "Legislação Federal",
                "metodo": "planalto",
                "metodo_usado": "planalto",
                "estruturado": True,
                "publicacoes": res_22["publicacoes"],
            }
        ]
        # filtrar_itens_janela_e_newsletters preserva os 3 atos retornados pela IA com flag propria.
        itens_ia = [
            {
                "fonte": "Planalto | Resenha Diaria",
                "titulo": "Lei Complementar nº 242 de 18/12/2026",
                "url": "https://normas.leg.br/?urn=urn:lex:br:federal:lei.complementar:2026-12-18;242",
                "data_publicacao": "2026-12-18",
                "resumo": "Altera tributos federais.",
            },
            {
                "fonte": "Planalto | Resenha Diaria",
                "titulo": "Lei nº 15.589 de 17/12/2026",
                "url": "https://normas.leg.br/?urn=urn:lex:br:federal:lei:2026-12-17;15589",
                "data_publicacao": "2026-12-18",
                "resumo": "Institui a FN-SUS.",
            },
        ]
        filtrados = gb.filtrar_itens_janela_e_newsletters(itens_ia, material_22, inicio_22, fim_22)
        self.assertEqual([i["titulo"] for i in filtrados], ["Lei Complementar nº 242 de 18/12/2026"])
        self.assertTrue(filtrados[0].get("indexacao_tardia_senado"))
        self.assertFalse(filtrados[0].get("newsletter_atrasada"))

        # publicacoes_nao_devolvidas recupera os demais (Decreto 13.210 e MPV 1.408).
        nao_dev, _ = gb.publicacoes_nao_devolvidas(material_22, filtrados, "gemini-teste")
        titulos_nd = {i["titulo"] for i in nao_dev}
        self.assertEqual(
            titulos_nd,
            {"Decreto nº 13.210 de 18/12/2026", "Medida Provisória nº 1.408 de 19/12/2026"},
        )
        for item_nd in nao_dev:
            self.assertTrue(item_nd.get("indexacao_tardia_senado"))
            self.assertFalse(item_nd.get("newsletter_atrasada"))

        # Registra edicao 22/12 e simula 23/12: nenhum dos 5 atos deve ser reenviado.
        hist_22 = gb.registrar_vistos_planalto(hist_21, material_22, filtrados + nao_dev, "2026-12-22")
        ctx_23 = {"vistos": {"urls": list(hist_22["urls"].keys()), "titulos": list(hist_22["titulos"].keys())}}
        res_23 = cd.coletar(cli, self.fonte, datetime.date(2026, 12, 22), datetime.date(2026, 12, 23), contexto_planalto=ctx_23)
        self.assertFalse(any(p.get("enviar") for p in res_23["publicacoes"]))
        self.assertFalse(any(p.get("elegivel_atrasada") for p in res_23["publicacoes"]))

    def test_bootstrap_indice_ignora_itens_fora_da_janela_nao_enviados(self):
        indice_ant = {
            "data_execucao": "2026-12-22",
            "fontes": [
                {
                    "fonte": "Planalto | Resenha Diaria",
                    "publicacoes": [
                        {
                            "titulo": "Medida Provisória nº 1.408 de 19/12/2026",
                            "url": "https://normas.leg.br/?urn=urn:lex:br:federal:medida.provisoria:2026-12-19;1408",
                            "na_janela": False,
                            "enviar": False,
                        },
                        {
                            "titulo": "Lei nº 15.589 de 17/12/2026",
                            "url": "https://normas.leg.br/?urn=urn:lex:br:federal:lei:2026-12-17;15589",
                            "na_janela": True,
                            "enviar": True,
                        },
                    ],
                }
            ],
        }
        boletim_ant = {
            "data_execucao": "2026-12-21",
            "itens": [
                {
                    "fonte": "Planalto | Resenha Diaria",
                    "titulo": "Decreto nº 13.209 de 17/12/2026",
                    "url": "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-17;13209",
                }
            ],
        }
        hist = gb.atualizar_historico_planalto(
            None,
            indice_anterior=indice_ant,
            boletim_anterior=boletim_ant,
            hoje=datetime.date(2026, 12, 23),
        )
        self.assertIn("https://normas.leg.br/?urn=urn:lex:br:federal:lei:2026-12-17;15589", hist["urls"])
        self.assertIn("https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-17;13209", hist["urls"])
        self.assertNotIn("https://normas.leg.br/?urn=urn:lex:br:federal:medida.provisoria:2026-12-19;1408", hist["urls"])

    def test_sem_historico_nao_marca_elegivel_atrasada(self):
        cli = ClienteSenadoFalso(self.listas, self.detalhes)
        res = cd.coletar(cli, self.fonte, datetime.date(2026, 12, 21), datetime.date(2026, 12, 22))
        self.assertFalse(any(p.get("elegivel_atrasada") for p in res["publicacoes"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
