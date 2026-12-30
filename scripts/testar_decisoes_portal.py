"""
Testa o contrato entre o portal de curadoria e o gerar_boletim_final.py.

Este teste não depende de rede, de credenciais nem do repositório real: cada
caso monta um boletim.json e um decisoes_alice.json em um diretório temporário
que imita a estrutura do repositório, executa o scripts/gerar_boletim_final.py
como subprocesso e verifica o resultado.

O que ele protege:
- o formato canônico gravado pelo portal gera os nove email_<slug>.html;
- itens adicionados manualmente na curadoria são publicados;
- notícia cuja fonte não tem faixa no Radar sai na faixa "Outras
  publicações", com a procedência real no título, em vez de travar a geração;
- o sumário lista todas as fontes do Radar: com link quando têm notícia, em
  cinza e sem link quando não têm;
- ajustes de Radar feitos por uma pessoa valem mais que a sugestão da IA;
- edições de título, resumo e URL são aplicadas;
- itens rejeitados não são publicados;
- qualquer revisão incompleta, em rascunho ou em formato antigo bloqueia a
  geração e preserva os e-mails anteriores.

Uso: python scripts/testar_decisoes_portal.py
"""

import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "scripts"))
import gerar_boletim_final as gerador_final  # noqa: E402

SCRIPT = BASE_DIR / "scripts" / "gerar_boletim_final.py"
MODULO_TEMPLATES = BASE_DIR / "scripts" / "templates_radar.py"
MODULO_AJUSTES = BASE_DIR / "scripts" / "ajustes_templates.py"
MODULO_DOU = BASE_DIR / "scripts" / "coleta_dou.py"
TEMPLATES_DIR = BASE_DIR / "templates"

SLUGS = [
    "trabalhista-empresarial",
    "direito-tributario",
    "societario-ma",
    "mercado-capitais-fundos",
    "regulatorio-oleo-gas",
    "imobiliario-infraestrutura",
    "ambiental-esg",
    "propriedade-intelectual",
    "contencioso-civel",
]

SENTINELA = "<!-- e-mail anterior preservado -->"


@dataclass
class Resultado:
    codigo: int
    saida: str
    emails: dict
    mensagens: dict
    resumo: dict


def boletim_exemplo():
    """Dois itens no mesmo formato que o gerar_boletim.py produz."""
    return {
        "data_execucao": "2026-08-27",
        "itens": [
            {
                "fonte": "CVM | Notícias",
                "categoria": "Financeiro e Mercado de Capitais",
                "titulo": "CVM orienta sobre a Resolução 244",
                "data_publicacao": "2026-08-27",
                "resumo": "Ofício circular sobre relatório de sustentabilidade.",
                "motivo_filtragem": "Orientação da CVM.",
                "palavras_chave_detectadas": ["CVM"],
                "boletins_confirmados": ["mercado-capitais-fundos", "ambiental-esg"],
                "boletins_rejeitados": [],
                "url": "https://www.gov.br/cvm/noticia-244",
                "boletins": ["mercado-capitais-fundos"],
            },
            {
                "fonte": "Destaques do D.O.U.",
                "categoria": "Legislação Federal",
                "titulo": "RESOLUÇÃO CPPI Nº 367",
                "data_publicacao": "2026-08-26",
                "resumo": "Resolução do Conselho do PPI.",
                "motivo_filtragem": "Ato normativo federal.",
                "palavras_chave_detectadas": ["PPI"],
                "boletins_confirmados": ["regulatorio-oleo-gas"],
                "boletins_rejeitados": [],
                "url": "https://www.in.gov.br/dou/resolucao-cppi-367",
                "boletins": ["regulatorio-oleo-gas"],
            },
        ],
        "boletins_config": {
            "boletins_disponiveis": SLUGS,
            "nomes_radares": {},
            "fontes_em_defeso": [
                {
                    "fonte": "CGU | Notícias",
                    "motivo": "Defeso eleitoral",
                    "reativar_em": "2026-10-26",
                }
            ],
        },
    }


def decisao(titulo, url, fonte, status, radares, **extras):
    """Monta uma decisão no formato canônico exportado pelo portal."""
    registro = {
        "id": "it-teste-" + str(abs(hash(url)) % 10**8),
        "status": status,
        "status_portal": extras.pop("status_portal", status),
        "origem": extras.pop("origem", "scraper"),
        "url": url,
        "fonte": fonte,
        "titulo": titulo,
        "radares_finais": radares,
        "boletins": radares,
    }
    registro.update(extras)
    return registro


def payload(decisoes, **extras):
    corpo = {
        "versao_formato": 2,
        "revisao_concluida": True,
        "origem": "portal-curadoria",
        "confirmado_em": "2026-08-27T18:00:00.000Z",
        "data_execucao": "2026-08-27",
        "total_itens": len(decisoes),
        "decisoes": decisoes,
    }
    corpo.update(extras)
    return corpo


def config_ajustes():
    """A configuração de ajustes do repositório, para o teste variar."""
    return json.loads(
        (TEMPLATES_DIR / "ajustes_templates.json").read_text(encoding="utf-8")
    )


def config_mapeamento():
    """O mapeamento de Radares do repositório, para o teste variar."""
    return json.loads(
        (TEMPLATES_DIR / "mapeamento_radares.json").read_text(encoding="utf-8")
    )


