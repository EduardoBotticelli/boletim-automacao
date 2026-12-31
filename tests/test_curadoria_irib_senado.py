"""Testes offline das correções de IRIB (links trocados) e Senado (prefixo 'Áudio:').

Não consome rede, Gemini nem Firecrawl e não altera entrada/emails/itens.json.
"""

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))

import coleta_direta as cd  # noqa: E402
import controle_newsletters as cn  # noqa: E402
import gerar_boletim as gb  # noqa: E402


class _ClienteFalso:
    """Cliente HTTP em memória para testes determinísticos."""

    def __init__(self, rotas=None):
        self.rotas = rotas or {}
        self.requisicoes = 0
        self.gets = []

    def baixar(self, url, aceitar=None, extras=None):
        self.requisicoes += 1
        self.gets.append(url)
        entrada = self.rotas(url) if callable(self.rotas) else self.rotas.get(url)
        if entrada is None:
            return {
                "url": url,
                "url_final": url,
                "status": 404,
                "erro": "HTTP 404",
                "tipo": "text/plain",
                "bytes": 0,
                "ms": 0,
                "texto": "",
                "corpo": b"",
                "bloqueio": "",
            }
        if isinstance(entrada, Exception):
            raise entrada
        status, corpo = entrada
        texto = json.dumps(corpo, ensure_ascii=False) if isinstance(corpo, (dict, list)) else str(corpo)
        return {
            "url": url,
            "url_final": url,
            "status": status,
            "erro": f"HTTP {status}" if status != 200 else "",
            "tipo": "application/json" if isinstance(corpo, (dict, list)) else "text/html; charset=utf-8",
            "bytes": len(texto.encode("utf-8")),
            "ms": 1,
            "texto": texto,
            "corpo": texto.encode("utf-8"),
            "bloqueio": "",
        }


def _wp_post(pid, date, slug, title, excerpt="", content=""):
    return {
        "id": pid,
        "date": date,
        "link": f"https://www.irib.org.br/{slug}/",
        "title": {"rendered": title},
        "excerpt": {"rendered": f"<p>{excerpt}</p>" if excerpt else ""},
        "content": {"rendered": f"<p>{content}</p>" if content else ""},
    }


