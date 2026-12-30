"""Testes offline da Etapa B: apresentação das notícias nos nove Radares."""

import collections
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import ajustes_templates as at
import gerar_boletim_final as gf
import templates_radar as tr


def _git_show(commit, caminho):
    return subprocess.check_output(
        ["git", "show", f"{commit}:{caminho}"],
        cwd=BASE,
        text=True,
    )


def _links_externos_noticias(html_texto):
    hrefs = re.findall(r'<a\b[^>]*\bhref="([^"]+)"', html_texto)
    return [
        u
        for u in hrefs
        if not u.startswith("#")
        and "forms.cloud.microsoft" not in u
        and "ldr.com.br" not in u
        and "linkedin.com" not in u
        and "instagram.com" not in u
    ]


class TestApresentacaoNoticiasRadares(unittest.TestCase):
    def test_01_colisao_de_placeholders_passagem_unica(self):
        modelo = (
            "<p class=MsoListParagraph style='mso-margin-top-alt:0cm;margin-bottom:10.0pt'>"
            "<b><span>Título | </span></b>"
            "<span>Acesse a matéria<b><br></b></span>"
            "<span>Descrição</span></p>"
        )
        noticia = {
            "titulo": "Guia sobre Acesse a matéria e Descrição no portal",
            "url": "https://exemplo.invalid/artigo?campo=Descrição",
            "resumo": "Texto que menciona Título | e Acesse a matéria literalmente.",
        }
        saida = tr._preencher_unidade(modelo, noticia, ultimo=True)
        self.assertIn("Guia sobre Acesse a matéria e Descrição no portal | ", saida)
        self.assertIn('href="https://exemplo.invalid/artigo?campo=Descrição"', saida)
        self.assertIn("Texto que menciona Título | e Acesse a matéria literalmente.", saida)
        self.assertEqual(len(re.findall(r"<a\b", saida)), 1)
        self.assertIn("margin-top:0cm;", saida)
        self.assertIn("margin-bottom:0cm", saida)

    def test_02_titulo_caixa_alta_normalizado_siglas_e_dou(self):
        # Casos reais do DOU citados na revisão
        self.assertEqual(
            gf.formatar_titulo_ato_dou(
                "RESOLUÇÃO DA DIRETORIA COLEGIADA ANVISA Nº 1.053, DE 28 DE DEZEMBRO DE 2026 "
                "(Agência Nacional de Vigilância Sanitária)"
            ),
            "Resolução RDC nº 1.053/2026 – Anvisa",
        )
        self.assertEqual(
            gf.formatar_titulo_ato_dou(
                "PORTARIA MPA Nº 813, DE 28 DE DEZEMBRO DE 2026 (Ministério da Pesca e Aquicultura)"
            ),
            "Portaria nº 813/2026 – MPA",
        )
        self.assertEqual(
            gf.formatar_titulo_ato_dou(
                "INSTRUÇÃO NORMATIVA CFA Nº 18, DE 22 DE DEZEMBRO DE 2026 (Conselho Federal de Administração)"
            ),
            "Instrução Normativa nº 18/2026 – CFA",
        )
        self.assertEqual(
            gf.formatar_titulo_ato_dou(
                "ATO NORMATIVO Nº 1.035, DE 28 DE DEZEMBRO DE 2026 (Superior Tribunal Militar)"
            ),
            "Ato Normativo nº 1.035/2026 – STM",
        )

        # Não-DOU em caixa alta: preserva siglas, nomes próprios e romanos por contexto
        self.assertEqual(gf.normalizar_titulo_caixa_alta("CNPJ TÉCNICO"), "CNPJ técnico")
        tjms = gf.normalizar_titulo_caixa_alta(
            "TJMS – TRIBUNAL DE JUSTIÇA DO ESTADO DE MATO GROSSO DO SUL "
            "CONSOLIDAÇÃO DE PROPRIEDADE FIDUCIÁRIA. NOTIFICAÇÃO EXTRAJUDICIAL."
        )
        self.assertEqual(
            tjms,
            "TJMS – Tribunal de Justiça do Estado de Mato Grosso do Sul "
            "consolidação de propriedade fiduciária. Notificação extrajudicial.",
        )
        self.assertEqual(
            gf.normalizar_titulo_caixa_alta("ALTERA O ANEXO IV E O QUE EU VI NA SESSÃO NO RIO DE JANEIRO"),
            "Altera o anexo IV e o que eu vi na sessão no Rio de Janeiro",
        )
        self.assertEqual(
            gf.normalizar_titulo_caixa_alta("PRAZO ATÉ 1º DE JANEIRO EM SANTA HELENA/MA"),
            "Prazo até 1º de janeiro em Santa Helena/MA",
        )
        # Título misto com siglas não é classificado como caixa alta
        self.assertFalse(gf._eh_titulo_caixa_alta("ANP, ANEEL e ONS divulgam nota técnica"))

        # Preservação de edição humana e origem manual
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl.html, _ = at.aplicar(tpl.html, "regulatorio-oleo-gas", cfg)
        est = tr.analisar(tpl.html)
        itens = [
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "TÍTULO MANUAL EM CAIXA ALTA",
                "url": "https://www.in.gov.br/web/dou/-/manual",
                "resumo": "Resumo manual com [...] mantido.",
                "boletins": ["regulatorio-oleo-gas"],
                "origem": "manual",
                "_titulo_editado_humano": True,
                "_resumo_editado_humano": True,
            },
            {
                "fonte": "Portal da Reforma Tributária",
                "titulo": "CNPJ TÉCNICO",
                "url": "https://exemplo.invalid/cnpj-tecnico",
                "resumo": "Orientação sobre inscrição.",
                "boletins": ["regulatorio-oleo-gas"],
            },
        ]
        por_anc, _, _ = gf.agrupar_por_secao(
            itens, "regulatorio-oleo-gas", est.secoes, mapeamento["aliases_fonte"], "", at.ancora_generica(cfg)
        )
        por_url = {n["url"]: n for lst in por_anc.values() for n in lst}
        # Item 1: fontes fora do DOU/Destaques NÃO têm o título alterado e são registradas para resumo_geracao_final.json
        self.assertEqual(por_url["https://www.in.gov.br/web/dou/-/manual"]["titulo"], "TÍTULO MANUAL EM CAIXA ALTA")
        self.assertEqual(por_url["https://www.in.gov.br/web/dou/-/manual"]["resumo"], "Resumo manual com [...] mantido.")
        self.assertEqual(por_url["https://exemplo.invalid/cnpj-tecnico"]["titulo"], "Portal da Reforma Tributária — CNPJ TÉCNICO")

        nao_dou_caps = gf.detectar_titulos_caixa_alta_nao_dou({"regulatorio-oleo-gas": itens})
        self.assertEqual(
            nao_dou_caps,
            [{"fonte": "Portal da Reforma Tributária", "radar": "regulatorio-oleo-gas", "titulo": "CNPJ TÉCNICO"}],
        )

    def test_03_ausencia_de_trecho_notas_tecnicas_e_reticencias_colchetes_no_email(self):
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl.html, _ = at.aplicar(tpl.html, "regulatorio-oleo-gas", cfg)
        est = tr.analisar(tpl.html)
        itens = [
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": (
                    "RESOLUÇÃO DA DIRETORIA COLEGIADA ANVISA Nº 1.053, DE 28 DE DEZEMBRO DE 2026 "
                    "(Agência Nacional de Vigilância Sanitária)"
                ),
                "url": "https://www.in.gov.br/web/dou/-/anvisa-1053",
                "resumo": (
                    "Altera a RDC nº 585, de 10 de dezembro de 2021. "
                    "(+9 páginas de continuação no DOU, págs. 308–320)"
                ),
                "trecho_do_ato": {"texto": "Art. 1º O Anexo I passa a vigorar [...]", "secao": "1", "pagina": 307},
                "boletins": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "Senado Federal | Notícias",
                "titulo": "Vale-cultura já pode ser usado em eventos esportivos",
                "url": "https://www12.senado.leg.br/noticias/materias/2026/12/28/vale-cultura",
                "resumo": "O uso do vale-cultura em eventos esportivos já está valendo. É o que determina a Lei 15.596, de 2026. [...]",
                "boletins": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "Portaria (p. 120) (Secretaria de Orçamento Federal)",
                "url": "https://www.in.gov.br/web/dou/-/sof-120",
                "resumo": "Atualiza tabela orçamentária.",
                "boletins": ["regulatorio-oleo-gas"],
            },
        ]
        por_anc, sem_sec, _ = gf.agrupar_por_secao(
            itens, "regulatorio-oleo-gas", est.secoes, mapeamento["aliases_fonte"], "", at.ancora_generica(cfg)
        )
        self.assertEqual(sem_sec, [])
        html_saida = tr.preencher(tpl.html, est, "29.12.2026", por_anc, [at.ancora_generica(cfg)])
        for proibido in ("Trecho do ato", "font-size:8.0pt", "#404040", "de continuação no DOU", "(p. 120)", "[...]"):
            self.assertNotIn(proibido, html_saida)
        # Frase terminada em ano de 4 dígitos ("de 2026.") mantém o ponto final sem reticências
        self.assertIn("É o que determina a Lei 15.596, de 2026.", html_saida)
        # Entrada original preservada intacta (para o portal)
        self.assertIn("trecho_do_ato", itens[0])
        self.assertIn("(+9 páginas de continuação no DOU", itens[0]["resumo"])

        # Item 2: os três comportamentos obrigatórios de remoção de "[...]"
        self.assertEqual(
            gf._limpar_reticencias_colchetes("Vigência imediata em 2026! [...]"),
            "Vigência imediata em 2026!",
        )
        self.assertEqual(
            gf._limpar_reticencias_colchetes("Houve aprovação integral? [...]"),
            "Houve aprovação integral?",
        )
        self.assertEqual(
            gf._limpar_reticencias_colchetes(
                "Primeira frase completa sobre a medida em 2026. Segunda parte cortada no meio da [...]"
            ),
            "Primeira frase completa sobre a medida em 2026.",
        )
        self.assertEqual(
            gf._limpar_reticencias_colchetes(
                "Dispõe com fundamento na Lei nº 12.846, de 1º de [...]"
            ),
            "Dispõe com fundamento na Lei nº 12.846, de 1º de…",
        )

    def test_04_grupo_sem_repeticao_e_omissao_distintivos_iguais_ou_truncados(self):
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl.html, _ = at.aplicar(tpl.html, "regulatorio-oleo-gas", cfg)
        est = tr.analisar(tpl.html)
        itens = [
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "Superior Tribunal Militar: 2 atos normativos de mesmo teor, nº 1.036, 1.037",
                "url": "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=29/12/2026&jornal=515&pagina=340",
                "resumo": (
                    "2 atos com o mesmo texto-base. Exemplo (nº 1.036): Abre crédito suplementar "
                    "em favor da Justiça Militar da União, para reforço de dotações consignadas no orçamento do exercício de 2026."
                ),
                "dou": {"orgao": "Poder Judiciário/Superior Tribunal Militar", "tipo": "Ato Normativo", "grupo": "serie", "atos": 2},
                "atos_do_grupo": [
                    {
                        "titulo": "ATO NORMATIVO Nº 1.036, DE 28 DE DEZEMBRO DE 2026",
                        "numero": "1.036",
                        "url": "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=29/12/2026&jornal=515&pagina=340&a=1",
                        "distintivo": "Abre crédito suplementar em favor da Justiça",
                        "pagina": 340,
                    },
                    {
                        "titulo": "ATO NORMATIVO Nº 1.037, DE 28 DE DEZEMBRO DE 2026",
                        "numero": "1.037",
                        "url": "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=29/12/2026&jornal=515&pagina=340&a=2",
                        "distintivo": "Abre crédito suplementar em favor da Justiça",
                        "pagina": 340,
                    },
                ],
                "boletins": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "Agência Nacional de Energia Elétrica: 2 despachos na mesma edição, nº 4.957, 4.977",
                "url": "https://www.in.gov.br/web/dou/-/aneel-4957",
                "resumo": "",
                "dou": {"orgao": "ANEEL", "tipo": "Despacho", "grupo": "lote", "atos": 2},
                "atos_do_grupo": [
                    {"titulo": "DESPACHO Nº 4.957", "numero": "4.957", "url": "https://www.in.gov.br/web/dou/-/aneel-4957", "distintivo": "Processo nº: 48500.028316/2026-07"},
                    {"titulo": "DESPACHO Nº 4.977", "numero": "4.977", "url": "https://www.in.gov.br/web/dou/-/aneel-4977", "distintivo": "Processo nº: 48500.037489/2026-16"},
                ],
                "boletins": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "Ministério das Cidades: 2 portarias na mesma edição, nº 1.830, 1.831",
                "url": "https://www.in.gov.br/web/dou/-/mcid-1830",
                "resumo": "2 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 1.830): Aprova o enquadramento no REIDI.",
                "dou": {"orgao": "MCID", "tipo": "Portaria", "grupo": "lote", "atos": 2},
                "atos_do_grupo": [
                    {"titulo": "PORTARIA Nº 1.830", "numero": "1.830", "url": "https://www.in.gov.br/web/dou/-/mcid-1830", "distintivo": "métito declaro"},
                    {"titulo": "PORTARIA Nº 1.831", "numero": "1.831", "url": "https://www.in.gov.br/web/dou/-/mcid-1831", "distintivo": "edo"},
                ],
                "boletins": ["regulatorio-oleo-gas"],
            },
        ]
        por_anc, _, _ = gf.agrupar_por_secao(
            itens, "regulatorio-oleo-gas", est.secoes, mapeamento["aliases_fonte"], "", at.ancora_generica(cfg)
        )
        stm = next(n for n in por_anc["DiarioOficialUniao"] if "Superior Tribunal Militar" in n["titulo"])
        self.assertEqual(
            stm["titulo"],
            "Superior Tribunal Militar: 2 atos normativos de crédito suplementar (nº 1.036 e nº 1.037)",
        )
        self.assertFalse(stm["resumo"].startswith("2 atos"))
        self.assertNotIn("Exemplo (nº 1.036)", stm["resumo"])
        self.assertEqual([a["distintivo"] for a in stm["atos_do_grupo"]], ["", ""])

        # Item 4: lote heterogêneo usa título genérico (não infere assunto do Exemplo) e descarta distintivos corrompidos
        mcid = next(n for n in por_anc["DiarioOficialUniao"] if "Ministério das Cidades" in n["titulo"])
        self.assertEqual(mcid["titulo"], "Ministério das Cidades: 2 portarias (nº 1.830 e nº 1.831)")
        self.assertEqual([a["distintivo"] for a in mcid["atos_do_grupo"]], ["", ""])

        aneel = next(n for n in por_anc["DiarioOficialUniao"] if "Energia Elétrica" in n["titulo"])
        self.assertEqual(aneel["resumo"], "2 atos publicados nesta edição do DOU.")
        self.assertEqual(
            [a["distintivo"] for a in aneel["atos_do_grupo"]],
            ["48500.028316/2026-07", "48500.037489/2026-16"],
        )

        # Valida diretamente também que distintivos ruidosos/cabeçalhos são rejeitados
        for ruim in ("métito declaro", "edo", "Fase", "ANEXO IV - NATUREZA", "4. GRUPO", "V Cronograma", "Valor anual por aluno"):
            self.assertEqual(gf._distintivo_util_email(ruim), "", ruim)

        html_saida = tr.preencher(tpl.html, est, "29.12.2026", por_anc, [at.ancora_generica(cfg)])
        self.assertNotIn("Atos do grupo", html_saida)
        self.assertNotIn("métito declaro", html_saida)
        self.assertNotIn("edo", html_saida.split("Ministério das Cidades", 1)[1].split("</p>", 1)[0])
        self.assertIn("Atos: <a ", html_saida)
        self.assertIn(" · ", html_saida)
        # F4: grupo explicitamente sem resumo não recebe <br> antes de "Atos:"
        unidade_sem_res = tr._preencher_unidade(
            "<p class=MsoListParagraph style='margin-bottom:10.0pt'><b><span>Título | </span></b><span>Acesse a matéria<b><br></b></span><span>Descrição</span></p>",
            {"titulo": "Teste", "url": "https://exemplo.invalid/g1", "resumo": "", "atos_do_grupo": [{"numero": "1", "url": "https://exemplo.invalid/g1", "distintivo": ""}]},
        )
        self.assertNotIn("<br>Atos:", unidade_sem_res)
        self.assertIn('Atos: <a href="https://exemplo.invalid/g1"', unidade_sem_res)

    def test_05_estilo_inline_real_dos_links_e_paragrafos(self):
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        # F7 e F10 nos templates reais
        for slug, arquivo in mapeamento["templates"].items():
            tpl = tr.carregar_template(str(BASE / "templates" / arquivo))
            self.assertNotIn("22.7pt", tpl.html, slug)
            self.assertNotIn("78.45pt", tpl.html, slug)
            if slug == "trabalhista-empresarial":
                self.assertNotIn("diário oficial da união <br>", tpl.html)
            if slug == "direito-tributario":
                self.assertIn("height:24.0pt", tpl.html)
            if slug == "ambiental-esg":
                self.assertIn("height:78.0pt", tpl.html)

        tpl_reg = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl_reg.html, _ = at.aplicar(tpl_reg.html, "regulatorio-oleo-gas", cfg)
        est = tr.analisar(tpl_reg.html)
        noticias = {
            "DiarioOficialUniao": [
                {
                    "titulo": "Ato 1",
                    "url": "https://exemplo.invalid/1",
                    "resumo": "Resumo 1.",
                },
                {
                    "titulo": "Ato 2",
                    "url": "https://exemplo.invalid/2",
                    "resumo": "Resumo 2.",
                    "atos_do_grupo": [
                        {"numero": "10", "url": "https://exemplo.invalid/10", "distintivo": ""},
                        {"numero": "11", "url": "https://exemplo.invalid/11", "distintivo": ""},
                    ],
                },
            ]
        }
        html_saida = tr.preencher(tpl_reg.html, est, "29.12.2026", noticias, [at.ancora_generica(cfg)])
        # F2: estilo inline em todo <a> de notícia e no <span> interno
        links_noticia = re.findall(
            r'<a\b[^>]*href="https://exemplo\.invalid/[^"]+"[^>]*>.*?</a>',
            html_saida,
            re.S,
        )
        self.assertEqual(len(links_noticia), 4)
        for lk in links_noticia:
            self.assertIn("color:#7F7F7F;text-decoration:none", lk)
            self.assertRegex(
                lk,
                r"<span style='[^']*font-size:11\.0pt;font-family:\"Arial\",sans-serif;color:#7F7F7F;text-decoration:none'>",
            )
        # margin-top:0cm inline em todos os <p> de notícia; F11: margin-bottom:0cm no último
        paragrafos = re.findall(r"<p class=MsoListParagraph\b[^>]*>", html_saida)
        self.assertEqual(len(paragrafos), 2)
        self.assertIn("margin-top:0cm;", paragrafos[0])
        self.assertIn("margin-bottom:10.0pt", paragrafos[0])
        self.assertIn("margin-top:0cm;", paragrafos[1])
        self.assertIn("margin-bottom:0cm", paragrafos[1])

    def test_06_item_sem_url_e_radar_vazio(self):
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["societario-ma"]))
        tpl.html, _ = at.aplicar(tpl.html, "societario-ma", cfg)
        est = tr.analisar(tpl.html)

        # Item sem URL (F5) e sem resumo (F4)
        html_sem_url = tr.preencher(
            tpl.html,
            est,
            "29.12.2026",
            {est.secoes[0].ancora: [{"titulo": "Nota sem link", "url": "", "resumo": ""}]},
            [at.ancora_generica(cfg)],
        )
        self.assertIn("Nota sem link", html_sem_url)
        self.assertNotIn("Nota sem link | ", html_sem_url)
        self.assertNotIn("Acesse a matéria", html_sem_url)
        self.assertNotIn("<b><br></b>", html_sem_url[html_sem_url.index("Nota sem link") : html_sem_url.index("Nota sem link") + 200])

        # Radar vazio (F6): sem bullet, sem negrito, sem <br>
        html_vazio = tr.preencher(tpl.html, est, "29.12.2026", {}, [at.ancora_generica(cfg)])
        m_vazio = re.search(
            r"<p\b[^>]*>(?:(?!</p>).)*" + re.escape(tr.TEXTO_SEM_NOTICIAS) + r"(?:(?!</p>).)*</p>",
            html_vazio,
            re.S,
        )
        self.assertIsNotNone(m_vazio)
        bloco = m_vazio.group(0)
        self.assertNotIn("supportLists", bloco)
        self.assertNotIn("·", bloco)
        self.assertNotIn("<b>", bloco)
        self.assertNotIn("<br", bloco.lower())
        self.assertIn('font-size:11.0pt;font-family:"Arial",sans-serif;color:black', bloco)

    def test_07_reprocessamento_offline_23_28_29_dez_contagem_links_invariante(self):
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        anc_gen = at.ancora_generica(cfg)
        aliases = mapeamento.get("aliases_fonte", {})
        padroes_manuais = mapeamento.get("secao_padrao_item_manual", {})

        esperados_por_edicao = {
            "2026-12-23": ("0096677", 159),
            "2026-12-28": ("9b42bfd", 164),
            "2026-12-29": ("426f52c", 190),
        }

        for data, (commit, total_esperado) in esperados_por_edicao.items():
            boletim = json.loads(_git_show(commit, "output/boletim.json"))
            dec_raw = json.loads(_git_show(commit, "output/decisoes_alice.json"))
            decs, _ = gf.extrair_lista_decisoes(dec_raw)
            aprovados, _, _, sem_dec, _ = gf.aplicar_decisoes(boletim["itens"], decs)
            self.assertEqual(sem_dec, [], data)
            agrupados = gf.agrupar_por_radar(aprovados)

            total_links_depois = 0
            for slug in gf.SLUGS:
                html_antes = _git_show(commit, f"output/email_{slug}.html")
                links_antes = collections.Counter(_links_externos_noticias(html_antes))

                tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"][slug]))
                tpl.html, _ = at.aplicar(tpl.html, slug, cfg)
                tpl.html = gf.corrigir_conectores_radar_tributario(tpl.html, slug)
                est = tr.analisar(tpl.html)
                por_anc, sem_sec, _ = gf.agrupar_por_secao(
                    agrupados[slug],
                    slug,
                    est.secoes,
                    aliases,
                    gf.texto_limpo(padroes_manuais.get(slug)),
                    anc_gen,
                )
                self.assertEqual(sem_sec, [], (data, slug))
                data_curta = gf.formatar_data_curta(data).replace("/", ".")
                html_depois = tr.preencher(tpl.html, est, data_curta, por_anc, [anc_gen], at.aviso_sem_noticia(cfg))
                msg = tr.montar_eml(f"Radar {slug}", html_depois, tpl.recursos)
                self.assertEqual(tr.conferir_eml(msg), [], (data, slug))

                links_depois = collections.Counter(_links_externos_noticias(html_depois))
                self.assertEqual(links_antes, links_depois, (data, slug))
                total_links_depois += sum(links_depois.values())

                for proibido in (
                    "Trecho do ato",
                    "font-size:8.0pt",
                    "de continuação no DOU",
                    "[...]",
                    "22.7pt",
                    "78.45pt",
                    "métito declaro",
                    "Despacho — Fase",
                    "ANEXO IV - NATUREZA",
                    "4. GRUPO",
                ):
                    self.assertNotIn(proibido, html_depois, (data, slug, proibido))
                if slug == "trabalhista-empresarial":
                    self.assertNotIn("diário oficial da união <br>", html_depois)

                # Item 3: nenhum item do DOU/Destaques sai sem descrição
                for it_raw in agrupados[slug]:
                    eh_dou = gf._eh_item_dou(it_raw) or gf.normalizar_texto(it_raw.get("fonte")).startswith("destaques do d")
                    if not eh_dou:
                        continue
                    url_raw = gf.url_segura(it_raw.get("url"))
                    correspondentes = [n for lst in por_anc.values() for n in lst if n["url"] == url_raw]
                    self.assertTrue(correspondentes, (data, slug, it_raw.get("titulo")))
                    for n in correspondentes:
                        self.assertTrue(n["resumo"].strip(), (data, slug, n["titulo"]))

            self.assertEqual(total_links_depois, total_esperado, data)

    def test_08_fallback_sem_ementa_trecho_e_nunca_vazio_no_dou(self):
        mapeamento = gf.carregar_mapeamento()
        cfg = at.carregar_config()
        tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl.html, _ = at.aplicar(tpl.html, "regulatorio-oleo-gas", cfg)
        est = tr.analisar(tpl.html)
        itens = [
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "PORTARIA ANP Nº 900, DE 28 DE DEZEMBRO DE 2026 (Agência Nacional do Petróleo)",
                "url": "https://www.in.gov.br/web/dou/-/anp-900",
                "resumo": "",
                "trecho_do_ato": {
                    "texto": (
                        "O DIRETOR-GERAL DA ANP, no uso de suas atribuições, resolve: "
                        "Art. 1º Ficam atualizados os critérios de fiscalização para o exercício de 2027. "
                        "Art. 2º Esta Portaria entra em vigor na data de sua publicação."
                    ),
                    "secao": "1",
                    "pagina": 55,
                },
                "boletins": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "CIRCULAR Nº 133, DE 28 DE DEZEMBRO DE 2026 (Secretaria de Comércio Exterior)",
                "url": "https://www.in.gov.br/web/dou/-/secex-133",
                "resumo": (
                    "O SECRETÁRIO DE COMÉRCIO EXTERIOR SUBSTITUTO, DO MINISTÉRIO DO DESENVOLVIMENTO, "
                    "nos termos do Acordo Geral sobre Tarifas e Comércio, aprovado pelo Decreto nº [...]"
                ),
                "boletins": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "titulo": "ATO Nº 999, DE 28 DE DEZEMBRO DE 2026 (Ministério da Fazenda)",
                "url": "https://www.in.gov.br/web/dou/-/mf-999",
                "resumo": "",
                "boletins": ["regulatorio-oleo-gas"],
            },
        ]
        por_anc, _, _ = gf.agrupar_por_secao(
            itens, "regulatorio-oleo-gas", est.secoes, mapeamento["aliases_fonte"], "", at.ancora_generica(cfg)
        )
        por_url = {n["url"]: n for lst in por_anc.values() for n in lst}
        self.assertEqual(
            por_url["https://www.in.gov.br/web/dou/-/anp-900"]["resumo"],
            "Art. 1º Ficam atualizados os critérios de fiscalização para o exercício de 2027.",
        )
        self.assertTrue(por_url["https://www.in.gov.br/web/dou/-/secex-133"]["resumo"].endswith("…"))
        self.assertNotIn("[...]", por_url["https://www.in.gov.br/web/dou/-/secex-133"]["resumo"])
        self.assertEqual(
            por_url["https://www.in.gov.br/web/dou/-/mf-999"]["resumo"],
            "Publicação no Diário Oficial da União.",
        )
        html_saida = tr.preencher(tpl.html, est, "29.12.2026", por_anc, [at.ancora_generica(cfg)])
        self.assertNotIn("Trecho do ato", html_saida)
        self.assertIn("Art. 1º Ficam atualizados os critérios de fiscalização para o exercício de 2027.", html_saida)
        self.assertIn('font-size:11.0pt;font-family:"Arial",sans-serif;color:#7F7F7F', html_saida)


if __name__ == "__main__":
    unittest.main(verbosity=2)