def executar(boletim, decisoes, ajustes=None, mapeamento=None):
    """
    Roda o gerar_boletim_final.py em uma cópia isolada do repositório.

    'ajustes' e 'mapeamento' substituem os JSON de configuração da pasta
    templates/, para o teste experimentar variações sem tocar no repositório.

    Devolve um Resultado com o código de saída, a saída de texto, as prévias
    em HTML, as mensagens .eml e o resumo.
    """
    with tempfile.TemporaryDirectory() as raiz:
        raiz = Path(raiz)
        (raiz / "scripts").mkdir()
        saida_dir = raiz / "output"
        saida_dir.mkdir()

        shutil.copy2(SCRIPT, raiz / "scripts" / SCRIPT.name)
        shutil.copy2(MODULO_TEMPLATES, raiz / "scripts" / MODULO_TEMPLATES.name)
        shutil.copy2(MODULO_AJUSTES, raiz / "scripts" / MODULO_AJUSTES.name)
        shutil.copy2(MODULO_DOU, raiz / "scripts" / MODULO_DOU.name)

        # Os templates oficiais entram por link simbólico: são ~10 MB e o
        # script só os lê. Quando o teste troca uma configuração, a pasta
        # passa a ser real e só os .msg continuam vindo por link.
        if ajustes is None and mapeamento is None:
            (raiz / "templates").symlink_to(TEMPLATES_DIR, target_is_directory=True)
        else:
            destino = raiz / "templates"
            destino.mkdir()
            for arquivo in TEMPLATES_DIR.iterdir():
                if arquivo.suffix != ".json":
                    (destino / arquivo.name).symlink_to(arquivo)

            configuracoes = {
                "ajustes_templates.json": ajustes,
                "mapeamento_radares.json": mapeamento,
            }
            for nome, valor in configuracoes.items():
                if valor is None:
                    shutil.copy2(TEMPLATES_DIR / nome, destino / nome)
                else:
                    (destino / nome).write_text(
                        json.dumps(valor, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )

        (saida_dir / "boletim.json").write_text(
            json.dumps(boletim, ensure_ascii=False), encoding="utf-8"
        )
        (saida_dir / "decisoes_alice.json").write_text(
            json.dumps(decisoes, ensure_ascii=False), encoding="utf-8"
        )

        # Arquivos de uma edição anterior: nenhuma falha pode sobrescrevê-los.
        for slug in SLUGS:
            (saida_dir / f"email_{slug}.html").write_text(SENTINELA, encoding="utf-8")
            (saida_dir / f"email_{slug}.eml").write_text(SENTINELA, encoding="utf-8")

        processo = subprocess.run(
            [sys.executable, str(raiz / "scripts" / SCRIPT.name)],
            capture_output=True,
            text=True,
        )

        emails = {
            slug: (saida_dir / f"email_{slug}.html").read_text(encoding="utf-8")
            for slug in SLUGS
            if (saida_dir / f"email_{slug}.html").exists()
        }

        mensagens = {
            slug: (saida_dir / f"email_{slug}.eml").read_bytes()
            for slug in SLUGS
            if (saida_dir / f"email_{slug}.eml").exists()
        }

        resumo_path = saida_dir / "resumo_geracao_final.json"
        resumo = (
            json.loads(resumo_path.read_text(encoding="utf-8"))
            if resumo_path.exists()
            else {}
        )

        return Resultado(
            codigo=processo.returncode,
            saida=processo.stdout + processo.stderr,
            emails=emails,
            mensagens=mensagens,
            resumo=resumo,
        )


# ---------------------------------------------------------------------------
# Casos de teste
# ---------------------------------------------------------------------------


def teste_fluxo_completo():
    """Aprovado + rejeitado + ajustado + manual gera os nove Radares."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos", "imobiliario-infraestrutura"],
                status_portal="ajustado",
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            decisao(
                "SENACON abre consulta sobre superendividamento",
                "https://www.gov.br/senacon/consulta-superendividamento",
                "SENACON | Notícias",
                "aprovado",
                ["contencioso-civel"],
                origem="manual",
                noticia={
                    "fonte": "SENACON | Notícias",
                    "categoria": "Adicionado manualmente",
                    "titulo": "SENACON abre consulta sobre superendividamento",
                    "data_publicacao": "2026-08-27",
                    "resumo": "Consulta pública sobre renegociação de dívidas.",
                    "url": "https://www.gov.br/senacon/consulta-superendividamento",
                    "boletins": ["contencioso-civel"],
                },
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    assert len(r.emails) == 9, f"esperava 9 arquivos, veio {len(r.emails)}"
    assert r.resumo["status"] == "sucesso"
    assert r.resumo["total_aprovados"] == 2
    assert r.resumo["total_itens_manuais"] == 1
    assert r.resumo["total_rejeitados"] == 1

    # O ajuste manual venceu: a IA sugeriu só mercado-capitais, a curadoria
    # acrescentou imobiliario-infraestrutura.
    assert "Resolução 244" in r.emails["mercado-capitais-fundos"]
    assert "Resolução 244" in r.emails["imobiliario-infraestrutura"]

    # O item manual foi publicado, na seção da fonte dele.
    assert "superendividamento" in r.emails["contencioso-civel"]

    # O item rejeitado não aparece em lugar nenhum.
    for slug, conteudo in r.emails.items():
        assert "CPPI" not in conteudo, f"item rejeitado vazou em {slug}"

    # Radar sem itens continua sendo gerado, com a mensagem padrão.
    assert (
        "Não foram identificadas atualizações para este Radar"
        in r.emails["trabalhista-empresarial"]
    )

    # O .eml é o artefato de envio: precisa existir para os nove Radares.
    assert len(r.mensagens) == 9, f"esperava 9 .eml, veio {len(r.mensagens)}"


def teste_atos_dou_do_regulatorio_entram_nas_secoes_cade_mec_mdic():
    boletim = boletim_exemplo()
    casos = [
        ("Ato do CADE", "CADE"),
        ("Ato do MEC", "MEC"),
        ("Ato do MDIC", "MDIC"),
    ]
    boletim["itens"] = []
    decisoes = []

    for indice, (titulo, secao) in enumerate(casos):
        url = f"https://www.in.gov.br/dou/ato-{indice}"
        boletim["itens"].append(
            {
                "fonte": "Diário Oficial da União | Seção 1",
                "secao_email": secao,
                "categoria": "Diário Oficial da União",
                "titulo": titulo,
                "data_publicacao": "2026-10-14",
                "resumo": "Ato normativo do órgão.",
                "boletins_confirmados": ["regulatorio-oleo-gas"],
                "boletins_rejeitados": [],
                "url": url,
                "boletins": ["regulatorio-oleo-gas"],
            }
        )
        decisoes.append(
            decisao(
                titulo,
                url,
                "Diário Oficial da União | Seção 1",
                "aprovado",
                ["regulatorio-oleo-gas"],
            )
        )

    r = executar(boletim, payload(decisoes))

    assert r.codigo == 0, f"esperava sucesso, saída:\n{r.saida}"
    arquivo = next(
        item for item in r.resumo["arquivos_gerados"]
        if item["slug"] == "regulatorio-oleo-gas"
    )
    assert set(arquivo["secoes_publicadas"]) == {"CADE", "MEC", "MDIC"}, arquivo
    assert all(titulo in r.emails["regulatorio-oleo-gas"] for titulo, _ in casos)


def teste_titulos_do_radar_tributario_preservam_da_em_minuscula():
    templates_radar = gerador_final.templates_radar
    template = templates_radar.carregar_template(
        str(TEMPLATES_DIR / "Template_Radar Tributário.msg")
    )
    estrutura_original = templates_radar.analisar(template.html)
    nomes_originais = {secao.ancora: secao.nome for secao in estrutura_original.secoes}
    assert nomes_originais["MinisterioFazenda"] == "Ministério Da Fazenda"
    assert nomes_originais["DiarioOficialUniao"] == "Diário Oficial Da União"

    corrigido = gerador_final.corrigir_conectores_radar_tributario(
        template.html, "direito-tributario"
    )
    estrutura_corrigida = templates_radar.analisar(corrigido)
    nomes_corrigidos = {secao.ancora: secao.nome for secao in estrutura_corrigida.secoes}

    assert nomes_corrigidos["MinisterioFazenda"] == "Ministério da Fazenda"
    assert nomes_corrigidos["DiarioOficialUniao"] == "Diário Oficial da União"
    assert gerador_final.corrigir_conectores_radar_tributario(
        template.html, "regulatorio-oleo-gas"
    ) == template.html


def teste_edicoes_de_texto():
    """Título, resumo e URL editados na curadoria chegam ao e-mail final."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
                titulo_editado="CVM detalha a aplicação da Resolução 244",
                resumo_editado="Resumo reescrito pela curadoria.",
                url_editada="https://www.gov.br/cvm/noticia-244-corrigida",
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    html = r.emails["mercado-capitais-fundos"]
    assert "CVM detalha a aplicação da Resolução 244" in html
    assert "Resumo reescrito pela curadoria." in html
    assert "noticia-244-corrigida" in html


def teste_item_sem_decisao_bloqueia():
    """Faltando decisão para um item, nada é publicado."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            )
        ]
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo != 0, "revisão incompleta deveria bloquear"
    assert r.resumo["status"] == "bloqueado_por_itens_sem_decisao"
    assert all(conteudo == SENTINELA for conteudo in r.emails.values())
    assert all(dados.decode() == SENTINELA for dados in r.mensagens.values())


def teste_status_pendente_bloqueia():
    """
    "pendente" não é decisão.

    O portal atual converte pendentes em rejeitados antes de exportar; se um
    cliente antigo mandar "pendente", a geração precisa parar em vez de chutar.
    """
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "pendente",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "aprovado",
                ["regulatorio-oleo-gas"],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo != 0, "status pendente deveria bloquear"
    assert all(conteudo == SENTINELA for conteudo in r.emails.values())
    assert all(dados.decode() == SENTINELA for dados in r.mensagens.values())


def teste_rascunho_bloqueia():
    """revisao_concluida: false não gera e-mail."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ],
        revisao_concluida=False,
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo != 0, "rascunho deveria bloquear"
    assert all(conteudo == SENTINELA for conteudo in r.emails.values())
    assert all(dados.decode() == SENTINELA for dados in r.mensagens.values())


def teste_formato_legado_bloqueia():
    """
    O formato antigo do portal ({id, status, boletins}, sem url/fonte/titulo)
    não tem chave de casamento com o boletim.json. Precisa bloquear, não
    publicar um boletim vazio.
    """
    decisoes = {
        "confirmadoEm": "2026-08-27T18:00:00.000Z",
        "itens": [
            {"id": "real-0", "status": "aprovado", "boletins": ["mercado-capitais-fundos"]},
            {"id": "real-1", "status": "rejeitado", "boletins": []},
        ],
    }

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo != 0, "formato legado deveria bloquear"
    assert r.resumo["status"] == "bloqueado_por_itens_sem_decisao"
    assert all(conteudo == SENTINELA for conteudo in r.emails.values())
    assert all(dados.decode() == SENTINELA for dados in r.mensagens.values())


def teste_aprovado_sem_radar_bloqueia():
    """Aprovar sem escolher nenhum Radar válido é inconsistente."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["radar-que-nao-existe"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo != 0, "aprovado sem Radar deveria bloquear"
    assert r.resumo["status"] == "bloqueado_por_itens_sem_decisao"
    assert all(conteudo == SENTINELA for conteudo in r.emails.values())
    assert all(dados.decode() == SENTINELA for dados in r.mensagens.values())



def teste_template_oficial_preservado():
    """
    O corpo publicado é o do template: imagens, avaliação, rodapé e links
    institucionais chegam intactos, e nenhum placeholder sobra.
    """
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    html = r.emails["mercado-capitais-fundos"]

    # Identidade visual e recursos do template.
    assert html.count("<img") == 9, "as imagens do template sumiram"
    assert "forms.cloud.microsoft" in html, "a avaliação da edição sumiu"
    assert "linkedin.com/company/loboderizzoadvogados" in html, "rodapé social sumiu"
    assert "www.ldr.com.br" in html, "link institucional sumiu"
    assert "VOLTAR AO SUM" in html, "o voltar ao sumário sumiu"

    # Nenhum placeholder remanescente.
    assert "00.00.2026" not in html
    assert "Título | " not in html
    assert "Descrição<" not in html

    # Data da edição e link real da matéria.
    assert "27.08.2026" in html
    assert "https://www.gov.br/cvm/noticia-244" in html


def teste_fonte_sem_noticia_sai_do_corpo_e_fica_cinza_no_sumario():
    """
    Fonte sem notícia sai do corpo, mas continua listada no sumário — em
    cinza e sem link, dizendo que foi consultada e não publicou nada.
    """
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    html = r.emails["mercado-capitais-fundos"]

    # A seção da CVM ficou, com link no sumário.
    assert "name=CVM" in html
    assert 'href="#CVM"' in html

    # As demais fontes saíram do corpo e perderam o link...
    for ausente in ("B3", "LatinLawyer", "COAF", "BancoCentral"):
        assert f"name={ausente}" not in html, f"seção {ausente} deveria ter saído"
        assert f'href="#{ausente}"' not in html, (
            f"{ausente} não deveria ter link: a seção não existe nesta edição"
        )

    # ... mas continuam no sumário, em cinza e com a legenda.
    for nome in ("b3", "latin lawyer", "coaf", "banco central (normas)"):
        assert f">{nome}<" in html, f"o sumário deixou de listar {nome}"

    assert "color:#808080" in html, "as fontes sem notícia não saíram em cinza"
    assert "Sem publicações nesta edição" in html, (
        "as fontes sem notícia saíram sem a legenda"
    )
    assert "font-size:7.5pt" in html, "a legenda saiu sem o tamanho menor"

    # A fonte que publicou não recebe a legenda.
    inicio = html.find('href="#CVM"')
    assert inicio != -1
    fim = html.find("</td>", inicio)
    assert "Sem publicações" not in html[inicio:fim], (
        "a CVM publicou e não devia ter a legenda"
    )


def teste_radar_vazio_usa_o_template_com_mensagem():
    """Radar sem notícia mantém o template e exibe a mensagem padrão."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    html = r.emails["ambiental-esg"]

    assert (
        "Não foram identificadas atualizações para este Radar no período analisado."
        in html
    )
    # O template continua inteiro.
    assert html.count("<img") == 9
    assert "forms.cloud.microsoft" in html
    assert "VOLTAR AO SUM" in html
    # E nenhuma faixa de fonte sobrou, nem a genérica.
    assert "Título | " not in html
    assert "Outras publicações" not in html

    # O sumário continua inteiro, todo em cinza: as fontes foram consultadas
    # e nenhuma publicou nada.
    for nome in ("anp", "aneel", "mapa", "ons", "ccee"):
        assert f">{nome}<" in html, f"o sumário deixou de listar {nome}"
    assert 'href="#ANP"' not in html, "fonte sem notícia não pode ter link"
    assert "color:#808080" in html, "o sumário da edição vazia não saiu em cinza"

    # Uma legenda por fonte do Radar. O Ambiental e ESG tem quinze, mais a
    # faixa genérica, que não é fonte consultada e some quando vazia.
    assert html.count("Sem publicações nesta edição") == 15, (
        "esperava uma legenda por fonte, saiu "
        f"{html.count('Sem publicações nesta edição')}"
    )


def teste_eml_carrega_as_imagens_do_template():
    """O .eml traz cada imagem referenciada por cid: como parte da mensagem."""
    import email
    import re
    from email import policy

    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    for slug, bruto in r.mensagens.items():
        mensagem = email.message_from_bytes(bruto, policy=policy.default)
        corpo = mensagem.get_body(preferencelist=("html",))
        assert corpo is not None, f"{slug}: .eml sem corpo HTML"

        conteudo = corpo.get_content()
        embutidos = {
            parte.get("Content-ID")
            for parte in mensagem.walk()
            if parte.get("Content-ID")
        }
        sem_comentario = re.sub(r"<!--.*?-->", " ", conteudo, flags=re.S)
        referenciados = set(re.findall(r"cid:([^\"'\s>)]+)", sem_comentario))

        assert referenciados, f"{slug}: o corpo não referencia imagem alguma"
        faltando = [
            cid for cid in referenciados if f"<{cid}>" not in embutidos
        ]
        assert not faltando, f"{slug}: imagens sem anexo correspondente: {faltando}"


def boletim_com_fonte_desconhecida():
    """O boletim de exemplo mais uma notícia sem faixa em Radar algum."""
    boletim = boletim_exemplo()
    boletim["itens"].append(
    {
        "fonte": "Tribunal Inexistente | Notícias",
        "categoria": "Teste",
        "titulo": "Notícia de fonte que o template não conhece",
        "data_publicacao": "2026-08-27",
        "resumo": "Não existe faixa desta fonte em Radar algum.",
        "motivo_filtragem": "Teste.",
        "palavras_chave_detectadas": [],
        "boletins_confirmados": ["mercado-capitais-fundos"],
        "boletins_rejeitados": [],
        "url": "https://exemplo.invalido/noticia",
        "boletins": ["mercado-capitais-fundos"],
    }
    )
    return boletim


def decisoes_com_fonte_desconhecida(radares):
    """Só a notícia de fonte desconhecida é aprovada."""
    return payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            decisao(
                "Notícia de fonte que o template não conhece",
                "https://exemplo.invalido/noticia",
                "Tribunal Inexistente | Notícias",
                "aprovado",
                radares,
            ),
        ]
    )


