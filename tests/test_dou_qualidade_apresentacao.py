"""Testes offline da Frente 3: qualidade editorial e apresentacao do DOU."""

import datetime
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import coleta_direta as cd
import coleta_dou as cdou
import gerar_boletim_final as gf
import templates_radar as tr


def _zip_inlabs(arquivos):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nome, xml_str in arquivos:
            zf.writestr(nome, xml_str.encode("utf-8"))
    return buf.getvalue()


def _xml_artigo(
    identifica="",
    ementa="",
    texto="",
    name="ato",
    art_type="Resolução",
    orgao="Ministério da Saúde/Agência Nacional de Vigilância Sanitária",
    pagina="10",
    url_title="ato-teste",
):
    return (
        f'<article name="{name}" artType="{art_type}" hierarchyStr="{orgao}" '
        f'numberPage="{pagina}" editionNumber="233" pubDate="07/12/2026" urlTitle="{url_title}">'
        f'<body><Identifica>{identifica}</Identifica><Ementa>{ementa}</Ementa><Texto>{texto}</Texto></body>'
        f'</article>'
    )


class TesteDouQualidadeApresentacao(unittest.TestCase):
    def test_01_limpo_remove_tags_inline_sem_quebrar_nos(self):
        bruto = "Nos termos dos arts. 1<sup>o</sup> e 2<sup>o</sup>, n<sup>os</sup> 14 e 16 da Lei <b>Complementar</b>."
        limpo = cdou._limpo(bruto)
        self.assertEqual(limpo, "Nos termos dos arts. 1o e 2o, nos 14 e 16 da Lei Complementar.")
        self.assertNotIn("n os", limpo)

    def test_02_cortar_nao_quebra_em_abreviacoes_ou_meio_de_palavra(self):
        anatel = (
            "O SUPERINTENDENTE DE OUTORGA, no uso das atribuições que lhe foram conferidas "
            "pelo art. 156 do Regimento Interno, aprovado pela Resolução nº 612, de 29 de abril "
            "de 2013, e pelo art. 42 da Portaria nº 900."
        )
        corte = cdou.cortar(anatel, 185)
        self.assertFalse(corte.endswith("art. [...]"), corte)
        self.assertTrue(corte.endswith(" [...]"))

        aneel = (
            "Processo nº: 48500.035193/2026-52. Decisão: declarar de utilidade pública a área "
            "destinada à passagem dos trechos de Linha de Transmissão que perfazem o Secc. 230 kV Norte."
        )
        corte_aneel = cdou.cortar(aneel, 168)
        self.assertFalse(corte_aneel.endswith("Secc. [...]"), corte_aneel)

    def test_03_extrair_trecho_pula_preambulo_omite_preambulo_puro_e_remove_duplicata(self):
        # 1) Preambulo seguido de clausula operativa: pula diretamente para Art. 1º
        suframa_corpo = (
            "O SUPERINTENDENTE DA SUFRAMA, no uso da competência delegada pelo art. 11 da Resolução nº 205, "
            "resolve: Art. 1º Fica aprovado o projeto técnico-econômico da empresa KTEVA SOLUÇÕES LTDA."
        )
        trecho = cdou.extrair_trecho_substantivo(suframa_corpo, resumo="Aprova o projeto da KTEVA.", tamanho=280)
        self.assertTrue(trecho.startswith("Art. 1º"), trecho)
        self.assertIn("KTEVA", trecho)

        # 2) Preambulo puro sem clausula operativa depois: omitido ao inves de exibir boilerplate
        confaz_puro = (
            "O Secretário-Executivo da Secretaria-Executiva do Conselho Nacional de Política Fazendária - CONFAZ, "
            "com fulcro no art. 5º da Lei Complementar nº 24, de 7 de janeiro de 1975, no uso das atribuições que lhe são conferidas"
        )
        self.assertEqual(
            cdou.extrair_trecho_substantivo(confaz_puro, resumo="Ratifica Convênios ICMS aprovados.", tamanho=280),
            "",
        )

        # 3) Trecho com pontuacao inicial de corte + duplicacao n os / nos
        self.assertEqual(
            cdou.extrair_trecho_substantivo("Considerando o disposto nos arts. 14 e 16.", resumo="Considerando o disposto n os arts. 14 e 16.", tamanho=280),
            "",
        )
        parcial = cdou.extrair_trecho_substantivo(". 14 e 16 da Lei nº 15.527 sobre telecomunicações.", resumo="Ementa diversa.", tamanho=280)
        self.assertTrue(parcial.startswith("14 e 16"), parcial)

    def test_04_rfb_solucao_consulta_assunto_inclui_primeira_frase_da_tese(self):
        texto_sc228 = (
            "SOLUÇÃO DE CONSULTA Nº 228, DE 2 DE DEZEMBRO DE 2026 "
            "Assunto: Imposto sobre a Renda Retido na Fonte - IRRF "
            "VALORES LIBERADOS POR OFÍCIO JUDICIAL. INSTITUIÇÃO FINANCEIRA DEPOSITÁRIA. FONTE PAGADORA. "
            "OBRIGAÇÕES ACESSÓRIAS. PRESTAÇÃO DE INFORMAÇÕES NA EFD-REINF E NA DCTFWEB. DISPENSA PARCIAL DE RETENÇÃO. "
            "Na hipótese de liberação de valores depositados judicialmente por meio de ofício, a instituição financeira "
            "depositária é responsável pela retenção do imposto quando configurar fonte pagadora dos rendimentos."
        )
        lido = {"identifica": "SOLUÇÃO DE CONSULTA Nº 228", "ementa": "", "paragrafos": [texto_sc228], "assinatura": []}
        resumo, _ = cdou.resumo_e_trecho(lido, 900)
        self.assertIn("Assunto:", resumo)
        self.assertIn("Na hipótese de liberação de valores depositados", resumo)
        self.assertIn("responsável pela retenção do imposto", resumo)

    def test_05_inlabs_separa_retificacao_ordena_natural_e_consolida_continuacoes(self):
        arquivos = [
            (
                "515_001_ret.xml",
                _xml_artigo(
                    identifica="ReTIFICAÇÃO",
                    texto="Na Resolução - RE nº 4.558, de 19 de novembro de 2026, onde se lê: X, leia-se: Y.",
                    art_type="Resolução",
                    orgao="Ministério da Saúde/Agência Nacional de Vigilância Sanitária",
                    pagina="191",
                    url_title="anvisa-retif",
                ),
            ),
            (
                "515_003_p10.xml",
                _xml_artigo(
                    identifica="",
                    name="Resolucao_4746_4637511_2026_010",
                    texto="MM COMERCIO MEDICAMENTOS EPP 27241111000188",
                    art_type="Resolução",
                    orgao="Ministério da Saúde/Agência Nacional de Vigilância Sanitária",
                    pagina="155",
                    url_title="anvisa-4746-p10",
                ),
            ),
            (
                "515_002_p2.xml",
                _xml_artigo(
                    identifica="",
                    name="Resolucao_4746_4637511_2026_002",
                    texto="FARMACIA MODELO LTDA 12345678000190",
                    art_type="Resolução",
                    orgao="Ministério da Saúde/Agência Nacional de Vigilância Sanitária",
                    pagina="147",
                    url_title="anvisa-4746-p2",
                ),
            ),
            (
                "515_010_seb_pai.xml",
                _xml_artigo(
                    identifica="Resolução CIF Nº 30, DE 4 DE dezembro DE 2026",
                    ementa="Especifica os indicadores do Fundeb para 2027.",
                    texto="Aprova as tabelas anexas.",
                    name="Resolução CIF 30",
                    art_type="Resolução",
                    orgao="Ministério da Educação/Secretaria de Educação Básica",
                    pagina="60",
                    url_title="seb-cif-30",
                ),
            ),
            (
                "515_011_seb_p10.xml",
                _xml_artigo(
                    identifica="",
                    name="Resolucao parte 1_010",
                    texto="CE 2305357 Icapuí",
                    art_type="Resolução",
                    orgao="Ministério da Educação/Secretaria de Educação Básica",
                    pagina="68",
                    url_title="seb-parte1-010",
                ),
            ),
            (
                "515_012_seb_p2.xml",
                _xml_artigo(
                    identifica="",
                    name="Resolucao parte 1_002",
                    texto="AC 1200401 Rio Branco",
                    art_type="Resolução",
                    orgao="Ministério da Educação/Secretaria de Educação Básica",
                    pagina="61",
                    url_title="seb-parte1-002",
                ),
            ),
        ]
        atos = cdou.ler_pacote_inlabs(_zip_inlabs(arquivos), "dou1", datetime.date(2026, 12, 7))
        # ANVISA retificacao + ANVISA 4746 consolidada + SEB CIF 30 consolidada = 3 atos (nao 6!).
        self.assertEqual(len(atos), 3)
        titulos = [a["titulo"] for a in atos]
        self.assertIn("ReTIFICAÇÃO", titulos)
        res_4746 = next(a for a in atos if "4746" in a["titulo"])
        self.assertEqual(res_4746["titulo"], "Resolução 4746/2026")
        self.assertEqual([p["pagina"] for p in res_4746["_partes_continuacao"]], [147, 155])
        seb_30 = next(a for a in atos if "CIF Nº 30" in a["titulo"])
        self.assertEqual([p["pagina"] for p in seb_30["_partes_continuacao"]], [61, 68])
        self.assertIn("páginas de continuação no DOU", seb_30["_resumo_xml"])

        # Garante que agrupar separa ReTIFICAÇÃO do restante das resolucoes mesmo em lote >= 4.
        for a in atos:
            a["radares"] = ["regulatorio-oleo-gas"]
            a["regras"] = {"regulatorio-oleo-gas": "teste"}
        anvisa_lote = [atos[0]] + [dict(res_4746, posicao=10 + i, url=f"u-{i}") for i in range(4)]
        cfg = {"agrupamento": {"lote_a_partir_de": 4, "serie_a_partir_de": 2, "nunca_agrupar": []}}
        grupos = cdou.agrupar(anvisa_lote, cfg)
        self.assertTrue(any(g["tipo"] == "avulso" and g["atos"][0]["titulo"] == "ReTIFICAÇÃO" for g in grupos))
        self.assertTrue(any(g["tipo"] == "lote" and len(g["atos"]) == 4 for g in grupos))

    def test_06_coleta_direta_cortar_ementa_receita_sem_meio_de_palavra(self):
        longa = (
            "Altera a Instrução Normativa RFB nº 2.119, de 6 de dezembro de 2022, que dispõe sobre o "
            "Cadastro Nacional da Pessoa Jurídica (CNPJ), conforme o art. 12 da Lei nº 14.195 e novas "
            "regras aplicáveis às sociedades empresárias e entidades sujeitas à inscrição obrigatória "
            "no âmbito da Secretaria Especial da Receita Federal do Brasil no exercício financeiro "
            "de 2026 e seguintes, além de revogar dispositivos complementares."
        )
        corte = cd._cortar_ementa(longa, 200)
        self.assertTrue(corte.endswith(" [...]"))
        self.assertFalse(corte.endswith("art. [...]"))
        corpo = corte[:-6].strip()
        self.assertIn(corpo, longa)
        # Proximo caractere na string original apos `corpo` deve ser espaco (nunca meio de palavra).
        if len(longa) > len(corpo):
            self.assertEqual(longa[len(corpo)], " ", corte)

    def test_07_preserva_edicoes_humanas_e_melhora_04_12_e_07_12_sem_alterar_templates(self):
        import ajustes_templates

        mapeamento = json.loads((BASE / "templates" / "mapeamento_radares.json").read_text(encoding="utf-8"))
        config_ajustes = ajustes_templates.carregar_config()
        ancora_gen = ajustes_templates.ancora_generica(config_ajustes)
        padroes_manuais = mapeamento.get("secao_padrao_item_manual", {})

        decisoes_07, _ = gf.extrair_lista_decisoes(
            json.loads((BASE / "output" / "decisoes_alice.json").read_text(encoding="utf-8"))
        )
        boletim_07 = json.loads((BASE / "output" / "boletim.json").read_text(encoding="utf-8"))
        aprovados_07, _, _, sem_dec_07, _ = gf.aplicar_decisoes(boletim_07["itens"], decisoes_07)
        self.assertEqual(sem_dec_07, [])
        dou_aprovados_07 = [it for it in aprovados_07 if "Diário Oficial" in (it.get("fonte") or "")]

        for dia_nome, dou_itens in [
            (
                "04/12",
                [
                    dict(it, boletins=it.get("boletins") or it.get("boletins_confirmados") or [])
                    for it in json.loads(subprocess.check_output(["git", "show", "1d821c4:output/boletim.json"], text=True, cwd=BASE))["itens"]
                    if "Diário Oficial" in (it.get("fonte") or "")
                ],
            ),
            ("07/12", dou_aprovados_07),
        ]:
            for slug in mapeamento["templates"]:
                itens_slug = [it for it in dou_itens if slug in (it.get("boletins") or [])]
                if not itens_slug:
                    continue
                template = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"][slug]))
                template.html, _ = ajustes_templates.aplicar(template.html, slug, config_ajustes)
                template.html = gf.corrigir_conectores_radar_tributario(template.html, slug)
                estrutura = tr.analisar(template.html)
                por_ancora, sem_secao, _ = gf.agrupar_por_secao(
                    itens_slug, slug, estrutura.secoes, mapeamento["aliases_fonte"],
                    gf.texto_limpo(padroes_manuais.get(slug)),
                    ancora_gen,
                )
                self.assertEqual(sem_secao, [], (dia_nome, slug))
                urls_in = {gf.url_segura(it.get("url")) for it in itens_slug if it.get("url")}
                for it in itens_slug:
                    for sub in it.get("atos_do_grupo") or []:
                        urls_in.add(gf.url_segura(sub.get("url")))

                rendered = tr.preencher(template.html, estrutura, "07.12.2026", por_ancora)
                rendered_norm = rendered.replace("&amp;", "&")
                for u in urls_in:
                    if u:
                        self.assertIn(u.replace("&amp;", "&"), rendered_norm, (dia_nome, slug, u))

                for noticias in por_ancora.values():
                    for n in noticias:
                        if n.get("trecho"):
                            txt_tr = n["trecho"]["texto"]
                            self.assertFalse(txt_tr[0] in ".,;:", txt_tr)
                            self.assertFalse(cdou._PREAMBULO_INICIO.match(txt_tr), txt_tr)
                        for sub in n.get("atos_do_grupo") or []:
                            self.assertNotIn("Resolucao_4746", sub["titulo"])
                            self.assertNotIn("Resolucao parte", sub["titulo"])
                            self.assertNotEqual(sub["titulo"].strip(), "DESPACHO")

        # Edicoes humanas de titulo_editado / resumo_editado nunca sao sobrescritas.
        dec_manual = {
            "titulo_editado": "DESPACHO — Título revisado pela curadoria",
            "resumo_editado": "O SUPERINTENDENTE editado manualmente pela Alice deve permanecer literal.",
            "status": "aprovado",
            "boletins_finais": ["regulatorio-oleo-gas"],
        }
        item_orig = {
            "fonte": "Diário Oficial da União | Seção 1",
            "categoria": "Diário Oficial da União",
            "titulo": "Título original",
            "url": "https://www.in.gov.br/web/dou/-/ato-manual-1",
            "resumo": "Resumo original",
            "trecho_do_ato": {"texto": "Trecho relevante mantido.", "secao": "1", "pagina": 5},
            "boletins": ["regulatorio-oleo-gas"],
        }
        editado = gf.aplicar_edicoes(item_orig, dec_manual)
        template = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        template.html, _ = ajustes_templates.aplicar(template.html, "regulatorio-oleo-gas", config_ajustes)
        estrutura = tr.analisar(template.html)
        por_ancora, _, _ = gf.agrupar_por_secao(
            [editado], "regulatorio-oleo-gas", estrutura.secoes, mapeamento["aliases_fonte"], "", ancora_gen
        )
        render_item = next(v[0] for v in por_ancora.values() if v)
        self.assertEqual(render_item["resumo"], dec_manual["resumo_editado"])
        self.assertEqual(render_item["titulo"], dec_manual["titulo_editado"])

    def test_08_melhorias_reais_lei_confaz_anatel_rfb(self):
        # 1. Lei assinada por Vice-Presidente em exercicio com CAPÍTULO I antes do Art. 1º
        lei_txt = (
            "O V I C E - P R E S I D E N T E D A R E P Ú B L I C A, no exercício do cargo de "
            "P R E S I D E N T E D A R E P Ú B L I C A Faço saber que o Congresso Nacional decreta e "
            "eu sanciono a seguinte Lei: CAPÍTULO I DISPOSIÇÕES GERAIS Art. 1º Esta Lei disciplina o "
            "compartilhamento de infraestrutura física aérea."
        )
        tr_lei = cdou.extrair_trecho_substantivo(lei_txt, tamanho=280)
        self.assertTrue(tr_lei.startswith("Art. 1º Esta Lei disciplina"), tr_lei)
        self.assertEqual(gf._extrair_trecho_substantivo_dou(lei_txt, tamanho=280), tr_lei)

        # 2. Ato Declaratório CONFAZ com longa lista de considerando antes do dois-pontos
        confaz_txt = (
            "O Secretário-Executivo da Secretaria-Executiva do CONFAZ, no uso das atribuições, "
            "declara ratificados os convênios ICMS a seguir identificados, celebrados na 436ª "
            "Reunião Extraordinária do CONFAZ, realizada no dia 17 de novembro de 2026: "
            "- Convênio ICMS nº 135/26 - Altera o Convênio ICMS nº 87/2002."
        )
        tr_confaz = cdou.extrair_trecho_substantivo(confaz_txt, tamanho=280)
        self.assertTrue(tr_confaz.startswith("Convênio ICMS nº 135/26"), tr_confaz)
        self.assertEqual(gf._extrair_trecho_substantivo_dou(confaz_txt, tamanho=280), tr_confaz)

        # 3. Consulta Pública ANATEL sem ementa iniciando com "submete a comentários"
        anatel_txt = (
            "O SUPERINTENDENTE DE OUTORGA E RECURSOS À PRESTAÇÃO DA ANATEL, no uso das atribuições "
            "que lhe foram conferidas pelo art. 156 do Regimento Interno, submete a comentários e "
            "sugestões do público geral proposta de Alteração nos Planos Básicos de Radiodifusão."
        )
        res_anatel = cdou._resumo_substantivo_sem_ementa(anatel_txt, tamanho=320)
        self.assertTrue(res_anatel.startswith("Submete a comentários e sugestões"), res_anatel)

        # 4. IN RFB com linha longa de pontilhado normativo
        rfb_txt = (
            "O SECRETÁRIO ESPECIAL DA RECEITA FEDERAL DO BRASIL, no uso da atribuição, aprova a "
            "seguinte Instrução Normativa: Art. 1º A Instrução Normativa RFB nº 2.172 passa a "
            "vigorar com as seguintes alterações: \"Art. 1º " + ("." * 120) + " § 1º Ficam mantidos os dados.\""
        )
        tr_rfb = cdou.extrair_trecho_substantivo(rfb_txt, tamanho=280)
        self.assertIn("(...)", tr_rfb)
        self.assertNotIn("..........", tr_rfb)
        self.assertEqual(gf._extrair_trecho_substantivo_dou(rfb_txt, tamanho=280), tr_rfb)

    def test_09_inlabs_nao_mistura_atos_numerados_e_preserva_manual_dou(self):
        import ajustes_templates

        # 1. Resolucao - RE nº 4.558 nao pode absorver chunks de Resolucao_4746_4637511_2026_*.
        zip_bytes = _zip_inlabs([
            (
                "515_101.xml",
                _xml_artigo(
                    identifica="RESOLUÇÃO - RE Nº 4.558, DE 4 DE DEZEMBRO DE 2026",
                    ementa="Dispõe sobre inspeção sanitária e registro de insumos.",
                    texto="A DIRETORIA COLEGIADA DA ANVISA resolve deferir o registro.",
                    pagina="45",
                    url_title="resolucao-re-n-4-558",
                ),
            ),
            (
                "515_102.xml",
                _xml_artigo(
                    identifica="",
                    ementa="",
                    texto="Anexo técnico da Resolução nº 4.746 — página 2.",
                    name="Resolucao_4746_4637511_2026_002",
                    pagina="70",
                    url_title="resolucao-4746-p2",
                ),
            ),
            (
                "515_103.xml",
                _xml_artigo(
                    identifica="",
                    ementa="",
                    texto="Anexo técnico da Resolução nº 4.746 — página 10.",
                    name="Resolucao_4746_4637511_2026_010",
                    pagina="78",
                    url_title="resolucao-4746-p10",
                ),
            ),
            (
                "515_201.xml",
                _xml_artigo(
                    identifica="RESOLUÇÃO CIF Nº 30, DE 4 DE DEZEMBRO DE 2026",
                    ementa="Aprova diretrizes do programa de recuperação ambiental.",
                    texto="O COMITÊ INTERFEDERATIVO resolve aprovar o plano anual.",
                    orgao="Presidência da República/Comitê Interfederativo",
                    pagina="60",
                    url_title="resolucao-cif-30",
                ),
            ),
            (
                "515_202.xml",
                _xml_artigo(
                    identifica="",
                    ementa="",
                    texto="Tabela anexa da Resolução CIF nº 30 — continuação.",
                    name="Resolucao parte 1_002",
                    orgao="Presidência da República/Comitê Interfederativo",
                    pagina="61",
                    url_title="resolucao-cif-30-p2",
                ),
            ),
            (
                "515_203.xml",
                _xml_artigo(
                    identifica="RESOLUÇÃO CIF Nº 31, DE 4 DE DEZEMBRO DE 2026",
                    ementa="Institui grupo técnico para acompanhamento das metas.",
                    texto="O COMITÊ INTERFEDERATIVO resolve instituir grupo técnico.",
                    orgao="Presidência da República/Comitê Interfederativo",
                    pagina="90",
                    url_title="resolucao-cif-31",
                ),
            ),
        ])
        atos = cdou.ler_pacote_inlabs(zip_bytes, "dou1")
        por_url = {a["url"]: a for a in atos}

        self.assertEqual(len(atos), 4, [a["titulo"] for a in atos])
        re_4558 = por_url["https://www.in.gov.br/web/dou/-/resolucao-re-n-4-558"]
        self.assertFalse(re_4558.get("_partes_continuacao"), re_4558)
        res_4746 = por_url["https://www.in.gov.br/web/dou/-/resolucao-4746-p2"]
        self.assertEqual(len(res_4746.get("_partes_continuacao") or []), 2)

        cif_30 = por_url["https://www.in.gov.br/web/dou/-/resolucao-cif-30"]
        cif_31 = por_url["https://www.in.gov.br/web/dou/-/resolucao-cif-31"]
        self.assertEqual(len(cif_30.get("_partes_continuacao") or []), 1)
        self.assertEqual(cif_30["_partes_continuacao"][0]["url"], "https://www.in.gov.br/web/dou/-/resolucao-cif-30-p2")
        self.assertFalse(cif_31.get("_partes_continuacao"), cif_31)
        for ato in atos:
            self.assertNotIn("_pai_anterior", ato)

        # 2. Item DOU adicionado manualmente (origem='manual') e item com resumo_editado
        # preservam o resumo literal (mesmo escrito em formato DOU), enquanto nao-DOU nao muda.
        mapeamento = json.loads((BASE / "templates" / "mapeamento_radares.json").read_text(encoding="utf-8"))
        config_ajustes = ajustes_templates.carregar_config()
        ancora_gen = ajustes_templates.ancora_generica(config_ajustes)
        template = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        template.html, _ = ajustes_templates.aplicar(template.html, "regulatorio-oleo-gas", config_ajustes)
        estrutura = tr.analisar(template.html)

        dec_manual_dou = {
            "id": "manual-dou-1",
            "origem": "manual",
            "status": "aprovado",
            "boletins_finais": ["regulatorio-oleo-gas"],
            "resumo_editado": "O SUPERINTENDENTE da ANP publica nota técnica manual que deve permanecer literal.",
            "noticia": {
                "fonte": "Diário Oficial da União | Seção 1",
                "categoria": "Diário Oficial da União",
                "titulo": "Portaria ANP manual de teste",
                "resumo": "O DIRETOR-GERAL resolve manter texto manual literal no boletim.",
                "data_publicacao": "2026-12-08",
                "url": "https://www.in.gov.br/web/dou/-/portaria-manual-1",
                "boletins": ["regulatorio-oleo-gas"],
            },
        }
        item_manual_reconstruido = gf.item_de_decisao(dec_manual_dou)
        self.assertTrue(item_manual_reconstruido.get("_resumo_editado_humano"))
        item_manual_editado = gf.aplicar_edicoes(item_manual_reconstruido, dec_manual_dou)
        self.assertTrue(item_manual_editado.get("_resumo_editado_humano"))

        item_manual_direto_dou = {
            "fonte": "Diário Oficial da União | Seção 1",
            "categoria": "Diário Oficial da União",
            "titulo": "Despacho manual direto",
            "resumo": "O SUPERINTENDENTE informa diretamente no item manual sem passar por aplicar_edicoes.",
            "url": "https://www.in.gov.br/web/dou/-/despacho-manual-2",
            "boletins": ["regulatorio-oleo-gas"],
            "origem": "manual",
        }
        item_nao_dou = {
            "fonte": "ANP | Notícias",
            "categoria": "Petróleo e Gás",
            "titulo": "Notícia regular ANP",
            "resumo": "O DIRETOR da ANP apresentou balanço anual em audiência pública.",
            "url": "https://www.gov.br/anp/pt-br/noticias/balanco-anual",
            "boletins": ["regulatorio-oleo-gas"],
        }

        por_ancora, sem_secao, _ = gf.agrupar_por_secao(
            [item_manual_editado, item_manual_direto_dou, item_nao_dou],
            "regulatorio-oleo-gas",
            estrutura.secoes,
            mapeamento["aliases_fonte"],
            gf.texto_limpo(mapeamento.get("secao_padrao_item_manual", {}).get("regulatorio-oleo-gas")),
            ancora_gen,
        )
        self.assertEqual(sem_secao, [])
        renderizados = {n["url"]: n for lst in por_ancora.values() for n in lst}
        self.assertEqual(
            renderizados["https://www.in.gov.br/web/dou/-/portaria-manual-1"]["resumo"],
            dec_manual_dou["resumo_editado"],
        )
        self.assertEqual(
            renderizados["https://www.in.gov.br/web/dou/-/despacho-manual-2"]["resumo"],
            item_manual_direto_dou["resumo"],
        )
        self.assertEqual(
            renderizados["https://www.gov.br/anp/pt-br/noticias/balanco-anual"]["resumo"],
            item_nao_dou["resumo"],
        )

    def test_10_oito_problemas_dou_via_coleta_inlabs_e_agrupamento(self):
        # 1) CNE: 2 sumulas reais + 45 chunks 'Sumula CES 480-2026_Capes-format' -> 2 atos (nao 47!)
        arquivos_cne = [
            (
                "515_409.xml",
                _xml_artigo(
                    identifica="SÚMULA DE PARECERES",
                    ementa="",
                    texto="REUNIÃO EXTRAORDINÁRIA DO DIA 22 DE JULHO DE 2026. Processo: 23000.000594/2019-72.",
                    art_type="Súmula",
                    orgao="Ministério da Educação/Conselho Nacional de Educação",
                    pagina="78",
                    url_title="sumula-pareceres-78",
                ),
            ),
            (
                "515_410.xml",
                _xml_artigo(
                    identifica="SÚMULA DO PARECER CNE/CES nº 480/2026",
                    ementa="",
                    texto="REUNIÃO ORDINÁRIA DOS DIAS 9, 10, 11 E 12 DE NOVEMBRO DE 2026.",
                    art_type="Súmula",
                    orgao="Ministério da Educação/Conselho Nacional de Educação",
                    pagina="81",
                    url_title="sumula-cne-ces-480",
                ),
            ),
        ]
        for idx in range(45):
            pag = 83 + idx * 2 if idx < 43 else 168
            arquivos_cne.append((
                f"515_{411 + idx}.xml",
                _xml_artigo(
                    identifica="Sumula CES 480-2026_Capes-format",
                    texto=f"Continuação página {pag}.",
                    name=f"Sumula CES 480-2026_Capes-format_{idx + 1:03d}",
                    art_type="Súmula",
                    orgao="Ministério da Educação/Conselho Nacional de Educação",
                    pagina=str(pag),
                    url_title=f"sumula-480-cont-{idx + 1}",
                ),
            ))
        # 2) ANPD 37 + 'Resolucao CD ANPD 37 2026 INCOM_' (p. 197)
        arquivos_cne.extend([
            (
                "515_143.xml",
                _xml_artigo(
                    identifica="RESOLUÇÃO CD/ANPD Nº 37, DE 21 DE dezembro DE 2026",
                    ementa="Aprova a Agenda Regulatória da ANPD para 2027-2028.",
                    texto="Aprova a Agenda Regulatória da ANPD.",
                    art_type="Resolução",
                    orgao="Ministério da Justiça e Segurança Pública/Agência Nacional de Proteção de Dados",
                    pagina="196",
                    url_title="resolucao-cd-anpd-37",
                ),
            ),
            (
                "515_144.xml",
                _xml_artigo(
                    identifica="Resolucao CD ANPD 37 2026 INCOM_",
                    texto="Anexo da Agenda Regulatória.",
                    name="Resolucao CD ANPD 37 2026 INCOM_",
                    art_type="Resolução",
                    orgao="Ministério da Justiça e Segurança Pública/Agência Nacional de Proteção de Dados",
                    pagina="197",
                    url_title="resolucao-cd-anpd-37-incom",
                ),
            ),
            # 5) INPI 108 placeholder no <Ementa>
            (
                "515_050.xml",
                _xml_artigo(
                    identifica="PORTARIA NORMATIVA INPI/PR Nº 108, DE 14 DE DEZEMBRO DE 2026",
                    ementa="Estabelece o sistema de cotas. Digite aqui a síntese do tema fundamental da norma.",
                    texto="Art. 1º Ficam estabelecidos os critérios. Digite aqui a síntese do tema fundamental da norma.",
                    art_type="Portaria",
                    orgao="Ministério do Desenvolvimento, Indústria, Comércio e Serviços/Instituto Nacional da Propriedade Industrial",
                    pagina="40",
                    url_title="portaria-inpi-108",
                ),
            ),
            # 8) ANVISA RDC 1.052 com 13 blocos distribuidos em 4 paginas distintas (299, 300, 303, 304)
            (
                "515_299.xml",
                _xml_artigo(
                    identifica="RESOLUÇÃO DA DIRETORIA COLEGIADA ANVISA Nº 1.052, DE 18 DE DEZEMBRO DE 2026",
                    ementa="Atualiza o Anexo I da Portaria SVS/MS nº 344.",
                    texto="Art. 1º Atualiza o Anexo I.",
                    art_type="Resolução",
                    orgao="Ministério da Saúde/Agência Nacional de Vigilância Sanitária",
                    pagina="299",
                    url_title="anvisa-rdc-1052",
                ),
            ),
            # Orfao tecnico sem pai -> fallback '{tipo} (p. {pagina})'
            (
                "515_600.xml",
                _xml_artigo(
                    identifica="",
                    texto="Tabela orçamentária sem ato pai.",
                    name="Portaria SOF_formatado_003__HY9G",
                    art_type="Portaria",
                    orgao="Ministério do Planejamento e Orçamento/Secretaria de Orçamento Federal",
                    pagina="120",
                    url_title="portaria-sof-orfa",
                ),
            ),
        ])
        for b_idx, pag_b in enumerate([299] + [300] * 2 + [303] * 6 + [304] * 4):
            arquivos_cne.append((
                f"515_{300 + b_idx}.xml",
                _xml_artigo(
                    identifica="",
                    texto=f"Lista bloco {b_idx + 1}.",
                    name=f"Resolucao 1052 2026_{b_idx + 2:03d}",
                    art_type="Resolução",
                    orgao="Ministério da Saúde/Agência Nacional de Vigilância Sanitária",
                    pagina=str(pag_b),
                    url_title=f"anvisa-rdc-1052-b{b_idx + 1}",
                ),
            ))

        atos = cdou.ler_pacote_inlabs(_zip_inlabs(arquivos_cne), "dou1", datetime.date(2026, 12, 22))
        self.assertEqual(len(atos), 6, [a["titulo"] for a in atos])

        sumulas = [a for a in atos if "Conselho Nacional de Educação" in a["orgao"]]
        self.assertEqual(len(sumulas), 2)
        s480 = next(a for a in sumulas if "480/2026" in a["titulo"])
        self.assertEqual(len(s480["_partes_continuacao"]), 45)
        self.assertIn("(+44 páginas de continuação no DOU", s480["_resumo_xml"]) if len({p["pagina"] for p in s480["_partes_continuacao"]}) == 44 else self.assertIn("páginas de continuação no DOU", s480["_resumo_xml"])
        for a in atos:
            self.assertNotIn("Capes-format", a["titulo"])
            self.assertNotIn("INCOM_", a["titulo"])
            self.assertNotIn("SOF_formatado", a["titulo"])

        # 6) Mes em minusculas normalizado na leitura INLABS
        anpd = next(a for a in atos if "ANPD" in a["titulo"])
        self.assertEqual(anpd["titulo"], "RESOLUÇÃO CD/ANPD Nº 37, DE 21 DE DEZEMBRO DE 2026")
        self.assertIn("(+1 página de continuação no DOU, p. 197)", anpd["_resumo_xml"])

        # 5) Placeholder removido da ementa e do texto
        inpi = next(a for a in atos if "INPI" in a["titulo"])
        self.assertNotIn("digite aqui", inpi["ementa_da_leitura"].lower())
        self.assertNotIn("digite aqui", inpi["inicio_do_texto"].lower())

        # 8) ANVISA RDC 1.052: 13 blocos em apenas 3 paginas distintas alem da pagina 299 -> '+3' (nao '+13'!)
        anvisa = next(a for a in atos if "1.052" in a["titulo"])
        self.assertEqual(len(anvisa["_partes_continuacao"]), 13)
        self.assertEqual(cdou.paginas_continuacao_dou(anvisa["_partes_continuacao"], 299), 3)
        self.assertIn("(+3 páginas de continuação no DOU, págs. 300–304)", anvisa["_resumo_xml"])

        # Orfao tecnico usa fallback 'Portaria (p. 120)'
        orfa = next(a for a in atos if "Secretaria de Orçamento Federal" in a["orgao"])
        self.assertEqual(orfa["titulo"], "Portaria (p. 120)")

        # 4) MEC despachos: identificador formal limpo
        despachos_mec = [
            {"titulo": "DESPACHO MEC DE 18 DE DEZEMBRO DE 2026", "inicio_do_texto": "Nos termos do art. 2º e conforme Parecer nº 01158/2026/CONJUR-MEC/CGU/AGU, de 15 de dezembro de 2026.", "ementa_da_leitura": ""},
            {"titulo": "DESPACHO MEC DE 18 DE DEZEMBRO DE 2026", "inicio_do_texto": "Nos termos do art. 2º e conforme Parecer nº 01169/2026/CONJUR-MEC/CGU/AGU, de 15 de dezembro de 2026.", "ementa_da_leitura": ""},
        ]
        self.assertEqual(
            cdou.distintivos(despachos_mec),
            ["Parecer nº 01158/2026/CONJUR-MEC/CGU/AGU", "Parecer nº 01169/2026/CONJUR-MEC/CGU/AGU"],
        )

        # 7) Faixas nao contiguas
        self.assertEqual(
            cdou.formatar_faixa_numeros(["759"] + [str(n) for n in range(781, 794)]),
            ", nº 759 e 781 a 793",
        )
        self.assertEqual(
            cdou.formatar_faixa_numeros([str(n) for n in range(132, 144) if n not in (135, 140)]),
            ", nº 132 a 134, 136 a 139 e 141 a 143",
        )

    def test_11_final_consolida_8_problemas_sem_perder_links_e_deduplica_destaques(self):
        import ajustes_templates

        mapeamento = json.loads((BASE / "templates" / "mapeamento_radares.json").read_text(encoding="utf-8"))
        config_ajustes = ajustes_templates.carregar_config()
        ancora_gen = ajustes_templates.ancora_generica(config_ajustes)

        # CNE legado com 2 sumulas + 45 chunks 'Sumula CES 480-2026_Capes-format'
        atos_cne = [
            {"titulo": "SÚMULA DE PARECERES", "numero": "", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=78", "pagina": 78, "distintivo": "REUNIÃO EXTRAORDINÁRIA DIA 22 JULHO 2026"},
            {"titulo": "SÚMULA DO PARECER CNE/CES nº 480/2026", "numero": "", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=81", "pagina": 81, "distintivo": "REUNIÃO ORDINÁRIA DOS DIAS 9 10 11 12 MÊS"},
        ] + [
            {"titulo": "Sumula CES 480-2026_Capes-format", "numero": "", "url": f"https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina={83 + i}", "pagina": 83 + i, "distintivo": ""}
            for i in range(45)
        ]
        item_cne = {
            "fonte": "Diário Oficial da União | Seção 1",
            "secao_email": "MEC",
            "categoria": "Diário Oficial da União",
            "titulo": "Conselho Nacional de Educação: 47 súmulas na mesma edição",
            "url": atos_cne[0]["url"],
            "resumo": "47 atos do mesmo órgão e tipo nesta edição. Exemplo: Súmula de pareceres.",
            "atos_do_grupo": atos_cne,
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Súmula", "orgao": "Ministério da Educação/Conselho Nacional de Educação", "grupo": True, "atos": 47, "pagina": 78},
        }
        item_anpd_pai = {
            "fonte": "Diário Oficial da União | Seção 1",
            "categoria": "Diário Oficial da União",
            "titulo": "RESOLUÇÃO CD/ANPD Nº 37, DE 21 DE DEZEMBRO DE 2026 (Agência Nacional de Proteção de Dados)",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=196",
            "resumo": "Aprova a Agenda Regulatória.",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Resolução", "orgao": "MJSP/ANPD", "pagina": 196},
        }
        item_anpd_incom = {
            "fonte": "Diário Oficial da União | Seção 1",
            "categoria": "Diário Oficial da União",
            "titulo": "Resolucao CD ANPD 37 2026 INCOM_ (Agência Nacional de Proteção de Dados)",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=197",
            "resumo": "Continuação.",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Resolução", "orgao": "MJSP/ANPD", "pagina": 197},
        }
        item_czpe_grupo = {
            "fonte": "Diário Oficial da União | Seção 1",
            "secao_email": "MDIC",
            "categoria": "Diário Oficial da União",
            "titulo": "Conselho Nacional das Zonas de Processamento de Exportação: 3 resoluções na mesma edição, nº 141 a 143",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=39",
            "resumo": "3 atos do mesmo órgão e tipo nesta edição.",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Resolução", "orgao": "MDIC/CZPE", "grupo": True, "atos": 3, "pagina": 39},
            "atos_do_grupo": [
                {"titulo": "RESOLUÇÃO CZPE/MDIC Nº 141, DE 18 DE DEZEMBRO DE 2026", "numero": "141", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=39", "pagina": 39},
                {"titulo": "RESOLUÇÃO CZPE/MDIC Nº 142, DE 18 DE DEZEMBRO DE 2026", "numero": "142", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=39", "pagina": 39},
                {"titulo": "RESOLUÇÃO CZPE/MDIC Nº 143, DE 18 DE DEZEMBRO DE 2026", "numero": "143", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=39", "pagina": 39},
            ],
        }
        item_czpe_destaque = {
            "fonte": "Destaques do D.O.U.",
            "categoria": "Destaques do D.O.U.",
            "titulo": "RESOLUÇÃO CZPE/MDIC Nº 143, DE 18 DE dezembro DE 2026",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=39",
            "resumo": "Aprova projeto.",
            "boletins": ["regulatorio-oleo-gas", "direito-tributario"],
        }
        item_mec_desp = {
            "fonte": "Diário Oficial da União | Seção 1",
            "secao_email": "MEC",
            "categoria": "Diário Oficial da União",
            "titulo": "Ministério da Educação: 2 despachos na mesma edição",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=77",
            "resumo": "2 atos do mesmo órgão e tipo nesta edição.",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Despacho", "orgao": "Ministério da Educação", "grupo": True, "atos": 2, "pagina": 77},
            "atos_do_grupo": [
                {"titulo": "DESPACHO MEC DE 18 DE DEZEMBRO DE 2026", "numero": "", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=77", "distintivo": "01158/2026/CONJUR-MEC/CGU/AGU 9 76/2026 que", "pagina": 77},
                {"titulo": "DESPACHO MEC DE 18 DE DEZEMBRO DE 2026", "numero": "", "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=77", "distintivo": "01169/2026/CONJUR-MEC/CGU/AGU 15 12/2026", "pagina": 77},
            ],
        }
        item_inpi = {
            "fonte": "Diário Oficial da União | Seção 1",
            "secao_email": "MDIC",
            "categoria": "Diário Oficial da União",
            "titulo": "PORTARIA GM/MDIC Nº 370, DE 21 DE dezembro DE 2026 (MDIC)",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=35",
            "resumo": "Institui o Programa Recicla Indústria. Digite aqui a síntese do tema fundamental da norma.",
            "trecho_do_ato": {"texto": "Art. 1º Fica instituído o programa. Digite aqui a síntese do tema fundamental da norma.", "secao": "1", "pagina": 35},
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Portaria", "orgao": "MDIC", "pagina": 35},
        }
        item_anvisa = {
            "fonte": "Diário Oficial da União | Seção 1",
            "categoria": "Diário Oficial da União",
            "titulo": "RESOLUÇÃO DA DIRETORIA COLEGIADA ANVISA Nº 1.052, DE 18 DE DEZEMBRO DE 2026 (ANVISA)",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=298",
            "resumo": "Atualiza listas. (+13 páginas de continuação no DOU, págs. 299–304)",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {
                "tipo": "Resolução",
                "orgao": "ANVISA",
                "pagina": 298,
                "partes_continuacao": [
                    {"titulo": f"Bloco {i}", "url": f"https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina={p}", "pagina": p}
                    for i, p in enumerate([299] + [300] * 2 + [303] * 6 + [304] * 4)
                ],
            },
        }
        item_orfao = {
            "fonte": "Diário Oficial da União | Seção 1",
            "categoria": "Diário Oficial da União",
            "titulo": "Portaria SOF_formatado_003__HY9G (Secretaria de Orçamento Federal)",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=16/12/2026&jornal=515&pagina=120",
            "resumo": "Orçamento.",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Portaria", "orgao": "MPO/SOF", "pagina": 120},
        }
        item_inmetro = {
            "fonte": "Diário Oficial da União | Seção 1",
            "secao_email": "MDIC",
            "categoria": "Diário Oficial da União",
            "titulo": "Inmetro: 4 portarias na mesma edição, nº 759 a 783",
            "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=41",
            "resumo": "4 atos do mesmo órgão e tipo nesta edição.",
            "boletins": ["regulatorio-oleo-gas"],
            "dou": {"tipo": "Portaria", "orgao": "MDIC/Inmetro", "grupo": True, "atos": 4, "pagina": 41},
            "atos_do_grupo": [
                {"titulo": f"PORTARIA Nº {n}", "numero": str(n), "url": f"https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina={41 + i}", "pagina": 41 + i}
                for i, n in enumerate([759, 781, 782, 783])
            ],
        }

        por_radar = gf.agrupar_por_radar([
            item_cne, item_anpd_pai, item_anpd_incom, item_czpe_grupo,
            item_czpe_destaque, item_mec_desp, item_inpi, item_anvisa,
            item_orfao, item_inmetro,
        ])
        # CZPE 143 removido de Destaques apenas no Regulatorio (onde esta no grupo MDIC); mantido no Tributario.
        self.assertFalse(any(i.get("fonte") == "Destaques do D.O.U." for i in por_radar["regulatorio-oleo-gas"]))
        self.assertTrue(any(i.get("fonte") == "Destaques do D.O.U." for i in por_radar["direito-tributario"]))

        tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl.html, _ = ajustes_templates.aplicar(tpl.html, "regulatorio-oleo-gas", config_ajustes)
        estrutura = tr.analisar(tpl.html)
        por_ancora, sem_secao, _ = gf.agrupar_por_secao(
            por_radar["regulatorio-oleo-gas"], "regulatorio-oleo-gas", estrutura.secoes, mapeamento["aliases_fonte"], "", ancora_gen
        )
        self.assertEqual(sem_secao, [])
        noticias = [n for lst in por_ancora.values() for n in lst]
        por_tit = {n["titulo"]: n for n in noticias}

        cne_n = next(n for n in noticias if "Conselho Nacional de Educação" in n["titulo"])
        self.assertTrue(cne_n["titulo"].startswith("Conselho Nacional de Educação: 2 súmulas"), cne_n["titulo"])
        self.assertEqual(len(cne_n["atos_do_grupo"]), 2)
        for sub_cne in cne_n["atos_do_grupo"]:
            self.assertNotIn("Capes-format", sub_cne["titulo"])
            self.assertNotIn("págs. de continuação", sub_cne["distintivo"])
            self.assertNotIn("9 10 11 12", sub_cne["distintivo"])

        self.assertFalse(any("INCOM_" in t for t in por_tit))
        anpd_n = next(n for n in noticias if "CD/ANPD" in n["titulo"])
        self.assertEqual(anpd_n["titulo"], "Resolução nº 37/2026 – CD/ANPD")
        self.assertNotIn("de continuação no DOU", anpd_n["resumo"])

        mec_n = next(n for n in noticias if "Ministério da Educação: 2 despachos" in n["titulo"])
        self.assertEqual([a["distintivo"] for a in mec_n["atos_do_grupo"]], ["01158/2026/CONJUR-MEC/CGU/AGU", "01169/2026/CONJUR-MEC/CGU/AGU"])

        inpi_n = next(n for n in noticias if "370/2026" in n["titulo"])
        self.assertEqual(inpi_n["titulo"], "Portaria nº 370/2026 – MDIC")
        self.assertNotIn("digite aqui", inpi_n["resumo"].lower())
        self.assertNotIn("trecho", inpi_n)

        anvisa_n = next(n for n in noticias if "1.052" in n["titulo"])
        self.assertEqual(anvisa_n["titulo"], "Resolução RDC nº 1.052/2026 – Anvisa")
        self.assertNotIn("de continuação no DOU", anvisa_n["resumo"])

        inmetro_n = next(n for n in noticias if "Inmetro:" in n["titulo"])
        self.assertTrue(inmetro_n["titulo"].endswith("(nº 759 e nº 781 a 783)"), inmetro_n["titulo"])

        self.assertIn("Portaria – SOF", por_tit)
        rendered = tr.preencher(tpl.html, estrutura, "22.12.2026", por_ancora)
        for proibido in ("Capes-format", "INCOM_", "SOF_formatado", "Digite aqui", "9 76/2026 que", "+13 páginas", "Trecho do ato", "de continuação no DOU", "font-size:8.0pt"):
            self.assertNotIn(proibido, rendered)

    def test_12_secao_email_fallback_para_dou_em_outros_radares(self):
        import ajustes_templates

        mapeamento = json.loads((BASE / "templates" / "mapeamento_radares.json").read_text(encoding="utf-8"))
        config_ajustes = ajustes_templates.carregar_config()
        ancora_gen = ajustes_templates.ancora_generica(config_ajustes)

        casos = [
            ("direito-tributario", "MDIC", "PORTARIA SECEX Nº 10"),
            ("societario-ma", "CADE", "DESPACHO DECISÓRIO CADE Nº 5"),
            ("propriedade-intelectual", "MDIC", "PORTARIA INPI Nº 107"),
            ("contencioso-civel", "MEC", "PORTARIA MEC Nº 871"),
        ]
        for slug, sec_email, tit in casos:
            tpl = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"][slug]))
            tpl.html, _ = ajustes_templates.aplicar(tpl.html, slug, config_ajustes)
            estrutura = tr.analisar(tpl.html)
            item = {
                "fonte": "Diário Oficial da União | Seção 1",
                "secao_email": sec_email,
                "categoria": "Diário Oficial da União",
                "titulo": tit,
                "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=10",
                "resumo": "Resumo teste.",
                "boletins": [slug],
            }
            por_ancora, sem_secao, enc = gf.agrupar_por_secao(
                [item], slug, estrutura.secoes, mapeamento["aliases_fonte"], "", ancora_gen
            )
            self.assertEqual(sem_secao, [], slug)
            self.assertEqual(enc, [], (slug, sec_email))
            ancora_item = next(a for a, lst in por_ancora.items() if lst)
            self.assertNotEqual(ancora_item, ancora_gen, (slug, sec_email))

        # Em regulatorio-oleo-gas continua indo para a secao especifica (CADE/MEC/MDIC).
        tpl_reg = tr.carregar_template(str(BASE / "templates" / mapeamento["templates"]["regulatorio-oleo-gas"]))
        tpl_reg.html, _ = ajustes_templates.aplicar(tpl_reg.html, "regulatorio-oleo-gas", config_ajustes)
        est_reg = tr.analisar(tpl_reg.html)
        for sec_email in ("CADE", "MEC", "MDIC"):
            item_reg = {
                "fonte": "Diário Oficial da União | Seção 1",
                "secao_email": sec_email,
                "titulo": f"Ato {sec_email}",
                "url": "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=22/12/2026&jornal=515&pagina=10",
                "resumo": "Resumo.",
                "boletins": ["regulatorio-oleo-gas"],
            }
            por_anc, _, enc = gf.agrupar_por_secao(
                [item_reg], "regulatorio-oleo-gas", est_reg.secoes, mapeamento["aliases_fonte"], "", ancora_gen
            )
            self.assertEqual(enc, [])
            ancora_reg = next(a for a, lst in por_anc.items() if lst)
            self.assertEqual(ancora_reg, sec_email)

    def test_13_edicao_humana_vazia_nao_ativa_flag(self):
        item = {
            "fonte": "Diário Oficial da União | Seção 1",
            "titulo": "PORTARIA GM/MDIC Nº 370, DE 21 DE dezembro DE 2026",
            "resumo": "Resumo. Digite aqui a síntese.",
        }
        atualizado = gf.aplicar_edicoes(item, {"titulo_editado": "", "resumo_editado": "   "})
        self.assertFalse(atualizado.get("_titulo_editado_humano"))
        self.assertFalse(atualizado.get("_resumo_editado_humano"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
