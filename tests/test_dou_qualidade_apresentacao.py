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


if __name__ == "__main__":
    unittest.main(verbosity=2)