POSTS_WP_JANELA_IRIB = [
    _wp_post(
        165001,
        "2026-12-16T10:00:00",
        "fndi-divulga-nota-de-posicionamento-sobre-projeto-de-lei-n-3-024-2026",
        "FNDI divulga Nota de Posicionamento sobre Projeto de Lei n. 3.024/2026",
        "Fórum Nacional de Desenvolvimento Imobiliário endossa proposta legislativa na Câmara dos Deputados.",
    ),
    _wp_post(
        165002,
        "2026-12-16T11:00:00",
        "provimento-cn-cnj-n-259-2026-ja-esta-em-vigor",
        "Provimento CN-CNJ n. 259/2026 está em vigor",
        "Corregedoria Nacional de Justiça do CNJ expede norma sobre supervisão dos serviços.",
    ),
    _wp_post(
        165010,
        "2026-12-17T12:00:00",
        "ja-acessou-o-irib-lumen-a-plataforma-de-inteligencia-artificial-do-irib",
        "Já acessou o IRIB Lúmen, a plataforma de Inteligência Artificial do IRIB?",
        "IRIB disponibiliza na Área do Associado a plataforma de inteligência artificial IRIB Lúmen.",
    ),
    _wp_post(
        165011,
        "2026-12-17T12:38:21",
        "pmcmv-alcanca-a-marca-de-29-milhoes-de-moradias-contratadas-desde-2023",
        "PMCMV alcança a marca de 2,9 milhões de moradias contratadas desde 2023",
        "Ministério das Cidades informa balanço do Programa Minha Casa, Minha Vida.",
    ),
    _wp_post(
        165012,
        "2026-12-17T13:00:00",
        "pnra-incluiu-quase-300-mil-familias-e-mda-destaca-criacao-do-programa-terra-da-gente",
        "PNRA incluiu quase 300 mil famílias e MDA destaca criação do programa “Terra da Gente”",
        "Desenvolvimento Agrário destaca inclusão de quase 300 mil famílias no Programa Nacional de Reforma Agrária.",
    ),
    _wp_post(
        165013,
        "2026-12-17T14:00:00",
        "central-nacional-de-prevencao-de-fraudes-e-disponibilizada-pelo-cnb-cf",
        "Central Nacional de Prevenção de Fraudes é disponibilizada pelo CNB/CF",
        "Colégio Notarial do Brasil integra novo recurso ao e-Notariado.",
    ),
    _wp_post(
        165014,
        "2026-12-17T15:00:00",
        "a-personalidade-juridica-do-condominio-edilicio-2",
        "A personalidade jurídica do condomínio edilício",
        "Artigo publicado pelo portal Migalhas e escrito por Vander Ferreira de Andrade.",
    ),
    _wp_post(
        165015,
        "2026-12-17T15:30:00",
        "parcelamento-do-solo-area-institucional-desafetacao-imutabilidade-da-destinacao-registro-impossibilidade-legalidade",
        "Parcelamento do solo. Área institucional – desafetação. Imutabilidade da destinação. Registro – impossibilidade. Legalidade.",
        "Conselho da Magistratura do TJSC, processo n. 0103100-58.2025.8.24.0710, comarca de Araranguá.",
    ),
    _wp_post(
        165016,
        "2026-12-17T16:00:00",
        "nota-de-credito-comercial-alienacao-fiduciaria-documento-apartado-registro-possibilidade",
        "Nota de Crédito Comercial. Alienação fiduciária. Documento apartado. Registro – possibilidade.",
        "IRIB Responde analisa registro de Nota de Crédito Comercial conforme artigo 46 da Lei n. 14.195/2021.",
    ),
    _wp_post(
        165050,
        "2026-12-21T10:00:00",
        "v-jornada-de-direito-processual-civil-cjf-prorroga-o-prazo-para-envio-de-propostas-de-enunciados",
        "V Jornada de Direito Processual Civil: CJF prorroga o prazo para envio de propostas de enunciados",
        "Centro de Estudos Judiciários do CJF estende prazo até 19 de janeiro de 2027.",
    ),
    _wp_post(
        165051,
        "2026-12-21T11:00:00",
        "cnr-publica-orientacoes-sobre-inscricao-no-novo-cnpj-dos-cartorios-e-a-emissao-de-certificados-digitais",
        "CNR publica orientações sobre inscrição no novo CNPJ dos Cartórios e a emissão de certificados digitais",
        "Confederação Nacional de Notários e Registradores divulga diretrizes sobre novo CNPJ.",
    ),
    _wp_post(
        165060,
        "2026-12-22T10:26:56",
        "projeto-de-lei-n-3-437-2026-e-aprovado-pela-ccjc-da-camara-dos-deputados",
        "Projeto de Lei n. 3.437/2026 é aprovado pela CCJC da Câmara dos Deputados",
        "CCJC da Câmara aprova proposta da Deputada Laura Carneiro sobre art. 496 do Código Civil.",
    ),
    _wp_post(
        165083,
        "2026-12-23T06:03:12",
        "pl-que-amplia-prazo-para-regularizacao-de-nucleos-urbanos-informais-e-aprovado-na-ccjc",
        "PL que amplia prazo para regularização de núcleos urbanos informais é aprovado na CCJC",
        "Substitutivo ao Projeto de Lei n. 2.586/2021, alterando a Lei n. 13.465/2017.",
    ),
]

POSTS_WP_ANTIGOS_BUSCA = [
    _wp_post(
        161001,
        "2026-09-17T10:22:23",
        "irib-e-uniregistral-firmam-parceria-para-oferecer-descontos-em-diversos-cursos",
        "IRIB e UNIREGISTRAL firmam parceria para oferecer descontos em diversos cursos!",
        "Convênio entre IRIB e UNIREGISTRAL oferece 30% de desconto em cursos livres.",
    ),
    _wp_post(
        163200,
        "2026-11-24T11:00:32",
        "mestrado-e-doutorado-em-direito-na-unisc-inscricoes-abertas",
        "Mestrado e Doutorado em Direito na UNISC: inscrições abertas!",
        "Universidade de Santa Cruz do Sul abre inscrições complementares stricto sensu.",
    ),
]