def teste_fonte_sem_secao_vai_para_outras_publicacoes():
    """
    Notícia aprovada cuja fonte não tem faixa no template é publicada na
    faixa "Outras publicações", com a procedência real no título.

    É a origem 1: a matriz do Filtro 1 e os templates do Marketing foram
    construídos em momentos diferentes e divergem.
    """
    r = executar(
        boletim_com_fonte_desconhecida(),
        decisoes_com_fonte_desconhecida(["mercado-capitais-fundos"]),
    )

    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    publicadas = next(
        arquivo["secoes_publicadas"]
        for arquivo in r.resumo["arquivos_gerados"]
        if arquivo["slug"] == "mercado-capitais-fundos"
    )
    assert publicadas == ["OutrasPublicacoes"], (
        f"a notícia deveria sair na faixa genérica, saiu em {publicadas}"
    )

    html = r.emails["mercado-capitais-fundos"]
    assert "Outras publicações" in html, "a faixa genérica não foi publicada"
    assert 'href="#OutrasPublicacoes"' in html, (
        "a faixa genérica não entrou no sumário"
    )
    assert "Tribunal Inexistente — Notícia de fonte que o template não conhece" in (
        html
    ), "a procedência real não aparece no título"

    # Nada foi descartado e o encaminhamento fica registrado.
    encaminhadas = r.resumo["noticias_em_outras_publicacoes"]
    assert len(encaminhadas) == 1, encaminhadas
    assert encaminhadas[0]["fonte"] == "Tribunal Inexistente | Notícias"
    assert encaminhadas[0]["radar"] == "mercado-capitais-fundos"
    assert encaminhadas[0]["publicada_em"] == "OutrasPublicacoes"

    # Nos Radares onde nada caiu na faixa, ela não aparece.
    for slug in SLUGS:
        if slug == "mercado-capitais-fundos":
            continue
        assert "Outras publicações" not in r.emails[slug], (
            f"{slug}: a faixa genérica vazia deveria ter saído do Radar"
        )
        assert "#OutrasPublicacoes" not in r.emails[slug], (
            f"{slug}: a faixa genérica vazia deveria ter saído do sumário"
        )


def teste_sem_faixa_generica_a_geracao_bloqueia():
    """
    Sem a faixa genérica declarada, a notícia sem faixa própria volta a
    bloquear a geração.

    É a garantia de que nada é descartado em silêncio: quando não há para
    onde mandar a notícia, o gerador para e preserva os e-mails anteriores.
    """
    ajustes = config_ajustes()
    ajustes.pop("secao_outras_publicacoes", None)

    r = executar(
        boletim_com_fonte_desconhecida(),
        decisoes_com_fonte_desconhecida(["mercado-capitais-fundos"]),
        ajustes=ajustes,
    )

    assert r.codigo != 0, "sem faixa genérica, a fonte sem seção deveria bloquear"
    assert r.resumo["status"] == "bloqueado_por_fonte_sem_secao_no_template"
    assert r.resumo["itens_sem_secao_no_template"][0]["fonte"] == (
        "Tribunal Inexistente | Notícias"
    )
    assert all(conteudo == SENTINELA for conteudo in r.emails.values())
    assert all(dados.decode() == SENTINELA for dados in r.mensagens.values())


def teste_radar_escolhido_a_mao_preserva_a_procedencia():
    """
    O caso concreto que travou a geração: notícia do Ministério da
    Agricultura aprovada para o Radar Regulatório e Óleo e Gás, que não tem
    faixa do MAPA.

    É a origem 2: no portal, qualquer Radar pode ser acrescentado a qualquer
    notícia. A mesma notícia vai para dois Radares e em cada um aparece sob a
    procedência certa — faixa do MAPA no Ambiental, que tem a faixa, e
    "Outras publicações" no Regulatório, que não tem.
    """
    boletim = boletim_exemplo()
    boletim["itens"].append(
        {
            "fonte": "Ministério da Agricultura | Notícias",
            "categoria": "Agropecuária",
            "titulo": "Fiscalização do Mapa identifica fábrica irregular de ração",
            "data_publicacao": "2026-09-23",
            "resumo": "Operação em fábrica de ração animal.",
            "motivo_filtragem": "Fiscalização federal.",
            "palavras_chave_detectadas": [],
            # A matriz do Filtro 1 não liga o MAPA ao Regulatório, então a
            # coleta entrega o item sem Radar algum.
            "boletins_confirmados": ["regulatorio-oleo-gas"],
            "boletins_rejeitados": [],
            "url": "https://www.gov.br/agricultura/fiscalizacao-racao",
            "boletins": [],
        }
    )

    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            decisao(
                "Fiscalização do Mapa identifica fábrica irregular de ração",
                "https://www.gov.br/agricultura/fiscalizacao-racao",
                "Ministério da Agricultura | Notícias",
                "aprovado",
                ["regulatorio-oleo-gas", "ambiental-esg"],
            ),
        ]
    )

    r = executar(boletim, decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    por_slug = {
        arquivo["slug"]: arquivo["secoes_publicadas"]
        for arquivo in r.resumo["arquivos_gerados"]
    }

    # No Ambiental existe a faixa do MAPA: publica lá, sob o próprio nome.
    assert por_slug["ambiental-esg"] == ["MAPA"], por_slug["ambiental-esg"]
    ambiental = r.emails["ambiental-esg"]
    assert "Fiscalização do Mapa identifica" in ambiental
    assert "Ministério da Agricultura — Fiscalização" not in ambiental, (
        "na faixa do MAPA a procedência já está na faixa; não repetir no título"
    )
    assert "Outras publicações" not in ambiental

    # No Regulatório não existe: publica na faixa genérica, com a fonte no
    # título, sem ser atribuída a nenhum outro órgão.
    assert por_slug["regulatorio-oleo-gas"] == ["OutrasPublicacoes"], (
        por_slug["regulatorio-oleo-gas"]
    )
    regulatorio = r.emails["regulatorio-oleo-gas"]
    assert "Ministério da Agricultura — Fiscalização do Mapa identifica" in (
        regulatorio
    ), "a procedência real não aparece no título"

    encaminhadas = r.resumo["noticias_em_outras_publicacoes"]
    assert [e["radar"] for e in encaminhadas] == ["regulatorio-oleo-gas"], (
        encaminhadas
    )


def item_manual_de_fonte_livre(radares):
    """Decisão de item adicionado à mão, com a fonte digitada em texto livre."""
    return decisao(
        "Latin Lawyer analisa operação de infraestrutura",
        "https://latinlawyer.com/analise-infraestrutura",
        "Latin Lawyer",
        "aprovado",
        radares,
        origem="manual",
        noticia={
            "fonte": "Latin Lawyer",
            "categoria": "Adicionado manualmente",
            "titulo": "Latin Lawyer analisa operação de infraestrutura",
            "data_publicacao": "2026-08-27",
            "resumo": "Análise de operação recente.",
            "url": "https://latinlawyer.com/analise-infraestrutura",
            "boletins": radares,
        },
    )


def teste_item_manual_com_fonte_livre_vai_para_outras_publicacoes():
    """
    Item adicionado à mão, com a fonte digitada, é publicado na faixa
    genérica com o nome que a pessoa digitou.

    É a origem 3: o portal aceita fonte em texto livre justamente para as
    fontes ainda fora do scraper, que não têm faixa em template nenhum.
    """
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            item_manual_de_fonte_livre(["trabalhista-empresarial"]),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    publicadas = next(
        arquivo["secoes_publicadas"]
        for arquivo in r.resumo["arquivos_gerados"]
        if arquivo["slug"] == "trabalhista-empresarial"
    )
    assert publicadas == ["OutrasPublicacoes"], publicadas

    html = r.emails["trabalhista-empresarial"]
    assert "Latin Lawyer — Latin Lawyer analisa operação de infraestrutura" in html
    assert 'href="#OutrasPublicacoes"' in html

    encaminhadas = r.resumo["noticias_em_outras_publicacoes"]
    assert len(encaminhadas) == 1 and encaminhadas[0]["origem"] == "manual", (
        encaminhadas
    )


def teste_secao_padrao_manual_continua_tendo_precedencia():
    """
    O 'secao_padrao_item_manual' continua disponível e vale mais que a faixa
    genérica, para o caso em que a fonte digitada é mesmo a de uma faixa.

    Aqui a pessoa digitou "Controladoria-Geral da União", que é a CGU do
    template escrita por extenso.
    """
    mapeamento = config_mapeamento()
    mapeamento["secao_padrao_item_manual"]["trabalhista-empresarial"] = "CGU"

    manual = item_manual_de_fonte_livre(["trabalhista-empresarial"])
    manual["fonte"] = "Controladoria-Geral da União"
    manual["titulo"] = "CGU publica relatório de integridade"
    manual["url"] = "https://www.gov.br/cgu/relatorio-integridade"
    manual["noticia"] = {
        "fonte": "Controladoria-Geral da União",
        "categoria": "Adicionado manualmente",
        "titulo": "CGU publica relatório de integridade",
        "data_publicacao": "2026-08-27",
        "resumo": "Relatório anual de integridade.",
        "url": "https://www.gov.br/cgu/relatorio-integridade",
        "boletins": ["trabalhista-empresarial"],
    }

    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            manual,
        ]
    )

    r = executar(boletim_exemplo(), decisoes, mapeamento=mapeamento)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    publicadas = next(
        arquivo["secoes_publicadas"]
        for arquivo in r.resumo["arquivos_gerados"]
        if arquivo["slug"] == "trabalhista-empresarial"
    )
    assert publicadas == ["CGU"], (
        f"o padrão manual deveria vencer a faixa genérica, saiu em {publicadas}"
    )
    assert not r.resumo["noticias_em_outras_publicacoes"]
    assert "Outras publicações" not in r.emails["trabalhista-empresarial"]


