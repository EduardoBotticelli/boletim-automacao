"""Testes offline completos para o tratamento de newsletters atrasadas e controle entre edicoes."""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import coleta_direta as cd  # noqa: E402
import controle_newsletters as cn  # noqa: E402
import gerar_boletim as gb  # noqa: E402
import gerar_boletim_final as gbf  # noqa: E402


def _fonte_email(nome: str = "iNFRA Energia") -> dict:
    return {"fonte": nome, "categoria": "Energia e Recursos", "url": "", "coleta": "email"}


def _item(
    fonte: str,
    titulo: str,
    url: str,
    data: str,
    descricao: str = "Resumo informativo sobre ato ou notícia regulatória.",
    **extras,
) -> dict:
    base = {
        "fonte": fonte,
        "titulo": titulo,
        "url": url,
        "data": data,
        "descricao": descricao,
    }
    base.update(extras)
    return base


class TesteNewslettersAtrasadas(unittest.TestCase):
    def _coletar_com_itens(
        self,
        itens: list[dict],
        fontes: list[dict],
        inicio: dt.date,
        fim: dt.date,
        *,
        ultima_coleta_em=None,
        historico=None,
    ):
        entrada = {
            "atualizado_em": f"{fim.isoformat()}T08:00:00-03:00",
            "itens": itens,
        }
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "itens.json"
            caminho.write_text(json.dumps(entrada, ensure_ascii=False), encoding="utf-8")
            anterior = cd.EMAIL_ITEMS_PATH
            cd.EMAIL_ITEMS_PATH = caminho
            try:
                return gb.coletar(
                    fc=None,
                    ativas=fontes,
                    inicio=inicio,
                    hoje=fim,
                    pausa=0,
                    historico={f["fonte"]: 5 for f in fontes},
                    coletor=cd.coletar,
                    contexto_email={"ultima_coleta_em": ultima_coleta_em, "historico": historico},
                )
            finally:
                cd.EMAIL_ITEMS_PATH = anterior

    def test_01_newsletter_recebida_antes_da_coleta_entra_na_janela_normal(self) -> None:
        fontes = [_fonte_email("iNFRA Energia")]
        itens = [
            _item(
                "iNFRA Energia",
                "ANEEL aprova regras tarifárias",
                "https://exemplo.invalid/n1",
                "2026-12-09",
                disponibilizado_em="2026-12-09T08:05:00-03:00",
            )
        ]
        material, _ = self._coletar_com_itens(
            itens,
            fontes,
            dt.date(2026, 12, 8),
            dt.date(2026, 12, 9),
            ultima_coleta_em="2026-12-07T08:31:00-03:00",
        )
        pubs = material[0]["publicacoes"]
        self.assertEqual(len(pubs), 1)
        self.assertTrue(pubs[0]["na_janela"])
        self.assertTrue(pubs[0]["enviar"])
        self.assertEqual(pubs[0]["data"], "2026-12-09")
        self.assertEqual(pubs[0]["motivo_elegibilidade"], "janela_normal")

    def test_02_newsletter_recebida_depois_da_coleta_entra_no_dia_seguinte(self) -> None:
        fontes = [_fonte_email("iNFRA Energia")]
        itens = [
            _item(
                "iNFRA Energia",
                "Publicação vespertina do dia 09",
                "https://exemplo.invalid/tarde-09",
                "2026-12-09",
                disponibilizado_em="2026-12-09T16:10:00-03:00",
            )
        ]
        material, _ = self._coletar_com_itens(
            itens,
            fontes,
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            ultima_coleta_em="2026-12-09T08:31:34-03:00",
        )
        pubs = material[0]["publicacoes"]
        self.assertTrue(pubs[0]["na_janela"])
        self.assertTrue(pubs[0]["enviar"])
        self.assertEqual(pubs[0]["data"], "2026-12-09")

    def test_03_newsletter_processada_com_atraso_maior_que_24h_caso_real_09_12(self) -> None:
        fontes = [_fonte_email("iNFRA Energia"), _fonte_email("Agência iNFRA")]
        itens = [
            _item(
                "iNFRA Energia",
                "Leilão de transmissão recebe novas diretrizes",
                "https://exemplo.invalid/infra-08-atrasado",
                "2026-12-08",
                disponibilizado_em="2026-12-09T13:36:32-03:00",
            ),
            _item(
                "Agência iNFRA",
                "ANTAQ atualiza normas portuárias",
                "https://exemplo.invalid/agencia-06-atrasado",
                "2026-12-06",
                disponibilizado_em="2026-12-09T13:36:10-03:00",
            ),
            _item(
                "iNFRA Energia",
                "Item antigo já processado antes da última coleta",
                "https://exemplo.invalid/antigo-ja-visto",
                "2026-12-06",
                disponibilizado_em="2026-12-06T15:00:00-03:00",
            ),
        ]
        material, _ = self._coletar_com_itens(
            itens,
            fontes,
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            ultima_coleta_em="2026-12-09T08:31:34-03:00",
        )
        dossier, _ = gb.montar_dossier(material)
        self.assertEqual(len(dossier), 2)

        pubs_infra = {p["url"]: p for p in material[0]["publicacoes"]}
        p_08 = pubs_infra["https://exemplo.invalid/infra-08-atrasado"]
        self.assertFalse(p_08["na_janela"])
        self.assertTrue(p_08["elegivel_atrasada"])
        self.assertTrue(p_08["enviar"])
        self.assertEqual(p_08["data"], "2026-12-08")

        p_ant = pubs_infra["https://exemplo.invalid/antigo-ja-visto"]
        self.assertFalse(p_ant["enviar"])

        p_06 = material[1]["publicacoes"][0]
        self.assertTrue(p_06["elegivel_atrasada"])
        self.assertTrue(p_06["enviar"])
        self.assertEqual(p_06["data"], "2026-12-06")

        # Preserva no filtro pós-Gemini sem alterar data_publicacao nem perder itens não devolvidos pela IA.
        filtrados = gb.filtrar_itens_janela_e_newsletters(
            [
                {
                    "fonte": "iNFRA Energia",
                    "categoria": "Energia e Recursos",
                    "titulo": "Leilão de transmissão recebe novas diretrizes",
                    "url": "https://exemplo.invalid/infra-08-atrasado",
                    "data_publicacao": "2026-12-08",
                    "resumo": "Resumo preservado.",
                    "boletins_confirmados": ["regulatorio-oleo-gas"],
                }
            ],
            material,
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
        )
        self.assertEqual(len(filtrados), 1)
        self.assertEqual(filtrados[0]["data_publicacao"], "2026-12-08")
        self.assertTrue(filtrados[0]["newsletter_atrasada"])

        nao_devolvidos, _ = gb.publicacoes_nao_devolvidas(material, filtrados, "gemini-test")
        self.assertEqual([n["url"] for n in nao_devolvidos], ["https://exemplo.invalid/agencia-06-atrasado"])
        self.assertEqual(nao_devolvidos[0]["data_publicacao"], "2026-12-06")
        self.assertTrue(nao_devolvidos[0]["newsletter_atrasada"])

    def test_04_newsletter_antes_de_fim_de_semana(self) -> None:
        fontes = [_fonte_email("Agência iNFRA")]
        itens = [
            _item("Agência iNFRA", "Sexta à tarde", "https://exemplo.invalid/sex", "2026-12-04", disponibilizado_em="2026-12-04T18:00:00-03:00"),
            _item("Agência iNFRA", "Quinta recuperada no sábado", "https://exemplo.invalid/qui-atrasada", "2026-12-03", disponibilizado_em="2026-12-05T11:00:00-03:00"),
        ]
        # Segunda 07/12 usa janela [04/12, 07/12] e ultima coleta em 04/12 08:31.
        material, _ = self._coletar_com_itens(
            itens,
            fontes,
            dt.date(2026, 12, 4),
            dt.date(2026, 12, 7),
            ultima_coleta_em="2026-12-04T08:31:00-03:00",
        )
        pubs = {p["url"]: p for p in material[0]["publicacoes"]}
        self.assertTrue(pubs["https://exemplo.invalid/sex"]["na_janela"])
        self.assertTrue(pubs["https://exemplo.invalid/sex"]["enviar"])
        self.assertTrue(pubs["https://exemplo.invalid/qui-atrasada"]["elegivel_atrasada"])
        self.assertTrue(pubs["https://exemplo.invalid/qui-atrasada"]["enviar"])

    def test_05_newsletter_apos_feriado_com_e_sem_disponibilizado_em(self) -> None:
        fontes = [_fonte_email("Tributário.com")]
        itens = [
            _item("Tributário.com", "Dia 07 sem campo novo", "https://exemplo.invalid/feriado-legado", "2026-12-07"),
            _item("Tributário.com", "Dia 07 com campo novo", "https://exemplo.invalid/feriado-novo", "2026-12-07", disponibilizado_em="2026-12-07T16:40:00-03:00"),
        ]
        # Feriado em 08/12 (sem coleta); coleta seguinte em 09/12 com janela [08/12, 09/12].
        material, _ = self._coletar_com_itens(
            itens,
            fontes,
            dt.date(2026, 12, 8),
            dt.date(2026, 12, 9),
            ultima_coleta_em="2026-12-07T08:31:00-03:00",
        )
        pubs = material[0]["publicacoes"]
        self.assertEqual([p["enviar"] for p in pubs], [True, True])
        self.assertEqual(pubs[0]["motivo_elegibilidade"], "atrasada_pos_lacuna_ou_feriado")
        self.assertEqual(pubs[1]["motivo_elegibilidade"], "atrasada_disponibilizada_pos_coleta")

    def test_06_noticia_ja_publicada_em_edicao_anterior_e_suprimida(self) -> None:
        historico = cn.atualizar_historico_newsletters(
            None,
            boletim_anterior={
                "data_execucao": "2026-12-09",
                "itens": [
                    {
                        "fonte": "IRIB",
                        "titulo": "Nota IRIB já publicada",
                        "url": "https://exemplo.invalid/irib-pub",
                        "data_publicacao": "2026-12-09",
                        "boletins": ["imobiliario-infraestrutura"],
                    }
                ],
            },
            decisoes_anteriores={
                "revisao_concluida": True,
                "data_execucao": "2026-12-09",
                "decisoes": [
                    {
                        "fonte": "IRIB",
                        "titulo": "Nota IRIB já publicada",
                        "url": "https://exemplo.invalid/irib-pub",
                        "status": "aprovado",
                        "radares_finais": ["imobiliario-infraestrutura"],
                    }
                ],
            },
            resumo_final_anterior={
                "status": "sucesso",
                "data_edicao": "2026-12-09",
                "publicadas_no_eml": [
                    {
                        "fonte": "IRIB",
                        "titulo": "Nota IRIB já publicada",
                        "url": "https://exemplo.invalid/irib-pub",
                        "data_publicacao": "2026-12-09",
                        "radares": ["imobiliario-infraestrutura"],
                    }
                ],
                "fora_do_email": [],
            },
            fontes_email=["IRIB"],
            hoje=dt.date(2026, 12, 10),
        )

        # Mesmo estando na janela [09/12, 10/12], não deve republicar na edição de 10/12.
        material, _ = self._coletar_com_itens(
            [_item("IRIB", "Nota IRIB já publicada", "https://exemplo.invalid/irib-pub", "2026-12-09")],
            [_fonte_email("IRIB")],
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            ultima_coleta_em="2026-12-09T08:31:00-03:00",
            historico=historico,
        )
        pub = material[0]["publicacoes"][0]
        self.assertTrue(pub["suprimida_ja_publicada"])
        self.assertFalse(pub["enviar"])
        self.assertEqual(pub["estado_historico_anterior"], "incluida_no_eml")

    def test_07_noticia_rejeitada_nao_e_considerada_publicada(self) -> None:
        historico = cn.atualizar_historico_newsletters(
            None,
            boletim_anterior={
                "data_execucao": "2026-12-09",
                "itens": [
                    {
                        "fonte": "iNFRA Energia",
                        "titulo": "Nota rejeitada pela curadoria",
                        "url": "https://exemplo.invalid/rejeitada",
                        "data_publicacao": "2026-12-09",
                        "boletins": ["regulatorio-oleo-gas"],
                    }
                ],
            },
            decisoes_anteriores={
                "revisao_concluida": True,
                "data_execucao": "2026-12-09",
                "decisoes": [
                    {
                        "fonte": "iNFRA Energia",
                        "titulo": "Nota rejeitada pela curadoria",
                        "url": "https://exemplo.invalid/rejeitada",
                        "status": "rejeitado",
                        "radares_finais": [],
                    }
                ],
            },
            resumo_final_anterior={
                "status": "sucesso",
                "data_edicao": "2026-12-09",
                "publicadas_no_eml": [],
                "fora_do_email": [
                    {
                        "fonte": "iNFRA Energia",
                        "titulo": "Nota rejeitada pela curadoria",
                        "url": "https://exemplo.invalid/rejeitada",
                        "motivo": "Retirada na curadoria",
                    }
                ],
            },
            fontes_email=["iNFRA Energia"],
            hoje=dt.date(2026, 12, 10),
        )
        ch = cn.chave_item("iNFRA Energia", "https://exemplo.invalid/rejeitada", "Nota rejeitada pela curadoria")
        reg = historico["itens"][ch]
        self.assertEqual(reg["estado"], "rejeitada")
        self.assertFalse(reg["publicada"])
        self.assertFalse(reg["em_eml"])
        self.assertTrue(reg["rejeitada"])

        # Fora da janela: rejeitada anteriormente não entra como "atrasada" por já ter passado por curadoria.
        pubs_atraso, _ = cn.avaliar_elegibilidade_email(
            [_item("iNFRA Energia", "Nota rejeitada pela curadoria", "https://exemplo.invalid/rejeitada", "2026-12-07", disponibilizado_em="2026-12-09T14:00:00-03:00")],
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            ultima_coleta_em="2026-12-09T08:31:00-03:00",
            historico=historico,
        )
        self.assertFalse(pubs_atraso[0]["suprimida_ja_publicada"])
        self.assertFalse(pubs_atraso[0]["elegivel_atrasada"])
        self.assertFalse(pubs_atraso[0]["enviar"])

        # Na janela normal: continua não tratada como publicada.
        pubs_norm, res = cn.avaliar_elegibilidade_email(
            [_item("iNFRA Energia", "Nota rejeitada pela curadoria", "https://exemplo.invalid/rejeitada", "2026-12-09")],
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            historico=historico,
        )
        self.assertFalse(pubs_norm[0]["suprimida_ja_publicada"])
        self.assertTrue(pubs_norm[0]["enviar"])
        self.assertEqual(res["rejeitadas_nao_publicadas"], 1)

    def test_08_noticias_distintas_com_mesma_url_nao_se_suprimem(self) -> None:
        url_edicao = "https://exemplo.invalid/edicao-dia-08"
        historico = cn.atualizar_historico_newsletters(
            None,
            resumo_final_anterior={
                "status": "sucesso",
                "data_edicao": "2026-12-09",
                "publicadas_no_eml": [
                    {
                        "fonte": "Tributário.com",
                        "titulo": "Nota A já publicada",
                        "url": url_edicao,
                        "data_publicacao": "2026-12-08",
                        "radares": ["direito-tributario"],
                    }
                ],
            },
            fontes_email=["Tributário.com"],
            hoje=dt.date(2026, 12, 10),
        )
        itens = [
            _item("Tributário.com", "Nota A já publicada", url_edicao, "2026-12-08", disponibilizado_em="2026-12-08T10:00:00-03:00"),
            _item("Tributário.com", "Nota B tardia com mesma URL", url_edicao, "2026-12-08", disponibilizado_em="2026-12-09T14:00:00-03:00"),
        ]
        material, _ = self._coletar_com_itens(
            itens,
            [_fonte_email("Tributário.com")],
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            ultima_coleta_em="2026-12-09T08:31:00-03:00",
            historico=historico,
        )
        pubs = {p["titulo"]: p for p in material[0]["publicacoes"]}
        self.assertFalse(pubs["Nota A já publicada"]["enviar"])
        self.assertTrue(pubs["Nota A já publicada"]["suprimida_ja_publicada"])
        self.assertTrue(pubs["Nota B tardia com mesma URL"]["enviar"])
        self.assertTrue(pubs["Nota B tardia com mesma URL"]["elegivel_atrasada"])

    def test_09_compatibilidade_legado_sem_novos_campos_e_diferenciacao_5_estados(self) -> None:
        # Legado: resumo_geracao_final sem publicadas_no_eml, decisoes aprovadas viram incluida_no_eml.
        hist = cn.atualizar_historico_newsletters(
            None,
            boletim_anterior={
                "data_execucao": "2026-12-09",
                "itens": [
                    {"fonte": "IRIB", "titulo": "Coletada sem radar", "url": "https://exemplo.invalid/c1", "data_publicacao": "2026-12-09", "boletins": []},
                    {"fonte": "IRIB", "titulo": "Sugerida com radar", "url": "https://exemplo.invalid/s1", "data_publicacao": "2026-12-09", "boletins": ["imobiliario-infraestrutura"]},
                ],
            },
            decisoes_anteriores={
                "revisao_concluida": True,
                "data_execucao": "2026-12-09",
                "decisoes": [
                    {"fonte": "IRIB", "titulo": "Sugerida com radar", "url": "https://exemplo.invalid/s1", "status": "aprovado", "radares_finais": ["imobiliario-infraestrutura"]},
                ],
            },
            resumo_final_anterior={"status": "sucesso", "data_edicao": "2026-12-09"},
            fontes_email=["IRIB"],
            hoje=dt.date(2026, 12, 10),
        )
        # Reprocessando com revisão de 10/12 sem resumo final ainda -> estado 'aprovada'.
        hist2 = cn.atualizar_historico_newsletters(
            hist,
            decisoes_anteriores={
                "revisao_concluida": True,
                "data_execucao": "2026-12-10",
                "decisoes": [
                    {"fonte": "IRIB", "titulo": "Aprovada sem EML ainda", "url": "https://exemplo.invalid/a1", "status": "aprovado", "radares_finais": ["imobiliario-infraestrutura"]},
                ],
            },
            resumo_final_anterior=None,
            fontes_email=["IRIB"],
            hoje=dt.date(2026, 12, 10),
        )
        hist3 = cn.registrar_coleta_edicao(
            hist2,
            [{"fonte": "IRIB", "titulo": "Nova sugerida", "url": "https://exemplo.invalid/s2", "data_publicacao": "2026-12-10", "boletins": ["imobiliario-infraestrutura"]}],
            "2026-12-10",
            fontes_email=["IRIB"],
        )
        estados = {v["titulo"]: v for v in hist3["itens"].values()}
        self.assertEqual(estados["Coletada sem radar"]["estado"], "coletada")
        self.assertFalse(estados["Coletada sem radar"]["publicada"])
        self.assertEqual(estados["Nova sugerida"]["estado"], "sugerida")
        self.assertFalse(estados["Nova sugerida"]["publicada"])
        self.assertEqual(estados["Aprovada sem EML ainda"]["estado"], "aprovada")
        self.assertTrue(estados["Aprovada sem EML ainda"]["publicada"])
        self.assertFalse(estados["Aprovada sem EML ainda"]["em_eml"])
        self.assertEqual(estados["Sugerida com radar"]["estado"], "incluida_no_eml")
        self.assertTrue(estados["Sugerida com radar"]["em_eml"])

        # Legado em itens.json (sem disponibilizado_em) de 07/12 NÃO vira enxurrada em 10/12 se houve coleta em 09/12.
        pubs_leg, _ = cn.avaliar_elegibilidade_email(
            [_item("IRIB", "Item antigo de 07/12 sem campo novo", "https://exemplo.invalid/old-07", "2026-12-07")],
            dt.date(2026, 12, 9),
            dt.date(2026, 12, 10),
            ultima_coleta_em="2026-12-09T08:31:00-03:00",
            historico=hist3,
        )
        self.assertFalse(pubs_leg[0]["enviar"])

        # Preserva Filtro 1 intacto.
        self.assertEqual(gb.MAPA[gb.chave_fonte("Secretaria de Prêmios e Apostas | Notícias")], [])
        self.assertEqual(len(gb.SLUGS), 9)

    def test_10_gerar_boletim_final_registra_publicadas_no_eml(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            base = Path(pasta)
            out = base / "output"
            out.mkdir()
            (out / "boletim.json").write_text(
                json.dumps({
                    "data_execucao": "2026-12-09",
                    "itens": [
                        {
                            "fonte": "IRIB",
                            "categoria": "Registros e Cartórios",
                            "titulo": "Nota IRIB aprovada",
                            "data_publicacao": "2026-12-08",
                            "resumo": "Resumo aprovado.",
                            "url": "https://exemplo.invalid/irib-1",
                            "boletins": ["imobiliario-infraestrutura"],
                            "boletins_confirmados": ["imobiliario-infraestrutura"],
                            "boletins_rejeitados": [],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            (out / "decisoes_alice.json").write_text(
                json.dumps({
                    "versao_formato": 2,
                    "revisao_concluida": True,
                    "origem": "portal-curadoria",
                    "data_execucao": "2026-12-09",
                    "decisoes": [
                        {
                            "id": "it-manual-test",
                            "fonte": "IRIB",
                            "titulo": "Nota IRIB aprovada",
                            "url": "https://exemplo.invalid/irib-1",
                            "status": "aprovado",
                            "radares_finais": ["imobiliario-infraestrutura"],
                            "boletins": ["imobiliario-infraestrutura"],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            with (
                patch.object(gbf, "OUTPUT_DIR", out),
                patch.object(gbf, "BOLETIM_PATH", out / "boletim.json"),
                patch.object(gbf, "DECISOES_PATH", out / "decisoes_alice.json"),
                patch.object(gbf, "RESUMO_PATH", out / "resumo_geracao_final.json"),
            ):
                gbf.main()
            resumo = json.loads((out / "resumo_geracao_final.json").read_text(encoding="utf-8"))
            self.assertEqual(resumo["status"], "sucesso")
            self.assertEqual(len(resumo["publicadas_no_eml"]), 1)
            self.assertEqual(resumo["publicadas_no_eml"][0]["url"], "https://exemplo.invalid/irib-1")
            self.assertEqual(resumo["publicadas_no_eml"][0]["radares"], ["imobiliario-infraestrutura"])


if __name__ == "__main__":
    unittest.main()