def _roteador_wp_irib(url):
    p = urlparse(url)
    if p.netloc != "www.irib.org.br" or not p.path.startswith("/wp-json/wp/v2/posts"):
        return (404, "not found")
    qs = parse_qs(p.query)
    if "search" in qs:
        termo = cd.sem_acento(qs["search"][0]).lower()
        achados = []
        for post in POSTS_WP_JANELA_IRIB + POSTS_WP_ANTIGOS_BUSCA:
            alvo = cd.sem_acento(
                f"{post['title']['rendered']} {post['excerpt']['rendered']} {post['link']}"
            ).lower()
            palavras = [w for w in termo.split() if len(w) >= 3]
            if palavras and any(w in alvo for w in palavras):
                achados.append(post)
        return (200, achados)
    return (200, POSTS_WP_JANELA_IRIB)


class TestCuradoriaIRIBESenado(unittest.TestCase):
    def _coletar_email_tmp(self, cli, itens, inicio, fim, contexto_email=None):
        payload = {
            "atualizado_em": f"{fim.isoformat()}T18:00:00-03:00",
            "itens": itens,
        }
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "itens.json"
            caminho.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(cd, "EMAIL_ITEMS_PATH", caminho):
                return cd.coletar(
                    cli,
                    {"fonte": "IRIB", "categoria": "Registros e Cartórios", "url": "", "coleta": "email"},
                    inicio,
                    fim,
                    contexto_email=contexto_email,
                )

    def test_irib_reconcilia_todos_os_exemplos_reais_trocados_apontando_para_a_propria_noticia(self):
        itens_trocados = [
            # 16/12: apontavam para documentário Terra de Gente / matéria anterior
            {
                "fonte": "IRIB",
                "titulo": "FNDI divulga Nota de Posicionamento sobre Projeto de Lei n. 3.024/2026",
                "url": "https://us.list-manage.com/wrong16a?e=dde6556ccf",
                "data": "2026-12-16",
                "descricao": "O Fórum Nacional de Desenvolvimento Imobiliário publicou manifestação endossando a proposta legislativa na Câmara dos Deputados.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Provimento CN-CNJ n. 259/2026 está em vigor",
                "url": "https://us.list-manage.com/wrong16b?e=dde6556ccf",
                "data": "2026-12-16",
                "descricao": "A Corregedoria Nacional de Justiça do Conselho Nacional de Justiça expediu norma sobre supervisão.",
            },
            # 17/12: lote completo com deslocamento -1 (primeiro ia para a home irib.org.br/)
            {
                "fonte": "IRIB",
                "titulo": "IRIB Lúmen é disponibilizado na Área do Associado",
                "url": "https://us.list-manage.com/15T9A6NknHc?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "O Instituto de Registro Imobiliário do Brasil lançou uma plataforma de inteligência artificial.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Balanço do Programa Minha Casa, Minha Vida",
                "url": "https://us.list-manage.com/XJFEyJqN5_w?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "O Ministério das Cidades informou que a iniciativa habitacional atingiu 2,9 milhões de unidades contratadas desde 2023.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Atualização sobre o Programa Nacional de Reforma Agrária",
                "url": "https://us.list-manage.com/14pFQxGs2RF?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "A pasta de Desenvolvimento Agrário declarou que cerca de 300 mil núcleos familiares ingressaram no programa federal.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Central Nacional de Prevenção de Fraudes lançada pelo CNB/CF",
                "url": "https://us.list-manage.com/uioPmZqINv8?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "O Colégio Notarial do Brasil integrou um novo recurso ao e-Notariado.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Parceria entre IRIB e UNIREGISTRAL oferece abatimento em capacitações",
                "url": "https://us.list-manage.com/14_0MbV8Blp?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "As instituições firmaram acordo para conceder abatimento de trinta por cento em capacitações livres.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Inscrições abertas para pós-graduação stricto sensu na UNISC",
                "url": "https://us.list-manage.com/PxdqmIf0410?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "A Universidade de Santa Cruz do Sul abriu inscrições complementares para mestrado e doutorado.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Artigo aborda a personalidade jurídica do condomínio edilício",
                "url": "https://us.list-manage.com/fk7NX4TtHPV?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "Texto publicado pelo portal Migalhas e escrito por Vander Ferreira de Andrade.",
            },
            {
                "fonte": "IRIB",
                "titulo": "TJSC nega registro de desafetação de área institucional de loteamento",
                "url": "https://us.list-manage.com/ubtyOeGTAqp?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "Conselho da Magistratura catarinense, processo n. 0103100-58.2025.8.24.0710 da comarca de Araranguá.",
            },
            {
                "fonte": "IRIB",
                "titulo": "IRIB Responde analisa registro de Nota de Crédito Comercial",
                "url": "https://us.list-manage.com/Yu7X0eSxrjE?e=dde6556ccf",
                "data": "2026-12-17",
                "descricao": "Nota de Crédito Comercial com garantia de alienação fiduciária em instrumento apartado, artigo 46 da Lei n. 14.195/2021.",
            },
            # 21/12, 22/12 e 23/12
            {
                "fonte": "IRIB",
                "titulo": "V Jornada de Direito Processual Civil: CJF prorroga o prazo para envio de propostas de enunciados",
                "url": "https://us.list-manage.com/TMjZXJd13Du?e=dde6556ccf",
                "data": "2026-12-21",
                "descricao": "O Centro de Estudos Judiciários do Conselho da Justiça Federal estendeu até 19 de janeiro de 2027 o prazo.",
            },
            {
                "fonte": "IRIB",
                "titulo": "CNR publica orientações sobre inscrição no novo CNPJ dos Cartórios e a emissão de certificados digitais",
                "url": "https://us.list-manage.com/CLNnXHSPZPq?e=dde6556ccf",
                "data": "2026-12-21",
                "descricao": "A Confederação Nacional de Notários e Registradores divulgou diretrizes para o novo CNPJ das serventias.",
            },
            {
                "fonte": "IRIB",
                "titulo": "Projeto de Lei n. 3.437/2026",
                "url": "https://us.list-manage.com/A1penwG4jSz?e=dde6556ccf",
                "data": "2026-12-22",
                "descricao": "A CCJC da Câmara dos Deputados aprovou a proposta da Deputada Federal Laura Carneiro sobre art. 496 do Código Civil.",
            },
            {
                "fonte": "IRIB",
                "titulo": "PL que amplia prazo para regularização de núcleos urbanos informais é aprovado na CCJC",
                "url": "https://us.list-manage.com/93h3F96lBck?e=dde6556ccf",
                "data": "2026-12-23",
                "descricao": "Substitutivo ao Projeto de Lei número 2.586 de 2021, alterando a Lei número 13.465 de 2017.",
            },
        ]

        esperados = {
            "FNDI divulga Nota de Posicionamento sobre Projeto de Lei n. 3.024/2026": "https://www.irib.org.br/fndi-divulga-nota-de-posicionamento-sobre-projeto-de-lei-n-3-024-2026/",
            "Provimento CN-CNJ n. 259/2026 está em vigor": "https://www.irib.org.br/provimento-cn-cnj-n-259-2026-ja-esta-em-vigor/",
            "IRIB Lúmen é disponibilizado na Área do Associado": "https://www.irib.org.br/ja-acessou-o-irib-lumen-a-plataforma-de-inteligencia-artificial-do-irib/",
            "Balanço do Programa Minha Casa, Minha Vida": "https://www.irib.org.br/pmcmv-alcanca-a-marca-de-29-milhoes-de-moradias-contratadas-desde-2023/",
            "Atualização sobre o Programa Nacional de Reforma Agrária": "https://www.irib.org.br/pnra-incluiu-quase-300-mil-familias-e-mda-destaca-criacao-do-programa-terra-da-gente/",
            "Central Nacional de Prevenção de Fraudes lançada pelo CNB/CF": "https://www.irib.org.br/central-nacional-de-prevencao-de-fraudes-e-disponibilizada-pelo-cnb-cf/",
            "Parceria entre IRIB e UNIREGISTRAL oferece abatimento em capacitações": "https://www.irib.org.br/irib-e-uniregistral-firmam-parceria-para-oferecer-descontos-em-diversos-cursos/",
            "Inscrições abertas para pós-graduação stricto sensu na UNISC": "https://www.irib.org.br/mestrado-e-doutorado-em-direito-na-unisc-inscricoes-abertas/",
            "Artigo aborda a personalidade jurídica do condomínio edilício": "https://www.irib.org.br/a-personalidade-juridica-do-condominio-edilicio-2/",
            "TJSC nega registro de desafetação de área institucional de loteamento": "https://www.irib.org.br/parcelamento-do-solo-area-institucional-desafetacao-imutabilidade-da-destinacao-registro-impossibilidade-legalidade/",
            "IRIB Responde analisa registro de Nota de Crédito Comercial": "https://www.irib.org.br/nota-de-credito-comercial-alienacao-fiduciaria-documento-apartado-registro-possibilidade/",
            "V Jornada de Direito Processual Civil: CJF prorroga o prazo para envio de propostas de enunciados": "https://www.irib.org.br/v-jornada-de-direito-processual-civil-cjf-prorroga-o-prazo-para-envio-de-propostas-de-enunciados/",
            "CNR publica orientações sobre inscrição no novo CNPJ dos Cartórios e a emissão de certificados digitais": "https://www.irib.org.br/cnr-publica-orientacoes-sobre-inscricao-no-novo-cnpj-dos-cartorios-e-a-emissao-de-certificados-digitais/",
            "Projeto de Lei n. 3.437/2026": "https://www.irib.org.br/projeto-de-lei-n-3-437-2026-e-aprovado-pela-ccjc-da-camara-dos-deputados/",
            "PL que amplia prazo para regularização de núcleos urbanos informais é aprovado na CCJC": "https://www.irib.org.br/pl-que-amplia-prazo-para-regularizacao-de-nucleos-urbanos-informais-e-aprovado-na-ccjc/",
        }

        cli = _ClienteFalso(_roteador_wp_irib)
        res = self._coletar_email_tmp(cli, itens_trocados, datetime.date(2026, 12, 16), datetime.date(2026, 12, 23))
        por_titulo = {p["titulo"]: p["url"] for p in res["publicacoes"]}
        self.assertEqual(len(por_titulo), len(esperados))
        for titulo, url_esperada in esperados.items():
            self.assertEqual(por_titulo[titulo], url_esperada, f"URL errada para: {titulo}")
        # UNIREGISTRAL e UNISC (publicadas meses antes) acionaram busca pontual ?search=
        self.assertTrue(any("search=" in u for u in cli.gets))

    def test_irib_parser_html_duas_colunas_botoes_imagem_e_ignora_banner_home(self):
        html_mailchimp = """
        <html><body>
          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><a href="https://mailchi.mp/irib/boletim-6224?e=dde6556ccf">Não consegue visualizar? Veja este e-mail em seu navegador.</a></td>
          </tr></tbody></table>
          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><a href="https://irib.org.br/"><img src="https://mcusercontent.com/logo.png"></a></td>
          </tr></tbody></table>

          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><div><strong>STF prorroga até março suspensão de penalidades previstas na NR-1</strong><br>Decisão cautelar suspende penalidades.</div></td>
          </tr></tbody></table>
          <table class="mcnButtonBlock"><tbody><tr>
            <td class="mcnButtonContent"><a class="mcnButton" href="https://www.irib.org.br/stf-prorroga-ate-marco-suspensao-de-penalidades-previstas-na-nr-1/?utm_source=BE">Saiba mais</a></td>
          </tr></tbody></table>

          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><div><strong>PL que amplia prazo para regularização de núcleos urbanos informais é aprovado na CCJC</strong><br>Substitutivo ao PL 2.586/2021.</div></td>
            <td class="mcnTextContent"><div><strong>A Gazeta: “Cartórios já resolveram mais de 3,7 milhões de casos em espera na Justiça desde 2007”</strong><br>Balanço da desjudicialização.</div></td>
          </tr></tbody></table>
          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><div><a href="https://www.irib.org.br/pl-que-amplia-prazo-para-regularizacao-de-nucleos-urbanos-informais-e-aprovado-na-ccjc/?utm_medium=email"><img src="https://mcusercontent.com/697e57ca.png"></a></div></td>
            <td class="mcnTextContent"><div><a href="https://www.irib.org.br/a-gazeta-cartorios-ja-resolveram-mais-de-37-milhoes-de-casos-em-espera-na-justica-desde-2007/ "><img src="https://mcusercontent.com/697e57ca.png"></a></div></td>
          </tr></tbody></table>

          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><strong>Artigos</strong></td>
          </tr></tbody></table>
          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><div><strong>A (des)necessidade de vênia conjugal no regime da separação obrigatória de bens</strong><br>Artigo publicado no Migalhas.</div></td>
          </tr></tbody></table>
          <table class="mcnButtonBlock"><tbody><tr>
            <td class="mcnButtonContent"><a class="mcnButton" href="https://www.migalhas.com.br/coluna/migalhas-notariais-e-registrais/470992/des-necessidade-de-venia-conjugal-na-separacao-obrigatoria-de-bens?utm_source=BE">Leia a íntegra</a></td>
          </tr></tbody></table>

          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><strong>Jurisprudência</strong></td>
          </tr></tbody></table>
          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><div><strong>TJES – TRIBUNAL DE JUSTIÇA DO ESTADO DO ESPÍRITO SANTO</strong><br>Ementa sobre qualificação registral.</div></td>
          </tr></tbody></table>
          <table class="mcnButtonBlock"><tbody><tr>
            <td class="mcnButtonContent"><a class="mcnButton" href="https://www.irib.org.br/wp-content/uploads/2026/12/TJES.-AC-n.-5001150-12.2023.8.08.0038.pdf">Veja a íntegra</a></td>
          </tr></tbody></table>

          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><strong>IRIB Responde</strong></td>
          </tr></tbody></table>
          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><div><strong>Condomínio de casas geminadas – instituição e especificação</strong><br>Resposta técnica aos associados.</div></td>
          </tr></tbody></table>
          <table class="mcnButtonBlock"><tbody><tr>
            <td class="mcnButtonContent"><a class="mcnButton" href="https://www.irib.org.br/associados/iribresponde/resposta/20612/">Veja a íntegra da pergunta e a resposta</a></td>
          </tr></tbody></table>

          <table class="mcnTextBlock"><tbody><tr>
            <td class="mcnTextContent"><a href="https://www.irib.org.br">www.irib.org.br</a> | <a href="https://irib.us17.list-manage.com/unsubscribe?u=123">Cancelar inscrição</a></td>
          </tr></tbody></table>
        </body></html>
        """
        extraidos = cd.extrair_itens_email_irib(html_mailchimp)
        self.assertEqual(len(extraidos), 6)
        pares = [(x["titulo"], x["url"]) for x in extraidos]
        self.assertEqual(pares, [
            (
                "STF prorroga até março suspensão de penalidades previstas na NR-1",
                "https://www.irib.org.br/stf-prorroga-ate-marco-suspensao-de-penalidades-previstas-na-nr-1/",
            ),
            (
                "PL que amplia prazo para regularização de núcleos urbanos informais é aprovado na CCJC",
                "https://www.irib.org.br/pl-que-amplia-prazo-para-regularizacao-de-nucleos-urbanos-informais-e-aprovado-na-ccjc/",
            ),
            (
                "A Gazeta: “Cartórios já resolveram mais de 3,7 milhões de casos em espera na Justiça desde 2007”",
                "https://www.irib.org.br/a-gazeta-cartorios-ja-resolveram-mais-de-37-milhoes-de-casos-em-espera-na-justica-desde-2007/",
            ),
            (
                "A (des)necessidade de vênia conjugal no regime da separação obrigatória de bens",
                "https://www.migalhas.com.br/coluna/migalhas-notariais-e-registrais/470992/des-necessidade-de-venia-conjugal-na-separacao-obrigatoria-de-bens",
            ),
            (
                "TJES – TRIBUNAL DE JUSTIÇA DO ESTADO DO ESPÍRITO SANTO",
                "https://www.irib.org.br/wp-content/uploads/2026/12/TJES.-AC-n.-5001150-12.2023.8.08.0038.pdf",
            ),
            (
                "Condomínio de casas geminadas – instituição e especificação",
                "https://www.irib.org.br/associados/iribresponde/resposta/20612/",
            ),
        ])

    def test_irib_preserva_historico_apos_reconciliacao_e_fallback_offline_seguro(self):
        item_antigo = {
            "fonte": "IRIB",
            "titulo": "Antigo fora da janela",
            "url": "https://us.list-manage.com/fora?e=dde6556ccf",
            "data": "2026-12-01",
            "descricao": "Não deve acionar HTTP.",
        }
        item_atual = {
            "fonte": "IRIB",
            "titulo": "Projeto de Lei n. 3.437/2026",
            "url": "https://us.list-manage.com/A1penwG4jSz?e=dde6556ccf",
            "data": "2026-12-22",
            "descricao": "A CCJC da Câmara aprovou proposta da Deputada Laura Carneiro sobre art. 496 do Código Civil.",
        }

        # (a) Falha 503 ou timeout não quebra coleta nem perde notícia.
        for falha in ((503, "erro temporário"), TimeoutError("timed out")):
            cli_err = _ClienteFalso(lambda _u, f=falha: f)
            res_err = self._coletar_email_tmp(
                cli_err,
                [item_atual],
                datetime.date(2026, 12, 22),
                datetime.date(2026, 12, 23),
            )
            self.assertEqual(len(res_err["publicacoes"]), 1)
            self.assertEqual(res_err["publicacoes"][0]["url"], item_atual["url"])
            self.assertTrue(res_err["publicacoes"][0]["enviar"])

        # (b) Apenas item fora da janela não dispara HTTP.
        cli_vazio = _ClienteFalso(_roteador_wp_irib)
        res_fora = self._coletar_email_tmp(
            cli_vazio,
            [item_antigo],
            datetime.date(2026, 12, 22),
            datetime.date(2026, 12, 23),
        )
        self.assertEqual(cli_vazio.requisicoes, 0)
        self.assertFalse(res_fora["publicacoes"][0]["enviar"])

        # (c) Item já publicado sob a URL canônica reconciliada é suprimido mesmo se itens.json trouxer list-manage.
        url_canonica = "https://www.irib.org.br/projeto-de-lei-n-3-437-2026-e-aprovado-pela-ccjc-da-camara-dos-deputados/"
        chave = cn.chave_item("IRIB", url_canonica, item_atual["titulo"])
        historico = {
            "versao": 1,
            "itens": {
                chave: {
                    "fonte": "IRIB",
                    "url": url_canonica,
                    "titulo": item_atual["titulo"],
                    "data": "2026-12-22",
                    "estado": "incluida_no_eml",
                    "ultima_edicao": "2026-12-22",
                    "publicada": True,
                    "em_eml": True,
                    "rejeitada": False,
                }
            },
        }
        cli_hist = _ClienteFalso(_roteador_wp_irib)
        res_hist = self._coletar_email_tmp(
            cli_hist,
            [item_atual],
            datetime.date(2026, 12, 21),
            datetime.date(2026, 12, 23),
            contexto_email={"historico": historico},
        )
        pub = res_hist["publicacoes"][0]
        self.assertEqual(pub["url"], url_canonica)
        self.assertTrue(pub["suprimida_ja_publicada"])
        self.assertFalse(pub["enviar"])
        self.assertEqual(pub["estado_historico_anterior"], "incluida_no_eml")
        self.assertEqual(pub["motivo_elegibilidade"], "suprimida_incluida_no_eml")
        self.assertEqual(res_hist["resumo_newsletters"]["janela_normal"], 0)
        self.assertEqual(res_hist["resumo_newsletters"]["suprimidas_ja_publicadas"], 1)

    def test_senado_remove_prefixo_audio_preservando_materias_siglas_e_outras_fontes(self):
        xml_senado = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Senado</title>
          <item>
            <title>Áudio: Direito a acompanhante para pessoas com deficiência em exames vai ao Plenário</title>
            <link>https://www12.senado.leg.br/noticias/audios/2026/12/direito-a-acompanhante-para-pessoas-com-deficiencia-em-exames-vai-ao-plenario</link>
            <pubDate>2026-12-28T13:00:00Z</pubDate>
            <description>Nota da Rádio Senado de 28/12.</description>
          </item>
          <item>
            <title>Áudio: Autorização para tratores circularem em acostamentos vai à sanção</title>
            <link>https://www12.senado.leg.br/noticias/audios/2026/12/autorizacao-para-tratores-circularem-em-acostamentos-vai-a-sancao</link>
            <pubDate>2026-12-28T14:00:00Z</pubDate>
            <description>Nota da Rádio Senado de 28/12.</description>
          </item>
          <item>
            <title>Áudio: CCT analisa projeto de combate à violência digital contra mulheres</title>
            <link>https://www12.senado.leg.br/noticias/audios/2026/12/cct-analisa-projeto-de-combate-a-violencia-digital-contra-mulheres</link>
            <pubDate>2026-12-29T13:00:00Z</pubDate>
            <description>Sigla CCT deve ser preservada.</description>
          </item>
          <item>
            <title>Áudio: Ângela Diniz: 50 anos de um marco na mobilização pelo direito à vida das mulheres</title>
            <link>https://www12.senado.leg.br/noticias/audios/2026/12/angela-diniz-50-anos-de-um-marco-na-mobilizacao-pelo-direito-a-vida-das-mulheres</link>
            <pubDate>2026-12-29T17:52:47Z</pubDate>
            <description>Dois-pontos internos devem ser preservados.</description>
          </item>
          <item>
            <title>Áudio: debate sobre regulação de gás</title>
            <link>https://www12.senado.leg.br/noticias/audios/2026/12/debate-gas</link>
            <pubDate>2026-12-30T11:00:00Z</pubDate>
            <description>Inicial minúscula deve ser capitalizada.</description>
          </item>
          <item>
            <title>Sancionada com vetos lei que regulamenta serviços de streaming no Brasil</title>
            <link>https://www12.senado.leg.br/noticias/materias/2026/12/30/sancionada-com-vetos-lei-que-regulamenta-servicos-de-streaming-no-brasil</link>
            <pubDate>2026-12-30T14:16:06Z</pubDate>
            <description>Matéria escrita da Agência Senado.</description>
          </item>
        </channel></rss>"""

        url_sen = "https://www12.senado.leg.br/noticias/feed/todasnoticias/RSS"
        cli_sen = _ClienteFalso({url_sen: (200, xml_senado)})
        res_sen = cd.coletar(
            cli_sen,
            {"fonte": "Senado Federal | Notícias", "url": url_sen, "coleta": "rss"},
            datetime.date(2026, 12, 28),
            datetime.date(2026, 12, 30),
        )
        por_url = {p["url"]: p["titulo"] for p in res_sen["publicacoes"]}
        self.assertEqual(
            por_url["https://www12.senado.leg.br/noticias/audios/2026/12/direito-a-acompanhante-para-pessoas-com-deficiencia-em-exames-vai-ao-plenario"],
            "Direito a acompanhante para pessoas com deficiência em exames vai ao Plenário",
        )
        self.assertEqual(
            por_url["https://www12.senado.leg.br/noticias/audios/2026/12/autorizacao-para-tratores-circularem-em-acostamentos-vai-a-sancao"],
            "Autorização para tratores circularem em acostamentos vai à sanção",
        )
        self.assertEqual(
            por_url["https://www12.senado.leg.br/noticias/audios/2026/12/cct-analisa-projeto-de-combate-a-violencia-digital-contra-mulheres"],
            "CCT analisa projeto de combate à violência digital contra mulheres",
        )
        self.assertEqual(
            por_url["https://www12.senado.leg.br/noticias/audios/2026/12/angela-diniz-50-anos-de-um-marco-na-mobilizacao-pelo-direito-a-vida-das-mulheres"],
            "Ângela Diniz: 50 anos de um marco na mobilização pelo direito à vida das mulheres",
        )
        self.assertEqual(
            por_url["https://www12.senado.leg.br/noticias/audios/2026/12/debate-gas"],
            "Debate sobre regulação de gás",
        )
        self.assertEqual(
            por_url["https://www12.senado.leg.br/noticias/materias/2026/12/30/sancionada-com-vetos-lei-que-regulamenta-servicos-de-streaming-no-brasil"],
            "Sancionada com vetos lei que regulamenta serviços de streaming no Brasil",
        )

        # Outra fonte (ex.: Câmara) não é alterada pela regra específica de senado.leg.br.
        xml_camara = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Câmara</title>
          <item>
            <title>Áudio: Debate na Câmara sobre transição energética</title>
            <link>https://www.camara.leg.br/noticias/999999-debate</link>
            <pubDate>Wed, 30 Dec 2026 12:00:00 GMT</pubDate>
            <description>Item hipotético de outra fonte.</description>
          </item>
        </channel></rss>"""
        itens_cam = cd.ler_feed_rss(xml_camara, url_base="https://www.camara.leg.br/noticias/rss/ultimas-noticias")
        self.assertEqual(itens_cam[0]["titulo"], "Áudio: Debate na Câmara sobre transição energética")

    def test_invariantes_filtro1_mapa_slugs_e_fontes_json_intactos(self):
        fontes = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
        self.assertEqual(len(fontes), 43)
        por_nome = {f["fonte"]: f for f in fontes}
        self.assertEqual(por_nome["IRIB"]["coleta"], "email")
        self.assertEqual(por_nome["IRIB"]["url"], "")
        self.assertEqual(por_nome["Senado Federal | Notícias"]["coleta"], "rss")
        self.assertEqual(len(gb.MAPA), 46)
        self.assertEqual(gb.MAPA["IRIB"], ["imobiliario-infraestrutura"])
        self.assertEqual(gb.MAPA["Senado Federal | Notícias"], ["regulatorio-oleo-gas"])
        self.assertEqual(len(gb.SLUGS), 9)


if __name__ == "__main__":
    unittest.main()