def teste_fonte_nova_publica_na_propria_secao():
    """
    Fonte que ganhou seção no template publica sob o próprio nome, não sob
    outra procedência.

    A ANTAQ não tinha seção no Radar Imobiliário e Infraestrutura; agora tem.
    """
    boletim = boletim_exemplo()
    boletim["itens"].append(
        {
            "fonte": "ANTAQ | Notícias",
            "categoria": "Infraestrutura",
            "titulo": "ANTAQ realiza visita técnica em Santos",
            "data_publicacao": "2026-09-22",
            "resumo": "Visita a empresas de navegação.",
            "motivo_filtragem": "Regulação portuária.",
            "palavras_chave_detectadas": [],
            "boletins_confirmados": ["imobiliario-infraestrutura"],
            "boletins_rejeitados": [],
            "url": "https://www.gov.br/antaq/visita-santos",
            "boletins": ["imobiliario-infraestrutura"],
        }
    )

    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            decisao(
                "ANTAQ realiza visita técnica em Santos",
                "https://www.gov.br/antaq/visita-santos",
                "ANTAQ | Notícias",
                "aprovado",
                ["imobiliario-infraestrutura"],
            ),
        ]
    )

    r = executar(boletim, decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    publicadas = next(
        arquivo["secoes_publicadas"]
        for arquivo in r.resumo["arquivos_gerados"]
        if arquivo["slug"] == "imobiliario-infraestrutura"
    )
    assert publicadas == ["ANTAQ"], (
        f"a notícia deveria sair na seção da ANTAQ, saiu em {publicadas}"
    )

    html = r.emails["imobiliario-infraestrutura"]
    assert "visita técnica em Santos" in html
    assert 'href="#ANTAQ"' in html, "a ANTAQ não entrou no sumário"


def teste_fontes_de_email_chegam_as_secoes_corretas():
    boletim = boletim_exemplo()
    itens = [
        {
            "fonte": "Portal da Reforma Tributária",
            "categoria": "Tributário",
            "titulo": "ITEM FICTÍCIO: aviso tributário recebido por e-mail",
            "data_publicacao": "2026-09-30",
            "resumo": "Resumo fictício.",
            "motivo_filtragem": "Teste offline.",
            "palavras_chave_detectadas": [],
            "boletins_confirmados": ["direito-tributario"],
            "boletins_rejeitados": [],
            "url": "https://exemplo.invalid/portal-reforma",
            "boletins": ["direito-tributario"],
        },
        {
            "fonte": "Kollemata | E-mails",
            "categoria": "Registros e Cartórios",
            "titulo": "ITEM FICTÍCIO: notícia imobiliária recebida por e-mail",
            "data_publicacao": "2026-09-30",
            "resumo": "Resumo fictício.",
            "motivo_filtragem": "Teste offline.",
            "palavras_chave_detectadas": [],
            "boletins_confirmados": ["imobiliario-infraestrutura"],
            "boletins_rejeitados": [],
            "url": "https://exemplo.invalid/kollemata",
            "boletins": ["imobiliario-infraestrutura"],
        },
    ]
    boletim["itens"].extend(itens)
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            *[
                decisao(item["titulo"], item["url"], item["fonte"], "aprovado", item["boletins"])
                for item in itens
            ],
        ]
    )

    resultado = executar(boletim, decisoes)
    assert resultado.codigo == 0, f"esperava sucesso, saída:\n{resultado.saida}"
    assert "aviso tributário recebido" in resultado.emails["direito-tributario"]
    assert 'href="#PortalReformaTributaria"' in resultado.emails["direito-tributario"]
    assert "notícia imobiliária recebida" in resultado.emails["imobiliario-infraestrutura"]
    assert 'href="#Kollemata"' in resultado.emails["imobiliario-infraestrutura"]


