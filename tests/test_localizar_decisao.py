import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import gerar_boletim_final as gbf


def test_dou_mesma_url_fonte_titulo_com_ids_sequenciais_portal():
    url = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=04/12/2026&jornal=515&pagina=73"
    fonte = "Diário Oficial da União | Seção 1"
    titulo = "Despacho (Agência Nacional de Mineração)"

    itens = [
        {
            "fonte": fonte,
            "titulo": titulo,
            "url": url,
            "resumo": "Relação nº 686/2026",
            "boletins": ["imobiliario-infraestrutura"],
        },
        {
            "fonte": fonte,
            "titulo": titulo,
            "url": url,
            "resumo": "Relação nº 378/2026",
            "boletins": ["imobiliario-infraestrutura"],
        },
    ]

    decisoes = [
        {
            "id": "it-9881388b",
            "status": "aprovado",
            "url": url,
            "fonte": fonte,
            "titulo": titulo,
            "boletins": ["imobiliario-infraestrutura"],
        },
        {
            "id": "it-9881388b-2",
            "status": "rejeitado",
            "url": url,
            "fonte": fonte,
            "titulo": titulo,
            "boletins": [],
        },
    ]

    aprovados, _, rejeitados, sem_decisao, decisoes_orfas = gbf.aplicar_decisoes(
        itens, decisoes
    )
    assert len(sem_decisao) == 0
    assert len(decisoes_orfas) == 0
    assert len(aprovados) == 1
    assert aprovados[0]["resumo"] == "Relação nº 686/2026"
    assert len(rejeitados) == 1


def test_urls_compartilhadas_titulos_diferentes():
    url = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=03/12/2026&jornal=515&pagina=10"
    fonte = "Diário Oficial da União | Seção 1"

    itens = [
        {"fonte": fonte, "titulo": "Portaria A", "url": url, "boletins": ["direito-tributario"]},
        {"fonte": fonte, "titulo": "Portaria B", "url": url, "boletins": ["direito-tributario"]},
    ]
    decisoes = [
        {"id": "it-1", "status": "aprovado", "url": url, "fonte": fonte, "titulo": "Portaria A", "boletins": ["direito-tributario"]},
        {"id": "it-2", "status": "rejeitado", "url": url, "fonte": fonte, "titulo": "Portaria B", "boletins": []},
    ]

    aprovados, _, rejeitados, sem_decisao, _ = gbf.aplicar_decisoes(itens, decisoes)
    assert len(sem_decisao) == 0
    assert len(aprovados) == 1
    assert aprovados[0]["titulo"] == "Portaria A"
    assert len(rejeitados) == 1


def test_titulos_identicos_urls_diferentes():
    fonte = "Diário Oficial da União | Seção 1"
    titulo = "Aviso de Licitação"

    itens = [
        {"fonte": fonte, "titulo": titulo, "url": "https://exemplo.com/1", "boletins": ["direito-tributario"]},
        {"fonte": fonte, "titulo": titulo, "url": "https://exemplo.com/2", "boletins": ["direito-tributario"]},
    ]
    decisoes = [
        {"id": "it-a", "status": "aprovado", "url": "https://exemplo.com/1", "fonte": fonte, "titulo": titulo, "boletins": ["direito-tributario"]},
        {"id": "it-b", "status": "aprovado", "url": "https://exemplo.com/2", "fonte": fonte, "titulo": titulo, "boletins": ["direito-tributario"]},
    ]

    aprovados, _, _, sem_decisao, _ = gbf.aplicar_decisoes(itens, decisoes)
    assert len(sem_decisao) == 0
    assert len(aprovados) == 2


def test_newsletter_sem_url_e_noticia_manual():
    itens = [
        {"fonte": "Newsletter Energia", "titulo": "Resumo Semanal", "url": "", "boletins": ["regulatorio-oleo-gas"]},
    ]
    decisoes = [
        {"id": "it-nl-1", "status": "aprovado", "url": "", "fonte": "Newsletter Energia", "titulo": "Resumo Semanal", "boletins": ["regulatorio-oleo-gas"]},
        {
            "id": "mn-manual-1",
            "status": "aprovado",
            "origem": "manual",
            "url": "https://exemplo.com/manual",
            "fonte": "Portal X",
            "titulo": "Notícia Manual",
            "resumo": "Texto manual",
            "boletins": ["regulatorio-oleo-gas"],
        },
    ]

    aprovados, manuais, _, sem_decisao, _ = gbf.aplicar_decisoes(itens, decisoes)
    assert len(sem_decisao) == 0
    assert len(aprovados) == 2
    assert manuais == 1


def test_ambiguidade_real_nao_associa_automaticamente_e_registra_diagnostico():
    url = "https://exemplo.com/mesma-url"
    fonte = "Fonte X"
    titulo = "Título Igual"

    itens = [
        {"fonte": fonte, "titulo": titulo, "url": url, "boletins": ["direito-tributario"]},
    ]
    decisoes = [
        {"id": "dec-x", "status": "aprovado", "url": url, "fonte": fonte, "titulo": titulo, "boletins": ["direito-tributario"]},
        {"id": "dec-y", "status": "rejeitado", "url": url, "fonte": fonte, "titulo": titulo, "boletins": []},
    ]

    _, _, _, sem_decisao, _ = gbf.aplicar_decisoes(itens, decisoes)
    assert len(sem_decisao) == 1
    motivo = sem_decisao[0].get("motivo", "")
    assert "Ambiguidade real" in motivo
    assert "dec-x" in motivo
    assert "dec-y" in motivo