def teste_mecanismo_de_alias_continua_disponivel():
    """
    O alias continua funcionando para casos futuros, mesmo sem nenhuma fonte
    dependendo dele hoje.

    O Ministério da Agricultura chega como MAPA no template do Radar
    Ambiental e ESG por meio de alias.
    """
    mapeamento = json.loads(
        (BASE_DIR / "templates" / "mapeamento_radares.json").read_text(encoding="utf-8")
    )
    aliases = mapeamento.get("aliases_fonte", {})
    assert "Ministério da Agricultura" in aliases, "o mecanismo de alias sumiu"

    boletim = boletim_exemplo()
    boletim["itens"].append(
        {
            "fonte": "Ministério da Agricultura | Notícias",
            "categoria": "Ambiental",
            "titulo": "MAPA publica normas de defesa agropecuária",
            "data_publicacao": "2026-09-22",
            "resumo": "Normas de defesa agropecuária.",
            "motivo_filtragem": "Teste de alias.",
            "palavras_chave_detectadas": [],
            "boletins_confirmados": ["ambiental-esg"],
            "boletins_rejeitados": [],
            "url": "https://www.gov.br/agricultura/normas",
            "boletins": ["ambiental-esg"],
        }
    )

    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
            decisao(
                "MAPA publica normas de defesa agropecuária",
                "https://www.gov.br/agricultura/normas",
                "Ministério da Agricultura | Notícias",
                "aprovado",
                ["ambiental-esg"],
            ),
        ]
    )

    r = executar(boletim, decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    publicadas = next(
        arquivo["secoes_publicadas"]
        for arquivo in r.resumo["arquivos_gerados"]
        if arquivo["slug"] == "ambiental-esg"
    )
    assert publicadas == ["MAPA"], publicadas


def teste_ancora_do_voltar_ao_sumario_existe():
    """
    Em todos os nove Radares, todo link interno tem âncora de destino.

    Antes do ajuste, o "VOLTAR AO SUMÁRIO" apontava para "#Sumario", que não
    existia em template nenhum.
    """
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"

    import re

    for slug, html in r.emails.items():
        ancoras = set(re.findall(r'<a[^>]*name="?([A-Za-z0-9_.-]+)"?', html))
        destinos = set(re.findall(r'href="#([A-Za-z0-9_.-]+)"', html))
        quebrados = sorted(destinos - ancoras)
        assert not quebrados, f"{slug}: links internos sem âncora: {quebrados}"

    # Vale também na edição vazia, onde a grade de fontes some inteira.
    vazio = r.emails["ambiental-esg"]
    assert "Não foram identificadas atualizações" in vazio
    ancoras = set(re.findall(r'<a[^>]*name="?([A-Za-z0-9_.-]+)"?', vazio))
    assert "Sumario" in ancoras, "a âncora do sumário sumiu na edição vazia"


def teste_todas_as_fontes_do_filtro1_tem_destino():
    """
    Toda fonte que o Filtro 1 permite para um Radar precisa ter seção no
    template ou alias no mapeamento. Sem isso, uma notícia dessa fonte
    bloquearia a edição inteira.
    """
    import re

    codigo = (BASE_DIR / "scripts" / "gerar_boletim.py").read_text(encoding="utf-8")
    espaco = {}
    for padrao in (r"^SLUGS = \[.*?\]$", r"^MAPA = \{.*?^\}$"):
        encontrado = re.search(padrao, codigo, re.M | re.S)
        assert encontrado, "não foi possível ler o Filtro 1 do gerar_boletim.py"
        exec(encontrado.group(0), espaco)

    mapeamento = json.loads(
        (BASE_DIR / "templates" / "mapeamento_radares.json").read_text(encoding="utf-8")
    )
    aliases = mapeamento.get("aliases_fonte", {})

    sys.path.insert(0, str(BASE_DIR / "scripts"))
    import ajustes_templates
    import templates_radar

    config_ajustes = ajustes_templates.carregar_config()
    faltando = []

    for fonte, slugs in espaco["MAPA"].items():
        orgao = templates_radar.normalizar(str(fonte).split("|")[0])

        for slug in slugs:
            template = templates_radar.carregar_template(
                str(BASE_DIR / "templates" / mapeamento["templates"][slug])
            )
            html, _ = ajustes_templates.aplicar(template.html, slug, config_ajustes)
            secoes = templates_radar.analisar(html).secoes

            destino = None
            for chave, destinos in aliases.items():
                if isinstance(destinos, dict) and templates_radar.normalizar(chave) == orgao:
                    destino = destinos.get(slug)
                    if destino:
                        break

            if destino:
                assert any(secao.ancora == destino for secao in secoes), (
                    f"{slug}: o alias de '{fonte}' aponta para a âncora "
                    f"'{destino}', que não existe no template"
                )
                continue

            casou = any(
                templates_radar.normalizar(secao.nome) == orgao
                or templates_radar.normalizar(secao.nome).startswith(orgao + " ")
                or orgao.startswith(templates_radar.normalizar(secao.nome) + " ")
                for secao in secoes
                if templates_radar.normalizar(secao.nome)
            )
            if not casou:
                faltando.append((slug, fonte))

    assert not faltando, "fontes do Filtro 1 sem destino no template: " + str(faltando)



def teste_estrutura_mime_embute_as_imagens():
    """
    A mensagem precisa ter a estrutura que o Outlook embute.

    Falha se a montagem MIME regredir para o formato em que as doze imagens
    viram anexos visíveis e o corpo mostra caixas quebradas, que foi o
    defeito observado: as partes estavam com Content-Disposition attachment
    e o multipart/related não declarava o tipo da parte raiz.

    Espelha o que o .msg oficial declara para cada anexo:
    PR_ATTACH_FLAGS = ATT_MHTML_REF, PR_ATTACHMENT_HIDDEN = 1 e
    PR_RENDERING_POSITION = -1.
    """
    import email
    import re
    from email import policy

    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "aprovado",
                ["mercado-capitais-fundos"],
            ),
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
            ),
        ]
    )

    r = executar(boletim_exemplo(), decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    assert len(r.mensagens) == 9, f"esperava 9 .eml, veio {len(r.mensagens)}"

    for slug, bruto in r.mensagens.items():
        mensagem = email.message_from_bytes(bruto, policy=policy.default)

        # 1. corpo e imagens no mesmo multipart/related, com o tipo da raiz
        #    declarado.
        assert mensagem.get_content_type() == "multipart/related", (
            f"{slug}: a raiz é {mensagem.get_content_type()}"
        )
        assert mensagem.get_param("type") == "multipart/alternative", (
            f"{slug}: o multipart/related não declara o tipo da parte raiz"
        )

        # 2. cabeçalhos básicos da mensagem.
        for cabecalho in ("Subject", "Date", "Message-ID"):
            assert mensagem.get(cabecalho), f"{slug}: falta {cabecalho}"

        # 3. sem X-Unsent: ele abre o arquivo em modo de composição, e o
        #    editor do Word descaracteriza o CSS do template (sumário em
        #    minúsculas, hiperlinks recoloridos, botões de avaliação fora de
        #    ordem). Conferido no Outlook comparando com o template.
        assert not mensagem.get("X-Unsent"), (
            f"{slug}: a mensagem tem X-Unsent e o corpo sairia "
            "descaracterizado no Outlook"
        )

        corpo = mensagem.get_body(preferencelist=("html",))
        assert corpo is not None, f"{slug}: sem corpo HTML"
        conteudo = corpo.get_content()

        embutidos = {}
        for parte in mensagem.walk():
            identificador = parte.get("Content-ID")
            if not identificador:
                continue

            # 3. Content-ID entre sinais de menor e maior.
            assert identificador.startswith("<") and identificador.endswith(">"), (
                f"{slug}: Content-ID fora do formato: {identificador}"
            )

            # 4. imagem embutida, não anexo.
            disposicao = (parte.get_content_disposition() or "").lower()
            assert disposicao == "inline", (
                f"{slug}: {identificador} está como "
                f"{disposicao or 'sem disposição'}, deveria ser inline"
            )

            # 5. codificação adequada para binário.
            assert parte.get("Content-Transfer-Encoding", "").lower() == "base64", (
                f"{slug}: {identificador} não está em base64"
            )

            embutidos[identificador.strip("<>")] = parte

        # 6. nenhum anexo visível.
        anexos = [
            parte.get_filename() or parte.get_content_type()
            for parte in mensagem.walk()
            if (parte.get_content_disposition() or "").lower() == "attachment"
        ]
        assert not anexos, f"{slug}: a mensagem tem anexo visível: {anexos}"

        # 7. todo cid que o cliente enxerga tem parte, e toda parte é
        #    referenciada. Referência dentro de comentário HTML não conta: é
        #    o caso do fallback VML, cujos recursos não entram na mensagem
        #    justamente porque o Outlook os listaria como anexos.
        sem_comentario = re.sub(r"<!--.*?-->", " ", conteudo, flags=re.S)
        referenciados = set(re.findall(r"cid:([^\"'\s>)]+)", sem_comentario))
        assert referenciados, f"{slug}: o corpo não referencia imagem alguma"

        so_em_comentario = (
            set(re.findall(r"cid:([^\"'\s>)]+)", conteudo)) - referenciados
        )
        embutidos_indevidos = sorted(so_em_comentario & set(embutidos))
        assert not embutidos_indevidos, (
            f"{slug}: recurso referenciado só dentro de comentário entrou na "
            f"mensagem e apareceria como anexo: {embutidos_indevidos}"
        )

        faltando = sorted(referenciados - set(embutidos))
        assert not faltando, f"{slug}: cid sem parte correspondente: {faltando}"

        sobrando = sorted(set(embutidos) - referenciados)
        assert not sobrando, (
            f"{slug}: parte embutida sem referência no corpo: {sobrando}"
        )


def teste_faixa_outras_publicacoes_existe_nos_nove_templates():
    """
    A faixa genérica é criada nos nove templates: sempre por cópia de uma
    seção do próprio template, sempre como última seção do Radar, e sem tocar
    em nada que já existia.
    """
    sys.path.insert(0, str(BASE_DIR / "scripts"))
    import ajustes_templates
    import templates_radar

    config = config_ajustes()
    mapeamento = config_mapeamento()

    ancora = ajustes_templates.ancora_generica(config)
    assert ancora, "a faixa genérica não está declarada"
    nome = config["secao_outras_publicacoes"]["nome"]

    sem_generica = dict(config)
    sem_generica.pop("secao_outras_publicacoes", None)

    for slug, arquivo in mapeamento["templates"].items():
        template = templates_radar.carregar_template(str(TEMPLATES_DIR / arquivo))

        antes, _ = ajustes_templates.aplicar(template.html, slug, sem_generica)
        depois, relatorio = ajustes_templates.aplicar(template.html, slug, config)

        estrutura_antes = templates_radar.analisar(antes)
        estrutura_depois = templates_radar.analisar(depois)

        # A faixa é a última seção do Radar.
        ultima = estrutura_depois.secoes[-1]
        assert ultima.ancora == ancora, f"{slug}: última seção é {ultima.ancora}"
        assert ultima.nome == nome, f"{slug}: faixa criada como {ultima.nome!r}"

        # Nenhuma seção existente mudou de nome, de âncora ou de posição.
        assert [(s.ancora, s.nome) for s in estrutura_depois.secoes[:-1]] == [
            (s.ancora, s.nome) for s in estrutura_antes.secoes
        ], f"{slug}: as seções existentes foram alteradas"

        # Tudo o que vem depois da última seção — avaliação da edição, rodapé
        # e links institucionais — continua byte a byte igual.
        cauda = antes[estrutura_antes.secoes[-1].fim_corpo :]
        assert cauda in depois, f"{slug}: o trecho final do template mudou"

        # A grade do sumário continua com três células por linha.
        celulas = ajustes_templates._celulas_do_sumario(depois, estrutura_depois)
        assert len(celulas) == 3 * len(estrutura_depois.linhas_sumario), (
            f"{slug}: a grade do sumário deixou de ter três células por linha"
        )
        assert f'href="#{ancora}"' in depois, f"{slug}: faixa fora do sumário"

        # E a cópia saiu de uma seção do próprio template.
        copiada_de = relatorio["secao_generica"]["copiada_de"]
        assert copiada_de in {s.ancora for s in estrutura_antes.secoes}, (
            f"{slug}: a faixa foi copiada de {copiada_de}, que não é do template"
        )


def _preparar_templates():
    """Carrega os nove templates com os ajustes aplicados, uma vez só."""
    sys.path.insert(0, str(BASE_DIR / "scripts"))
    import ajustes_templates
    import templates_radar

    config = config_ajustes()
    mapeamento = config_mapeamento()

    preparados = {}
    for slug, arquivo in mapeamento["templates"].items():
        template = templates_radar.carregar_template(str(TEMPLATES_DIR / arquivo))
        html, _ = ajustes_templates.aplicar(template.html, slug, config)
        preparados[slug] = html

    return ajustes_templates, templates_radar, config, preparados


def _linhas_do_sumario(templates_radar, html):
    """
    As linhas da tabela que vêm antes da primeira faixa de fonte.

    Na edição vazia não sobra faixa nenhuma — a primeira seção vira a linha
    da mensagem padrão —, então essa linha também encerra o sumário.
    """
    tags = templates_radar._varrer_tags(html)
    linhas = templates_radar._elementos_de_topo(html, tags, "tr", "table", 0)

    for indice, (inicio, fim) in enumerate(linhas):
        trecho = html[inicio:fim]
        if templates_radar._ancora_de_secao(trecho):
            return linhas[:indice]
        if templates_radar.TEXTO_SEM_NOTICIAS in trecho:
            return linhas[:indice]

    return linhas


def _celulas_do_sumario_por_texto(
    templates_radar, html, linhas, ignorar=(), remover=""
):
    """
    As células da grade do sumário, indexadas pelo texto visível.

    O texto de uma entrada às vezes vem partido em mais de um trecho no HTML
    do Word ("diário oficial da união" com o parêntese em outro estilo), então
    a comparação é feita pelo texto já montado, não por busca de string.

    'ignorar' deixa de fora a célula da data da edição, que muda de conteúdo
    de propósito e fica na mesma faixa do sumário. 'remover' tira a legenda
    "Sem publicações nesta edição" do texto, para a célula continuar sendo
    reconhecida pelo nome da fonte.
    """
    celulas = {}
    for inicio, fim in linhas:
        for a, b in templates_radar._filhos_diretos(html, "td", inicio, fim):
            visivel = templates_radar._texto_visivel(html[a:b])
            if remover:
                visivel = visivel.replace(remover, "").strip()
            if visivel and visivel not in ignorar:
                celulas[visivel] = html[a:b]
    return celulas


def _conferir_sumario(
    templates_radar, slug, html, saida, estrutura, com_noticia, aviso
):
    """
    Confere o sumário da edição contra o do template.

    'com_noticia' são as âncoras que têm notícia nesta edição. As demais
    precisam continuar listadas, sem link, em cinza e com a legenda abaixo
    do nome — e a grade precisa sair com as mesmas linhas e as mesmas
    células do template.
    """
    linhas_antes = _linhas_do_sumario(templates_radar, html)
    linhas_depois = _linhas_do_sumario(templates_radar, saida)

    assert len(linhas_antes) == len(linhas_depois), (
        f"{slug}: o sumário perdeu linhas ({len(linhas_antes)} -> "
        f"{len(linhas_depois)})"
    )

    # A data da edição também vive nessa faixa e muda de propósito.
    datas = {templates_radar._PLACEHOLDER_DATA, "23.09.2026"}
    antes = _celulas_do_sumario_por_texto(
        templates_radar, html, linhas_antes, datas
    )
    depois = _celulas_do_sumario_por_texto(
        templates_radar, saida, linhas_depois, datas, aviso.texto
    )

    assert sorted(antes) == sorted(depois), (
        f"{slug}: o sumário mudou de conteúdo. "
        f"Sumiram: {sorted(set(antes) - set(depois))}"
    )

    def celulas_da_linha(texto_html, linhas):
        return sum(
            len(templates_radar._filhos_diretos(texto_html, "td", a, b))
            for a, b in linhas
        )

    assert celulas_da_linha(html, linhas_antes) == celulas_da_linha(
        saida, linhas_depois
    ), f"{slug}: o sumário perdeu células da grade"

    for secao in estrutura.secoes:
        celula = next(
            (c for c in estrutura.celulas_sumario if c.ancora == secao.ancora),
            None,
        )
        assert celula is not None, f"{slug}: {secao.ancora} não está no sumário"

        fragmento = depois.get(celula.nome)
        assert fragmento is not None, (
            f"{slug}: {celula.nome!r} sumiu da grade do sumário"
        )

        if secao.ancora in com_noticia:
            assert f'href="#{secao.ancora}"' in fragmento, (
                f"{slug}: {secao.ancora} tem notícia e perdeu o link"
            )
            assert aviso.texto not in fragmento, (
                f"{slug}: {secao.ancora} tem notícia e não devia ter a legenda"
            )
            continue

        # Sem notícia: some do corpo, fica no sumário, sem link, em cinza e
        # com a legenda abaixo do nome.
        assert 'href="#' not in fragmento, (
            f"{slug}: {secao.ancora} não tem seção e não pode ter link"
        )
        assert aviso.cor in fragmento, f"{slug}: {celula.nome!r} não saiu em cinza"
        assert aviso.texto in fragmento, (
            f"{slug}: {celula.nome!r} saiu sem a legenda"
        )
        assert f"font-size:{aviso.tamanho}" in fragmento, (
            f"{slug}: a legenda de {celula.nome!r} saiu sem o tamanho menor"
        )

        # A legenda é um parágrafo novo dentro da mesma célula.
        original = html[celula.inicio : celula.fim]
        assert fragmento.count("<p ") == original.count("<p ") + 1, (
            f"{slug}: a legenda de {celula.nome!r} não virou um parágrafo "
            "dentro da célula"
        )

        # E a célula em si não foi tocada: largura, altura, bordas e fundo.
        import re as _re

        abertura_original = _re.match(r"<td\b[^>]*>", original)
        abertura_nova = _re.match(r"<td\b[^>]*>", fragmento)
        assert abertura_original and abertura_nova, f"{slug}: célula sem <td>"
        assert abertura_original.group(0) == abertura_nova.group(0), (
            f"{slug}: a célula de {celula.nome!r} mudou de atributos"
        )


def teste_sumario_lista_todas_as_fontes_do_radar():
    """
    O sumário lista todas as fontes previstas no template, tenham ou não
    notícia. A que tem, com link; a que não tem, em cinza e sem link.

    A grade continua com as mesmas linhas e as mesmas células do template:
    como nenhuma célula é removida, nada desloca e nada muda de largura.
    """
    ajustes_templates, templates_radar, config, preparados = _preparar_templates()

    generica = ajustes_templates.ancora_generica(config)
    aviso = ajustes_templates.aviso_sem_noticia(config)

    for slug, html in preparados.items():
        estrutura = templates_radar.analisar(html)

        # Uma notícia na primeira fonte e outra na faixa genérica, para
        # nenhuma linha do sumário sair e a comparação ser exata.
        primeira = estrutura.secoes[0]
        noticias = {
            primeira.ancora: [
                {"titulo": "Teste", "url": "https://exemplo.invalido/", "resumo": "."}
            ],
            generica: [
                {"titulo": "Outra", "url": "https://exemplo.invalido/2", "resumo": "."}
            ],
        }

        saida = templates_radar.preencher(
            html, estrutura, "23.09.2026", noticias, [generica], aviso
        )

        _conferir_sumario(
            templates_radar,
            slug,
            html,
            saida,
            estrutura,
            {primeira.ancora, generica},
            aviso,
        )


def teste_radar_com_todas_as_fontes_vazias():
    """
    Radar em que nenhuma fonte publicou: o sumário sai inteiro em cinza, com
    a legenda em cada célula, e a grade continua com três células por linha.

    A faixa "Outras publicações" é a única que some, porque não é fonte
    consultada — e por isso nunca recebe a legenda.
    """
    ajustes_templates, templates_radar, config, preparados = _preparar_templates()

    generica = ajustes_templates.ancora_generica(config)
    aviso = ajustes_templates.aviso_sem_noticia(config)
    nome_generica = config["secao_outras_publicacoes"]["nome"]

    for slug, html in preparados.items():
        estrutura = templates_radar.analisar(html)

        # Nenhuma notícia em Radar nenhum.
        saida = templates_radar.preencher(
            html, estrutura, "23.09.2026", {}, [generica], aviso
        )

        assert templates_radar.TEXTO_SEM_NOTICIAS in saida, (
            f"{slug}: a edição vazia perdeu a mensagem padrão"
        )
        assert nome_generica not in saida, (
            f"{slug}: a faixa genérica vazia continuou na edição"
        )

        linhas_antes = _linhas_do_sumario(templates_radar, html)
        linhas_depois = _linhas_do_sumario(templates_radar, saida)

        def contagens(texto_html, linhas):
            return sorted(
                len(templates_radar._filhos_diretos(texto_html, "td", a, b))
                for a, b in linhas
            )

        antes = contagens(html, linhas_antes)
        depois = contagens(saida, linhas_depois)

        # A grade só pode perder a linha inteira que existia apenas para a
        # faixa genérica. Nenhuma outra célula sai, e nenhuma linha muda de
        # tamanho.
        assert depois == antes or sorted(depois + [3]) == antes, (
            f"{slug}: a grade do sumário mudou de forma {antes} -> {depois}"
        )

        datas = {templates_radar._PLACEHOLDER_DATA, "23.09.2026"}
        listadas = _celulas_do_sumario_por_texto(
            templates_radar, saida, linhas_depois, datas, aviso.texto
        )

        for celula in estrutura.celulas_sumario:
            if celula.ancora == generica:
                continue

            fragmento = listadas.get(celula.nome)
            assert fragmento is not None, (
                f"{slug}: o sumário deixou de listar {celula.nome!r}"
            )
            assert f'href="#{celula.ancora}"' not in saida, (
                f"{slug}: {celula.ancora} não tem seção e não pode ter link"
            )
            assert aviso.texto in fragmento, (
                f"{slug}: {celula.nome!r} saiu sem a legenda"
            )

        assert aviso.cor in saida, f"{slug}: o sumário vazio não saiu em cinza"

        # Uma legenda por fonte listada (a genérica não conta).
        fontes = len([c for c in estrutura.celulas_sumario if c.ancora != generica])
        assert saida.count(aviso.texto) == fontes, (
            f"{slug}: esperava {fontes} legendas, saiu "
            f"{saida.count(aviso.texto)}"
        )


def teste_faixa_generica_vazia_sai_do_sumario():
    """
    A faixa "Outras publicações" não é fonte consultada: sem notícia, ela
    sai do sumário em vez de aparecer em cinza.
    """
    ajustes_templates, templates_radar, config, preparados = _preparar_templates()

    generica = ajustes_templates.ancora_generica(config)
    aviso = ajustes_templates.aviso_sem_noticia(config)
    nome = config["secao_outras_publicacoes"]["nome"]

    for slug, html in preparados.items():
        estrutura = templates_radar.analisar(html)
        primeira = estrutura.secoes[0]

        saida = templates_radar.preencher(
            html,
            estrutura,
            "23.09.2026",
            {
                primeira.ancora: [
                    {"titulo": "Teste", "url": "https://exemplo.invalido/", "resumo": "."}
                ]
            },
            [generica],
            aviso,
        )

        assert nome not in saida, f"{slug}: a faixa genérica vazia continuou na edição"
        assert f'href="#{generica}"' not in saida, (
            f"{slug}: a faixa genérica vazia continuou no sumário"
        )

        # A grade não pode encolher por causa disso: quando a faixa dividia a
        # linha com outras fontes, a célula dela fica em branco; quando a
        # linha era só dela, a linha inteira sai.
        linhas_antes = _linhas_do_sumario(templates_radar, html)
        linhas_depois = _linhas_do_sumario(templates_radar, saida)

        def contagens(texto_html, linhas):
            return sorted(
                len(templates_radar._filhos_diretos(texto_html, "td", a, b))
                for a, b in linhas
            )

        antes = contagens(html, linhas_antes)
        depois = contagens(saida, linhas_depois)

        assert depois == antes or sorted(depois + [3]) == antes, (
            f"{slug}: a grade do sumário mudou de forma {antes} -> {depois}"
        )


def teste_espacamento_entre_noticias_vale_em_todas_as_secoes():
    """
    O espaço entre notícias é o declarado na configuração, em todos os
    parágrafos de notícia dos nove templates — inclusive nas seções criadas
    pelos ajustes, que são cópias feitas antes desta troca.
    """
    import re

    _, templates_radar, config, preparados = _preparar_templates()

    valor = config["espacamento_entre_noticias"]
    assert valor, "o espaçamento não está declarado"

    for slug, html in preparados.items():
        estrutura = templates_radar.analisar(html)

        for secao in estrutura.secoes:
            unidades = templates_radar._unidades_de_noticia(html, secao)
            assert unidades, f"{slug}: seção {secao.ancora} sem parágrafo de notícia"

            for inicio, _fim in unidades:
                abertura = re.match(r"<p\b[^>]*>", html[inicio:])
                assert abertura, f"{slug}: parágrafo de notícia sem tag de abertura"
                assert f"margin-bottom:{valor}" in abertura.group(0), (
                    f"{slug}: parágrafo de notícia da seção {secao.ancora} ficou "
                    f"com {abertura.group(0)[:120]!r}"
                )


def teste_o_que_fica_fora_do_email_vai_para_o_resumo_com_o_motivo():
    """Retirado na revisao e sem Radar definido ficam registrados, cada um com o seu motivo."""
    decisoes = payload(
        [
            decisao(
                "CVM orienta sobre a Resolução 244",
                "https://www.gov.br/cvm/noticia-244",
                "CVM | Notícias",
                "rejeitado",
                [],
                status_portal="rejeitado",
                acao_revisao="retirada",
                radares_originais=["mercado-capitais-fundos"],
                motivo="Retirada na revisão.",
            ),
            # Decisao sem "motivo": o gerador deduz pelo status_portal.
            decisao(
                "RESOLUÇÃO CPPI Nº 367",
                "https://www.in.gov.br/dou/resolucao-cppi-367",
                "Destaques do D.O.U.",
                "rejeitado",
                [],
                status_portal="sem_radar",
            ),
        ],
        radares_sem_conteudo_confirmados=list(SLUGS),
    )

    r = executar(boletim_exemplo(), decisoes)

    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    assert r.resumo["total_rejeitados"] == 2
    por_titulo = {x["titulo"]: x for x in r.resumo["fora_do_email"]}
    assert por_titulo["CVM orienta sobre a Resolução 244"]["motivo"] == "Retirada na revisão."
    assert por_titulo["CVM orienta sobre a Resolução 244"]["acao_revisao"] == "retirada"
    assert por_titulo["RESOLUÇÃO CPPI Nº 367"]["motivo"].startswith("Chegou sem Radar definido")
    assert "1 sem Radar definido" in r.saida, r.saida
    for slug, conteudo in r.emails.items():
        assert "CPPI" not in conteudo and "Resolução 244" not in conteudo, slug


def teste_mme_decisoes_nao_misturam_e_geracao_final_preserva_242_e_243():
    """
    Caminho completo offline do MME (API simulada -> coleta -> boletim.json ->
    curadoria simulada -> gerar_boletim_final.py):
    - Consultas 242 e 243 com mesma URL permanecem distintas;
    - A mesma consulta (243 duplicada) nao aparece duplicada;
    - Decisao da 243 sozinha nao casa com a 242;
    - Arquivos finais preservam ambas as consultas com suas edicoes proprias;
    - MME permanece suspenso em fontes.json.
    """
    import datetime
    import coleta_direta
    import gerar_boletim_final as gbf

    # Confirma que MME esta ativo com coleta direta pela API publica (sem Firecrawl).
    fontes = json.loads((BASE_DIR / "fontes.json").read_text(encoding="utf-8"))
    mme_cfg = next(f for f in fontes if f.get("fonte") == "MME | Consultas Públicas")
    assert mme_cfg.get("ativo") is True and not mme_cfg.get("suspenso"), mme_cfg
    assert mme_cfg.get("coleta") == "mme_consultas", mme_cfg

    # 1) API simulada -> coleta_mme_consultas
    portal = coleta_direta.MME_PORTAL
    original_post = coleta_direta._mme_post
    coleta_direta._mme_post = lambda cliente, pagina, tamanho=20: {
        "content": [
            {"id": 243, "titulo": "Flexibilidade operativa do SIN", "dtPublicadoDou": "2026-11-27", "area": "SEE", "status": "Aberta", "dtInicio": "2026-11-27", "dtFim": "2026-12-27"},
            {"id": 242, "titulo": "Revisão do Luz para Todos", "dtPublicadoDou": "2026-11-26", "area": "SEE", "status": "Aberta", "dtInicio": "2026-11-26", "dtFim": "2026-12-26"},
            {"id": 243, "titulo": "Flexibilidade operativa do SIN", "dtPublicadoDou": "2026-11-27", "area": "SEE", "status": "Aberta"},
        ],
        "last": True,
    }
    try:
        coletado = coleta_direta.coleta_mme_consultas(
            None,
            mme_cfg,
            datetime.date(2026, 11, 25),
            datetime.date(2026, 11, 27),
        )
    finally:
        coleta_direta._mme_post = original_post

    pubs = coletado["publicacoes"]
    assert [p["id_consulta_mme"] for p in pubs] == [243, 242], pubs

    # 2) Classificacao simulada (boletim.json)
    itens_mme = [
        {
            "fonte": "MME | Consultas Públicas",
            "categoria": "Energia e Recursos",
            "id_consulta_mme": p["id_consulta_mme"],
            "titulo": p["titulo"],
            "data_publicacao": p["data"],
            "resumo": p["descricao"],
            "motivo_filtragem": "Classificacao simulada.",
            "palavras_chave_detectadas": ["consulta pública"],
            "boletins_confirmados": ["regulatorio-oleo-gas"],
            "boletins_rejeitados": [],
            "url": portal,
            "boletins": ["regulatorio-oleo-gas"],
        }
        for p in pubs
    ]

    # 3) Isolamento: apenas decisao da 243 NAO pode casar com a 242!
    decisao_243_sozinha = [
        {
            "fonte": "MME | Consultas Públicas",
            "titulo": itens_mme[0]["titulo"],
            "url": portal,
            "id_consulta_mme": 243,
            "status": "aprovado",
            "boletins_finais": ["regulatorio-oleo-gas"],
        }
    ]
    aprov_parcial, _, _, sem_dec_parcial, _ = gbf.aplicar_decisoes(itens_mme, decisao_243_sozinha)
    assert [i["id_consulta_mme"] for i in aprov_parcial] == [243]
    assert len(sem_dec_parcial) == 1 and "242" in sem_dec_parcial[0]["titulo"]

    # Deduplicacao preserva 243 e 242, mas elimina 243 repetida.
    dedup = gbf.remover_duplicados([itens_mme[0], dict(itens_mme[0]), itens_mme[1]])
    assert [i["id_consulta_mme"] for i in dedup] == [243, 242]

    # 4) Geracao final completa com ambas aprovadas (e 243 com titulo editado)
    boletim = boletim_exemplo()
    boletim["itens"] = itens_mme
    decisoes = payload(
        [
            {
                "fonte": "MME | Consultas Públicas",
                "titulo": itens_mme[0]["titulo"],
                "titulo_editado": "Consulta Pública MME nº 243 (editada na curadoria)",
                "url": portal,
                "status": "aprovado",
                "boletins_finais": ["regulatorio-oleo-gas"],
            },
            {
                "fonte": "MME | Consultas Públicas",
                "titulo": itens_mme[1]["titulo"],
                "url": portal,
                "status": "aprovado",
                "boletins_finais": ["regulatorio-oleo-gas"],
            },
        ]
    )

    r = executar(boletim, decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    html_reg = r.emails["regulatorio-oleo-gas"]
    assert html_reg.count("Consulta Pública MME nº 243 (editada na curadoria)") == 1, html_reg
    assert html_reg.count("Consulta Pública MME nº 242: Revisão do Luz para Todos") == 1, html_reg
    assert r.resumo["total_aprovados"] == 2, r.resumo


def teste_duas_noticias_distintas_com_mesma_url_sao_preservadas_no_email_final():
    """
    Duas publicacoes distintas que compartilham a mesma URL (ex.: edicao unica
    de newsletter ou pagina coletiva de atos) nao podem colidir na deduplicacao
    final quando aprovadas na curadoria; duplicatas exatas continuam removidas.
    """
    url_comum = "https://tributario.com.br/boletim/edicao-2026-12-02"
    item_a = {
        "fonte": "Tributário.com",
        "categoria": "Tributário",
        "titulo": "CONFAZ regulamenta manutenção de incentivos de ICMS na transição",
        "data_publicacao": "2026-12-02",
        "resumo": "Convênio define cronograma de convalidação.",
        "motivo_filtragem": "Ato normativo tributário.",
        "palavras_chave_detectadas": ["ICMS"],
        "boletins_confirmados": ["direito-tributario"],
        "boletins_rejeitados": [],
        "url": url_comum,
        "boletins": ["direito-tributario"],
    }
    item_b = {
        "fonte": "Tributário.com",
        "categoria": "Tributário",
        "titulo": "Reforma tributária exige revisão imediata de contratos para absorver CBS e IBS",
        "data_publicacao": "2026-12-02",
        "resumo": "Cláusulas de repasse tributário demandam adequação contratual.",
        "motivo_filtragem": "Impacto tributário empresarial.",
        "palavras_chave_detectadas": ["CBS", "IBS"],
        "boletins_confirmados": ["direito-tributario"],
        "boletins_rejeitados": [],
        "url": url_comum,
        "boletins": ["direito-tributario"],
    }

    # Duplicata exata (mesma URL + mesmo titulo) continua sendo eliminada,
    # mas os dois titulos distintos na mesma URL permanecem.
    dedup = gerador_final.remover_duplicados([item_a, dict(item_a), item_b])
    assert [i["titulo"] for i in dedup] == [item_a["titulo"], item_b["titulo"]], dedup

    boletim = boletim_exemplo()
    boletim["itens"] = [item_a, item_b]
    decisoes = payload(
        [
            decisao(
                item_a["titulo"],
                url_comum,
                "Tributário.com",
                "aprovado",
                ["direito-tributario"],
            ),
            decisao(
                item_b["titulo"],
                url_comum,
                "Tributário.com",
                "aprovado",
                ["direito-tributario"],
            ),
        ]
    )

    r = executar(boletim, decisoes)
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    assert r.resumo["total_aprovados"] == 2, r.resumo
    html_trib = r.emails["direito-tributario"]
    assert item_a["titulo"] in html_trib, "primeira noticia com URL compartilhada sumiu"
    assert item_b["titulo"] in html_trib, "segunda noticia com URL compartilhada sumiu"


def teste_colisao_dupla_url_e_titulo_em_atos_distintos_do_dou():
    """
    Reproduz o bloqueio real de 03/12/2026: dois atos distintos da ANM no DOU
    compartilham a URL da pagina 170, enquanto um terceiro ato na pagina 168
    compartilha a mesma fonte e titulo normalizado ('DESPACHO (ANM)').
    localizar_decisao() deve desempatar por url+fonte+titulo sem perder nenhum
    item, e remover_duplicados() deve continuar eliminando duplicata exata
    (mesma URL + mesmo titulo, ex.: RESOLUCAO ANA nº 315 em Destaques e DOU 1).
    """
    url_p168 = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=03/12/2026&jornal=515&pagina=168"
    url_p170 = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=03/12/2026&jornal=515&pagina=170"
    fonte_dou1 = "Diário Oficial da União | Seção 1"

    itens_anm = [
        {
            "fonte": fonte_dou1,
            "categoria": "Diário Oficial da União",
            "titulo": "Despacho (Agência Nacional de Mineração)",
            "data_publicacao": "2026-12-03",
            "resumo": "Relação nº 640/2026",
            "boletins_confirmados": ["regulatorio-oleo-gas"],
            "boletins_rejeitados": [],
            "url": url_p168,
            "boletins": ["regulatorio-oleo-gas"],
        },
        {
            "fonte": fonte_dou1,
            "categoria": "Diário Oficial da União",
            "titulo": "Agência Nacional de Mineração: 2 despachos de mesmo teor",
            "data_publicacao": "2026-12-03",
            "resumo": "Relação nº 642/2026",
            "boletins_confirmados": ["direito-tributario"],
            "boletins_rejeitados": [],
            "url": url_p170,
            "boletins": ["direito-tributario"],
        },
        {
            "fonte": fonte_dou1,
            "categoria": "Diário Oficial da União",
            "titulo": "DESPACHO (Agência Nacional de Mineração)",
            "data_publicacao": "2026-12-03",
            "resumo": "Relação nº 645/2026",
            "boletins_confirmados": ["regulatorio-oleo-gas"],
            "boletins_rejeitados": [],
            "url": url_p170,
            "boletins": ["regulatorio-oleo-gas"],
        },
    ]

    decisoes_lista = [
        {
            "id": "it-8a5fe74f",
            "fonte": fonte_dou1,
            "titulo": "Despacho (Agência Nacional de Mineração)",
            "url": url_p168,
            "status": "aprovado",
            "radares_finais": ["regulatorio-oleo-gas"],
            "boletins": ["regulatorio-oleo-gas"],
        },
        {
            "id": "it-8c5dabde",
            "fonte": fonte_dou1,
            "titulo": "Agência Nacional de Mineração: 2 despachos de mesmo teor",
            "url": url_p170,
            "status": "aprovado",
            "radares_finais": ["direito-tributario"],
            "boletins": ["direito-tributario"],
        },
        {
            "id": "it-8c5dabde-2",
            "fonte": fonte_dou1,
            "titulo": "DESPACHO (Agência Nacional de Mineração)",
            "url": url_p170,
            "status": "aprovado",
            "radares_finais": ["regulatorio-oleo-gas"],
            "boletins": ["regulatorio-oleo-gas"],
        },
    ]

    aprov, manuais, rej, sem_dec, nao_casadas = gerador_final.aplicar_decisoes(itens_anm, decisoes_lista)
    assert len(aprov) == 3 and manuais == 0 and not rej, (len(aprov), manuais, rej)
    assert sem_dec == [] and nao_casadas == [], (sem_dec, nao_casadas)

    boletim = boletim_exemplo()
    boletim["itens"] = itens_anm
    r = executar(boletim, payload(decisoes_lista))
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    assert r.resumo["total_aprovados"] == 3, r.resumo
    assert "Relação nº 642/2026" in r.emails["direito-tributario"]
    assert "Relação nº 640/2026" in r.emails["regulatorio-oleo-gas"]
    assert "Relação nº 645/2026" in r.emails["regulatorio-oleo-gas"]

    # Duplicata exata (mesma URL + mesmo titulo em fontes diferentes) segue eliminada.
    url_ana = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=03/12/2026&jornal=515&pagina=151"
    ana_dest = {"fonte": "Destaques do D.O.U.", "titulo": "RESOLUÇÃO ANA Nº 315", "url": url_ana}
    ana_dou1 = {"fonte": fonte_dou1, "titulo": "RESOLUÇÃO ANA Nº 315", "url": url_ana}
    assert gerador_final.remover_duplicados([ana_dest, ana_dou1]) == [ana_dest]


def teste_formatacao_enxuta_dou_grupos_e_trecho_sem_repeticao():
    """
    Grupos do DOU omitem 'Trecho do ato' e compactam distintivos em lotes
    grandes mantendo todos os links individuais; atos avulsos limitam o
    trecho a 280 chars e removem pontuacao inicial ou repeticao do resumo.
    """
    fonte_dou1 = "Diário Oficial da União | Seção 1"
    itens_teste = [
        {
            "fonte": fonte_dou1,
            "categoria": "Diário Oficial da União",
            "titulo": "Agência Nacional de Transportes Terrestres: 8 decisões na mesma edição",
            "data_publicacao": "2026-12-03",
            "resumo": "8 atos do mesmo órgão e tipo nesta edição. Exemplo: Decisão SUPAS nº 1.",
            "trecho_do_ato": {"texto": "Texto bruto muito longo que não deve aparecer no grupo.", "secao": "1", "pagina": 243},
            "atos_do_grupo": [
                {"numero": str(i), "titulo": f"Decisão {i}", "url": f"https://www.in.gov.br/web/dou/-/dec-{i}", "distintivo": "Distintivo muito longo " * 4}
                for i in range(1, 9)
            ],
            "url": "https://www.in.gov.br/web/dou/-/dec-1",
            "boletins": ["regulatorio-oleo-gas"],
        },
        {
            "fonte": fonte_dou1,
            "categoria": "Diário Oficial da União",
            "titulo": "PORTARIA SERES/MEC Nº 642 (Secretaria de Regulação)",
            "data_publicacao": "2026-12-03",
            "resumo": "Considerando o disposto nos arts. [...]",
            "trecho_do_ato": {"texto": ". 14 e 16 da Lei nº 15.527. " + ("Texto adicional de fundamentação jurídica. " * 12), "secao": "1", "pagina": 130},
            "url": "https://www.in.gov.br/web/dou/-/portaria-642",
            "boletins": ["regulatorio-oleo-gas"],
        },
    ]
    boletim = boletim_exemplo()
    boletim["itens"] = itens_teste
    decisoes = payload([
        decisao(itens_teste[0]["titulo"], itens_teste[0]["url"], fonte_dou1, "aprovado", ["regulatorio-oleo-gas"]),
        decisao(itens_teste[1]["titulo"], itens_teste[1]["url"], fonte_dou1, "aprovado", ["regulatorio-oleo-gas"]),
    ])
    r = executar(boletim, decisoes)
    assert r.codigo == 0, r.saida
    html_reg = r.emails["regulatorio-oleo-gas"]
    assert "Texto bruto muito longo" not in html_reg
    assert "Distintivo muito longo" not in html_reg
    assert "Trecho do ato" not in html_reg
    assert "[...]" not in html_reg
    assert "Portaria nº 642/2026 – SERES/MEC" in html_reg
    assert "Atos: " in html_reg and " · " in html_reg
    for i in range(1, 9):
        assert f"https://www.in.gov.br/web/dou/-/dec-{i}" in html_reg


def teste_preserva_atos_distintos_dou_mesma_url_e_titulo_no_mesmo_radar():
    """
    Reproduz o incidente real de 09/12/2026: duas RETIFICACOES distintas do
    CARF na mesma pagina 104 do DOU, com mesma URL, mesmo titulo e mesma fonte,
    ambas aprovadas para o Radar Tributario, devem chegar juntas ao e-mail final
    enquanto clones exatos e duplicatas Destaques x DOU 1 seguem eliminados.
    """
    url_p104 = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=09/12/2026&jornal=515&pagina=104"
    fonte_dou1 = "Diário Oficial da União | Seção 1"
    dou_meta = {
        "orgao": "Ministério da Fazenda/Conselho Administrativo de Recursos Fiscais",
        "tipo": "Retificação",
        "pagina": 104,
        "edicao": "231",
        "aberto": True,
        "nao_aberto": "",
    }
    carf_1 = {
        "fonte": fonte_dou1,
        "categoria": "Diário Oficial da União",
        "titulo": "RETIFICAÇÃO (Conselho Administrativo de Recursos Fiscais)",
        "data_publicacao": "2026-12-09",
        "resumo": "Na pauta ordinária síncrona presencial ou híbrida de julgamento da 2ª Turma Ordinária da 3ª Câmara da 1ª Seção do CARF, publicada no DOU nº 226 de 02/12/2026, Seção 1, pág. 111.",
        "dou": dict(dou_meta),
        "url": url_p104,
        "boletins": ["direito-tributario"],
    }
    carf_2 = {
        "fonte": fonte_dou1,
        "categoria": "Diário Oficial da União",
        "titulo": "RETIFICAÇÃO (Conselho Administrativo de Recursos Fiscais)",
        "data_publicacao": "2026-12-09",
        "resumo": "Na pauta extraordinária assíncrona de julgamento da 1ª Turma Ordinária da 3ª Câmara da 2ª Seção do CARF, publicada no DOU nº 229 de 07/12/2026, Seção 1, pág. 104.",
        "dou": dict(dou_meta),
        "url": url_p104,
        "boletins": ["direito-tributario"],
    }

    # Mesmo com clone exato, preserva os dois atos distintos e descarta apenas o clone.
    assert gerador_final.remover_duplicados([carf_1, dict(carf_1), carf_2]) == [carf_1, carf_2]

    # Mesmo ato em fontes distintas (Destaques x DOU 1), inclusive com resumo nao vazio, continua deduplicado.
    condraf_url = "http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=09/12/2026&jornal=515&pagina=74"
    condraf_dest = {
        "fonte": "Destaques do D.O.U.",
        "titulo": "Resolução CONDRAF Nº 43",
        "url": condraf_url,
        "resumo": "Revalida a homologação de 5 Territórios Rurais.",
    }
    condraf_dou = {
        "fonte": fonte_dou1,
        "titulo": "Resolução CONDRAF Nº 43",
        "url": condraf_url,
        "resumo": "Revalida a homologação de 5 Territórios Rurais (DOU).",
        "dou": {"orgao": "CONDRAF", "tipo": "Resolução"},
    }
    assert gerador_final.remover_duplicados([condraf_dest, condraf_dou]) == [condraf_dest]

    # End-to-end: decisoes do portal preservam ambos os CARF no e-mail do Radar Tributario.
    h = gerador_final.fnv1a_32(gerador_final.chave_canonica_portal(url_p104, fonte_dou1, carf_1["titulo"]))
    id_base = f"it-{h}"
    decisoes_lista = [
        {
            "id": id_base,
            "fonte": fonte_dou1,
            "titulo": carf_1["titulo"],
            "url": url_p104,
            "status": "aprovado",
            "radares_finais": ["direito-tributario"],
            "boletins": ["direito-tributario"],
        },
        {
            "id": f"{id_base}-2",
            "fonte": fonte_dou1,
            "titulo": carf_2["titulo"],
            "url": url_p104,
            "status": "aprovado",
            "radares_finais": ["direito-tributario"],
            "boletins": ["direito-tributario"],
        },
    ]
    boletim = boletim_exemplo()
    boletim["itens"] = [carf_1, carf_2]
    r = executar(boletim, payload(decisoes_lista))
    assert r.codigo == 0, f"esperava sucesso, saida:\n{r.saida}"
    assert r.resumo["total_aprovados"] == 2, r.resumo
    html_trib = r.emails["direito-tributario"]
    assert "2ª Turma Ordinária da 3ª Câmara da 1ª Seção do CARF" in html_trib
    assert "1ª Turma Ordinária da 3ª Câmara da 2ª Seção do CARF" in html_trib


TESTES = [
    teste_fluxo_completo,
    teste_atos_dou_do_regulatorio_entram_nas_secoes_cade_mec_mdic,
    teste_titulos_do_radar_tributario_preservam_da_em_minuscula,
    teste_edicoes_de_texto,
    teste_item_sem_decisao_bloqueia,
    teste_status_pendente_bloqueia,
    teste_rascunho_bloqueia,
    teste_formato_legado_bloqueia,
    teste_aprovado_sem_radar_bloqueia,
    teste_template_oficial_preservado,
    teste_fonte_sem_noticia_sai_do_corpo_e_fica_cinza_no_sumario,
    teste_radar_vazio_usa_o_template_com_mensagem,
    teste_eml_carrega_as_imagens_do_template,
    teste_estrutura_mime_embute_as_imagens,
    teste_fonte_sem_secao_vai_para_outras_publicacoes,
    teste_sem_faixa_generica_a_geracao_bloqueia,
    teste_radar_escolhido_a_mao_preserva_a_procedencia,
    teste_item_manual_com_fonte_livre_vai_para_outras_publicacoes,
    teste_secao_padrao_manual_continua_tendo_precedencia,
    teste_faixa_outras_publicacoes_existe_nos_nove_templates,
    teste_sumario_lista_todas_as_fontes_do_radar,
    teste_radar_com_todas_as_fontes_vazias,
    teste_faixa_generica_vazia_sai_do_sumario,
    teste_espacamento_entre_noticias_vale_em_todas_as_secoes,
    teste_fonte_nova_publica_na_propria_secao,
    teste_fontes_de_email_chegam_as_secoes_corretas,
    teste_mecanismo_de_alias_continua_disponivel,
    teste_ancora_do_voltar_ao_sumario_existe,
    teste_todas_as_fontes_do_filtro1_tem_destino,
    teste_o_que_fica_fora_do_email_vai_para_o_resumo_com_o_motivo,
    teste_mme_decisoes_nao_misturam_e_geracao_final_preserva_242_e_243,
    teste_duas_noticias_distintas_com_mesma_url_sao_preservadas_no_email_final,
    teste_colisao_dupla_url_e_titulo_em_atos_distintos_do_dou,
    teste_formatacao_enxuta_dou_grupos_e_trecho_sem_repeticao,
    teste_preserva_atos_distintos_dou_mesma_url_e_titulo_no_mesmo_radar,
]


def main():
    falhas = 0

    for teste in TESTES:
        try:
            teste()
        except AssertionError as erro:
            falhas += 1
            print(f"FALHOU  {teste.__name__}: {erro}")
        except Exception as erro:  # pragma: no cover - erro inesperado
            falhas += 1
            print(f"ERRO    {teste.__name__}: {erro!r}")
        else:
            print(f"ok      {teste.__name__}")

    print("-" * 60)
    if falhas:
        print(f"{falhas} de {len(TESTES)} testes falharam.")
        raise SystemExit(1)

    print(f"{len(TESTES)} testes passaram.")


if __name__ == "__main__":
    main()
