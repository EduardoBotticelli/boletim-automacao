"""
Testa a montagem do dossier, a classificacao em lotes e o resgate por
escassez do scripts/gerar_boletim.py.

Nao acessa rede nem usa chave: o cliente do Gemini e falso e o conteudo das
paginas e sintetico. O que estes testes protegem:

- o bloco da busca complementar sobrevive ao limite de caracteres, inclusive
  quando a pagina sozinha ja encheria MAX_CHARS (era o defeito que descartava
  65% do que a busca encontrava);
- um lote que falha nao derruba os outros, e as fontes dele nao somem;
- o resgate por escassez respeita o Filtro 1, o piso e a exclusao
  institucional, e identifica o item para a curadoria;
- a escolha do modelo usa configuração, alias e catálogo sem rede real;
- 429/503 repetem com espera crescente e os logs não incluem mensagens da API;
- a chamada que trava desce para o proximo modelo no tempo-limite, e o que
  nao cabe no prazo da etapa da IA segue pelas regras sem IA;
- a busca complementar e paga uma vez por escopo e cada publicacao entra uma
  vez no dossier, na fonte certa;
- o dossier guardado em disco refaz exatamente o mesmo dossier.

Uso: python scripts/testar_coleta.py
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))


def _stub(nome, **atributos):
    modulo = types.ModuleType(nome)
    for chave, valor in atributos.items():
        setattr(modulo, chave, valor)
    sys.modules[nome] = modulo
    return modulo


# O modulo importa firecrawl e google.genai no topo. Nenhum dos dois e usado
# pelas funcoes testadas aqui, entao entram como stub para o teste rodar sem
# as dependencias de coleta instaladas.
_stub("firecrawl", Firecrawl=object)
_stub("google")
_stub("google.genai", Client=object)
_stub("google.genai.types", GenerateContentConfig=lambda **opcoes: opcoes, HttpOptions=lambda **opcoes: opcoes)
sys.modules["google"].genai = sys.modules["google.genai"]
sys.modules["google.genai"].types = sys.modules["google.genai.types"]

import gerar_boletim as gb  # noqa: E402
import gemini_cascata  # noqa: E402


# ---------------------------------------------------------------------------
# P1 - a busca complementar precisa caber no dossier
# ---------------------------------------------------------------------------


def descobertas_falsas(quantidade):
    return [
        {
            "titulo": f"Publicacao {i}",
            "url": f"https://exemplo.invalido/noticia-{i}",
            "descricao": "Resumo da publicacao " + str(i),
        }
        for i in range(quantidade)
    ]


def teste_busca_sobrevive_em_pagina_grande():
    """
    O caso que o diagnostico encontrou: pagina maior que MAX_CHARS.

    Antes, o bloco da busca era concatenado e cortado fora inteiro. Agora ele
    entra e a pagina ocupa o que sobra.
    """
    bruto = "x" * 80000
    descobertas = descobertas_falsas(30)

    conteudo, chars_busca, truncado = gb.montar_conteudo(bruto, descobertas)

    assert len(conteudo) <= gb.MAX_CHARS, len(conteudo)
    assert chars_busca > 0, "o bloco da busca nao entrou"
    assert truncado, "a pagina era maior que o espaco e deveria constar cortada"

    for item in descobertas:
        assert item["url"] in conteudo, f"{item['url']} ficou de fora do dossier"

    # E a pagina continua presente: a busca nao pode engolir o conteudo.
    assert conteudo.startswith("x" * 1000)


def teste_sem_busca_o_comportamento_nao_muda():
    bruto = "y" * 80000
    conteudo, chars_busca, truncado = gb.montar_conteudo(bruto, [])
    assert conteudo == bruto[: gb.MAX_CHARS]
    assert chars_busca == 0
    assert truncado


def teste_pagina_pequena_cabe_inteira():
    bruto = "z" * 1200
    descobertas = descobertas_falsas(3)
    conteudo, chars_busca, truncado = gb.montar_conteudo(bruto, descobertas)
    assert bruto in conteudo, "a pagina pequena deveria caber inteira"
    assert chars_busca > 0
    assert not truncado


def teste_bloco_da_busca_tem_teto():
    """Busca com muitos resultados nao pode ocupar o dossier inteiro."""
    bruto = "w" * 80000
    descobertas = [
        {
            "titulo": "T" * 400,
            "url": f"https://exemplo.invalido/{i}",
            "descricao": "D" * 800,
        }
        for i in range(60)
    ]
    conteudo, chars_busca, _ = gb.montar_conteudo(bruto, descobertas)

    assert chars_busca <= gb.LIMITE_BUSCA_CHARS, chars_busca
    assert len(conteudo) <= gb.MAX_CHARS
    sobrou_de_pagina = len(conteudo) - chars_busca
    assert sobrou_de_pagina >= gb.MAX_CHARS // 2, (
        f"a pagina ficou com apenas {sobrou_de_pagina} caracteres"
    )


# ---------------------------------------------------------------------------
# P2 - classificacao em lotes
# ---------------------------------------------------------------------------


def dossier_falso(quantidade):
    return [
        {"fonte": f"Fonte {i}", "categoria": "Teste", "url": f"https://exemplo.invalido/{i}", "conteudo": "conteudo"}
        for i in range(quantidade)
    ]


def teste_lotes_cobrem_todas_as_fontes():
    dossier = dossier_falso(14)
    chamadas = []

    def falso_gemini(cliente, prompt, orcamento=None):
        chamadas.append(prompt)
        # Devolve um item por fonte citada no prompt.
        itens = [
            {"fonte": d["fonte"], "titulo": f"Item de {d['fonte']}", "boletins_confirmados": []}
            for d in dossier
            if f'"{d["fonte"]}"' in prompt
        ]
        return {"itens": itens}, MODELOS_TESTE[0], [{"status": "sucesso"}]

    original, gb.gemini = gb.gemini, falso_gemini
    original_intervalo, gb.INTERVALO_LOTES = gb.INTERVALO_LOTES, 0
    try:
        unido, modelos, registro, falharam = gb.classificar(None, "PROMPT", "\nCTX\n", dossier)
    finally:
        gb.gemini = original
        gb.INTERVALO_LOTES = original_intervalo

    esperado = -(-len(dossier) // gb.LOTE_FONTES)
    assert len(chamadas) == esperado, f"{len(chamadas)} chamadas, esperava {esperado}"
    assert len(registro) == esperado
    assert not falharam
    assert len(unido["itens"]) == len(dossier), unido["itens"]
    assert set(modelos) == {MODELOS_TESTE[0]}

    vistos = {i["fonte"] for i in unido["itens"]}
    assert vistos == {d["fonte"] for d in dossier}, "alguma fonte ficou sem classificacao"


def teste_lote_que_falha_nao_derruba_os_outros():
    dossier = dossier_falso(12)

    def falso_gemini(cliente, prompt, orcamento=None):
        if '"Fonte 0"' in prompt:
            return None, "", [{"status": "erro", "erro": "429"}]
        itens = [
            {"fonte": d["fonte"], "titulo": "x", "boletins_confirmados": []}
            for d in dossier
            if f'"{d["fonte"]}"' in prompt
        ]
        return {"itens": itens}, MODELOS_TESTE[1], [{"status": "sucesso"}]

    original, gb.gemini = gb.gemini, falso_gemini
    original_intervalo, gb.INTERVALO_LOTES = gb.INTERVALO_LOTES, 0
    try:
        unido, modelos, registro, falharam = gb.classificar(None, "P", "\nC\n", dossier)
    finally:
        gb.gemini = original
        gb.INTERVALO_LOTES = original_intervalo

    assert unido is not None, "o lote bom deveria ter sobrevivido"
    assert len(falharam) == gb.LOTE_FONTES, falharam
    assert "Fonte 0" in falharam
    assert all(i["fonte"] not in falharam for i in unido["itens"])
    assert len(unido["itens"]) == len(dossier) - gb.LOTE_FONTES


def teste_todos_os_lotes_falhando_devolve_nada():
    def falso_gemini(cliente, prompt, orcamento=None):
        return None, "", [{"status": "erro"}]

    original, gb.gemini = gb.gemini, falso_gemini
    original_intervalo, gb.INTERVALO_LOTES = gb.INTERVALO_LOTES, 0
    try:
        unido, modelos, registro, falharam = gb.classificar(None, "P", "\nC\n", dossier_falso(6))
    finally:
        gb.gemini = original
        gb.INTERVALO_LOTES = original_intervalo

    assert unido is None
    assert len(falharam) == 6
    assert [r["situacao"] for r in registro] == ["falhou"]


# ---------------------------------------------------------------------------
# Resgate por escassez desativado / candidatos recuperaveis para revisao humana
# ---------------------------------------------------------------------------


def item(fonte, titulo, boletins, rejeitados, **extras):
    registro = {
        "fonte": fonte,
        "titulo": titulo,
        "boletins": list(boletins),
        "boletins_rejeitados": [dict(r) for r in rejeitados],
        "motivo_filtragem": "Motivo original.",
    }
    registro.update(extras)
    return registro


def teste_piso_resgate_desativado():
    """Nao deve existir cota minima artificial de 5 noticias por Radar."""
    assert gb.PISO_RESGATE == 0


def teste_resgate_nao_preenche_radar_vazio_nem_parcial():
    """
    Radares com menos de 5 noticias ou vazios permanecem como estao:
    nenhuma noticia e promovida apenas para atingir quantidade.
    """
    itens = [
        item("SENACON | Notícias", "Aprovada 1", ["contencioso-civel"], []),
        item("SENACON | Notícias", "Aprovada 2", ["contencioso-civel"], []),
    ] + [
        item(
            "SENACON | Notícias",
            f"Descartada {i}",
            [],
            [{"boletim": "contencioso-civel", "motivo": "Possivel, mas insuficiente."}],
        )
        for i in range(6)
    ]

    resgates = gb.resgatar_por_escassez(itens, 5)

    assert resgates == []
    # Todos os 8 itens continuam preservados (nenhum descartado foi excluido).
    assert len(itens) == 8
    # Radar parcial permanece com 2 noticias (nao e preenchido ate 5).
    promovidos = [i for i in itens if "contencioso-civel" in i["boletins"]]
    assert len(promovidos) == 2
    # Radar vazio (ex.: ambiental-esg) permanece com 0 noticias.
    assert [i for i in itens if "ambiental-esg" in i["boletins"]] == []


def teste_resgate_preserva_candidatos_descartados_para_revisao_humana():
    """
    Candidatos legitimos descartados pela IA nao sao excluidos, mantem
    boletins_rejeitados e motivo_filtragem intactos, e ficam marcados em
    candidatos_revisao para recuperacao humana.
    """
    itens = [
        item(
            "SENACON | Notícias",
            "Decisao relevante sobre recall",
            [],
            [{"boletim": "contencioso-civel", "motivo": "Possivel, mas insuficiente."}],
            url="https://www.gov.br/mj/pt-br/senacon/recall",
        )
    ]

    resgates = gb.resgatar_por_escassez(itens, 5)
    candidatos = gb.identificar_candidatos_revisao(itens)

    assert resgates == []
    assert len(itens) == 1
    registro = itens[0]
    assert registro["boletins"] == []
    assert registro["boletins_rejeitados"] == [
        {"boletim": "contencioso-civel", "motivo": "Possivel, mas insuficiente."}
    ]
    assert registro["motivo_filtragem"] == "Motivo original."
    assert "resgates" not in registro
    assert registro["candidatos_revisao"] == [
        {
            "boletim": "contencioso-civel",
            "nome_radar": gb.NOMES["contencioso-civel"],
            "motivo_da_recusa": "Possivel, mas insuficiente.",
        }
    ]
    assert candidatos == [
        {
            "boletim": "contencioso-civel",
            "fonte": "SENACON | Notícias",
            "titulo": "Decisao relevante sobre recall",
            "url": "https://www.gov.br/mj/pt-br/senacon/recall",
            "motivo_da_recusa": "Possivel, mas insuficiente.",
        }
    ]


def teste_candidatos_revisao_respeitam_filtro_1():
    """
    A matriz continua mandando: fonte nao mapeada para o Radar nao vira
    candidato recuperavel para aquele Radar.
    """
    itens = [
        item(
            "INPI | Notícias",  # so alimenta propriedade-intelectual
            "Publicacao do INPI",
            ["propriedade-intelectual"],
            [{"boletim": "contencioso-civel", "motivo": "Possivel, mas insuficiente."}],
        )
    ]

    candidatos = gb.identificar_candidatos_revisao(itens)

    assert candidatos == []
    assert "candidatos_revisao" not in itens[0]
    assert itens[0]["boletins"] == ["propriedade-intelectual"]


def teste_candidatos_revisao_ignoram_recusa_do_filtro_1():
    """Recusa escrita pelo Filtro 1 nao e opiniao da IA: nao vira candidato."""
    itens = [
        item(
            "SENACON | Notícias",
            "Publicacao",
            [],
            [{"boletim": "contencioso-civel", "motivo": "Filtro 1: fonte 'x' não está mapeada"}],
        )
    ]
    assert gb.identificar_candidatos_revisao(itens) == []
    assert "candidatos_revisao" not in itens[0]
    assert len(itens) == 1


def teste_candidatos_revisao_ignoram_exclusao_institucional():
    """
    Item com exclusao institucional continua preservado na lista, mas nao
    e sinalizado como candidato recuperavel nem promovido.
    """
    itens = [
        item(
            "SENACON | Notícias",
            "Aviso de pauta",
            [],
            [{"boletim": "contencioso-civel", "motivo": "Possivel, mas insuficiente."}],
            exclusao_editorial_automatica="Comunicação institucional.",
        )
    ]
    assert gb.resgatar_por_escassez(itens, 5) == []
    assert gb.identificar_candidatos_revisao(itens) == []
    assert len(itens) == 1
    assert itens[0]["boletins"] == []
    assert "candidatos_revisao" not in itens[0]


def teste_candidatos_revisao_mantem_ordem_dos_slugs_e_nao_altera_selecao():
    """
    Multiplos Radares recuperaveis seguem a ordem de SLUGS e a selecao dos
    demais itens permanece inalterada.
    """
    itens = [
        item(
            "Planalto | Resenha Diaria",
            "Medida provisoria abrangente",
            ["regulatorio-oleo-gas"],
            [
                {"boletim": "contencioso-civel", "motivo": "Impacto indireto."},
                {"boletim": "direito-tributario", "motivo": "Impacto tributario secundario."},
                {"boletim": "regulatorio-oleo-gas", "motivo": "Duplicado ja selecionado."},
            ],
        )
    ]
    gb.resgatar_por_escassez(itens, 5)
    assert itens[0]["boletins"] == ["regulatorio-oleo-gas"]
    slugs_candidatos = [c["boletim"] for c in itens[0]["candidatos_revisao"]]
    assert slugs_candidatos == ["direito-tributario", "contencioso-civel"]
    assert slugs_candidatos == [s for s in gb.SLUGS if s in slugs_candidatos]


def teste_auditoria_html_exibe_candidato_recuperavel():
    """Itens sem classificacao na auditoria mostram os Radares recuperaveis."""
    import gerar_auditoria_html

    boletim = {
        "data_execucao": "2026-04-14",
        "janela_aplicada": {"inicio": "2026-04-13", "fim": "2026-04-14"},
        "itens": [
            {
                "fonte": "SENACON | Notícias",
                "titulo": "Nota tecnica descartada pela IA",
                "boletins": [],
                "candidatos_revisao": [
                    {
                        "boletim": "contencioso-civel",
                        "nome_radar": gb.NOMES["contencioso-civel"],
                        "motivo_da_recusa": "Possivel, mas insuficiente.",
                    }
                ],
            }
        ],
        "boletins_config": {"boletins_disponiveis": gb.SLUGS, "nomes_radares": gb.NOMES},
        "auditoria": {},
    }
    html = gerar_auditoria_html.renderizar_auditoria(boletim, {})
    assert "Candidato recuperável" in html
    assert "Nota tecnica descartada pela IA" in html
    assert gb.NOMES["contencioso-civel"] in html


# ---------------------------------------------------------------------------
# Cascata do Gemini: cada erro com a sua resposta
# ---------------------------------------------------------------------------


class ErroFalso(Exception):
    """Imita os erros do google-genai, que trazem o codigo HTTP em .code."""

    def __init__(self, codigo, mensagem):
        super().__init__(f"{codigo} {mensagem}")
        self.code = codigo


MODELOS_TESTE = (
    "gemini-10.0-flash",
    "gemini-9.0-flash",
    "gemini-8.0-flash",
    "gemini-7.0-flash",
    "gemini-6.0-flash",
)


class ClienteFalso:
    """Cada modelo devolve, na ordem, o que o roteiro manda; o ultimo passo se repete."""

    def __init__(self, roteiro, catalogo=None, versoes_resposta=None):
        self.roteiro = {modelo: list(passos) for modelo, passos in roteiro.items()}
        self.chamadas = []
        self.models = self
        self.catalogo = catalogo if catalogo is not None else MODELOS_TESTE
        self.consultas_catalogo = 0
        self.versoes_resposta = versoes_resposta or {}

    def list(self):
        self.consultas_catalogo += 1
        return [
            types.SimpleNamespace(name=f"models/{item}", supported_actions=["generateContent"])
            if isinstance(item, str)
            else types.SimpleNamespace(**item)
            for item in self.catalogo
        ]

    def generate_content(self, model, contents, config):
        self.chamadas.append(model)
        passos = self.roteiro.get(model) or [ErroFalso(503, "UNAVAILABLE")]
        passo = passos.pop(0) if len(passos) > 1 else passos[0]
        if isinstance(passo, Exception):
            raise passo
        if isinstance(passo, types.SimpleNamespace):
            return passo
        return types.SimpleNamespace(
            text=json.dumps(passo),
            model_version=self.versoes_resposta.get(model),
        )


def com_esperas_registradas(funcao):
    esperas = []
    original, gb.time.sleep = gb.time.sleep, esperas.append
    try:
        return funcao(), esperas
    finally:
        gb.time.sleep = original


def teste_503_espera_e_repete_no_mesmo_modelo():
    primeiro = MODELOS_TESTE[0]
    cliente = ClienteFalso({primeiro: [ErroFalso(503, "UNAVAILABLE"), {"itens": []}]})
    orcamento = {"espera": 0}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", orcamento))

    assert modelo == primeiro, f"desceu para {modelo}"
    assert esperas == [gb.ESPERAS_SOBRECARGA[0]], esperas
    assert orcamento["espera"] == gb.ESPERAS_SOBRECARGA[0], orcamento
    assert orcamento["modelo_que_respondeu"] == primeiro, orcamento
    assert [t.get("tipo_erro") for t in logs if t["status"] == "erro"] == ["sobrecarga"]


def teste_503_persistente_desce_so_depois_das_esperas():
    primeiro, segundo = MODELOS_TESTE[0], MODELOS_TESTE[1]
    cliente = ClienteFalso({primeiro: [ErroFalso(503, "UNAVAILABLE")], segundo: [{"itens": []}]})

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", {"espera": 0}))

    assert modelo == segundo
    assert esperas == list(gb.ESPERAS_SOBRECARGA), esperas
    assert cliente.chamadas.count(primeiro) == len(gb.ESPERAS_SOBRECARGA) + 1


def teste_429_retrocede_com_espera_e_sucesso_no_mesmo_modelo():
    primeiro = MODELOS_TESTE[0]
    cliente = ClienteFalso({primeiro: [ErroFalso(429, "RESOURCE_EXHAUSTED"), {"itens": []}]})

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", {"espera": 0}))

    assert modelo == primeiro
    assert esperas == [gb.ESPERAS_SOBRECARGA[0]], esperas
    assert cliente.chamadas == [primeiro, primeiro]
    assert logs[0]["tipo_erro"] == "cota"
    assert "modelo" not in logs[0] and "erro" not in logs[0], logs[0]


def teste_teto_de_espera_faz_a_cascata_descer_sem_esperar():
    primeiro, segundo = MODELOS_TESTE[0], MODELOS_TESTE[1]
    cliente = ClienteFalso({
        primeiro: [ErroFalso(503, "UNAVAILABLE")],
        segundo: [{"itens": []}],
    })
    orcamento = {"espera": gb.TETO_ESPERA_SOBRECARGA - 10}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", orcamento))

    assert modelo == segundo
    assert esperas == [], "a espera crescente excederia o teto compartilhado"
    assert orcamento["espera"] == gb.TETO_ESPERA_SOBRECARGA - 10


def teste_teto_esgotado_nao_espera_em_modelo_nenhum():
    primeiro, segundo, terceiro = MODELOS_TESTE[:3]
    cliente = ClienteFalso({
        primeiro: [ErroFalso(503, "UNAVAILABLE")],
        segundo: [ErroFalso(503, "UNAVAILABLE")],
        terceiro: [{"itens": []}],
    })
    orcamento = {"espera": gb.TETO_ESPERA_SOBRECARGA}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", orcamento))

    assert modelo == terceiro, modelo
    assert esperas == [], esperas
    assert cliente.chamadas == [primeiro, segundo, terceiro], cliente.chamadas


def teste_lotes_seguintes_vao_direto_ao_modelo_que_respondeu():
    """
    Apos um modelo responder, os lotes seguintes priorizam diretamente esse
    modelo funcional, pulam os modelos ja marcados como indisponiveis e o
    primeiro lote preserva reserva de orcamento para os lotes seguintes.
    """
    primeiro, segundo, terceiro = MODELOS_TESTE[:3]
    cliente = ClienteFalso({primeiro: [ErroFalso(503, "UNAVAILABLE")], segundo: [ErroFalso(503, "UNAVAILABLE")], terceiro: [{"itens": []}]})
    dossier = dossier_falso(14)
    saida = io.StringIO()

    with contextlib.redirect_stdout(saida):
        (unido, modelos, registro, falharam), esperas = com_esperas_registradas(lambda: gb.classificar(cliente, "P", "\nC\n", dossier))

    assert modelos == [terceiro] * 3 and falharam == [], (modelos, falharam)
    # Com 3 lotes e teto global de 180 s, o Lote 1 tem cota de 60 s (15+30 no
    # primeiro e 15 no segundo), preservando 120 s para os Lotes 2 e 3;
    # Lotes 2 e 3 vao direto ao terceiro sem desperdiçar chamadas no primeiro/segundo.
    assert cliente.chamadas == [primeiro] * 3 + [segundo] * 2 + [terceiro, terceiro, terceiro], cliente.chamadas
    assert esperas == [15, 30, 15, gb.INTERVALO_LOTES, gb.INTERVALO_LOTES], esperas
    assert [r["espera_por_sobrecarga_s"] for r in registro] == [60, 0, 0], registro
    assert "nova tentativa" in saida.getvalue(), saida.getvalue()


def teste_primeiro_modelo_que_volta_desfaz_a_fixacao():
    """
    O modelo funcional fixado e tentado primeiro; se ele falhar, a cascata
    avanca para o proximo modelo do catalogo e atualiza o modelo fixado.
    """
    proximo, fixado = MODELOS_TESTE[3], MODELOS_TESTE[2]
    cliente = ClienteFalso({fixado: [ErroFalso(503, "UNAVAILABLE")], proximo: [{"itens": []}]})
    orcamento = {"espera": 0, "modelo_que_respondeu": fixado}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", orcamento))

    assert modelo == proximo
    assert cliente.chamadas == [fixado] * 4 + [proximo], cliente.chamadas
    assert orcamento["modelo_que_respondeu"] == proximo
    assert fixado in orcamento["modelos_indisponiveis"]


def teste_modelo_fixado_que_falha_desce_e_tenta_por_ultimo_os_que_pulou():
    m = MODELOS_TESTE
    cota = ErroFalso(429, "RESOURCE_EXHAUSTED")
    cliente = ClienteFalso({m[0]: [ErroFalso(503, "UNAVAILABLE")], m[2]: [cota], m[3]: [cota], m[4]: [cota], m[1]: [{"itens": []}]})
    orcamento = {"espera": 0, "modelo_que_respondeu": m[2]}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", orcamento))

    assert cliente.chamadas == [m[2]] * 4 + [m[3]] * 4 + [m[4], m[0], m[1]], cliente.chamadas
    assert esperas == list(gb.ESPERAS_SOBRECARGA) * 2, esperas
    assert modelo == m[1] and orcamento["modelo_que_respondeu"] == m[1], orcamento


def teste_resposta_invalida_repete_uma_vez_e_desce():
    primeiro, segundo = MODELOS_TESTE[0], MODELOS_TESTE[1]
    cliente = ClienteFalso({primeiro: [{"sem": "itens"}], segundo: [{"itens": [{"titulo": "x"}]}]})

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", {"espera": 0}))

    assert modelo == segundo and dados["itens"] == [{"titulo": "x"}]
    assert esperas == [10], esperas
    assert [t["tipo_erro"] for t in logs if t["status"] == "erro"] == ["outro", "outro"]


def teste_modelo_de_variavel_e_prioritario_sem_consultar_catalogo():
    modelo = MODELOS_TESTE[1]
    cliente = ClienteFalso({modelo: [{"itens": []}]})
    anterior = os.environ.get("GEMINI_MODEL")
    os.environ["GEMINI_MODEL"] = modelo
    try:
        (dados, usado, logs), _ = com_esperas_registradas(
            lambda: gb.gemini(cliente, "P", {"espera": 0})
        )
    finally:
        if anterior is None:
            os.environ.pop("GEMINI_MODEL", None)
        else:
            os.environ["GEMINI_MODEL"] = anterior

    assert usado == modelo and dados == {"itens": []}
    assert cliente.chamadas == [modelo] and cliente.consultas_catalogo == 0
    assert logs[0]["modelo"] == modelo


def teste_alias_funciona_sem_consultar_catalogo():
    cliente = ClienteFalso({MODELOS_TESTE[0]: [{"itens": []}]})
    anterior = os.environ.pop("GEMINI_MODEL", None)
    try:
        (dados, usado, _), _ = com_esperas_registradas(
            lambda: gb.gemini(cliente, "P", {"espera": 0})
        )
    finally:
        if anterior is not None:
            os.environ["GEMINI_MODEL"] = anterior

    assert usado == MODELOS_TESTE[0] and dados == {"itens": []}
    assert cliente.chamadas == [MODELOS_TESTE[0]]
    assert "gemini-flash-latest" not in cliente.chamadas
    assert cliente.consultas_catalogo == 1


def teste_alias_indisponivel_escolhe_flash_estavel_mais_recente():
    cliente = ClienteFalso(
        {"gemini-flash-latest": [ErroFalso(404, "NOT_FOUND")], MODELOS_TESTE[1]: [{"itens": []}]},
        catalogo=[
            MODELOS_TESTE[3],
            MODELOS_TESTE[1],
            "gemini-10.0-flash-preview",
            "gemini-12.0-flash-lite",
            "gemini-11.0-flash-image",
            "gemini-13.0-pro",
        ],
    )
    anterior = os.environ.get("GEMINI_MODEL")
    os.environ["GEMINI_MODEL"] = "gemini-flash-latest"
    try:
        (dados, usado, logs), esperas = com_esperas_registradas(
            lambda: gb.gemini(cliente, "P", {"espera": 0})
        )
    finally:
        if anterior is None:
            os.environ.pop("GEMINI_MODEL", None)
        else:
            os.environ["GEMINI_MODEL"] = anterior

    assert dados == {"itens": []} and usado == MODELOS_TESTE[1]
    assert cliente.chamadas == ["gemini-flash-latest", MODELOS_TESTE[1]]
    assert cliente.consultas_catalogo == 1
    assert esperas == [], f"modelo inexistente deve avançar sem espera: {esperas}"
    assert logs[0]["tipo_erro"] == "inexistente" and logs[0]["http_code"] == 404
    assert all("modelo" not in item for item in logs if item["status"] == "erro")


def teste_nome_canonico_retornado_pela_api_e_o_registrado():
    alias = MODELOS_TESTE[0]
    real = MODELOS_TESTE[1]
    cliente = ClienteFalso(
        {alias: [{"itens": []}]},
        versoes_resposta={alias: f"models/{real}"},
    )
    anterior = os.environ.pop("GEMINI_MODEL", None)
    try:
        (_, usado, logs), _ = com_esperas_registradas(
            lambda: gb.gemini(cliente, "P", {"espera": 0})
        )
    finally:
        if anterior is not None:
            os.environ["GEMINI_MODEL"] = anterior

    assert usado == real and logs[0]["modelo"] == real


def teste_catalogo_sem_modelo_compativel_tem_erro_claro():
    cliente = ClienteFalso(
        {MODELOS_TESTE[0]: [ErroFalso(404, "NOT_FOUND")]},
        catalogo=[
            "gemini-10.0-flash-preview",
            "gemini-11.0-flash-audio",
            "gemini-13.0-pro",
        ],
    )
    anterior = os.environ.pop("GEMINI_MODEL", None)
    try:
        try:
            gemini_cascata.generate_with_fallback(
                cliente,
                "P",
                {},
                lambda response: response.text,
            )
        except gemini_cascata.NoAvailableGeminiModel as error:
            assert "Nenhum modelo Flash estável disponível" in str(error)
        else:
            raise AssertionError("deveria informar que nenhum modelo está disponível")
    finally:
        if anterior is not None:
            os.environ["GEMINI_MODEL"] = anterior


def teste_resumo_da_cascata_aponta_a_queda():
    lotes = [
        {"lote": 1, "fontes": ["A"], "modelo": MODELOS_TESTE[0], "espera_por_sobrecarga_s": 90},
        {"lote": 2, "fontes": ["B"], "modelo": MODELOS_TESTE[3], "espera_por_sobrecarga_s": 210},
        {"lote": 3, "fontes": ["C"], "modelo": "", "espera_por_sobrecarga_s": 0},
    ]
    resumo = gb.resumo_cascata(lotes)
    assert resumo["modelos_utilizados"] == [MODELOS_TESTE[0], MODELOS_TESTE[3]]
    assert resumo["lotes_sem_modelo"] == 1
    assert resumo["espera_por_sobrecarga_s"] == 300
    assert "1 lote(s) sem modelo" in resumo["aviso"]
    assert resumo["lotes"][2]["modelo"] == "falhou"
    assert gb.resumo_cascata(lotes[:1])["aviso"] == ""


# ---------------------------------------------------------------------------
# Busca complementar: uma por escopo, repartida entre as fontes
# ---------------------------------------------------------------------------

ANP = "https://www.gov.br/anp/pt-br"
# Coletadas pelo Firecrawl ("coleta" ausente) e com "busca": true, que e o que
# faz a busca complementar rodar.
FONTES_ANP = [
    {"fonte": "ANP | Notícias", "categoria": "Energia", "url": f"{ANP}/canais_atendimento/imprensa/noticias-comunicados", "pagina_inteira": True, "busca": True},
    {"fonte": "ANP | Consultas e Audiências Públicas", "categoria": "Energia", "url": f"{ANP}/assuntos/consultas-e-audiencias-publicas/consulta-audiencia-publica", "busca": True},
    {"fonte": "ANP | Consultas Prévias", "categoria": "Energia", "url": f"{ANP}/assuntos/consultas-e-audiencias-publicas/consulta-previa", "busca": True},
    {"fonte": "ANP | Pautas e Atas", "categoria": "Energia", "url": f"{ANP}/composicao/diretoria-colegiada/pautas", "busca": True},
]
ANEEL = {"fonte": "ANEEL | Últimas Notícias", "categoria": "Energia", "url": "https://www.gov.br/aneel/pt-br/assuntos/noticias"}
ACHADOS_ANP = [
    (f"{ANP}/canais_atendimento/imprensa/noticias-comunicados/anp-publica-painel", "ANP publica painel", "d1"),
    (f"{ANP}/assuntos/consultas-e-audiencias-publicas/consulta-audiencia-publica/2026/cp-12", "Consulta publica 12", "d2"),
    (f"{ANP}/assuntos/consultas-e-audiencias-publicas/consulta-previa/cp-3", "Consulta previa 3", "d3"),
    (f"{ANP}/assuntos/precos/boletim-semanal", "Boletim semanal de precos", "d4"),
    (f"{ANP}/assuntos/consultas-e-audiencias-publicas/consulta-audiencia-publica", "A propria listagem", "d5"),
]


class FirecrawlFalso:
    def __init__(self, paginas, achados):
        self.paginas, self.achados = paginas, achados
        self.coletas, self.buscas = [], []

    def scrape(self, url, formats=None, only_main_content=True):
        self.coletas.append(url)
        pagina = self.paginas[url]
        if isinstance(pagina, Exception):
            raise pagina
        return types.SimpleNamespace(markdown=pagina)

    def search(self, consulta, limit=10):
        self.buscas.append(consulta)
        alvo = consulta.split()[0][len("site:"):]
        return types.SimpleNamespace(web=[
            types.SimpleNamespace(url=u, title=t, description=d) for u, t, d in self.achados.get(alvo, [])
        ])


def paginas_padrao(**trocas):
    paginas = {f["url"]: "listagem " * 5000 for f in FONTES_ANP}  # 45 mil: pede busca
    paginas[ANEEL["url"]] = "noticia " * 1500  # 12 mil: nao pede
    paginas.update(trocas)
    return paginas


def coletar_falso(paginas, achados=None):
    import datetime

    fc = FirecrawlFalso(paginas, {"www.gov.br/anp/pt-br": ACHADOS_ANP} if achados is None else achados)
    dia = datetime.date(2026, 9, 29)
    material, buscas = gb.coletar(fc, FONTES_ANP + [ANEEL], dia, dia, pausa=0)
    return fc, material, buscas


def teste_busca_e_paga_uma_vez_por_escopo():
    fc, material, buscas = coletar_falso(paginas_padrao())

    assert len(fc.buscas) == 1, fc.buscas
    assert fc.buscas[0].startswith("site:www.gov.br/anp/pt-br ")
    assert len(buscas) == 1 and buscas[0]["resultados"] == 4, buscas
    assert gb.creditos_estimados(material, buscas)["total"] == 5 + gb.CREDITOS_POR_BUSCA


def teste_resultado_da_busca_vai_para_a_fonte_mais_especifica():
    fc, material, buscas = coletar_falso(paginas_padrao())
    por_fonte = {m["fonte"]: [d["titulo"] for d in m["descobertas"]] for m in material}

    assert por_fonte["ANP | Notícias"] == ["ANP publica painel", "Boletim semanal de precos"], por_fonte
    assert por_fonte["ANP | Consultas e Audiências Públicas"] == ["Consulta publica 12"]
    assert por_fonte["ANP | Consultas Prévias"] == ["Consulta previa 3"]
    assert por_fonte["ANP | Pautas e Atas"] == []
    assert por_fonte["ANEEL | Últimas Notícias"] == []


def teste_cada_publicacao_entra_uma_vez_no_dossier():
    fc, material, buscas = coletar_falso(paginas_padrao())
    dossier, processadas = gb.montar_dossier(material)

    for url, titulo, _ in ACHADOS_ANP[:4]:
        vezes = sum(entrada["conteudo"].count(f"URL: {url}\n") for entrada in dossier)
        assert vezes == 1, f"{titulo} aparece {vezes} vez(es) no dossier"
    propria = ACHADOS_ANP[4][0]
    assert all(f"URL: {propria}\n" not in entrada["conteudo"] for entrada in dossier), "a propria listagem entrou"

    consultas = next(p for p in processadas if p["fonte"] == "ANP | Consultas e Audiências Públicas")
    assert consultas["busca_complementar_executada"] and consultas["escopo_busca"] == "www.gov.br/anp/pt-br"
    assert "ANP | Notícias" in consultas["busca_compartilhada_com"]


def teste_busca_nao_vai_para_pagina_com_erro():
    trocas = {FONTES_ANP[0]["url"]: "Conteúdo restrito " * 400}
    fc, material, buscas = coletar_falso(paginas_padrao(**trocas))
    por_fonte = {m["fonte"]: m for m in material}

    assert por_fonte["ANP | Notícias"]["status"] == "erro_conteudo_origem"
    assert por_fonte["ANP | Notícias"]["descobertas"] == []
    # O que era da fonte com erro, e o que nao casava com ninguem, fica com a
    # primeira fonte de pe do escopo, em vez de sumir.
    titulos = [d["titulo"] for d in por_fonte["ANP | Consultas e Audiências Públicas"]["descobertas"]]
    assert "ANP publica painel" in titulos and "Boletim semanal de precos" in titulos, titulos
    assert sum(len(m["descobertas"]) for m in material) == 4


def teste_escopo_todo_com_erro_nao_gasta_busca():
    trocas = {f["url"]: RuntimeError("timeout") for f in FONTES_ANP}
    fc, material, buscas = coletar_falso(paginas_padrao(**trocas))

    assert fc.buscas == [], "gastou busca num escopo sem nenhuma pagina de pe"
    assert all(m["status"] == "erro" for m in material if m["fonte"].startswith("ANP"))
    assert gb.creditos_estimados(material, buscas)["buscas"] == 0


def teste_pagina_pequena_com_resultado_de_busca_nao_e_descartada():
    trocas = {FONTES_ANP[1]["url"]: "curta"}
    fc, material, buscas = coletar_falso(paginas_padrao(**trocas))
    dossier, processadas = gb.montar_dossier(material)
    consultas = next(p for p in processadas if p["fonte"] == "ANP | Consultas e Audiências Públicas")
    assert consultas["status"] == "ok", consultas
    assert consultas["publicacoes_localizadas"] == 1


# ---------------------------------------------------------------------------
# Dossier guardado
# ---------------------------------------------------------------------------


def teste_dossier_guardado_refaz_o_mesmo_dossier():
    grande = "pagina grande " * 6000  # 84 mil, acima do que fica guardado
    trocas = {FONTES_ANP[0]["url"]: grande, FONTES_ANP[3]["url"]: RuntimeError("timeout")}
    fc, material, buscas = coletar_falso(paginas_padrao(**trocas))
    original = gb.montar_dossier(material)

    with tempfile.TemporaryDirectory() as pasta:
        pasta = Path(pasta)
        (pasta / "fonte-que-saiu.md").write_text("velho", encoding="utf-8")
        gb.salvar_dossier(material, {"data_execucao": "2026-09-29", "buscas_complementares": buscas}, pasta=pasta)

        assert not (pasta / "fonte-que-saiu.md").exists(), "arquivo de fonte antiga ficou para tras"
        guardada = (pasta / "anp-noticias.md").read_text(encoding="utf-8")
        assert len(guardada) == gb.LIMITE_PAGINA_GUARDADA

        indice, recuperado = gb.carregar_dossier(pasta=pasta)
        assert indice["data_execucao"] == "2026-09-29"
        assert indice["buscas_complementares"] == buscas

    refeito = gb.montar_dossier(recuperado)
    assert refeito == original, "o dossier refeito do disco difere do original"


# ---------------------------------------------------------------------------
# Coleta sem Firecrawl
# ---------------------------------------------------------------------------

import datetime as _dt

import coleta_direta as cd  # noqa: E402

INICIO, FIM = _dt.date(2026, 9, 29), _dt.date(2026, 9, 30)


class ClienteHttpFalso:
    """Responde por URL (ou pelo comeco dela) o que o teste manda."""

    def __init__(self, respostas):
        self.respostas = respostas
        self.pedidos = []
        self.requisicoes = 0

    def baixar(self, url, aceitar=None, extras=None):
        self.pedidos.append(url)
        self.requisicoes += 1
        resposta = next((v for k, v in self.respostas.items() if url.startswith(k)), (404, ""))
        status, texto = resposta
        return {"url": url, "status": status, "erro": "" if status == 200 else f"HTTP {status}", "tipo": "",
                "bytes": len(texto), "ms": 0, "url_final": url, "texto": texto, "corpo": texto.encode(), "bloqueio": ""}


LINHA_RECEITA = """<tr class='linhaResultados'>
 <!-- <td width="10%"><a href='link.action?idAto=153836'>Ato Declaratório Executivo</a></td> -->
 <td width="10%"><a href='https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153836/vs/MTU=' target="_blank"> Ato Declarat&#xF3;rio Executivo </a></td>
 <td width="10%"><a href='https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153836/vs/MTU='> 79 </a></td>
 <td width="10%"><div><a href='https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153836/vs/MTU='> Corat</a></div></td>
 <td width="10%"><a href='https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153836/vs/MTU='> {data} </a></td>
 <td><a href='https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153836/vs/MTU='>Divulga a taxa de juros aplicável.</a></td>
</tr>"""


def teste_receita_le_as_linhas_da_tabela():
    html_texto = "<table><thead></thead><tbody>" + LINHA_RECEITA.format(data="29/09/2026") + LINHA_RECEITA.format(data="25/09/2026").replace("153836", "153801") + "</tbody></table>"
    publicacoes = cd.ler_linhas_receita(html_texto)
    assert [p["data"] for p in publicacoes] == ["2026-09-29", "2026-09-25"], publicacoes
    assert publicacoes[0]["titulo"] == "Ato Declaratório Executivo Corat nº 79", publicacoes[0]
    assert publicacoes[0]["url"].endswith("/consulta/externa/153836")
    assert publicacoes[0]["descricao"] == "Divulga a taxa de juros aplicável."


def teste_receita_reconhece_linhas_sem_a_classe_antiga_e_linka_o_ato():
    html_texto = """<table><tbody>
    <tr class="resultado linha-grid">
      <td><a href="/sijut2consulta/link.action?idAto=153836">Solução de Consulta</a></td>
      <td>197</td><td>Cosit</td><td>14/10/2026</td>
      <td>Assunto: Imposto sobre a Renda.</td>
    </tr>
    <tr data-row="153801">
      <td><a href="https://normasinternet2.receita.fazenda.gov.br/sijut2consulta/link.action?idAto=153801">Solução de Consulta</a></td>
      <td>196</td><td>Cosit</td><td>14/10/2026</td>
      <td>Assunto: Contribuição Social sobre o Lucro Líquido.</td>
    </tr>
    </tbody></table>"""
    publicacoes = cd.ler_linhas_receita(html_texto)
    assert len(publicacoes) == 2, publicacoes
    assert [p["url"] for p in publicacoes] == [
        "https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153836",
        "https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/153801",
    ]
    assert all("consulta.action" not in p["url"] for p in publicacoes)


def teste_agricultura_registra_licitacoes_e_titulos_repetidos():
    itens = [
        {"fonte": "Ministério da Agricultura | Notícias", "titulo": "Pregão Eletrônico nº 29/2026", "url": "https://agricultura.gov.br/pregao-29"},
        {"fonte": "Ministério da Agricultura | Notícias", "titulo": "AVISO DE LICITAÇÃO para contratação", "url": "https://agricultura.gov.br/licitacao"},
        {"fonte": "Ministério da Agricultura | Notícias", "titulo": "Pesquisa de defesa agropecuária", "url": "https://agricultura.gov.br/pesquisa-1"},
        {"fonte": "Ministério da Agricultura | Notícias", "titulo": "Pesquisa de defesa agropecuária", "url": "https://agricultura.gov.br/pesquisa-2"},
        {"fonte": "Outra fonte", "titulo": "Pesquisa de defesa agropecuária", "url": "https://exemplo.gov.br/pesquisa"},
    ]

    auditoria = gb.excluir_avisos_agricultura(itens)

    assert len(itens) == 5, "os registros originais devem continuar disponíveis para auditoria"
    assert len(auditoria) == 3, auditoria
    assert "pregão" in itens[0]["exclusao_editorial_automatica"].lower()
    assert "licitação" in itens[1]["exclusao_editorial_automatica"].lower()
    assert "repetido" in itens[3]["exclusao_editorial_automatica"].lower()
    assert "exclusao_editorial_automatica" not in itens[2]
    assert "exclusao_editorial_automatica" not in itens[4]
    assert {registro["url"] for registro in auditoria} == {
        "https://agricultura.gov.br/pregao-29",
        "https://agricultura.gov.br/licitacao",
        "https://agricultura.gov.br/pesquisa-2",
    }


def teste_receita_segue_a_paginacao_ate_sair_da_janela():
    url = "http://normas.exemplo/consulta.action?ordem=DESC&p=1"
    pagina1 = LINHA_RECEITA.format(data="30/09/2026") * 3
    pagina2 = LINHA_RECEITA.format(data="29/09/2026") + LINHA_RECEITA.format(data="26/09/2026")
    cliente = ClienteHttpFalso({url: (200, pagina1), url.replace("p=1", "p=2"): (200, pagina2)})
    coleta = cd.coletar(cliente, {"fonte": "Receita", "url": url, "coleta": "receita"}, INICIO, FIM)
    assert len(cliente.pedidos) == 2, cliente.pedidos
    assert coleta["listadas"] == 5
    assert sum(p["enviar"] for p in coleta["publicacoes"]) == 4


def teste_b3_le_a_data_de_dois_digitos_e_o_pdf():
    texto = (
        "[29/09/26 062-2026-VPC-Ofício Circular Deslistagem do Futuro de S&P Merval](https://www.b3.com.br/x/#panel0a)\n\n"
        "A negociação do contrato será descontinuada a partir de 01/10/2026.\n\n"
        "[Download do Documento](https://www.b3.com.br/data/files/OC%20062.pdf)\n\n"
        "[25/09/26 047-2026-VNC-Ofício Circular Prorrogação](https://www.b3.com.br/x/#panel1a)\n\nOutra chamada.\n"
    )
    publicacoes = cd.ler_oficios_b3(texto)
    assert [p["data"] for p in publicacoes] == ["2026-09-29", "2026-09-25"]
    assert publicacoes[0]["url"].endswith("OC%20062.pdf")
    assert publicacoes[0]["titulo"].startswith("062-2026-VPC")
    assert "descontinuada" in publicacoes[0]["descricao"] and "Download" not in publicacoes[0]["descricao"]


def teste_volto_usa_a_api_e_devolve_o_endereco_publico():
    resposta = json.dumps({"items": [
        {"@id": "https://www.gov.br/anatel/++api++/pt-br/assuntos/noticias/n1", "@type": "News Item", "title": "N1", "description": "D1", "effective": "2026-09-29T10:00:00-03:00"},
        {"@id": "https://www.gov.br/anatel/++api++/pt-br/assuntos/noticias/n0", "@type": "News Item", "title": "N0", "description": "D0", "effective": "2026-09-20T10:00:00-03:00"},
    ]})
    cliente = ClienteHttpFalso({"https://www.gov.br/anatel/++api++/pt-br/assuntos/noticias/@search": (200, resposta)})
    coleta = cd.coletar(cliente, {"fonte": "ANATEL", "url": "https://www.gov.br/anatel/pt-br/assuntos/noticias", "coleta": "volto"}, INICIO, FIM)
    assert "portal_type=News%20Item" in cliente.pedidos[0]
    assert coleta["publicacoes"][0]["url"] == "https://www.gov.br/anatel/pt-br/assuntos/noticias/n1"
    assert [p["enviar"] for p in coleta["publicacoes"]] == [True, False]


def teste_bc_sem_normativo_na_janela_confere_se_a_api_responde():
    vazio = json.dumps({"TotalRows": 0, "Rows": []})
    ultimos = json.dumps({"Rows": [{"Title": "Comunicado 1", "Data1OWSDATE": "2026-09-20T03:00:00Z"}]})
    cliente = ClienteHttpFalso({cd.BCB_BUSCA.format(linhas=100, filtro="")[:60]: (200, vazio)})
    cliente.respostas = {"https://www.bcb.gov.br/api/search/app/normativos/buscanormativos?querytext=ContentType:normativo%20AND%20contentSource:normativos&rowlimit=100": (200, vazio),
                         "https://www.bcb.gov.br/api/search/app/normativos/buscanormativos?querytext=ContentType:normativo%20AND%20contentSource:normativos&rowlimit=5": (200, ultimos)}
    coleta = cd.coletar(cliente, {"fonte": "BC", "url": "x", "coleta": "api_bcb"}, INICIO, FIM)
    assert coleta["publicacoes"] == [] and coleta["listadas"] == 1, coleta
    assert len(cliente.pedidos) == 2


def teste_listagem_tira_menu_sem_data_e_respeita_o_padrao_de_link():
    base = "https://www.exemplo.gov.br/orgao/pt-br/noticias"
    html_texto = ("<div id='content-core'>"
                  + "".join(f"<article><a href='{base}/n{i}'>Publicação número {i} da listagem</a><span>2{i}/09/2026</span></article>" for i in range(6, 10))
                  + f"<a href='{base}/menu'>Link de menu sem data qualquer</a></div>")
    html_texto = html_texto.replace("id='content-core'", 'id="content-core"')
    cliente = ClienteHttpFalso({base: (200, html_texto)})
    coleta = cd.coletar(cliente, {"fonte": "X", "url": base, "coleta": "html"}, INICIO, FIM)
    assert coleta["listadas"] == 4, [p["titulo"] for p in coleta["publicacoes"]]
    assert [p["data"] for p in coleta["publicacoes"] if p["enviar"]] == ["2026-09-29"], coleta["publicacoes"]
    coleta = cd.coletar(ClienteHttpFalso({base: (200, html_texto)}), {"fonte": "X", "url": base, "coleta": "html", "padrao_link": "/n9"}, INICIO, FIM)
    assert coleta["listadas"] == 1


def teste_pagina_do_ano_da_anp_so_le_o_que_esta_dentro_do_ano():
    base = "https://www.gov.br/anp/pt-br/assuntos/consultas/consulta-previa"
    html_texto = ('<div id="content-core">'
                  f"<a href='{base}/2026/cp-2'>Consulta Prévia nº 2/2026 aberta hoje</a> 29/09/2026 "
                  f"<a href='{base}/2026/cp-1'>Consulta Prévia nº 1/2026 com audiência</a> 13/10/2026 "
                  "<a href='https://www.gov.br/anp/pt-br/assuntos/air'>Análise de Impacto Regulatório do menu</a></div>")
    cliente = ClienteHttpFalso({f"{base}/2026": (200, html_texto)})
    coleta = cd.coletar(cliente, {"fonte": "ANP", "url": base, "coleta": "anp_ano"}, INICIO, FIM)
    assert coleta["listadas"] == 2, coleta["publicacoes"]
    # Data futura pode ser a da audiencia: vai ao Gemini em vez de sumir.
    assert all(p["enviar"] for p in coleta["publicacoes"])


def teste_coleta_email_usa_itens_ficticios_sem_url_de_fonte_ou_firecrawl():
    fontes = [
        {"fonte": "Portal da Reforma Tributária", "categoria": "Tributário", "url": "", "coleta": "email"},
        {"fonte": "Kollemata | E-mails", "categoria": "Registros e Cartórios", "url": "", "coleta": "email"},
    ]
    entrada = {
        "atualizado_em": "2026-09-30T10:00:00-03:00",
        "itens": [
            {
                "fonte": "Portal da Reforma Tributária",
                "titulo": "ITEM FICTÍCIO: atualização tributária recebida por e-mail",
                "url": "https://exemplo.invalid/reforma-1",
                "data": "2026-09-30",
                "descricao": "Resumo fictício; a data é a chegada do e-mail.",
            },
            {
                "fonte": "Portal da Reforma Tributária",
                "titulo": "ITEM FICTÍCIO: notícia fora da janela",
                "url": "https://exemplo.invalid/reforma-antiga",
                "data": "2026-09-28",
                "descricao": "Resumo fictício.",
            },
            {
                "fonte": "Kollemata | E-mails",
                "titulo": "ITEM FICTÍCIO: notícia imobiliária recebida por e-mail",
                "url": "https://exemplo.invalid/kollemata-1",
                "data": "2026-09-29",
                "descricao": "Resumo fictício.",
            },
            {
                "fonte": "Fonte que não existe",
                "titulo": "ITEM FICTÍCIO: não deve ser associado",
                "url": "https://exemplo.invalid/ignorado",
                "data": "2026-09-30",
                "descricao": "Resumo fictício.",
            },
        ],
    }

    with tempfile.TemporaryDirectory() as pasta:
        caminho = Path(pasta) / "itens.json"
        caminho.write_text(json.dumps(entrada), encoding="utf-8")
        anterior = cd.EMAIL_ITEMS_PATH
        cd.EMAIL_ITEMS_PATH = caminho
        try:
            fc = FirecrawlFalso({}, {})
            material, buscas = gb.coletar(
                fc, fontes, INICIO, FIM, pausa=0, cliente=ClienteHttpFalso({}),
                historico={fonte["fonte"]: 5 for fonte in fontes}, coletor=cd.coletar,
            )
            dossier, processadas = gb.montar_dossier(material)
        finally:
            cd.EMAIL_ITEMS_PATH = anterior

    assert not fc.coletas and not fc.buscas, "fonte de e-mail não deve ir ao Firecrawl"
    assert not buscas
    assert all(item["metodo_usado"] == "email" and item["url"] == "" for item in material)
    publicacoes = [p for item in material for p in item["publicacoes"]]
    assert all(p["hora"] == "" and p["descricao"] for p in publicacoes)
    assert [item["fonte"] for item in dossier] == [fonte["fonte"] for fonte in fontes]
    por_fonte = {item["fonte"]: item["conteudo"] for item in dossier}
    assert "atualização tributária recebida" in por_fonte["Portal da Reforma Tributária"]
    assert "fora da janela" not in por_fonte["Portal da Reforma Tributária"]
    assert "notícia imobiliária recebida" in por_fonte["Kollemata | E-mails"]
    portal = next(item for item in processadas if item["fonte"] == "Portal da Reforma Tributária")
    assert portal["publicacoes_listadas"] == 2 and portal["publicacoes_enviadas"] == 1


def teste_entrada_email_ausente_ou_invalida_registra_motivo_sem_firecrawl():
    fonte = {"fonte": "Portal da Reforma Tributária", "categoria": "Tributário", "url": "", "coleta": "email"}
    for conteudo in (None, '{"atualizado_em": "2026-09-30T10:00:00-03:00", "itens": "inválido"}'):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "itens.json"
            if conteudo is not None:
                caminho.write_text(conteudo, encoding="utf-8")
            anterior = cd.EMAIL_ITEMS_PATH
            cd.EMAIL_ITEMS_PATH = caminho
            try:
                fc = FirecrawlFalso({}, {})
                material, _ = gb.coletar(
                    fc, [fonte], INICIO, FIM, pausa=0, cliente=ClienteHttpFalso({}),
                    historico={fonte["fonte"]: 5}, coletor=cd.coletar,
                )
                _, processadas = gb.montar_dossier(material)
            finally:
                cd.EMAIL_ITEMS_PATH = anterior

        registro = material[0]
        assert not fc.coletas, "entrada ausente/inválida não deve tentar Firecrawl com URL vazia"
        assert registro["estruturado"] and registro["metodo_usado"] == "email"
        assert registro["publicacoes"] == [] and registro["aviso_coleta"]
        assert processadas[0]["sem_publicacao_na_janela"]
        assert processadas[0]["aviso_coleta"] == registro["aviso_coleta"]


def teste_entrada_email_vazia_nao_dispara_fallback_historico():
    fonte = {"fonte": "Portal da Reforma Tributária", "categoria": "Tributário", "url": "", "coleta": "email"}
    entrada = {"atualizado_em": "2026-09-30T10:00:00-03:00", "itens": []}
    with tempfile.TemporaryDirectory() as pasta:
        caminho = Path(pasta) / "itens.json"
        caminho.write_text(json.dumps(entrada), encoding="utf-8")
        anterior = cd.EMAIL_ITEMS_PATH
        cd.EMAIL_ITEMS_PATH = caminho
        try:
            fc = FirecrawlFalso({}, {})
            material, _ = gb.coletar(
                fc, [fonte], INICIO, FIM, pausa=0, cliente=ClienteHttpFalso({}),
                historico={fonte["fonte"]: 5}, coletor=cd.coletar,
            )
            _, processadas = gb.montar_dossier(material)
        finally:
            cd.EMAIL_ITEMS_PATH = anterior

    assert not fc.coletas, "uma caixa de entrada vazia não deve tentar Firecrawl"
    assert material[0]["metodo_usado"] == "email" and material[0]["publicacoes"] == []
    assert processadas[0]["sem_publicacao_na_janela"]


def teste_metodo_desconhecido_e_falha():
    try:
        cd.coletar(ClienteHttpFalso({}), {"fonte": "X", "url": "x", "coleta": "firecrawl"}, INICIO, FIM)
    except cd.FalhaColeta:
        return
    raise AssertionError("devia ter falhado")


def teste_bloqueio_e_falha_sem_nova_tentativa():
    cliente = ClienteHttpFalso({"https://x.gov.br/l": (403, "")})
    try:
        cd.coletar(cliente, {"fonte": "X", "url": "https://x.gov.br/l", "coleta": "html"}, INICIO, FIM)
    except cd.FalhaColeta as erro:
        assert "403" in str(erro)
        assert len(cliente.pedidos) == 1
        return
    raise AssertionError("devia ter falhado")


# --- no pipeline -------------------------------------------------------------

def publicacao(titulo, data, enviar=True):
    return {"titulo": titulo, "url": f"https://x.gov.br/{titulo}", "data": data, "hora": "", "descricao": "d", "na_janela": enviar and bool(data), "enviar": enviar}


def coletor_falso(respostas):
    def coletor(cliente, fonte, inicio, fim):
        resposta = respostas[fonte["fonte"]]
        if isinstance(resposta, Exception):
            raise resposta
        return {"publicacoes": resposta, "listadas": len(resposta), "texto": "pagina", "requisicoes": 1}
    return coletor


FONTES_NOVAS = [
    {"fonte": "Direta", "categoria": "C", "url": "https://x.gov.br/direta", "coleta": "html"},
    {"fonte": "Quebrada", "categoria": "C", "url": "https://x.gov.br/quebrada", "coleta": "html"},
    {"fonte": "Vazia", "categoria": "C", "url": "https://x.gov.br/vazia", "coleta": "html"},
    {"fonte": "Pelo Firecrawl", "categoria": "C", "url": "https://y.gov.br/fc"},
]


def coletar_novo(respostas, historico=None, fontes=FONTES_NOVAS):
    fc = FirecrawlFalso({f["url"]: "pagina do firecrawl " * 100 for f in fontes}, {})
    material, buscas = gb.coletar(fc, fontes, INICIO, FIM, pausa=0, cliente=object(), historico=historico or {}, coletor=coletor_falso(respostas))
    return fc, {m["fonte"]: m for m in material}, material, buscas


def teste_fonte_gratuita_nao_gasta_firecrawl_e_a_que_falha_cai_para_ele():
    respostas = {"Direta": [publicacao("a", "2026-09-29")], "Quebrada": cd.FalhaColeta("listagem: HTTP 500"), "Vazia": [publicacao("b", "2026-09-01", enviar=False)]}
    fc, por_fonte, material, buscas = coletar_novo(respostas)
    assert sorted(fc.coletas) == ["https://x.gov.br/quebrada", "https://y.gov.br/fc"], fc.coletas
    assert por_fonte["Direta"]["metodo_usado"] == "html" and por_fonte["Direta"]["creditos_firecrawl"] == 0
    assert por_fonte["Quebrada"]["queda_firecrawl"] and "HTTP 500" in por_fonte["Quebrada"]["motivo_queda"]
    assert por_fonte["Quebrada"]["metodo_usado"] == "firecrawl" and por_fonte["Quebrada"]["creditos_firecrawl"] == 1
    creditos = gb.creditos_estimados(material, buscas)
    assert creditos["coletas"] == 2 and creditos["quedas_para_firecrawl"] == 1 and creditos["total"] == 2


def teste_zero_publicacoes_e_falha_quando_a_fonte_costuma_trazer():
    respostas = {"Direta": [], "Quebrada": [], "Vazia": [], }
    fontes = FONTES_NOVAS[:3]
    fc, por_fonte, _, _ = coletar_novo(respostas, historico={"Direta": 12, "Quebrada": None, "Vazia": 0}, fontes=fontes)
    assert por_fonte["Direta"]["queda_firecrawl"] and "anterior: 12" in por_fonte["Direta"]["motivo_queda"]
    assert por_fonte["Quebrada"]["queda_firecrawl"], "sem historico, zero tambem e falha"
    assert not por_fonte["Vazia"]["queda_firecrawl"], "fonte que ja vinha vazia pode continuar vazia"
    assert "https://x.gov.br/vazia" not in fc.coletas


def teste_dossier_leva_so_o_que_interessa_e_registra_fonte_sem_janela():
    respostas = {"Direta": [publicacao("na-janela", "2026-09-29"), publicacao("sem-data", ""), publicacao("antiga", "2026-09-01", enviar=False)],
                 "Quebrada": [publicacao("outra", "2026-09-30")], "Vazia": [publicacao("velha", "2026-09-10", enviar=False)]}
    _, _, material, _ = coletar_novo(respostas)
    dossier, processadas = gb.montar_dossier(material)
    por_fonte = {d["fonte"]: d for d in dossier}
    assert "https://x.gov.br/na-janela" in por_fonte["Direta"]["conteudo"]
    assert "https://x.gov.br/sem-data" in por_fonte["Direta"]["conteudo"], "sem data nunca sai"
    assert "https://x.gov.br/antiga" not in por_fonte["Direta"]["conteudo"]
    assert "Vazia" not in por_fonte, "fonte sem nada na janela nao vai ao Gemini"
    vazia = next(p for p in processadas if p["fonte"] == "Vazia")
    assert vazia["sem_publicacao_na_janela"] and vazia["publicacoes_listadas"] == 1
    direta = next(p for p in processadas if p["fonte"] == "Direta")
    assert (direta["metodo_usado"], direta["publicacoes_na_janela"], direta["publicacoes_enviadas"]) == ("html", 1, 2)


def teste_dossier_estruturado_se_refaz_do_disco():
    respostas = {"Direta": [publicacao("a", "2026-09-29"), publicacao("b", "")], "Quebrada": cd.FalhaColeta("x"), "Vazia": []}
    _, _, material, buscas = coletar_novo(respostas, historico={"Vazia": 0})
    original = gb.montar_dossier(material)
    with tempfile.TemporaryDirectory() as pasta:
        gb.salvar_dossier(material, {"data_execucao": "2026-09-30", "buscas_complementares": buscas}, pasta=Path(pasta))
        _, recuperado = gb.carregar_dossier(pasta=Path(pasta))
        assert gb.historico_de_listagem(Path(pasta)) == {"Direta": 2, "Quebrada": None, "Vazia": 0, "Pelo Firecrawl": None}
    assert gb.montar_dossier(recuperado) == original


def teste_busca_so_roda_onde_a_fonte_pede():
    fontes = [dict(FONTES_NOVAS[0], busca=True), FONTES_NOVAS[3]]
    fc = FirecrawlFalso({f["url"]: "pagina " * 1000 for f in fontes}, {"x.gov.br": [("https://x.gov.br/achado", "Achado", "d")]})
    material, buscas = gb.coletar(fc, fontes, INICIO, FIM, pausa=0, cliente=object(), coletor=coletor_falso({"Direta": [publicacao("a", "2026-09-29")]}))
    assert [b["escopo"] for b in buscas] == ["x.gov.br"], buscas
    direta = material[0]
    assert direta["creditos_firecrawl"] == gb.CREDITOS_POR_BUSCA and direta["descobertas"][0]["titulo"] == "Achado"


def teste_fonte_reativada_com_erro_vai_para_o_log():
    ativas = [{"fonte": "COAF", "suspenso": True, "reativar_em": "2026-10-26", "motivo_suspensao": "Defeso eleitoral"}, {"fonte": "Outra"}]
    processadas = [{"fonte": "COAF", "status": "erro_conteudo_origem", "erro": "Conteúdo restrito"}, {"fonte": "Outra", "status": "erro"}]
    avisos = gb.fontes_reativadas_com_erro(ativas, processadas, _dt.date(2026, 10, 27))
    assert [a["fonte"] for a in avisos] == ["COAF"] and avisos[0]["erro"] == "Conteúdo restrito"
    assert gb.fontes_reativadas_com_erro(ativas, [{"fonte": "COAF", "status": "ok"}], _dt.date(2026, 10, 27)) == []


def teste_coleta_do_fontes_json_e_valida():
    fontes = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
    for fonte in fontes:
        assert fonte.get("coleta", "firecrawl") in set(cd.METODOS) | {"firecrawl", "dou"}, fonte
    email = {f["fonte"]: f for f in fontes if f.get("coleta") == "email"}
    assert set(email) == {
        "RC Ambiental", "Latin Lawyer", "Agência iNFRA", "iNFRA Energia",
        "IRIB", "Kollemata | E-mails", "Tributário.com", "Portal da Reforma Tributária",
    }
    assert all(f["url"] == "" for f in email.values())
    assert {nome: gb.MAPA[nome] for nome in email} == {
        "RC Ambiental": ["ambiental-esg"],
        "Latin Lawyer": ["societario-ma", "mercado-capitais-fundos", "imobiliario-infraestrutura"],
        "Agência iNFRA": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
        "iNFRA Energia": ["regulatorio-oleo-gas", "imobiliario-infraestrutura"],
        "IRIB": ["imobiliario-infraestrutura"],
        "Kollemata | E-mails": ["imobiliario-infraestrutura"],
        "Tributário.com": ["direito-tributario"],
        "Portal da Reforma Tributária": ["direito-tributario"],
    }
    assert gb.EMAIL["regulatorio-oleo-gas"] == ["Agência Eixos"]
    com_busca = sorted(f["fonte"] for f in fontes if f.get("busca"))
    assert com_busca == ["CVM | Notícias", "Ministério da Agricultura | Notícias"], com_busca
    coaf = next(f for f in fontes if f["fonte"].startswith("COAF"))
    assert coaf["suspenso"] and coaf["reativar_em"] == "2026-10-26" and coaf["motivo_suspensao"] == "Defeso eleitoral"
    mme = next(f for f in fontes if f["fonte"] == "MME | Consultas Públicas")
    assert mme["ativo"] is True and not mme.get("suspenso") and mme["coleta"] == "mme_consultas"


def teste_publicacao_que_a_ia_nao_devolve_vai_ao_portal_sem_radar():
    material = [{
        "fonte": "Receita", "estruturado": True,
        "publicacoes": [
            publicacao("devolvida", "2026-09-30"), publicacao("omitida", "2026-09-30"), publicacao("sem-data", ""),
            dict(publicacao("futura", "2026-10-13"), na_janela=False), publicacao("antiga", "2026-09-01", enviar=False),
        ],
    }, {"fonte": "Pelo Firecrawl", "estruturado": False, "publicacoes": []}]
    itens = [{"fonte": "Receita", "titulo": "Outro título", "url": "https://x.gov.br/devolvida"}]
    novos, registro = gb.publicacoes_nao_devolvidas(material, itens, "test-flash-lite")
    assert sorted(i["url"] for i in novos) == ["https://x.gov.br/omitida", "https://x.gov.br/sem-data"], novos
    assert all(i["boletins_confirmados"] == [] and i["nao_classificada_pela_ia"] for i in novos)
    assert novos[0]["motivo_filtragem"].startswith("[Não classificada pela IA]") and "flash-lite" in novos[0]["motivo_filtragem"]
    assert registro["Receita"] == {"ao_portal": 2, "so_registradas": 1, "titulos": ["omitida", "sem-data", "futura"]}
    # Casar pelo titulo tambem conta: a IA as vezes devolve outro endereco.
    novos, _ = gb.publicacoes_nao_devolvidas(material, [{"titulo": "omitida", "url": "https://outro"}, {"url": "https://x.gov.br/devolvida"}, {"url": "https://x.gov.br/sem-data"}], "m")
    assert novos == []


def _linha_receita(orgao, numero, data="30/09/2026", ato="1538"):
    return (LINHA_RECEITA.replace("153836", f"{ato}{numero}").replace("> Corat<", f"> {orgao}<").replace("> 79 <", f"> {numero} <").format(data=data))


def teste_receita_so_manda_ao_gemini_os_orgaos_da_lista():
    url = "http://normas.exemplo/consulta.action?ordem=DESC&p=1"
    pagina = "".join([
        _linha_receita("Cosit", 190), _linha_receita("ALF/BSB", 47), _linha_receita("DRF/SOR", 1507),
        _linha_receita("SRRF08", 1280), _linha_receita("RFB/PGFN", 12), _linha_receita("", 5),
        _linha_receita("DRF/NHO", 34, data="20/09/2026"),
    ])
    cliente = ClienteHttpFalso({url: (200, pagina)})
    fonte = {"fonte": "Receita", "url": url, "coleta": "receita", "orgaos": ["RFB", "Cosit", "Corat"]}
    coleta = cd.coletar(cliente, fonte, INICIO, FIM)
    por_titulo = {p["titulo"]: p for p in coleta["publicacoes"]}
    assert por_titulo["Ato Declaratório Executivo Cosit nº 190"]["orgao"] == "Cosit"
    enviadas = sorted(p["titulo"] for p in coleta["publicacoes"] if p["enviar"])
    # Cosit e ato conjunto da RFB vao; ato sem orgao informado tambem, porque nao da para saber de onde e.
    assert enviadas == ["Ato Declaratório Executivo Cosit nº 190", "Ato Declaratório Executivo RFB/PGFN nº 12", "Ato Declaratório Executivo nº 5"], enviadas
    # Nada some: o excluido continua na coleta, com o motivo; o de fora da janela nao conta como excluido.
    assert coleta["excluidas_por_orgao"] == {"ALF": 1, "DRF": 1, "SRRF08": 1}, coleta["excluidas_por_orgao"]
    assert "ALF/BSB" in por_titulo["Ato Declaratório Executivo ALF/BSB nº 47"]["excluida_pelo_filtro"]
    assert "excluida_pelo_filtro" not in por_titulo["Ato Declaratório Executivo DRF/NHO nº 34"]
    assert coleta["listadas"] == 7
    # Sem lista de orgaos, a fonte manda tudo o que esta na janela, como antes.
    sem_lista = cd.coletar(ClienteHttpFalso({url: (200, pagina)}), dict(fonte, orgaos=[]), INICIO, FIM)
    assert sum(p["enviar"] for p in sem_lista["publicacoes"]) == 6 and sem_lista["excluidas_por_orgao"] == {}


def teste_dossier_e_log_registram_os_atos_excluidos_pelo_orgao():
    fora = dict(publicacao("alfandega", "2026-09-30", enviar=False), na_janela=True, orgao="ALF/BSB", excluida_pelo_filtro="Órgão ALF/BSB fora da lista")
    registro = {"fonte": "Receita Federal | Normas", "categoria": "Tributário", "url": "u", "status": "ok", "estruturado": True,
                "publicacoes": [publicacao("cosit", "2026-09-30"), fora], "publicacoes_listadas": 2, "excluidas_por_orgao": {"ALF": 1}}
    dossier, processadas = gb.montar_dossier([registro])
    assert "cosit" in dossier[0]["conteudo"] and "alfandega" not in dossier[0]["conteudo"]
    assert processadas[0]["excluidas_pelo_filtro_de_orgao"] == 1 and processadas[0]["orgaos_excluidos"] == {"ALF": 1}
    assert processadas[0]["publicacoes_na_janela"] == 2 and processadas[0]["publicacoes_enviadas"] == 1
    with tempfile.TemporaryDirectory() as pasta:
        gb.salvar_dossier([dict(registro, pagina="")], {"data_execucao": "2026-09-30"}, pasta=Path(pasta))
        _, material = gb.carregar_dossier(Path(pasta))
    guardada = next(p for p in material[0]["publicacoes"] if p["titulo"] == "alfandega")
    assert guardada["excluida_pelo_filtro"] and material[0]["excluidas_por_orgao"] == {"ALF": 1}


def teste_receita_do_fontes_json_filtra_por_orgao_central():
    fontes = json.loads(gb.FONTES.read_text(encoding="utf-8"))
    receita = next(f for f in fontes if f["fonte"].startswith("Receita Federal"))
    orgaos = {o.lower() for o in receita["orgaos"]}
    assert {"cosit", "corat", "sutri", "coana", "rfb"} <= orgaos
    assert not orgaos & {"alf", "drf", "irf", "decex", "srrf08", "drj"}


PROMPT_FALSO = """
# 1. Radar A
Slug técnico: `a`
## Palavras e temas indicativos
oferta pública; debêntures; CVM; Banco Central; energia; ANA; comum.

# 2. Radar B
Slug técnico: `b`
## Palavras e temas indicativos
energia elétrica; transmissão; concessão; leilão; comum.
## Projetos em acompanhamento
- PL 2780/2024

---

# 3. Radar C
Slug técnico: `c`
## Palavras e temas indicativos
licenciamento ambiental; desmatamento; carbono; comum.
"""


def _sugestor(com_secao=None, fontes=None):
    import sugestao_sem_ia as ss
    filtro1 = {"Unico | Noticias": ["b"], "Duas | Noticias": ["a", "b"], "Tres | Noticias": ["a", "b", "c"],
               "Banco Central | Normas": ["a", "b"], "Planalto | Resenha Diaria": ["a", "b", "c"],
               "Destaques do D.O.U.": ["a", "b"], "Sem Secao | Noticias": ["c"]}
    com_secao = com_secao or {k: set(v) for k, v in filtro1.items() if k != "Sem Secao | Noticias"}
    return ss.Sugestor(ss.termos_do_prompt(PROMPT_FALSO), filtro1, com_secao, fontes or {}, {"a": "Radar A", "b": "Radar B", "c": "Radar C"})


def teste_termos_do_prompt_descartam_o_que_nao_distingue_radar():
    import sugestao_sem_ia as ss
    termos = ss.termos_do_prompt(PROMPT_FALSO)
    chaves = {s: {t.chave for t in v} for s, v in termos.items()}
    assert "comum" not in chaves["a"] | chaves["b"] | chaves["c"]  # esta nas tres listas
    assert "pl 2780/2024" in chaves["b"] and "oferta publica" in chaves["a"]
    ana = next(t for t in termos["a"] if t.original == "ANA")
    assert ana.casa("Resolucao da ANA sobre outorga") and not ana.casa("Ana Paula assume a diretoria")
    # O prompt real: nove Radares, todos com termos.
    reais = ss.termos_do_prompt(gb.PROMPT.read_text(encoding="utf-8"))
    assert sorted(reais) == sorted(gb.SLUGS) and all(len(v) > 20 for v in reais.values())


def teste_sugestao_segue_matriz_palavras_e_perfil_nessa_ordem():
    fontes = {"Banco Central | Normas": {"url": "https://www.bcb.gov.br/x", "radar_predominante": {"radar": "a", "base": "74 de 74"}},
              "Duas | Noticias": {"url": "https://duas.gov.br"}}
    s = _sugestor(fontes=fontes)
    r = s.sugerir({"fonte": "Unico | Notícias", "titulo": "Qualquer coisa", "resumo": ""})
    assert (r["radares"], r["metodo"]) == (["b"], "matriz"), r
    r = s.sugerir({"fonte": "Duas | Noticias", "titulo": "CVM abre oferta pública de ações", "resumo": ""})
    assert (r["radares"], r["metodo"]) == (["a"], "palavras_chave") and "oferta pública" in r["evidencia"], r
    # Um termo so, de uma palavra, nao basta; sem perfil, fica sem Radar e diz por que.
    r = s.sugerir({"fonte": "Duas | Noticias", "titulo": "Seminário discute energia", "resumo": ""})
    assert r["radares"] == [] and "termo genérico" in r["motivo_sem_radar"], r
    # Empate sem perfil: sem Radar.
    r = s.sugerir({"fonte": "Duas | Noticias", "titulo": "Leilão de transmissão e debêntures da CVM", "resumo": ""})
    assert r["radares"] == [] and "empatadas" in r["motivo_sem_radar"], r
    # O nome da propria fonte nao conta como palavra-chave; o perfil decide.
    r = s.sugerir({"fonte": "Banco Central | Normas", "titulo": "Comunicado nº 46.044", "resumo": "Divulga taxa do Banco Central (BCB)."})
    assert (r["radares"], r["metodo"]) == (["a"], "perfil_da_fonte") and "74 de 74" in r["evidencia"], r
    # Empate desfeito pelo perfil.
    r = s.sugerir({"fonte": "Banco Central | Normas", "titulo": "Leilão e debêntures", "resumo": ""})
    assert (r["radares"], r["metodo"]) == (["a"], "palavras_chave") and "empate" in r["evidencia"], r
    # Radar sem secao no template nunca e sugerido, nem pela matriz.
    r = s.sugerir({"fonte": "Sem Secao | Noticias", "titulo": "Licenciamento ambiental e carbono", "resumo": ""})
    assert r["radares"] == [] and "seção" in r["motivo_sem_radar"], r
    r = s.sugerir({"fonte": "Fonte Nova | Noticias", "titulo": "Oferta pública", "resumo": ""})
    assert r["radares"] == [] and "Filtro 1" in r["motivo_sem_radar"], r


def teste_fonte_generica_nunca_vai_para_todos_os_radares():
    s = _sugestor(fontes={"Planalto | Resenha Diaria": {"radar_predominante": {"radar": "a", "base": "x"}}})
    # Um termo so nao basta em fonte generica, nem com perfil declarado.
    r = s.sugerir({"fonte": "Planalto | Resenha Diaria", "titulo": "Decreto sobre desmatamento", "resumo": ""})
    assert r["radares"] == [] and "genérica" in r["motivo_sem_radar"], r
    r = s.sugerir({"fonte": "Planalto | Resenha Diaria", "titulo": "Decreto regulamenta licenciamento ambiental e mercado de carbono", "resumo": ""})
    assert (r["radares"], r["metodo"]) == (["c"], "palavras_chave"), r
    # Dois Radares com dois termos cada: empate, sem Radar.
    r = s.sugerir({"fonte": "Planalto | Resenha Diaria", "titulo": "Lei sobre carbono e desmatamento, leilão e concessão", "resumo": ""})
    assert r["radares"] == [], r
    # Pelo nome (DOU) a fonte e generica mesmo sem a marca no fontes.json, e a matriz nao vale para ela.
    assert s.generica("Destaques do D.O.U.", ["a", "b"])
    r = s.sugerir({"fonte": "Destaques do D.O.U.", "titulo": "Portaria sobre debêntures", "resumo": ""})
    assert r["radares"] == [], r


def teste_distribuir_poe_o_radar_sugerido_em_boletins():
    import sugestao_sem_ia as ss
    itens = [
        {"fonte": "Unico | Noticias", "titulo": "Leilão", "resumo": "", "boletins": [], "nao_classificada_pela_ia": True},
        {"fonte": "Duas | Noticias", "titulo": "Evento", "resumo": "", "boletins": [], "nao_classificada_pela_ia": True},
        {"fonte": "Unico | Noticias", "titulo": "Inscrições para o curso", "resumo": "", "boletins": [], "nao_classificada_pela_ia": True, "exclusao_editorial_automatica": "x"},
        {"fonte": "Unico | Noticias", "titulo": "Classificada pela IA", "boletins": ["b"]},
    ]
    resumo = ss.distribuir(itens, _sugestor(), "test-flash-lite", {"b": "Radar B"})
    assert resumo["itens"] == 3 and resumo["com_radar_sugerido"] == 1 and resumo["sem_radar"] == 2
    assert resumo["por_metodo"] == {"matriz": 1, "palavras_chave": 0, "perfil_da_fonte": 0} and resumo["por_radar"] == {"b": 1}
    assert resumo["por_fonte"]["Unico | Noticias"]["matriz"] == 1
    # O Radar sugerido vira o Radar do item: chega ao portal incluido, como o da IA.
    assert itens[0]["boletins"] == ["b"] and itens[1]["boletins"] == [] and itens[2]["boletins"] == []
    assert itens[3]["boletins"] == ["b"] and "sugestao_sem_ia" not in itens[3]
    assert itens[0]["sugestao_sem_ia"]["radares"] == ["b"]
    assert itens[0]["motivo_filtragem"].startswith("[Sugestão sem IA: Radar B, por matriz do Filtro 1]") and "não pela IA" in itens[0]["motivo_filtragem"]
    assert itens[1]["motivo_filtragem"].startswith("[Não classificada pela IA]") and "flash-lite" in itens[1]["motivo_filtragem"]
    assert "institucional" in itens[2]["sugestao_sem_ia"]["motivo_sem_radar"]
    # Sem sugestor (templates ilegiveis), tudo segue sem Radar, com o motivo.
    itens = [{"fonte": "Unico | Noticias", "titulo": "Leilão", "boletins": [], "nao_classificada_pela_ia": True}]
    assert ss.distribuir(itens, None, "m", {})["sem_radar"] == 1 and "indisponível" in itens[0]["motivo_filtragem"]


def teste_distribuicao_so_le_os_templates_quando_ha_o_que_distribuir():
    original = gb.montar_sugestor
    gb.montar_sugestor = lambda fontes: (_ for _ in ()).throw(AssertionError("não devia ler os templates"))
    try:
        assert gb.distribuir_sem_ia([{"fonte": "X", "boletins": ["b"]}], [], "m")["itens"] == 0
        gb.montar_sugestor = lambda fontes: (None, "template ilegível")
        itens = [{"fonte": "Unico | Noticias", "titulo": "Leilão", "boletins": [], "nao_classificada_pela_ia": True}]
        resumo = gb.distribuir_sem_ia(itens, [], "m")
        assert resumo["sugestao_indisponivel"] == "template ilegível" and resumo["sem_radar"] == 1
    finally:
        gb.montar_sugestor = original


def teste_todo_radar_do_filtro1_tem_secao_no_template():
    import sugestao_sem_ia as ss
    com_secao = ss.secoes_dos_templates(list(gb.MAPA), gb.SLUGS)
    faltam = {f: sorted(set(v) - com_secao[f]) for f, v in gb.MAPA.items() if set(v) - com_secao[f]}
    assert faltam == {}, faltam


def teste_ato_interno_do_bc_vai_sem_radar_com_o_motivo():
    import datetime
    import sugestao_sem_ia as ss
    fontes = gb.fontes_execucao(datetime.datetime(2026, 9, 29), datetime.datetime(2026, 9, 30), datetime.date(2026, 9, 30))
    bc = next(f for f in fontes if f["fonte"] == "Banco Central | Normas")
    s = _sugestor(fontes={"Banco Central | Normas": dict(bc, radar_predominante={"radar": "a", "base": "74 de 74"})})
    interno = {"fonte": "Banco Central | Normas", "titulo": "Ato de Diretor N° 705", "resumo": "Designa servidores para compor a Comissão que procederá a inquérito na Sefer."}
    r = s.sugerir(interno)
    assert r["radares"] == [] and r["excluida_da_sugestao"] and "ato interno do Banco Central" in r["motivo_sem_radar"], r
    assert "Não recebe sugestão de Radar sem IA: ato interno" in ss.motivo(r, "m", {})
    # O tipo sozinho nao basta: liquidacao extrajudicial e de instituicao de fora.
    r = s.sugerir({"fonte": "Banco Central | Normas", "titulo": "Ato do Presidente n° 1.386", "resumo": "Decreta a liquidação extrajudicial da Sefer DTVM."})
    assert "excluida_da_sugestao" not in r and r["radares"] == ["a"], r
    # Nem o assunto sozinho: comunicado sobre administradores de instituicoes segue o perfil.
    r = s.sugerir({"fonte": "Banco Central | Normas", "titulo": "Comunicado N° 46.040", "resumo": "Divulga nome aprovado de pessoas nomeadas para cargos de órgãos estatutários."})
    assert r["radares"] == ["a"] and r["metodo"] == "perfil_da_fonte", r
    resumo = ss.distribuir([dict(interno, boletins=[], nao_classificada_pela_ia=True)], s, "m", {})
    assert resumo["sem_radar"] == 1 and list(resumo["motivos_sem_radar"]) == ["ato interno do Banco Central (comissão de inquérito, pessoal ou organização interna)"]


def teste_resumo_perde_os_restos_da_pagina():
    casos = {
        # CCEE: contador do carrossel, carregamento, menu e aviso de cookies.
        "Primeira edição on-line da capacitação apresenta modelos de formação de preços : 1 de 3 Loading... Menu de Navegação a ccee comunicação ajuda Fechar Ao clicar em ‘Aceitar todos os":
            "Primeira edição on-line da capacitação apresenta modelos de formação de preços",
        "Evento apresentou análises de comportamento do preço e projeções : NOTICIAS":
            "Evento apresentou análises de comportamento do preço e projeções",
        "- Dados trazem o número mais atual Tags: TESOURO": "Dados trazem o número mais atual",
        "Espaços voltam a receber exposições tags: publicado Noticia CONSUMIDOR": "Espaços voltam a receber exposições",
        "Houve ações em 17 estados. Anterior [6](https://www.gov.br/anp/pt-br/assun": "Houve ações em 17 estados.",
        "Resolução cria mecanismos de transparência [Compartilhe por LinkedIn](https://www.linkedin.c":
            "Resolução cria mecanismos de transparência",
        # So resto de pagina: fica vazio, em vez de texto quebrado.
        "tags: publicado Noticia tags: publicado Noticia": "",
        "Rolar para cima Entre em contato! Os cookies necessários são cruciais": "",
        # Texto de verdade passa intacto, com data, numero e sigla.
        "Lei nº 15.526, de 29 de setembro de 2026": "Lei nº 15.526, de 29 de setembro de 2026",
        "Reunião, realizada em 29/9/2026, também rejeitou acordo (REIDI).": "Reunião, realizada em 29/9/2026, também rejeitou acordo (REIDI).",
        "Retificação": "Retificação",
    }
    for entrada, esperado in casos.items():
        assert cd.limpar_resumo(entrada) == esperado, (entrada, cd.limpar_resumo(entrada))


def teste_listagem_tira_data_tags_e_chapeu_e_mantem_os_acentos():
    base = "https://www.gov.br/mme/pt-br/assuntos/noticias"
    texto = (
        f"[MME abre consulta pública sobre concessões de hidrelétricas]({base}/consulta-hidreletricas)\n\n"
        "29/09/2026\n\n-\nContribuições poderão ser enviadas até 23 de outubro e vão subsidiar a elaboração de decreto\n\n"
        "Tags:\n\nTESOURO\n\nRenovaBio\n\n"
        f"[MME abre consulta pública sobre metas do RenovaBio para 2027]({base}/renovabio)\n\n"
        "30/09/2026\n\n—\núltima modificação\n30/09/2026 10h58\n\n"
        "Reunião, realizada em 29/9/2026, também aprovou o cronograma\n\nPLANEJAMENTO ENERGÉTICO | TRANSIÇÃO\n\n"
        f"[Saiba como evitar acidentes elétricos dentro de casa]({base}/acidentes)\n\n"
        "29/09/2026\n\n-\nA redução tarifária média foi de 14,67%\n\nDistribuição\n\n"
        f"[Anterior]({base}?b_start=0) [6]({base}?b_start=50)\n"
    )
    publicacoes = {p["url"].rsplit("/", 1)[-1]: p["descricao"] for p in cd.publicacoes_da_listagem(texto, base, INICIO, FIM)}
    assert publicacoes["consulta-hidreletricas"] == "Contribuições poderão ser enviadas até 23 de outubro e vão subsidiar a elaboração de decreto", publicacoes
    assert publicacoes["renovabio"] == "Reunião, realizada em 29/9/2026, também aprovou o cronograma", publicacoes
    assert publicacoes["acidentes"] == "A redução tarifária média foi de 14,67%", publicacoes


# ---------------------------------------------------------------------------
# Tempo-limite de cada chamada e prazo da etapa da IA
# ---------------------------------------------------------------------------


class Relogio:
    """Substitui time.monotonic; o teste avanca o tempo quando quer."""

    def __init__(self):
        self.agora = 1000.0

    def __call__(self):
        return self.agora


def com_relogio(funcao, relogio):
    original, gb.time.monotonic = gb.time.monotonic, relogio
    try:
        return funcao()
    finally:
        gb.time.monotonic = original


class ClienteQueTrava(ClienteFalso):
    """O modelo em 'travados' nao responde ate o teste liberar."""

    def __init__(self, roteiro, travados):
        super().__init__(roteiro)
        self.travados = set(travados)
        self.liberar = threading.Event()

    def generate_content(self, model, contents, config):
        if model in self.travados:
            self.chamadas.append(model)
            self.liberar.wait(30)
            raise RuntimeError("liberada pelo teste")
        return super().generate_content(model, contents, config)


def teste_chamada_que_trava_desce_para_o_proximo_modelo():
    primeiro, segundo = MODELOS_TESTE[0], MODELOS_TESTE[1]
    cliente = ClienteQueTrava({segundo: [{"itens": [{"titulo": "x"}]}]}, travados=[primeiro])
    original = gb.TEMPO_CHAMADA, gb.MINIMO_CHAMADA
    gb.TEMPO_CHAMADA, gb.MINIMO_CHAMADA = 0.3, 0.1
    try:
        comeco = time.monotonic()
        (dados, modelo, logs), esperas = com_esperas_registradas(lambda: gb.gemini(cliente, "P", {"espera": 0}))
        duracao = time.monotonic() - comeco
    finally:
        gb.TEMPO_CHAMADA, gb.MINIMO_CHAMADA = original
        cliente.liberar.set()

    assert modelo == segundo and dados["itens"] == [{"titulo": "x"}], modelo
    assert duracao < 3, f"esperou {duracao:.1f} s pela chamada travada"
    assert esperas == [], f"chamada travada nao se repete: {esperas}"
    assert cliente.chamadas.count(primeiro) == 1
    assert logs[0]["tipo_erro"] == "tempo", logs[0]
    assert all("duracao_s" in t for t in logs)


def teste_tempo_esgotado_e_reconhecido_em_toda_forma():
    class ReadTimeout(Exception):
        pass

    assert gb.tipo_de_erro(gb.SemResposta("Sem resposta em 180 s")) == "tempo"
    assert gb.tipo_de_erro(ReadTimeout("The read operation timed out")) == "tempo"
    assert gb.tipo_de_erro(ErroFalso(504, "DEADLINE_EXCEEDED. Deadline expired before operation could complete.")) == "tempo"
    assert gb.tipo_de_erro(ErroFalso(504, "Gateway Timeout")) == "tempo"
    assert gb.tipo_de_erro(ErroFalso(503, "UNAVAILABLE")) == "sobrecarga"
    assert gb.tipo_de_erro(ErroFalso(429, "RESOURCE_EXHAUSTED")) == "cota"


def teste_cliente_do_gemini_sai_com_tempo_limite():
    criados = []
    original_cliente, gb.genai.Client = gb.genai.Client, lambda **opcoes: criados.append(opcoes)
    original_chave = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = "falsa"
    try:
        gb.cliente_gemini()
    finally:
        gb.genai.Client = original_cliente
        if original_chave is None:
            os.environ.pop("GEMINI_API_KEY")
        else:
            os.environ["GEMINI_API_KEY"] = original_chave
    assert criados[0]["http_options"] == {"timeout": gb.TEMPO_CHAMADA * 1000}, criados


def teste_prazo_curto_corta_a_espera_por_sobrecarga():
    primeiro, segundo = MODELOS_TESTE[0], MODELOS_TESTE[1]
    cliente = ClienteFalso({primeiro: [ErroFalso(503, "UNAVAILABLE")], segundo: [{"itens": []}]})
    relogio = Relogio()
    orcamento = {"espera": 0, "limite": relogio.agora + gb.MINIMO_CHAMADA + gb.ESPERAS_SOBRECARGA[0] - 1}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: com_relogio(lambda: gb.gemini(cliente, "P", orcamento), relogio))

    assert modelo == segundo, modelo
    assert esperas == [], f"esperar {gb.ESPERAS_SOBRECARGA[0]} s e repetir passaria do prazo: {esperas}"
    assert orcamento["espera"] == 0 and not orcamento.get("esgotado")


def teste_sem_tempo_para_uma_chamada_nem_chama():
    cliente = ClienteFalso({})
    relogio = Relogio()
    orcamento = {"espera": 0, "limite": relogio.agora + gb.MINIMO_CHAMADA - 1}

    (dados, modelo, logs), esperas = com_esperas_registradas(lambda: com_relogio(lambda: gb.gemini(cliente, "P", orcamento), relogio))

    assert dados is None and modelo == "" and cliente.chamadas == []
    assert orcamento["esgotado"] is True


def teste_prazo_esgotado_manda_os_lotes_seguintes_para_as_regras():
    dossier = dossier_falso(14)
    relogio = Relogio()
    chamadas = []

    def falso_gemini(cliente, prompt, orcamento=None):
        chamadas.append(prompt)
        relogio.agora += 990  # o primeiro lote consome quase todo o prazo
        itens = [{"fonte": d["fonte"], "titulo": "x", "boletins_confirmados": []} for d in dossier if f'"{d["fonte"]}"' in prompt]
        return {"itens": itens}, MODELOS_TESTE[0], [{"status": "sucesso"}]

    original = gb.gemini
    gb.gemini = falso_gemini
    try:
        (unido, modelos, registro, falharam), esperas = com_esperas_registradas(
            lambda: com_relogio(lambda: gb.classificar(None, "P", "\nC\n", dossier, limite=relogio.agora + 1000), relogio)
        )
    finally:
        gb.gemini = original

    assert len(chamadas) == 1, "lote fora do prazo nao vai a IA"
    assert [r["situacao"] for r in registro] == ["classificado", "fora_do_prazo", "fora_do_prazo"], registro
    assert falharam == [d["fonte"] for d in dossier[gb.LOTE_FONTES:]], falharam
    assert len(unido["itens"]) == gb.LOTE_FONTES
    assert esperas == [], f"sem prazo para o proximo lote, nao espera o intervalo: {esperas}"
    cascata = gb.resumo_cascata(registro)
    assert [l["modelo"] for l in cascata["lotes"]][1:] == ["fora do prazo", "fora do prazo"]
    assert cascata["lotes_sem_modelo"] == 2


def teste_etapa_da_ia_diz_o_que_seguiu_pelas_regras():
    registro = [
        {"lote": 1, "fontes": ["A", "B"], "modelo": MODELOS_TESTE[0], "situacao": "classificado", "tentativas": [{"status": "erro", "tipo_erro": "tempo"}, {"status": "sucesso"}]},
        {"lote": 2, "fontes": ["Receita", "Pagina"], "modelo": "", "situacao": "falhou", "tentativas": []},
        {"lote": 3, "fontes": ["BC"], "modelo": "", "situacao": "fora_do_prazo", "tentativas": []},
    ]
    material = [{"fonte": "Receita", "estruturado": True}, {"fonte": "BC", "estruturado": True}, {"fonte": "Pagina", "estruturado": False}]

    etapa = gb.resumo_etapa_ia(registro, 1500, 1499.6, material)

    assert etapa["situacao"] == "parcial"
    assert (etapa["lotes_classificados"], etapa["lotes_que_falharam"], etapa["lotes_fora_do_prazo"]) == (1, 1, 1)
    assert etapa["chamadas_sem_resposta"] == 1 and etapa["prazo_s"] == 1500
    assert set(etapa["fontes_nao_classificadas"]) == {"Receita", "Pagina", "BC"}
    bc = gb.motivo_fonte_nao_classificada(etapa["fontes_nao_classificadas"]["BC"])
    assert bc.startswith("A etapa da IA passou do prazo") and bc.endswith("seguiram pelas regras sem IA."), bc
    pagina = gb.motivo_fonte_nao_classificada(etapa["fontes_nao_classificadas"]["Pagina"])
    assert "falhou em todos os modelos" in pagina and pagina.endswith("não foi lida."), pagina
    assert gb.resumo_etapa_ia(registro[1:], 60, 60, material)["situacao"] == "sem_ia"
    assert gb.resumo_etapa_ia(registro[:1], 60, 60, material)["situacao"] == "completa"
    assert gb.resumo_etapa_ia([], 60, 0, material)["situacao"] == "completa", "sem dossier nao ha o que classificar"


def teste_log_do_workflow_mostra_o_andamento():
    texto = (BASE / ".github" / "workflows" / "boletim.yml").read_text(encoding="utf-8")
    assert 'PYTHONUNBUFFERED: "1"' in texto, "sem isso o log do passo so aparece no fim"
    assert texto.count("GEMINI_MODEL: ${{ vars.GEMINI_MODEL }}") == 3


def teste_listagem_dinamica_vazia_nao_extrai_menus_nem_rodape():
    base = "https://www.gov.br/aneel/pt-br/assuntos/noticias"
    menu_gigante = "".join(
        f"<li><a href='https://www.gov.br/aneel/pt-br/assuntos/tema-{i}'>Tema Institucional {i} da Agencia</a></li>"
        for i in range(40)
    )
    html_texto = (
        f"<html><body><nav id='main-navigation'><ul>{menu_gigante}</ul></nav>"
        f"<div id='content-core'><h1>Notícias</h1><p>Pesquisar Notícias</p>"
        f"<p>Resultados da pesquisa:</p><p>Carregando</p></div>"
        f"<footer id='portal-footer'><ul>{menu_gigante}</ul></footer></body></html>"
    )
    cliente = ClienteHttpFalso({base: (200, html_texto)})
    fonte = {"fonte": "ANEEL | Últimas Notícias", "categoria": "Energia e Recursos", "url": base, "coleta": "html"}
    try:
        cd.coletar(cliente, fonte, INICIO, FIM)
        raise AssertionError("listagem com Carregando deveria falhar em coleta_direta")
    except cd.FalhaColeta as erro:
        assert erro.tipo == "conteudo_nao_extraido", erro.tipo

    # Se o Firecrawl tambem receber a tela de Carregando, nao entra no dossier nem vira menu.
    fc = FirecrawlFalso({base: "Notícias\nPesquisar Notícias\nResultados da pesquisa:\nCarregando\n" + "Menu " * 200}, {})
    material, _ = gb.coletar(fc, [fonte], INICIO, FIM, pausa=0, cliente=cliente, coletor=cd.coletar)
    assert material[0]["status"] == "conteudo_nao_extraido", material[0]
    dossier, processadas = gb.montar_dossier(material)
    assert dossier == []
    assert processadas[0]["status"] == "conteudo_nao_extraido"


def teste_cvm_carregando_com_busca_aproveita_descobertas():
    base = "https://www.gov.br/cvm/pt-br/assuntos/noticias"
    html_texto = (
        "<div id='content-core'><p>Pesquisar Notícias</p><p>Resultados da pesquisa: Carregando</p></div>"
        "<footer id='portal-footer'><a href='https://www.gov.br/cvm/pt-br/assuntos/governanca'>Governança</a></footer>"
    )
    cliente = ClienteHttpFalso({base: (200, html_texto)})
    fonte = {"fonte": "CVM | Notícias", "categoria": "Financeiro", "url": base, "coleta": "html", "busca": True}
    fc = FirecrawlFalso(
        {base: "Pesquisar Notícias\nResultados da pesquisa:\nCarregando\n" + "Texto " * 150},
        {"www.gov.br/cvm/pt-br": [("https://www.gov.br/cvm/pt-br/assuntos/noticias/cvm-edita-resolucao", "CVM edita resolução", "Nova norma.")]},
    )
    material, buscas = gb.coletar(fc, [fonte], INICIO, FIM, pausa=0, cliente=cliente, coletor=cd.coletar)
    assert buscas[0]["executada"] and buscas[0]["resultados"] == 1
    dossier, processadas = gb.montar_dossier(material)
    assert len(dossier) == 1 and "cvm-edita-resolucao" in dossier[0]["conteudo"]
    assert processadas[0]["status"] == "ok" and processadas[0]["conteudo_da_busca_complementar"]


def teste_pagina_legitima_sem_data_e_sem_marcador_dinamico_e_preservada():
    base = "https://www.gov.br/mme/pt-br/assuntos/conselhos-e-comites/cnpe/comunicacoes"
    html_texto = (
        "<div id='content-core'>"
        f"<a href='{base}/resolucao-cnpe-1'>Resolução CNPE nº 1 estabelece novas diretrizes de biocombustíveis</a>"
        f"<a href='{base}/resolucao-cnpe-2'>Resolução CNPE nº 2 aprova cronograma de leilões de capacidade</a>"
        "</div><footer id='portal-footer'><a href='https://www.gov.br/mme/pt-br/acesso-a-informacao'>Acesso</a></footer>"
    )
    cliente = ClienteHttpFalso({base: (200, html_texto)})
    coleta = cd.coletar(cliente, {"fonte": "CNPE", "url": base, "coleta": "html"}, INICIO, FIM)
    assert coleta["listadas"] == 2
    assert all(p["enviar"] and p["data"] == "" for p in coleta["publicacoes"])


def teste_extracao_de_data_ignora_lei_citada_antes_da_data_da_consulta():
    base = "https://www.gov.br/anp/pt-br/assuntos/consultas-e-audiencias-publicas/consulta-audiencia-publica"
    html_texto = (
        "<div id='content-core'>"
        f"<p><a href='{base}/2026/consulta-26-2026'>Consulta e Audiência Públicas nº 26/2026</a></p>"
        "<p>Objetivo: receber contribuições sobre proposta de resolução nos termos previstos na Lei nº 15.075, de 26 de dezembro de 2024, para contratos de E&amp;P.</p>"
        "<p>Consulta pública: 30/09/2026 a 15/10/2026</p>"
        "<p>Audiência Pública: 21/10/2026</p>"
        "</div>"
    )
    cliente = ClienteHttpFalso({f"{base}/2026": (200, html_texto)})
    coleta = cd.coletar(cliente, {"fonte": "ANP | Consultas", "url": base, "coleta": "anp_ano"}, INICIO, FIM)
    assert coleta["listadas"] == 1
    pub = coleta["publicacoes"][0]
    assert pub["data"] == "2026-09-30", pub
    assert pub["na_janela"] and pub["enviar"], pub


def teste_deteccao_de_erros_de_origem_e_mma_sem_credito_firecrawl():
    # Cloudflare 520, Bad Gateway e template JS vazio (ONS)
    assert gb.falha_conteudo("Error 520 Cloudflare origin web server Ray ID: abc")[0] == "erro_conteudo_origem"
    assert gb.falha_conteudo("<html><body><pre>Bad Gateway</pre></body></html>")[0] == "erro_conteudo_origem"
    assert gb.falha_conteudo("# Notícias\nNenhum item encontrado\n- [{{texto}}](https://x/{{link}})")[0] == "conteudo_nao_extraido"
    # CCEE com Loading... em carrossel mas com publicacoes nao falha
    assert cd.detectar_falha_conteudo("Notícia real 10/10/2026 Loading...", publicacoes=[{"titulo": "x"}]) == ("", "")

    # MMA retornando Conteudo Restrito na coleta direta nao gasta Firecrawl
    url_mma = "https://www.gov.br/mma/pt-br/assuntos/noticias/ultimas-noticias"
    html_restrito = "<div id='content-core'><h1>Conteúdo Restrito</h1><p>É necessário autenticar para visualizar essa página.</p></div>"
    cliente = ClienteHttpFalso({url_mma: (200, html_restrito)})
    fc = FirecrawlFalso({}, {})
    fonte = {"fonte": "Ministério do Meio Ambiente | Notícias", "categoria": "Ambiental", "url": url_mma, "coleta": "html"}
    material, _ = gb.coletar(fc, [fonte], INICIO, FIM, pausa=0, cliente=cliente, coletor=cd.coletar)
    assert fc.coletas == [], f"nao devia gastar Firecrawl em Conteudo Restrito: {fc.coletas}"
    assert material[0]["status"] == "erro_conteudo_origem"


def teste_anp_ano_usa_url_do_ano_no_fallback_e_apara_menu_govbr():
    base = "https://www.gov.br/anp/pt-br/composicao/diretoria-colegiada/pautas-atas"
    url_2026 = f"{base}/2026"
    fonte = {"fonte": "ANP | Pautas", "categoria": "Energia", "url": base, "coleta": "anp_ano", "pagina_inteira": True}

    def coletor_timeout(cliente, f, inicio, fim):
        raise cd.FalhaColeta("página de 2026: The read operation timed out", url_fallback=url_2026)

    menu = "[Ir para o Conteúdo](https://www.gov.br/anp#c)\n" + ("- [Menu](https://www.gov.br/anp/menu)\n" * 1000)
    corpo = "\n# Pautas e Atas 2026\n" + ("Ata da reunião ordinária realizada em 30/09/2026.\n" * 30)
    fc = FirecrawlFalso({url_2026: menu + corpo}, {})
    material, _ = gb.coletar(fc, [fonte], INICIO, FIM, pausa=0, cliente=object(), coletor=coletor_timeout)
    assert fc.coletas == [url_2026], f"fallback deveria usar {url_2026}, usou {fc.coletas}"
    assert material[0]["url_coletada"] == url_2026
    assert material[0]["pagina"].startswith("# Pautas e Atas 2026"), material[0]["pagina"][:80]


def teste_receita_aceita_linhas_sem_href_e_fallback_filtra_orgaos():
    url = "http://normas.receita.fazenda.gov.br/sijut2consulta/consulta.action?p=1"
    html_sem_link = """<table><tbody>
    <tr><td>Tipo do ato</td><td>Nº</td><td>Órgão</td><td>Publicação</td><td>Ementa</td></tr>
    <tr><td>Ato Declaratório Executivo</td><td>71</td><td>ALF/BHE</td><td>30/09/2026</td><td>Habilita no Repetro.</td></tr>
    <tr><td>Solução de Consulta</td><td>210</td><td>Cosit</td><td>30/09/2026</td><td>Interpreta legislação tributária.</td></tr>
    </tbody></table>"""
    linhas = cd.ler_linhas_receita(html_sem_link, url_padrao=url)
    assert len(linhas) == 2 and all(p["url"] == url for p in linhas), linhas

    itens = [
        {"fonte": "Receita Federal | Normas", "titulo": "Ato Declaratório Executivo N° 71 - ALF/BHE", "boletins": ["direito-tributario"]},
        {"fonte": "Receita Federal | Normas", "titulo": "Solução de Consulta N° 210 - Cosit", "boletins": ["direito-tributario"]},
    ]
    fontes = [{"fonte": "Receita Federal | Normas", "orgaos": ["RFB", "Cosit", "Corat"]}]
    processadas = [{"fonte": "Receita Federal | Normas", "metodo_usado": "firecrawl", "queda_firecrawl": True}]
    excl = gb.filtrar_orgaos_fallback(itens, fontes, processadas)
    assert excl == {"Receita Federal | Normas": {"ALF": 1}}, excl
    assert "exclusao_editorial_automatica" in itens[0]
    assert "exclusao_editorial_automatica" not in itens[1]


def teste_relatorio_cobertura_separa_cinco_estados_e_auditoria_html():
    import gerar_auditoria_html as auditoria_html

    ativas = [
        {"fonte": "Fonte Funcionando", "categoria": "Tributário", "coleta": "html"},
        {"fonte": "Fonte Sem Novidades", "categoria": "Energia", "coleta": "html"},
        {"fonte": "Fonte Falha Tecnica", "categoria": "Energia", "coleta": "firecrawl"},
        {"fonte": "Fonte Nao Extraida", "categoria": "Energia", "coleta": "html"},
        {"fonte": "Fonte Estruturada IA Falhou", "categoria": "Ambiental", "coleta": "email"},
    ]
    suspensas = [{"fonte": "MME | Consultas Públicas", "categoria": "Energia", "coleta": "mme_consultas", "motivo_suspensao": "Aguardando testes", "reativar_em": ""}]
    processadas = [
        {"fonte": "Fonte Funcionando", "status": "ok", "metodo_usado": "html", "publicacoes_listadas": 3, "publicacoes_na_janela": 1, "publicacoes_enviadas": 1, "tamanho_chars": 1200},
        {"fonte": "Fonte Sem Novidades", "status": "ok", "metodo_usado": "html", "sem_publicacao_na_janela": True, "publicacoes_listadas": 10, "publicacoes_na_janela": 0, "publicacoes_enviadas": 0, "tamanho_chars": 0},
        {"fonte": "Fonte Falha Tecnica", "status": "erro_conteudo_origem", "metodo_usado": "firecrawl", "erro": "Cloudflare 520", "tamanho_chars": 1200},
        {"fonte": "Fonte Nao Extraida", "status": "conteudo_nao_extraido", "metodo_usado": "firecrawl", "erro": "Listagem dinâmica não carregada (Carregando).", "tamanho_chars": 900},
        {"fonte": "Fonte Estruturada IA Falhou", "status": "ok", "metodo_usado": "email", "publicacoes_listadas": 4, "publicacoes_na_janela": 4, "publicacoes_enviadas": 4, "tamanho_chars": 2000},
    ]
    itens = [
        {"fonte": "Fonte Funcionando", "titulo": "Norma 1", "boletins": ["direito-tributario"]},
        {"fonte": "Fonte Estruturada IA Falhou", "titulo": "Portaria X", "boletins": ["ambiental-esg"]},
    ]
    etapa_ia = {"fontes_nao_classificadas": {"Fonte Estruturada IA Falhou": {"situacao": "falhou", "lote": 2, "publicacoes_seguem_pelas_regras": True}}}
    cov = gb.montar_cobertura_fontes(ativas, suspensas, processadas, itens, etapa_ia, {"Fonte Nao Extraida"}, {"Fonte Sem Novidades"})
    assert cov["resumo"] == {
        "funcionando": 2,
        "sem_novidades": 1,
        "falha_tecnica": 1,
        "conteudo_nao_extraido": 1,
        "suspensa": 1,
        "total": 6,
    }, cov["resumo"]
    por_nome = {r["fonte"]: r for r in cov["fontes"]}
    assert por_nome["Fonte Estruturada IA Falhou"]["estado_cobertura"] == "funcionando"
    assert por_nome["Fonte Estruturada IA Falhou"]["status_ia"] == "falhou"
    assert por_nome["MME | Consultas Públicas"]["estado_cobertura"] == "suspensa"

    boletim_falso = {
        "boletins_config": {"nomes_radares": gb.NOMES, "boletins_disponiveis": gb.SLUGS, "fontes_em_defeso": [{"fonte": "MME | Consultas Públicas", "motivo": "Aguardando testes", "reativar_em": ""}]},
        "itens": itens,
        "validacao_fontes": [],
        "cobertura_fontes": cov,
        "fontes_sem_resultado": [{"fonte": "Fonte Nao Extraida", "motivo": "Carregando"}],
        "fontes_sem_publicacao_hoje": [{"fonte": "Fonte Sem Novidades", "motivo": "Sem itens"}],
        "fontes_com_erro_tecnico": [{"fonte": "Fonte Falha Tecnica", "motivo": "Cloudflare 520"}],
        "estatisticas_por_boletim": {},
        "auditoria": {},
    }
    log_falso = {"fontes_processadas": processadas, "cobertura_fontes": cov, "resultado": {}}
    html_out = auditoria_html.renderizar_auditoria(boletim_falso, log_falso)
    for rotulo in ("Resumo de cobertura", "Funcionando", "Sem novidades", "Falha técnica", "Conteúdo não extraído", "Suspensa", "MME | Consultas Públicas"):
        assert rotulo in html_out, rotulo


def teste_cascata_pula_modelo_indisponivel_404_e_prioriza_funcional():
    """
    Modelos 404/inexistentes nao sao chamados de novo em lotes seguintes e o
    modelo funcional responde primeiro sem desperdicar backoff.
    """
    m = MODELOS_TESTE
    cliente = ClienteFalso({
        m[0]: [ErroFalso(404, "MODEL_NOT_FOUND")],
        m[1]: [ErroFalso(504, "DEADLINE_EXCEEDED")],
        m[2]: [{"itens": []}],
    })
    dossier = dossier_falso(12)
    (unido, modelos, registro, falharam), esperas = com_esperas_registradas(
        lambda: gb.classificar(cliente, "P", "\nC\n", dossier)
    )
    assert modelos == [m[2], m[2]] and falharam == []
    # Lote 1: m[0] (404), m[1] (504), m[2] (ok). Lote 2: direto em m[2].
    assert cliente.chamadas == [m[0], m[1], m[2], m[2]], cliente.chamadas
    assert esperas == [gb.INTERVALO_LOTES], esperas


def teste_cascata_ultimo_recurso_tenta_modelo_transitorio_se_todos_falharem():
    """
    Se todos os modelos ativos falharem, modelos com erro transitorio anterior
    sao tentados uma vez como ultimo recurso (sem backoff) e reabilitados se
    responderem; modelos 404 continuam excluidos.
    """
    m = MODELOS_TESTE
    cliente = ClienteFalso({
        m[0]: [ErroFalso(404, "NOT_FOUND")],
        m[1]: [{"itens": []}],
        m[2]: [ErroFalso(429, "RESOURCE_EXHAUSTED")],
        m[3]: [ErroFalso(429, "RESOURCE_EXHAUSTED")],
        m[4]: [ErroFalso(429, "RESOURCE_EXHAUSTED")],
    })
    orcamento = {
        "espera": gb.TETO_ESPERA_SOBRECARGA,
        "modelos_indisponiveis": {m[0]: "inexistente", m[1]: "sobrecarga"},
    }
    (dados, modelo, _), esperas = com_esperas_registradas(
        lambda: gb.gemini(cliente, "P", orcamento)
    )
    # m[0] (404) nunca e chamado; m[2..4] falham; m[1] responde como ultimo recurso.
    assert m[0] not in cliente.chamadas
    assert modelo == m[1]
    assert m[1] not in orcamento["modelos_indisponiveis"]
    assert esperas == []


def teste_lotes_balanceados_por_volume_de_caracteres():
    """
    Fontes grandes e pequenas sao balanceadas por caracteres respeitando
    MAX_CHARS_LOTE e LOTE_FONTES, sem perder nenhuma fonte.
    """
    dossier = [
        {"fonte": f"Grande {i}", "conteudo": "x" * 22_000} for i in range(3)
    ] + [
        {"fonte": f"Pequena {i}", "conteudo": "y" * 2_000} for i in range(6)
    ]
    lotes = gb.lotes_de(dossier, gb.LOTE_FONTES, max_chars=45_000)
    assert len(lotes) >= 2
    assert all(len(lote) <= gb.LOTE_FONTES for lote in lotes)
    for lote in lotes:
        chars = sum(gb._tamanho_item_dossier(x) for x in lote)
        assert chars <= 45_000, f"lote excedeu teto: {chars}"
    todas = [x["fonte"] for lote in lotes for x in lote]
    assert sorted(todas) == sorted(x["fonte"] for x in dossier)


def teste_separacao_falhas_coleta_e_classificacao():
    """
    Fontes coletadas normalmente cujo lote Gemini falhou vao para
    fontes_com_falha_classificacao e NAO para fontes_com_erro_tecnico.
    """
    processadas = [
        {"fonte": "MMA | Notícias", "status": "erro_conteudo_origem", "erro": "Conteúdo restrito"},
        {"fonte": "ANEEL | Últimas Notícias", "status": "ok"},
        {"fonte": "CVM | Notícias", "status": "ok"},
    ]
    etapa_ia = {
        "fontes_nao_classificadas": {
            "ANEEL | Últimas Notícias": {"situacao": "fora_do_prazo", "lote": 4, "publicacoes_seguem_pelas_regras": True},
            "CVM | Notícias": {"situacao": "falhou", "lote": 5, "publicacoes_seguem_pelas_regras": False},
        }
    }
    erros_coleta, falhas_ia = gb.separar_falhas_coleta_e_classificacao(
        processadas, etapa_ia, ["MMA | Notícias", "ANEEL | Últimas Notícias", "CVM | Notícias"]
    )
    assert [e["fonte"] for e in erros_coleta] == ["MMA | Notícias"]
    assert [f["fonte"] for f in falhas_ia] == ["ANEEL | Últimas Notícias", "CVM | Notícias"]
    assert falhas_ia[0]["situacao"] == "fora_do_prazo"
    assert falhas_ia[1]["situacao"] == "falhou"


def teste_relevancia_editorial_apenas_informativa_nao_altera_selecao():
    """
    A classificacao de relevancia e natureza e apenas informativa: nunca
    exclui noticias nem altera 'boletins' ou 'boletins_rejeitados', mesmo
    quando marcada como 'baixa'.
    """
    import gerar_auditoria_html

    item_ia_baixa = {
        "fonte": "ANEEL | Últimas Notícias",
        "titulo": "Nota informativa setorial",
        "resumo": "Comunicado sobre cronograma.",
        "boletins": ["regulatorio-oleo-gas"],
        "boletins_rejeitados": [{"boletim": "ambiental-esg", "motivo": "Indireto."}],
        "relevancia_editorial": "baixa",
        "natureza_ato": "noticia_setorial",
        "motivo_relevancia": "Sem alteracao normativa.",
    }
    item_heuristica_norma = {
        "fonte": "ANP | Notícias",
        "titulo": "ANP publica Resolução nº 999 sobre biocombustíveis",
        "resumo": "Nova norma regula comercializacao.",
        "boletins": ["regulatorio-oleo-gas"],
        "boletins_rejeitados": [],
    }
    item_heuristica_cp = {
        "fonte": "CVM | Notícias",
        "titulo": "CVM abre consulta pública sobre fundos de investimento",
        "resumo": "Prazo de 30 dias para manifestacoes.",
        "boletins": ["mercado-capitais-fundos"],
        "boletins_rejeitados": [],
    }

    itens = [item_ia_baixa, item_heuristica_norma, item_heuristica_cp]
    for it in itens:
        gb.classificar_relevancia_informativa(it)

    # Nenhuma selecao de Radar foi alterada e nenhum item foi excluido.
    assert item_ia_baixa["boletins"] == ["regulatorio-oleo-gas"]
    assert item_ia_baixa["boletins_rejeitados"] == [{"boletim": "ambiental-esg", "motivo": "Indireto."}]
    assert item_ia_baixa["relevancia_editorial"] == "baixa"
    assert item_ia_baixa["relevancia_origem"] == "ia"

    assert item_heuristica_norma["relevancia_editorial"] == "alta"
    assert item_heuristica_norma["natureza_ato"] == "norma_ou_regulacao"
    assert item_heuristica_norma["relevancia_origem"] == "heuristica"

    assert item_heuristica_cp["relevancia_editorial"] == "alta"
    assert item_heuristica_cp["natureza_ato"] == "consulta_ou_audiencia_publica"

    resumo = gb.resumo_relevancia_editorial(itens)
    assert resumo["relevancia"] == {"alta": 2, "media": 0, "baixa": 1}

    boletim = {
        "data_execucao": "2026-04-14",
        "janela_aplicada": {"inicio": "2026-04-13", "fim": "2026-04-14"},
        "itens": itens,
        "fontes_com_erro_tecnico": [{"fonte": "MMA | Notícias", "motivo": "Erro HTTP"}],
        "fontes_com_falha_classificacao": [{"fonte": "ANEEL | Últimas Notícias", "situacao": "fora_do_prazo", "motivo": "Prazo IA"}],
        "boletins_config": {"boletins_disponiveis": gb.SLUGS, "nomes_radares": gb.NOMES},
        "auditoria": {"relevancia_editorial_distribuicao": resumo},
    }
    html = gerar_auditoria_html.renderizar_auditoria(boletim, {})
    assert "Erros técnicos de coleta" in html
    assert "Falhas de classificação (IA)" in html
    assert "Relevância editorial (informativa)" in html


def teste_mme_coleta_preserva_id_paginacao_e_datas_ausentes():
    """
    Coleta simulada do MME preserva id_consulta_mme para 243 e 242, deduplica
    o mesmo ID, aceita dtPublicadoDou ausente, para ao sair da janela e falha
    se atingir limite de paginas ainda dentro da janela.
    """
    import datetime
    import coleta_direta

    paginas = {
        0: {
            "content": [
                {"id": 243, "titulo": "Flexibilidade operativa do SIN", "dtPublicadoDou": "2026-11-27", "area": "SEE", "status": "Aberta", "dtInicio": "2026-11-27", "dtFim": "2026-12-27"},
                {"id": 242, "titulo": "Revisão do Luz para Todos", "dtPublicadoDou": None, "area": "SEE", "status": "Aberta", "dtInicio": "2026-11-26", "dtFim": "2026-12-26"},
                {"id": 243, "titulo": "Flexibilidade operativa do SIN (duplicada)", "dtPublicadoDou": "2026-11-27"},
            ] + [
                {"id": 240 - i, "titulo": f"Consulta intermediaria {240 - i}", "dtPublicadoDou": "2026-11-26"}
                for i in range(17)
            ],
            "last": False,
            "totalPages": 3,
        },
        1: {
            "content": [
                {"id": 210, "titulo": "Consulta antiga fora da janela", "dtPublicadoDou": "2026-11-01"},
            ],
            "last": False,
            "totalPages": 3,
        },
    }
    chamadas = []

    def falso_post(cliente, pagina, tamanho=20):
        chamadas.append(pagina)
        return paginas[pagina]

    original = coleta_direta._mme_post
    coleta_direta._mme_post = falso_post
    try:
        res = coleta_direta.coleta_mme_consultas(
            None,
            {"fonte": "MME | Consultas Públicas"},
            datetime.date(2026, 11, 25),
            datetime.date(2026, 11, 27),
        )
    finally:
        coleta_direta._mme_post = original

    assert chamadas == [0, 1], chamadas
    por_id = {p["id_consulta_mme"]: p for p in res["publicacoes"]}
    assert 243 in por_id and 242 in por_id
    assert sum(p["id_consulta_mme"] == 243 for p in res["publicacoes"]) == 1
    assert por_id[243]["data"] == "2026-11-27"
    assert por_id[242]["data"] == ""
    assert por_id[243]["url"] == coleta_direta.MME_PORTAL
    assert por_id[242]["url"] == coleta_direta.MME_PORTAL

    # Paginas repetidas (API ignora pageNumber) devem parar sem loop infinito.
    chamadas_rep = []

    def falso_post_repetido(cliente, pagina, tamanho=20):
        chamadas_rep.append(pagina)
        return {
            "content": [
                {"id": 243 - i, "titulo": f"Consulta {243 - i}", "dtPublicadoDou": "2026-11-27"}
                for i in range(20)
            ],
            "last": False,
        }

    coleta_direta._mme_post = falso_post_repetido
    try:
        res_rep = coleta_direta.coleta_mme_consultas(
            None,
            {"fonte": "MME | Consultas Públicas"},
            datetime.date(2026, 11, 25),
            datetime.date(2026, 11, 27),
        )
    finally:
        coleta_direta._mme_post = original
    assert chamadas_rep == [0, 1], chamadas_rep
    assert len(res_rep["publicacoes"]) == 20

    # 10 paginas cheias dentro da janela devem falhar explicitamente.
    def falso_post_infinito(cliente, pagina, tamanho=20):
        base_id = 1000 - pagina * 20
        return {
            "content": [
                {"id": base_id - i, "titulo": f"Consulta {base_id - i}", "dtPublicadoDou": "2026-11-27"}
                for i in range(20)
            ],
            "last": False,
        }

    coleta_direta._mme_post = falso_post_infinito
    try:
        try:
            coleta_direta.coleta_mme_consultas(
                None,
                {"fonte": "MME | Consultas Públicas"},
                datetime.date(2026, 11, 25),
                datetime.date(2026, 11, 27),
            )
            raise AssertionError("deveria falhar ao atingir limite de paginas na janela")
        except coleta_direta.FalhaColeta as erro:
            assert "limite de páginas" in str(erro)
    finally:
        coleta_direta._mme_post = original


def teste_mme_preserva_id_e_deduplica_na_classificacao_e_recuperacao():
    """
    Itens MME devolvidos pela IA sem id_consulta_mme recebem o ID extraido do
    titulo, duplicatas do mesmo ID sao eliminadas e a consulta 242 nao devolvida
    pela IA e recuperada sem colidir com a 243 na mesma URL.
    """
    import coleta_direta

    portal = coleta_direta.MME_PORTAL
    itens_ia = [
        {"fonte": "MME | Consultas Públicas", "titulo": "Consulta Pública MME nº 243: Flexibilidade operativa", "url": portal, "boletins": ["regulatorio-oleo-gas"]},
        {"fonte": "MME | Consultas Públicas", "titulo": "Consulta Pública MME nº 243: Flexibilidade operativa (duplicata)", "url": portal, "boletins": ["regulatorio-oleo-gas"]},
    ]
    itens = gb.preservar_e_deduplicar_mme(itens_ia)
    assert len(itens) == 1
    assert itens[0]["id_consulta_mme"] == 243

    material = [{
        "fonte": "MME | Consultas Públicas",
        "categoria": "Energia e Recursos",
        "estruturado": True,
        "dou": False,
        "publicacoes": [
            {"id_consulta_mme": 243, "titulo": "Consulta Pública MME nº 243: Flexibilidade operativa", "url": portal, "data": "2026-11-27", "descricao": "Desc 243", "enviar": True, "na_janela": True},
            {"id_consulta_mme": 242, "titulo": "Consulta Pública MME nº 242: Revisão do Luz para Todos", "url": portal, "data": "", "descricao": "Desc 242", "enviar": True, "na_janela": True},
        ],
    }]
    novos, _ = gb.publicacoes_nao_devolvidas(material, itens, "modelo-falso")
    assert len(novos) == 1
    assert novos[0]["id_consulta_mme"] == 242
    itens = gb.preservar_e_deduplicar_mme(itens + novos)
    assert [i["id_consulta_mme"] for i in itens] == [243, 242]


def teste_seis_lotes_nao_esgotam_orcamento_no_primeiro_lote():
    """
    Em 6 lotes consecutivos, um Lote 1 com falha total nao consome todos os
    180 s de espera: os lotes seguintes continuam tendo orcamento de backoff
    para superar picos transitorios (429/503), e o lote 1 e retomado no mesmo
    ciclo com o modelo funcional comprovado.
    """
    m = MODELOS_TESTE
    lite = "gemini-5.0-flash-lite"
    roteiro = {
        m[0]: [ErroFalso(503, "UNAVAILABLE")],
        m[1]: [
            ErroFalso(503, "UNAVAILABLE"),
            ErroFalso(503, "UNAVAILABLE"),
            ErroFalso(429, "RESOURCE_EXHAUSTED"),
            {"itens": []},
        ],
        m[2]: [ErroFalso(503, "UNAVAILABLE")],
        m[3]: [ErroFalso(503, "UNAVAILABLE")],
        m[4]: [ErroFalso(503, "UNAVAILABLE")],
        lite: [
            ErroFalso(503, "UNAVAILABLE"),
            ErroFalso(429, "RESOURCE_EXHAUSTED"),
            {"itens": [{"fonte": "Fonte 6", "titulo": "ok", "boletins_confirmados": []}]},
        ],
    }
    cliente = ClienteFalso(roteiro, catalogo=[m[1], m[2], m[3], m[4], lite])
    dossier = dossier_falso(36)  # 6 lotes de 6 fontes

    (unido, modelos, registro, falharam), _ = com_esperas_registradas(
        lambda: gb.classificar(cliente, "P", "\nC\n", dossier)
    )
    assert registro[0]["situacao"] == "classificado" and registro[0].get("recuperado") is True, registro[0]
    assert registro[0]["espera_por_sobrecarga_s"] == 30, registro[0]
    assert registro[1]["situacao"] == "classificado", registro[1]
    assert registro[1]["espera_por_sobrecarga_s"] == 15, registro[1]
    assert [r["situacao"] for r in registro] == ["classificado"] * 6
    assert falharam == []
    assert modelos == [m[1]] * 6
    total_espera = sum(r["espera_por_sobrecarga_s"] for r in registro)
    assert total_espera == 45 <= gb.TETO_ESPERA_SOBRECARGA


def teste_seis_lotes_evita_repeticao_de_modelos_404_504_e_persistentes():
    """
    Simula 6 lotes consecutivos com erros 404, 429, 503 e 504:
    - Modelos 404 e 504 sao tentados apenas 1 vez em toda a execucao;
    - Modelos que falham tambem no ultimo recurso viram 'persistente' e os
      lotes seguintes fazem apenas 1 sonda rotativa por lote sem chamar alias cego.
    """
    m = MODELOS_TESTE
    lite = "gemini-5.0-flash-lite"
    cliente = ClienteFalso(
        {
            "gemini-6.5-flash": [ErroFalso(404, "NOT_FOUND")],
            m[1]: [ErroFalso(504, "DEADLINE_EXCEEDED")],
            m[2]: [ErroFalso(429, "RESOURCE_EXHAUSTED")],
            m[3]: [ErroFalso(503, "UNAVAILABLE")],
            lite: [ErroFalso(503, "UNAVAILABLE")],
        },
        catalogo=[m[1], m[2], m[3], "gemini-6.5-flash", lite],
    )
    dossier = dossier_falso(36)  # 6 lotes
    (unido, modelos, registro, falharam), _ = com_esperas_registradas(
        lambda: gb.classificar(cliente, "P", "\nC\n", dossier)
    )

    assert unido is None and len(registro) == 6
    assert cliente.chamadas.count("gemini-6.5-flash") == 1, cliente.chamadas
    assert cliente.chamadas.count(m[1]) == 1, cliente.chamadas
    assert "gemini-flash-latest" not in cliente.chamadas
    for indice_lote in (2, 3, 4, 5):
        assert len(registro[indice_lote]["tentativas"]) == 1, registro[indice_lote]
    resumo = gb.resumo_cascata(registro)
    indisp = resumo.get("modelos_indisponiveis") or {}
    assert indisp.get("gemini-6.5-flash") == "inexistente"
    assert indisp.get(m[1]) == "tempo"
    assert indisp.get(lite) == "persistente"
    assert resumo["espera_por_sobrecarga_s"] <= gb.TETO_ESPERA_SOBRECARGA


def teste_fallback_gemini_3_5_flash_lite_em_sobrecarga_dos_flash():
    """
    Reproduz o cenario de 02/12/2026 em 6 lotes: GEMINI_MODEL com 404 e todos
    os modelos Flash padrao em 503, mas gemini-3.5-flash-lite disponivel.
    Todos os 6 lotes sao classificados pelo Flash-Lite e os Lotes 2..6 vao
    direto a ele sem tentar novamente os modelos em 503.
    """
    m = MODELOS_TESTE
    lite = "gemini-5.0-flash-lite"
    cliente = ClienteFalso(
        {
            "gemini-config-antigo": [ErroFalso(404, "NOT_FOUND")],
            m[0]: [ErroFalso(503, "UNAVAILABLE")],
            m[1]: [ErroFalso(503, "UNAVAILABLE")],
            m[2]: [ErroFalso(503, "UNAVAILABLE")],
            lite: [{"itens": [{"fonte": "Fonte 0", "titulo": "Classificado pelo Lite", "boletins_confirmados": []}]}],
        },
        catalogo=[m[1], m[2], lite],
    )
    dossier = dossier_falso(36)  # 6 lotes
    anterior = os.environ.get("GEMINI_MODEL")
    os.environ["GEMINI_MODEL"] = "gemini-config-antigo"
    try:
        (unido, modelos, registro, falharam), _ = com_esperas_registradas(
            lambda: gb.classificar(cliente, "P", "\nC\n", dossier)
        )
    finally:
        if anterior is None:
            os.environ.pop("GEMINI_MODEL", None)
        else:
            os.environ["GEMINI_MODEL"] = anterior

    assert falharam == []
    assert modelos == [lite] * 6
    assert unido is not None and len(unido["itens"]) == 6
    # Nos Lotes 2..6, faz exatamente 1 chamada por lote direto ao Flash-Lite!
    for r in registro[1:]:
        assert len(r["tentativas"]) == 1 and r["modelo"] == lite, r
    assert cliente.chamadas.count("gemini-config-antigo") == 1
    assert sum(r["espera_por_sobrecarga_s"] for r in registro) <= 30


def teste_classificar_ignora_fontes_com_erro_coleta_e_preserva_reprocessamento():
    """
    Fontes com falha de coleta ('erro_tecnico' no dossier) nao gastam chamadas
    ao Gemini nem criam lotes fantasmas, preservando o dossier em disco para
    '--reprocessar'.
    """
    dossier_misto = [
        {"fonte": "Destaques do D.O.U.", "categoria": "Legislação", "url": "https://in.gov.br", "conteudo": "", "erro_tecnico": "URL rejected"},
        {"fonte": "B3 | Ofícios", "categoria": "Financeiro", "url": "https://b3.com.br", "conteudo": "", "erro_tecnico": "Cloudflare"},
        {"fonte": "ANP | Notícias", "categoria": "Energia", "url": "https://gov.br/anp", "conteudo": "Noticia valida " * 30},
    ]
    cliente = ClienteFalso({
        MODELOS_TESTE[0]: [{"itens": [{"fonte": "ANP | Notícias", "titulo": "Ato ANP", "boletins_confirmados": []}]}],
    })
    (unido, modelos, registro, falharam), _ = com_esperas_registradas(
        lambda: gb.classificar(cliente, "P", "\nC\n", dossier_misto)
    )
    assert len(registro) == 1
    assert registro[0]["fontes"] == ["ANP | Notícias"]
    assert falharam == []
    assert len(cliente.chamadas) == 1

    # Se todas as entradas do dossier tiverem erro_tecnico, nenhuma chamada ao Gemini e feita.
    so_erros = dossier_misto[:2]
    cliente_vazio = ClienteFalso({})
    (unido_vazio, modelos_vazios, reg_vazio, falh_vazio), _ = com_esperas_registradas(
        lambda: gb.classificar(cliente_vazio, "P", "\nC\n", so_erros)
    )
    assert cliente_vazio.chamadas == []
    assert reg_vazio == [] and falh_vazio == [] and unido_vazio["itens"] == []


# ---------------------------------------------------------------------------
# Matriz editorial EXCLUIR / AMBIGUO / MANTER (sinais A e B, Filtro 1 intacto)
# ---------------------------------------------------------------------------


def _definicao_bcb_real():
    import datetime
    hoje = datetime.date(2026, 12, 2)
    agora = datetime.datetime(2026, 12, 2, 9, 0, tzinfo=datetime.timezone.utc)
    fontes = gb.fontes_execucao(agora - datetime.timedelta(days=1), agora, hoje)
    return next(f for f in fontes if f["fonte"] == "Banco Central | Normas")


def teste_matriz_editorial_casos_sinteticos_e_ajuste_sistema():
    casos = [
        # Palavra juridica isolada (LGPD / Lei 13.709 / STF / Resolucao 175) NAO protege.
        ("Universidade realiza seminário sobre a LGPD", "Evento discutiu a Lei 13.709/2018.", "EXCLUIR"),
        ("Palestra analisa decisão do STF sobre ICMS", "Especialistas comentaram o julgamento.", "EXCLUIR"),
        ("CVM 50 anos: painel discute Resolução 175", "Painelistas comentaram a norma.", "EXCLUIR"),
        # Contexto + predicado performativo de ato concreto -> AMBIGUO (mantem Radar + alerta).
        ("Em seminário, ANPD anuncia consulta pública sobre IA", "", "AMBIGUO"),
        ("Presidente sanciona lei do licenciamento em cerimônia no Planalto", "", "AMBIGUO"),
        ("Anvisa realiza webinar e prorroga prazo da consulta pública 1.200", "", "AMBIGUO"),
        # Colisoes lexicais protegidas -> MANTER.
        ("Congresso Nacional aprova MP do setor elétrico", "", "MANTER"),
        ("Encontro de contas: Receita regulamenta compensação", "", "MANTER"),
        ("Concurso de credores no STJ define ordem de pagamento", "", "MANTER"),
        ("Sistema Cantareira", "Resolução regula uso da água.", "MANTER"),
        # Ajuste A: indisponibilidade de sistema sem impacto -> EXCLUIR; com prazo/obrigacao/protocolo -> AMBIGUO.
        ("Receita Federal interrompe sistema do CNPJ para implantação de novos módulos cadastrais",
         "O Fisco federal paralisou a plataforma de registros corporativos para atualizar as ferramentas.", "EXCLUIR"),
        ("Instabilidade no AVA Visa", "Equipe técnica atua na normalização.", "EXCLUIR"),
        ("Indisponibilidade do SEI suspende prazos e protocolos administrativos",
         "O órgão informou que prazos processuais foram suspensos.", "AMBIGUO"),
        ("Instabilidade no portal da Receita afeta cumprimento de obrigações acessórias",
         "Contribuintes relatam erro na entrega de declarações.", "AMBIGUO"),
        # Objeto interno anula verbo performativo.
        ("ANPD assina contrato com Cebraspe e confirma banca como organizadora do 1º concurso da Agência",
         "A ANPD assinou contrato com o Cebraspe para definir a banca organizadora de seu primeiro concurso público.", "EXCLUIR"),
    ]
    for titulo, resumo, esperado in casos:
        it = {"fonte": "Tributário.com", "titulo": titulo, "resumo": resumo}
        res = gb.avaliar_criterio_editorial(it)
        assert res["decisao"] == esperado, f"{titulo!r}: esperado {esperado}, veio {res}"

        # Confirma comportamento de aplicar_exclusao_editorial sobre Radares ja filtrados.
        finais = ["direito-tributario"]
        depois = gb.aplicar_exclusao_editorial(it, finais)
        if esperado == "EXCLUIR":
            assert depois == []
            assert it.get("exclusao_editorial_automatica")
            assert it.get("radares_elegiveis_antes_da_exclusao") == ["direito-tributario"]
            assert "alerta_editorial" not in it
        elif esperado == "AMBIGUO":
            assert depois == ["direito-tributario"], f"AMBIGUO nunca remove Radar: {titulo!r}"
            assert it.get("alerta_editorial")
            assert "exclusao_editorial_automatica" not in it
        else:
            assert depois == ["direito-tributario"]
            assert "exclusao_editorial_automatica" not in it and "alerta_editorial" not in it


def teste_matriz_editorial_bcb_rotineiro_ambiguos_e_atos_normativos():
    defin = _definicao_bcb_real()
    casos = [
        # Rotineiros B5 -> EXCLUIR
        ("Comunicado N° 46.424", "Divulga o resultado de leilões de swap.", "EXCLUIR"),
        ("Comunicado N° 46.421", "Divulga o valor da Unidade Padrão de Capital (UPC).", "EXCLUIR"),
        ("Comunicado N° 46.413", "Divulga as Taxas Básicas Financeiras (TBF), os Redutores \"R\" e as Taxas Referenciais (TR) relativos a 1 de dezembro de 2026.", "EXCLUIR"),
        ("Comunicado N° 46.412", "Divulga as condições de oferta pública para a realização de operações compromissadas com instituições financeiras participantes do módulo Oferta Pública (Ofpub).", "EXCLUIR"),
        ("Comunicado N° 46.408", "Comunica a ativação dos certificados digitais do Banco Central do Brasil, para uso exclusivo nos ambientes de homologação e de produção do SPI/ICOM, DICT e ARQ, na Rede do Sistema Financeiro Nacional (RSFN).", "EXCLUIR"),
        # Ajuste B: aprovacoes individuais de dirigentes (46.416 e 46.402) -> AMBIGUO (nao excluir)
        ("Comunicado N° 46.416", "Divulga nome aprovado de pessoas eleitas/nomeadas para cargos de órgãos estatutários ou contratuais de sociedades autorizadas a funcionar pelo Banco Central do Brasil.", "AMBIGUO"),
        ("Comunicado N° 46.402", "Divulga nome aprovado de pessoas eleitas/nomeadas para cargos de órgãos estatutários ou contratuais de sociedades autorizadas a funcionar pelo Banco Central do Brasil.", "AMBIGUO"),
        # Atos com efeito externo/procedimental ou normativos -> MANTER
        ("Comunicado N° 46.409", "Divulga nome de pessoas com interesse em assumir a condição de controladores de instituição de pagamento, conforme consta do pedido de alteração de controle de 13 de novembro de 2025.", "MANTER"),
        ("Comunicado N° 46.404", "Divulga a Taxa Legal (TLm), o Fator Selicm e o Fator IPCAm referentes a dezembro de 2026.", "MANTER"),
        ("Comunicado N° 46.415", "Prorroga o prazo para conclusão de inquérito.", "MANTER"),
        ("Comunicado N° 46.414", "Divulga, para fins de recebimento de eventuais objeções, nomes de pessoas eleitas ou nomeadas para ocupar cargos de administração em instituições autorizadas a funcionar.", "MANTER"),
        ("Instrução Normativa BCB N° 791", "Dispõe sobre procedimento a ser observado por cooperativa de crédito.", "MANTER"),
        ("Resolução BCB N° 500", "Divulga o resultado de leilões de swap e altera regra.", "MANTER"),
        # Comunicado com modelo rotineiro + verbo normativo extra -> AMBIGUO
        ("Comunicado N° 46.999", "Divulga o resultado de leilões de swap e altera regra de margem.", "AMBIGUO"),
    ]
    for titulo, resumo, esperado in casos:
        it = {"fonte": "Banco Central | Normas", "titulo": titulo, "resumo": resumo}
        res = gb.avaliar_criterio_editorial(it, definicao=defin)
        assert res["decisao"] == esperado, f"{titulo}: esperado {esperado}, veio {res}"
        depois = gb.aplicar_exclusao_editorial(it, ["mercado-capitais-fundos"], definicao=defin)
        if esperado == "EXCLUIR":
            assert depois == [] and it.get("exclusao_editorial_automatica")
        elif esperado == "AMBIGUO":
            assert depois == ["mercado-capitais-fundos"] and it.get("alerta_editorial")
        else:
            assert depois == ["mercado-capitais-fundos"]


def teste_fallback_sem_ia_nao_reintroduz_excluidos_editorialmente():
    import sugestao_sem_ia as ss
    defin_bcb = _definicao_bcb_real()
    fontes = {
        "Banco Central | Normas": defin_bcb,
        "Unico | Noticias": {"url": "https://unico.gov.br"},
    }
    filtro1 = {
        "Banco Central | Normas": ["mercado-capitais-fundos", "direito-tributario"],
        "Unico | Noticias": ["propriedade-intelectual"],
    }
    com_secao = {k: set(v) for k, v in filtro1.items()}
    termos = ss.termos_do_prompt(gb.PROMPT.read_text(encoding="utf-8"))
    sugestor = ss.Sugestor(termos, filtro1, com_secao, fontes, gb.NOMES)

    # 1) BCB swap sem IA: ja barrado pela exclusao editorial E tambem por Sugestor.excluida().
    item_bcb_swap = {
        "fonte": "Banco Central | Normas",
        "titulo": "Comunicado N° 46.424",
        "resumo": "Divulga o resultado de leilões de swap.",
        "boletins": [],
        "nao_classificada_pela_ia": True,
    }
    assert sugestor.sugerir(item_bcb_swap)["radares"] == []
    gb.aplicar_exclusao_editorial(item_bcb_swap, [], definicao=defin_bcb)

    # 2) Fonte de 1 Radar (matriz) excluida editorialmente (evento sobre LGPD).
    item_evento = {
        "fonte": "Unico | Noticias",
        "titulo": "Universidade realiza seminário sobre a LGPD",
        "resumo": "Debate sobre a Lei 13.709/2018.",
        "boletins": [],
        "nao_classificada_pela_ia": True,
    }
    gb.aplicar_exclusao_editorial(item_evento, [], definicao=None)
    assert item_evento.get("exclusao_editorial_automatica")
    assert sugestor.sugerir(item_evento)["radares"] == []

    # 3) Item AMBIGUO (46.416) continua elegivel para sugestao/revisao humana.
    item_bcb_amb = {
        "fonte": "Banco Central | Normas",
        "titulo": "Comunicado N° 46.416",
        "resumo": "Divulga nome aprovado de pessoas eleitas/nomeadas para cargos de órgãos estatutários ou contratuais de sociedades autorizadas a funcionar pelo Banco Central do Brasil.",
        "boletins": [],
        "nao_classificada_pela_ia": True,
    }
    gb.aplicar_exclusao_editorial(item_bcb_amb, [], definicao=defin_bcb)
    assert item_bcb_amb.get("alerta_editorial") and "exclusao_editorial_automatica" not in item_bcb_amb

    itens = [item_bcb_swap, item_evento, item_bcb_amb]
    ss.distribuir(itens, sugestor, "gemini-3.5-flash-lite", gb.NOMES)
    assert item_bcb_swap["boletins"] == []
    assert item_evento["boletins"] == []
    assert item_bcb_amb["boletins"] == ["mercado-capitais-fundos"]
    assert gb.identificar_candidatos_revisao(itens) == []
    assert gb.resgatar_por_escassez(itens, 5) == []
    assert len(itens) == 3


def teste_relevancia_baixa_nao_exclui_e_padroes_natureza_offline():
    # Ajuste D: relevancia 'baixa' sozinha nao exclui noticia setorial.
    it_qav = {
        "fonte": "iNFRA Energia",
        "titulo": "Petrobras reajusta preço do querosene de aviação em 0,8%",
        "resumo": "A Petrobras elevou em R$ 0,05 por litro o valor do QAV.",
        "boletins": ["regulatorio-oleo-gas"],
        "relevancia_editorial": "baixa",
        "natureza_ato": "noticia_setorial",
    }
    depois = gb.aplicar_exclusao_editorial(it_qav, list(it_qav["boletins"]))
    assert depois == ["regulatorio-oleo-gas"]
    gb.classificar_relevancia_informativa(it_qav)
    assert it_qav["relevancia_editorial"] == "baixa" and it_qav["boletins"] == ["regulatorio-oleo-gas"]

    # Heuristica offline reconhece verbos normativos e esclarecimentos.
    it_norma = {"fonte": "Tributário.com", "titulo": "O CONFAZ regulamenta a manutenção de incentivos de ICMS", "resumo": ""}
    gb.classificar_relevancia_informativa(it_norma)
    assert it_norma["natureza_ato"] == "norma_ou_regulacao" and it_norma["relevancia_editorial"] == "alta"

    it_veda = {"fonte": "Tributário.com", "titulo": "Sefaz-SP veda uso de NF-e complementar consolidada", "resumo": ""}
    gb.classificar_relevancia_informativa(it_veda)
    assert it_veda["natureza_ato"] == "norma_ou_regulacao"

    it_escl = {"fonte": "Tributário.com", "titulo": "Sefaz-SP esclarece incidência do ICMS no café cru", "resumo": ""}
    gb.classificar_relevancia_informativa(it_escl)
    assert it_escl["natureza_ato"] == "orientacao_ou_nota_tecnica"


def teste_regressao_154_itens_reais_02_12_e_invariancia_filtro1():
    import copy, datetime
    caminho = BASE / "output" / "boletim.json"
    if not caminho.exists():
        return
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    if dados.get("data_execucao") != "2026-12-02" or len(dados.get("itens", [])) != 154:
        return

    hoje = datetime.date(2026, 12, 2)
    agora = datetime.datetime(2026, 12, 2, 9, 0, tzinfo=datetime.timezone.utc)
    fontes = gb.fontes_execucao(agora - datetime.timedelta(days=1), agora, hoje)
    defs = {" ".join(gb.sem_acento(f.get("fonte", "")).lower().split()): f for f in fontes}

    itens_proc = []
    com_radar_antes = com_radar_depois = 0
    ambiguos = []
    for orig in dados["itens"]:
        it = copy.deepcopy(orig)
        it.pop("exclusao_editorial_automatica", None)
        it.pop("alerta_editorial", None)
        finais = list(orig.get("boletins") or [])
        permitidos = set(gb.MAPA.get(gb.chave_fonte(it.get("fonte", "")), []))
        assert set(finais) <= permitidos
        if finais:
            com_radar_antes += 1
        defin = defs.get(" ".join(gb.sem_acento(it.get("fonte", "")).lower().split()))
        novos = gb.aplicar_exclusao_editorial(it, finais, definicao=defin)
        # Invariante do Filtro 1: nunca acrescenta Radar nem sai da matriz.
        assert set(novos) <= set(finais) <= permitidos
        it["boletins"] = novos
        if novos:
            com_radar_depois += 1
        if it.get("alerta_editorial"):
            ambiguos.append(it["titulo"])
        itens_proc.append(it)

    # Nenhum item e removido do JSON.
    assert len(itens_proc) == 154
    assert com_radar_antes == 140 and com_radar_depois == 103
    # Os 3 casos ambiguos esperados (46.416, 46.402 e INPI Indicacoes Geograficas).
    assert any("46.416" in t for t in ambiguos)
    assert any("46.402" in t for t in ambiguos)
    assert any("Indicações Geográficas" in t for t in ambiguos)
    assert len(ambiguos) == 3
    # Prompt mantem Regra 5 com distincao ato concreto x referencia contextual e exemplo LGPD.
    texto_prompt = gb.PROMPT.read_text(encoding="utf-8")
    assert "Ato jurídico concreto" in texto_prompt
    assert "Referência contextual" in texto_prompt
    assert "seminário sobre a LGPD" in texto_prompt


# ---------------------------------------------------------------------------
# Auditoria de cobertura de fontes (Etapa F: 15 cenarios offline)
# ---------------------------------------------------------------------------


class ClienteCoberturaFalso:
    """Cliente HTTP deterministico (GET e POST JSON) com suporte a redirecionamento."""

    def __init__(self, get_rotas=None, post_fn=None):
        self.get_rotas = get_rotas or {}
        self.post_fn = post_fn
        self.gets = []
        self.posts = []
        self.requisicoes = 0

    def baixar(self, url, aceitar=None, extras=None):
        self.gets.append(url)
        self.requisicoes += 1
        achado = (404, "", url)
        if url in self.get_rotas:
            bruto = self.get_rotas[url]
            achado = (*bruto, url) if len(bruto) == 2 else bruto
        else:
            for padrao, bruto in self.get_rotas.items():
                if url.startswith(padrao):
                    achado = (*bruto, url) if len(bruto) == 2 else bruto
                    break
        status, texto, url_final = achado
        return {
            "url": url,
            "status": status,
            "erro": "" if status == 200 else f"HTTP {status}",
            "tipo": "application/json" if texto.lstrip().startswith(("{", "[")) else "text/html",
            "bytes": len(texto),
            "ms": 0,
            "url_final": url_final,
            "texto": texto,
            "corpo": texto.encode("utf-8"),
            "bloqueio": cd._bloqueio(status, texto),
        }

    def post_json(self, url, payload, extras=None):
        self.posts.append((url, payload, extras))
        self.requisicoes += 1
        status, dados = self.post_fn(url, payload) if self.post_fn else (404, {})
        texto = dados if isinstance(dados, str) else json.dumps(dados, ensure_ascii=False)
        return {
            "url": url,
            "status": status,
            "erro": "" if status == 200 else f"HTTP {status}",
            "tipo": "application/json",
            "bytes": len(texto),
            "ms": 0,
            "url_final": url,
            "texto": texto,
            "corpo": texto.encode("utf-8"),
            "bloqueio": cd._bloqueio(status, texto),
        }


def teste_api_receita_json_paginacao_coautores_e_janela_vazia():
    """
    Valida a API publica de Normas da Receita Federal:
    - filtro DD/MM/AAAA em dataPublicacao e paginacao ate quantidadePaginas;
    - coautores centrais ('RFB / CGIBS', 'PGFN / RFB') aceitos vs unidades locais
      ('ALF/MNS', 'Disit/SRRF08') excluidas com rastreabilidade;
    - reconstrucao de URL canonica por idAto quando urlVisualizacao vem vazia;
    - sonda de saude em janela vazia (sem falso erro de 'zero publicacoes');
    - upgrade automatico de 'consulta.action' quando retorna shell SPA Angular.
    """
    import datetime

    ini = datetime.date(2026, 12, 1)
    fim = datetime.date(2026, 12, 2)
    orgaos_cfg = ["RFB", "Cosit", "Corat", "Subsecretaria de Tributação e Contencioso"]

    paginas_api = {
        1: {
            "atos": [
                {
                    "idAto": 169985,
                    "tipoAto": {"nomeTipoAto": "Ato Conjunto"},
                    "numeroAto": "9",
                    "orgaos": [{"siglaOrgao": "RFB"}, {"siglaOrgao": "CGIBS"}],
                    "dataPublicacao": "02/12/2026",
                    "ementa": "<p>Institui o Piloto da Nota Fiscal da CBS e do IBS.</p>",
                    "urlVisualizacao": "http://normas.receita.fazenda.gov.br/sijut2consulta/link.action?idAto=169985",
                },
                {
                    "idAto": 169984,
                    "tipoAto": {"nomeTipoAto": "Portaria Conjunta"},
                    "numeroAto": "15",
                    "orgaos": [{"siglaOrgao": "PGFN"}, {"siglaOrgao": "RFB"}],
                    "dataPublicacao": "02/12/2026",
                    "ementa": "Regulamenta transação tributária federal.",
                    "urlVisualizacao": "",
                },
            ],
            "quantidadePaginas": 2,
            "quantidadeTotal": 4,
        },
        2: {
            "atos": [
                # Repete 169985 para provar deduplicacao entre paginas + 2 unidades locais
                {
                    "idAto": 169985,
                    "tipoAto": {"nomeTipoAto": "Ato Conjunto"},
                    "numeroAto": "9",
                    "orgaos": [{"siglaOrgao": "RFB"}, {"siglaOrgao": "CGIBS"}],
                    "dataPublicacao": "02/12/2026",
                    "ementa": "Duplicado.",
                    "urlVisualizacao": "http://normas.receita.fazenda.gov.br/sijut2consulta/link.action?idAto=169985",
                },
                {
                    "idAto": 169980,
                    "tipoAto": {"nomeTipoAto": "Ato Declaratório Executivo"},
                    "numeroAto": "88",
                    "orgaos": [{"siglaOrgao": "ALF/MNS"}],
                    "dataPublicacao": "01/12/2026",
                    "ementa": "Alfândega de Manaus.",
                    "urlVisualizacao": "",
                },
                {
                    "idAto": 169979,
                    "tipoAto": {"nomeTipoAto": "Solução de Consulta"},
                    "numeroAto": "8012",
                    "orgaos": [{"siglaOrgao": "Disit/SRRF08"}],
                    "dataPublicacao": "01/12/2026",
                    "ementa": "Solução vinculada da 8ª Região Fiscal.",
                    "urlVisualizacao": "",
                },
            ],
            "quantidadePaginas": 2,
            "quantidadeTotal": 4,
        },
    }

    cliente = ClienteCoberturaFalso(
        post_fn=lambda _u, p: (200, paginas_api[p["paginacaoPaginaAtual"]])
    )
    fonte = {
        "fonte": "Receita Federal | Normas",
        "categoria": "Tributário",
        "url": "https://normas.receita.fazenda.gov.br/pesquisa",
        "coleta": "receita",
        "orgaos": orgaos_cfg,
    }
    res = cd.api_receita(cliente, fonte, ini, fim, paginas=6, por_pagina=2)
    assert len(cliente.posts) == 2, cliente.posts
    assert cliente.posts[0][1]["dataInicio"] == "01/12/2026"
    assert cliente.posts[0][1]["dataFim"] == "02/12/2026"
    assert res["listadas"] == 4

    for p in res["publicacoes"]:
        p["na_janela"] = True
        p["enviar"] = True
    excl = cd.filtrar_por_orgao(res["publicacoes"], orgaos_cfg)
    assert excl == {"ALF": 1, "Disit": 1}, excl
    enviados = [p for p in res["publicacoes"] if p["enviar"]]
    assert [p["titulo"] for p in enviados] == [
        "Ato Conjunto RFB / CGIBS nº 9",
        "Portaria Conjunta PGFN / RFB nº 15",
    ]
    assert enviados[1]["url"] == "https://normasinternet2.receita.fazenda.gov.br/#/consulta/externa/169984"

    # Janela vazia: sonda de saude confirma indice ativo -> sem_publicacao_na_janela sem falso erro.
    def post_janela_vazia(_u, payload):
        if payload.get("dataInicio"):
            return 200, {"atos": [], "quantidadePaginas": 0, "quantidadeTotal": 0}
        return 200, {"atos": [{"idAto": i, "tipoAto": {"nomeTipoAto": "IN"}, "numeroAto": str(i), "dataPublicacao": "28/11/2026"} for i in range(5)], "quantidadeTotal": 5000}

    cliente_vazio = ClienteCoberturaFalso(post_fn=post_janela_vazia)
    fc = FirecrawlFalso({}, {})
    material, _ = gb.coletar(
        fc, [fonte], ini, fim, pausa=0, cliente=cliente_vazio,
        historico={"Receita Federal | Normas": 20}, coletor=cd.coletar,
    )
    assert not fc.coletas, "janela vazia com sonda saudavel nao deve acionar Firecrawl"
    _, processadas = gb.montar_dossier(material)
    assert processadas[0]["sem_publicacao_na_janela"] is True
    assert processadas[0]["publicacoes_listadas"] == 5

    # Upgrade automatico se URL legada consulta.action devolver SPA Angular sem <table>.
    spa_html = "<!doctype html><html><body><app-root></app-root></body></html>"
    url_legada = "http://normas.receita.fazenda.gov.br/sijut2consulta/consulta.action?p=1"
    cliente_spa = ClienteCoberturaFalso(
        get_rotas={url_legada: (200, spa_html)},
        post_fn=lambda _u, _p: (200, paginas_api[1]),
    )
    res_spa = cd.coletar(
        cliente_spa,
        {"fonte": "Receita Federal | Normas", "url": url_legada, "coleta": "receita"},
        ini, fim,
    )
    assert len(cliente_spa.posts) == 1 and res_spa["listadas"] == 2


def teste_volto_redirecionamento_paginacao_e_hora_iso():
    """
    Valida api_volto para portais gov.br migrados para Plone 6 Volto:
    - redirecionamento automatico quando o caminho antigo (/noticias) retorna 404
      na ++api++ e redireciona para /central-de-conteudos/noticias (caso ANTAQ);
    - paginacao multi-pagina via b_start ate sair da janela;
    - extracao de horario em fuso de Brasilia e remocao de /++api++ na URL final.
    """
    import datetime

    ini = datetime.date(2026, 12, 1)
    fim = datetime.date(2026, 12, 2)
    api_antiga = "https://www.gov.br/antaq/++api++/pt-br/noticias/@search"
    url_antiga = "https://www.gov.br/antaq/pt-br/noticias"
    url_nova = "https://www.gov.br/antaq/pt-br/central-de-conteudos/noticias"
    api_p1 = (
        "https://www.gov.br/antaq/++api++/pt-br/central-de-conteudos/noticias/@search"
        "?portal_type=News%20Item&sort_on=effective&sort_order=descending&b_size=2"
        "&metadata_fields=effective&metadata_fields=created&metadata_fields=Description"
    )
    api_p2 = api_p1.replace("&b_size=2", "&b_size=2&b_start=2")

    p1 = json.dumps({
        "items_total": 4,
        "items": [
            {"@id": "https://www.gov.br/antaq/++api++/pt-br/noticias/n1", "@type": "News Item", "title": "Notícia 1", "description": "Desc 1", "effective": "2026-12-02T14:30:00+00:00"},
            {"@id": "https://www.gov.br/antaq/++api++/pt-br/noticias/n2", "@type": "News Item", "title": "Notícia 2", "description": "Desc 2", "effective": "2026-12-01T12:15:00-03:00"},
        ],
    })
    p2 = json.dumps({
        "items_total": 4,
        "items": [
            {"@id": "https://www.gov.br/antaq/++api++/pt-br/noticias/n2", "@type": "News Item", "title": "Notícia 2 dup", "description": "Desc 2", "effective": "2026-12-01T12:15:00-03:00"},
            {"@id": "https://www.gov.br/antaq/++api++/pt-br/noticias/n0", "@type": "News Item", "title": "Notícia antiga", "description": "Desc 0", "effective": "2026-11-28T09:00:00-03:00"},
        ],
    })
    cliente = ClienteCoberturaFalso({
        api_p2: (200, p2),
        api_p1: (200, p1),
        api_antiga: (404, "{}"),
        url_antiga: (200, "<html></html>", url_nova),
    })
    res = cd.api_volto(cliente, {"fonte": "ANTAQ | Notícias", "url": url_antiga}, ini, fim, b_size=2, max_paginas=5)
    assert res["listadas"] == 3
    assert [p["url"] for p in res["publicacoes"]] == [
        "https://www.gov.br/antaq/pt-br/noticias/n1",
        "https://www.gov.br/antaq/pt-br/noticias/n2",
        "https://www.gov.br/antaq/pt-br/noticias/n0",
    ]
    assert res["publicacoes"][0]["hora"] == "11:30"
    assert res["publicacoes"][1]["hora"] == "12:15"
    assert [p["na_janela"] for p in res["publicacoes"]] == [True, True, False]


def teste_paginacao_html_bcb_e_wordpress_sem_duplicar():
    """
    Garante paginacao completa sem duplicacao em listagem_html (?b_start:int=),
    api_bcb (startrow=100) e wordpress (page=2 + intersecao com HTML).
    """
    import datetime

    ini = datetime.date(2026, 12, 1)
    fim = datetime.date(2026, 12, 2)

    # 1) listagem_html com paginacao Plone (?b_start:int=10)
    itens_p1 = "".join(
        f'<article><a href="https://www.gov.br/mma/pt-br/noticias/noticia-dezembro-{i:02d}">'
        f'Ministério publica portaria ambiental número {i:02d} de 2026</a>'
        f'<span>02/12/2026 10h00</span></article>'
        for i in range(10)
    )
    html_p1 = f'<html><body><div id="content-core">{itens_p1}<a href="?b_start:int=10">Próximo</a></div></body></html>'
    html_p2 = (
        '<html><body><div id="content-core">'
        '<article><a href="https://www.gov.br/mma/pt-br/noticias/noticia-dezembro-10">'
        'Ministério abre consulta pública sobre inspeção veicular</a><span>01/12/2026 18h00</span></article>'
        '<article><a href="https://www.gov.br/mma/pt-br/noticias/noticia-novembro-99">'
        'Notícia anterior fora da janela de coleta</a><span>29/11/2026 09h00</span></article>'
        '</div></body></html>'
    )
    base_mma = "https://www.gov.br/mma/pt-br/noticias"
    cli_html = ClienteCoberturaFalso({
        f"{base_mma}?b_start:int=10": (200, html_p2),
        base_mma: (200, html_p1),
    })
    res_html = cd.listagem_html(cli_html, {"fonte": "MMA", "url": base_mma}, ini, fim)
    assert res_html["listadas"] == 12
    assert sum(1 for p in res_html["publicacoes"] if p["na_janela"]) == 11

    # 2) api_bcb com mais de 100 normativos na janela (startrow=0 -> startrow=100)
    lote_bcb_1 = [
        {"Titulo": f"Comunicado N° {46500 - i}", "Data": "2026-12-02T10:00:00Z", "Tipo": "Comunicado", "Numero": str(46500 - i), "Assunto": "Norma"}
        for i in range(100)
    ]
    lote_bcb_2 = [
        {"Titulo": "Resolução BCB N° 601", "Data": "2026-12-01T10:00:00Z", "Tipo": "Resolução BCB", "Numero": "601", "Assunto": "Câmbio"},
    ]

    def get_bcb(url):
        if "startrow=100" in url:
            return 200, json.dumps({"TotalRows": 101, "conteudo": lote_bcb_2})
        return 200, json.dumps({"TotalRows": 101, "conteudo": lote_bcb_1})

    cli_bcb = ClienteCoberturaFalso()
    cli_bcb.baixar = lambda url, aceitar=None, extras=None: {
        "url": url, "status": 200, "erro": "", "tipo": "application/json",
        "bytes": 100, "ms": 0, "url_final": url, "texto": get_bcb(url)[1], "corpo": b"", "bloqueio": "",
    }
    res_bcb = cd.api_bcb(cli_bcb, {"fonte": "BCB"}, ini, fim)
    assert res_bcb["listadas"] == 101

    # 3) wordpress paginando page=1 e page=2 e deduplicando item presente no HTML
    wp_html = (
        '<html><body><main>'
        '<a href="https://ccee.exemplo/post-1">CCEE divulga regras de comercialização para 2027</a> 02/12/2026'
        '</main></body></html>'
    )
    wp_p1 = json.dumps([
        {"date": "2026-12-02T11:00:00", "link": "https://ccee.exemplo/post-1/", "title": {"rendered": "CCEE divulga regras de comercialização para 2027"}, "excerpt": {"rendered": "Resumo 1"}},
        {"date": "2026-12-02T09:00:00", "link": "https://ccee.exemplo/post-2", "title": {"rendered": "CCEE publica despacho de garantias financeiras"}, "excerpt": {"rendered": "Resumo 2"}},
    ])
    wp_p2 = json.dumps([
        {"date": "2026-12-01T15:00:00", "link": "https://ccee.exemplo/post-3", "title": {"rendered": "CCEE aprova procedimento de comercialização"}, "excerpt": {"rendered": "Resumo 3"}},
    ])
    cli_wp = ClienteCoberturaFalso({
        "https://ccee.exemplo/wp-json/wp/v2/posts?per_page=2&page=2": (200, wp_p2),
        "https://ccee.exemplo/wp-json/wp/v2/posts?per_page=2": (200, wp_p1),
        "https://ccee.exemplo/noticias": (200, wp_html),
    })
    res_wp = cd.wordpress(cli_wp, {"fonte": "CCEE", "url": "https://ccee.exemplo/noticias"}, ini, fim, per_page=2)
    assert res_wp["listadas"] == 3, res_wp["publicacoes"]


def teste_anp_pautas_atas_extrai_todos_pdfs_contexto_e_fora_de_ordem():
    """
    Verifica a extracao completa de Pautas e Atas da Diretoria Colegiada da ANP:
    - rotulos curtos ('Pauta', 'Ata') sao preservados e contextualizados com a reuniao;
    - datas '(publicação em DD/MM/AAAA)' logo apos cada PDF prevalecem sobre datas vizinhas;
    - atas recem-publicadas fora de ordem cronologica (em reunioes antigas) e
      documentos sem data informada nao sao descartados;
    - no dossie real salvo da ANP, todos os documentos unicos do ano sao extraidos sem depender de quantidade historica fixa.
    """
    import datetime
    from urllib.parse import urlparse

    ini = datetime.date(2026, 12, 1)
    fim = datetime.date(2026, 12, 2)
    base = "https://www.gov.br/anp/pt-br/acesso-a-informacao/institucional/diretoria-colegiada/pautas-e-atas-de-reunioes-de-diretoria/2026"

    trecho_sintetico = f"""
* Reunião de Diretoria nº 1.196 - 04/12/2026
  * [Pauta]({base}/pauta-1196.pdf) (publicação em 30/11/2026)
  * [Pauta suplementar]({base}/pauta-1196-sup.pdf)
* Reunião de Diretoria nº 1.190 - 25/09/2026
  * [Pauta]({base}/pauta-1190.pdf) (publicação em 19/09/2026)
  * [Ata]({base}/ata-1190.pdf) (publicação em 02/12/2026)
  * [Resoluções de Diretoria aprovadas]({base}/rd-1190.pdf) (publicação em 30/09/2026)
  * [Pauta]({base}/pauta-1190.pdf) (publicação em 19/09/2026)
* [1]({base}?p=1)
* [Próximo]({base}?p=2)
"""
    pubs = cd.publicacoes_da_listagem(trecho_sintetico, base, ini, fim, indice_documentos=True)
    por_arq = {p["url"].rsplit("/", 1)[-1]: p for p in pubs}
    assert len(pubs) == len(por_arq) == 5
    assert set(por_arq) == {"pauta-1196.pdf", "pauta-1196-sup.pdf", "pauta-1190.pdf", "ata-1190.pdf", "rd-1190.pdf"}
    assert por_arq["pauta-1196.pdf"]["titulo"] == "Reunião de Diretoria nº 1.196 — Pauta"
    assert por_arq["pauta-1196.pdf"]["data"] == "2026-11-30"
    assert por_arq["pauta-1190.pdf"]["data"] == "2026-09-19"
    # Ata antiga publicada em 02/12/2026 (fora de ordem) entra na janela!
    assert por_arq["ata-1190.pdf"]["titulo"] == "Reunião de Diretoria nº 1.190 — Ata"
    assert por_arq["ata-1190.pdf"]["data"] == "2026-12-02" and por_arq["ata-1190.pdf"]["na_janela"] is True
    # Documento sem data continua sinalizado para envio/inspecao na pagina de indice.
    assert por_arq["pauta-1196-sup.pdf"]["data"] == ""

    # Fixture real do dossie atual, quando presente no repositorio.
    # Nao depende de quantidade historica fixa: compara os documentos extraidos
    # com todos os links de documento unicos presentes no proprio dossie salvo.
    dossie_real = BASE / "output" / "dossier" / "anp-pautas-e-atas-da-diretoria-colegiada.md"
    if dossie_real.exists():
        import re

        md = dossie_real.read_text(encoding="utf-8")
        prefixo_anp = (
            "https://www.gov.br/anp/pt-br/composicao/diretoria-colegiada/reunioes-da-diretoria-colegiada/"
            "pautas-atas-e-calendario-de-reunioes-da-diretoria-colegiada/"
        )
        m_ano = re.search(re.escape(prefixo_anp) + r"(20\d{2})/", md)
        if m_ano:
            base_real = f"{prefixo_anp}{m_ano.group(1)}"
            caminho_real = urlparse(base_real).path.lower() + "/"
            esperados_doc = {
                m.group(2).split("#")[0].rstrip("/").lower()
                for m in cd.LINK_MD.finditer(md)
                if urlparse(m.group(2)).path.rstrip("/").lower().startswith(caminho_real)
                and cd.DOCUMENTO_EXT.search(urlparse(m.group(2)).path)
                and not cd.TITULO_NAVEGACAO_CURTO.match(" ".join(m.group(1).split()))
                and len(" ".join(m.group(1).split())) >= 3
            }
            reais = [
                p for p in cd.publicacoes_da_listagem(md, base_real, ini, fim, indice_documentos=True)
                if urlparse(p["url"]).path.rstrip("/").lower().startswith(caminho_real)
            ]
            chaves_reais = [p["url"].split("#")[0].rstrip("/").lower() for p in reais]
            assert esperados_doc, "dossie real da ANP deveria conter documentos do ano"
            assert len(reais) == len(set(chaves_reais)), "documentos duplicados nao foram deduplicados"
            assert set(chaves_reais) == esperados_doc, (
                f"divergencia nos documentos extraidos do dossie ANP: "
                f"faltando={sorted(esperados_doc - set(chaves_reais))}, "
                f"extras={sorted(set(chaves_reais) - esperados_doc)}"
            )
            for p in reais:
                esperado_na_janela = bool(
                    p["data"] and ini <= datetime.date.fromisoformat(p["data"]) <= fim
                )
                assert p["na_janela"] is esperado_na_janela, p


def teste_ons_sharepoint_vazio_vira_conteudo_nao_extraido_sem_falso_sem_novidades():
    """
    Pagina JS/SharePoint (ex.: ONS | Noticias) que renderiza '# Notícias /
    Nenhum item encontrado' sem datas e sem filtro temporal na URL deve ser
    classificada como 'conteudo_nao_extraido' (e nunca como falso 'sem_novidades').
    """
    md_ons = "# Notícias\n\nPesquisar\n\nNenhum item encontrado\n"
    url_ons = "https://www.ons.org.br/paginas/imprensa/noticias"
    cat, motivo = cd.detectar_falha_conteudo(md_ons, url=url_ons)
    assert cat == "conteudo_nao_extraido" and "Nenhum item encontrado" in motivo

    # Já uma busca filtrada por data na URL que retorna 'Nenhum item encontrado' é legítima.
    cat_busca, _ = cd.detectar_falha_conteudo(
        md_ons, url="https://portal.exemplo.gov.br/busca?dtIni=01/12/2026&dtFim=02/12/2026"
    )
    assert cat_busca == ""

    # No pipeline completo (coletar -> montar_dossier), ONS cai em conteudo_nao_extraido.
    fc = FirecrawlFalso({url_ons: md_ons}, {})
    fonte_ons = {"fonte": "ONS | Notícias", "categoria": "Energia e Recursos", "url": url_ons}
    material, _ = gb.coletar(fc, [fonte_ons], INICIO, FIM, pausa=0)
    assert material[0]["status"] == "conteudo_nao_extraido"
    dossier, processadas = gb.montar_dossier(material)
    assert dossier == []
    assert processadas[0]["status"] == "conteudo_nao_extraido"


def teste_robots_txt_retenta_502_transitorio_e_respeita_disallow_post_e_get():
    """
    Cliente.regras() retenta 1 vez quando /robots.txt sofre 502/503 transitorio
    (evitando derrubar todas as fontes gov.br de uma vez) e bloqueia tanto GET
    quanto POST quando robots.txt proibe o caminho.
    """
    import email.message
    import io
    import urllib.error
    import urllib.request

    respostas_rede = {
        "https://transitorio.gov.br/robots.txt": [
            (502, "Bad Gateway"),
            (200, "User-agent: *\nAllow: /\n"),
        ],
        "https://transitorio.gov.br/dados": [(200, '{"ok": true}')],
        "https://restrito.gov.br/robots.txt": [
            (200, "User-agent: *\nDisallow: /api/privado\n"),
        ],
        "https://restrito.gov.br/api/privado": [(200, '{"nao_deve_chamar": true}')],
    }
    chamadas_rede = []

    class HandlerMemoria(urllib.request.BaseHandler):
        def https_open(self, req):
            url = req.full_url
            chamadas_rede.append((req.get_method(), url))
            fila = respostas_rede[url]
            codigo, corpo = fila.pop(0) if len(fila) > 1 else fila[0]
            hdrs = email.message.Message()
            hdrs["Content-Type"] = "text/plain; charset=utf-8"
            dados = corpo.encode("utf-8")
            if codigo >= 400:
                raise urllib.error.HTTPError(url, codigo, "Erro", hdrs, io.BytesIO(dados))
            resp = urllib.response.addinfourl(io.BytesIO(dados), hdrs, url, codigo)
            return resp

    esperas = []
    sleep_real = cd.time.sleep
    cd.time.sleep = esperas.append
    try:
        cli = cd.Cliente()
        abridor = urllib.request.OpenerDirector()
        abridor.add_handler(HandlerMemoria())
        abridor.add_handler(urllib.request.HTTPDefaultErrorHandler())
        cli.abridor = abridor

        r_ok = cli.post_json("https://transitorio.gov.br/dados", {"pagina": 1})
        assert r_ok["status"] == 200, r_ok
        assert chamadas_rede.count(("GET", "https://transitorio.gov.br/robots.txt")) == 2

        r_get_bloq = cli.baixar("https://restrito.gov.br/api/privado")
        r_post_bloq = cli.post_json("https://restrito.gov.br/api/privado", {"x": 1})
        assert r_get_bloq["status"] == "robots" and r_post_bloq["status"] == "robots"
        assert ("GET", "https://restrito.gov.br/api/privado") not in chamadas_rede
        assert ("POST", "https://restrito.gov.br/api/privado") not in chamadas_rede
    finally:
        cd.time.sleep = sleep_real


def teste_fatiamento_fonte_grande_reconciliacao_url_e_mesma_url_irmas():
    """
    Reproduz e protege contra as 3 perdas silenciosas identificadas na Etapa B:
    1. Fonte estruturada > 30.000 chars (42 itens Tributario.com com links de
       rastreamento longos) e fatiada em itens inteiros sem corte no meio;
    2. Item devolvido pela IA com titulo truncado e URL trocada pela de outro
       item e reconciliado com o titulo integral e a URL canonica coletada;
    3. Publicacoes irmas que compartilham legitimamente a mesma URL nao sao
       descartadas por colisao de URL em publicacoes_nao_devolvidas.
    """
    pubs_grandes = [
        {
            "titulo": (
                "Reforma tributária exige revisão imediata de contratos empresariais para absorver a CBS e o IBS"
                if i == 31
                else f"Notícia tributária número {i + 1:02d} sobre regulamentação complementar de tributos"
            ),
            "url": f"https://tracking.tributario.exemplo/click?id={i + 1:02d}&token={'x' * 720}",
            "data": "2026-12-02",
            "hora": "",
            "descricao": "Resumo completo da publicação coletada por newsletter.",
            "na_janela": True,
            "enviar": True,
        }
        for i in range(42)
    ]
    material_grande = [{
        "fonte": "Tributário.com",
        "categoria": "Tributário",
        "url": "",
        "status": "ok",
        "metodo": "email",
        "metodo_usado": "email",
        "estruturado": True,
        "publicacoes_listadas": 42,
        "publicacoes": pubs_grandes,
    }]
    dossier, processadas = gb.montar_dossier(material_grande)
    assert len(dossier) >= 2, "42 itens com URLs de 750 chars devem gerar 2+ fatias"
    assert len(processadas) == 1
    assert processadas[0]["publicacoes_enviadas"] == 42
    assert processadas[0]["conteudo_truncado"] is False
    assert all(len(fatia["conteudo"]) <= gb.MAX_CHARS for fatia in dossier)
    combinado = "\n".join(f["conteudo"] for f in dossier)
    for p in pubs_grandes:
        assert p["titulo"] in combinado and p["url"] in combinado

    # Reconciliacao: IA devolveu item #32 com titulo cortado e URL copiada do item #30 ([064] real de 02/12).
    itens_ia = [
        {
            "fonte": "Tributário.com",
            "titulo": pubs_grandes[29]["titulo"],
            "url": pubs_grandes[29]["url"],
            "boletins": ["direito-tributario"],
        },
        {
            "fonte": "Tributário.com",
            "titulo": "Reforma tributária exige revisão imediata de contratos empresariais para absorver a CBS e o I",
            "url": pubs_grandes[29]["url"],
            "boletins": ["direito-tributario"],
        },
    ]
    corrigidos = gb.reconciliar_metadados_estruturados(material_grande, itens_ia)
    assert corrigidos == 1
    assert itens_ia[1]["titulo"] == pubs_grandes[31]["titulo"]
    assert itens_ia[1]["url"] == pubs_grandes[31]["url"]

    # Duas publicacoes distintas compartilhando legitimamente a mesma URL:
    # se a IA devolveu apenas a primeira, a segunda e resgatada por publicacoes_nao_devolvidas.
    url_edicao = "https://boletim.exemplo.org/edicao-unica"
    material_url_comum = [{
        "fonte": "Portal da Reforma Tributária",
        "categoria": "Tributário",
        "estruturado": True,
        "dou": False,
        "publicacoes": [
            {"titulo": "Comitê Gestor aprova regimento interno provisório", "url": url_edicao, "data": "2026-12-02", "descricao": "Ato 1", "na_janela": True, "enviar": True},
            {"titulo": "Receita publica leiaute técnico da nota fiscal unificada", "url": url_edicao, "data": "2026-12-02", "descricao": "Ato 2", "na_janela": True, "enviar": True},
        ],
    }]
    devolvidos_parcial = [
        {"fonte": "Portal da Reforma Tributária", "titulo": "Comitê Gestor aprova regimento interno provisório", "url": url_edicao, "boletins": ["direito-tributario"]},
    ]
    resgatados, _ = gb.publicacoes_nao_devolvidas(material_url_comum, devolvidos_parcial, "modelo-falso")
    assert [r["titulo"] for r in resgatados] == ["Receita publica leiaute técnico da nota fiscal unificada"]


def teste_fontes_json_43_fontes_configuracao_pos_auditoria_e_filtro1_intacto():
    """
    Garante que todas as 43 fontes (40 em fontes.json + 3 dinamicas) estao
    presentes, com os coletores estruturados pos-auditoria configurados, e que
    o Filtro 1 (SLUGS, MAPA e templates) permanece 100% inalterado.
    """
    import datetime

    brutas = json.loads((BASE / "fontes.json").read_text(encoding="utf-8"))
    assert len(brutas) == 40, len(brutas)
    por_nome = {f["fonte"]: f for f in brutas}

    assert por_nome["CVM | Notícias"]["coleta"] == "volto" and por_nome["CVM | Notícias"].get("busca") is True
    assert por_nome["ANEEL | Últimas Notícias"]["coleta"] == "volto"
    assert por_nome["COAF | Notícias"]["coleta"] == "volto"
    assert por_nome["ANTAQ | Notícias"]["coleta"] == "volto"
    assert por_nome["ANTAQ | Notícias"]["url"] == "https://www.gov.br/antaq/pt-br/central-de-conteudos/noticias"
    assert por_nome["B3 | Ofícios e Comunicados"]["url"] == "https://www.b3.com.br/pt_br/regulacao/oficios-e-comunicados/"
    assert por_nome["Receita Federal | Normas"]["url"] == "https://normas.receita.fazenda.gov.br/pesquisa"
    assert por_nome["Receita Federal | Normas"]["coleta"] == "receita"
    assert por_nome["Ministério do Meio Ambiente | Notícias"]["url"] == "https://www.gov.br/mma/pt-br/noticias"
    assert por_nome["MME | Consultas Públicas"]["coleta"] == "mme_consultas"
    assert not por_nome["MME | Consultas Públicas"].get("suspenso")
    assert por_nome["ONS | Notícias"]["coleta"] == "ons"

    hoje = datetime.date(2026, 12, 2)
    agora = datetime.datetime(2026, 12, 2, 12, 0, tzinfo=datetime.timezone.utc)
    execucao = gb.fontes_execucao(agora - datetime.timedelta(days=1), agora, hoje)
    ativas = [f for f in execucao if gb.estado(f, hoje) == "ativa"]
    suspensas = [f for f in execucao if gb.estado(f, hoje) == "suspensa"]
    assert len(execucao) == 43, len(execucao)
    assert len(ativas) == 43 and len(suspensas) == 0, ([f["fonte"] for f in suspensas], len(ativas))

    # Invariancia estrita do Filtro 1 (SLUGS e MAPA).
    assert gb.SLUGS == [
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
    assert len(gb.MAPA) == 43
    assert gb.MAPA["Secretaria de Premios e Apostas | Noticias"] == []


def teste_api_ons_odata_fuso_brasilia_skiptoken_e_fallback():
    """
    Valida o coletor 'ons' (endpoint publico OData Multicanais - Noticias):
    - converte PublishDate UTC ('2026-12-03T00:17:00Z') para data/hora em Brasilia ('2026-12-02' '21:17');
    - extrai $skiptoken de d.__next sem chamar o host interno admmulticanais.ons.org.br;
    - deduplica IDs repetidos entre paginas e monta URL publica details.aspx?i={Id};
    - cai para Firecrawl se a API do ONS falhar, mantendo deteccao de casca vazia.
    """
    import datetime

    ini = datetime.date(2026, 12, 1)
    fim = datetime.date(2026, 12, 2)
    p1 = json.dumps({
        "d": {
            "results": [
                {
                    "Id": 13637,
                    "Title": "Diretor-Geral do ONS participa de primeiro leilão de baterias",
                    "Subtitle": "Certame contratou 2,1 GW de potência para o SIN.",
                    "PublishDate": "2026-12-03T00:17:00Z",
                },
                {
                    "Id": 13628,
                    "Title": "ONS atualizará Painel de Margens para Escoamento de Geração",
                    "Subtitle": "Nova versão será publicada até 21 de dezembro.",
                    "PublishDate": "2026-12-01T14:01:00Z",
                },
            ],
            "__next": "https://admmulticanais.ons.org.br/_api/web/lists/getbytitle('Multicanais%20-%20Not%C3%ADcias')/items?%24skiptoken=Paged%3dTRUE%26p_ID%3d13628&%24top=2",
        }
    })
    p2 = json.dumps({
        "d": {
            "results": [
                {
                    "Id": 13628,
                    "Title": "ONS atualizará Painel de Margens (duplicado)",
                    "Subtitle": "Duplicado.",
                    "PublishDate": "2026-12-01T14:01:00Z",
                },
                {
                    "Id": 13624,
                    "Title": "ONS abre consulta externa sobre a Sistemática da 1ª Temporada de Acesso de 2027",
                    "Subtitle": "Contribuições até 11 de dezembro.",
                    "PublishDate": "2026-11-30T20:30:00Z",
                },
            ]
        }
    })

    cli = ClienteCoberturaFalso({
        f"{cd.ONS_API_URL}?$skiptoken=": (200, p2),
        cd.ONS_API_URL: (200, p1),
    })
    fonte_ons = {
        "fonte": "ONS | Notícias",
        "categoria": "Energia e Recursos",
        "url": "https://www.ons.org.br/paginas/imprensa/noticias",
        "coleta": "ons",
    }
    res = cd.api_ons(cli, fonte_ons, ini, fim, por_pagina=2, max_paginas=5)
    assert len(cli.gets) == 2
    assert all("proxyportais.ons.org.br" in u and "admmulticanais" not in u for u in cli.gets)
    assert res["listadas"] == 3
    assert [p["url"] for p in res["publicacoes"]] == [
        "https://www.ons.org.br/paginas/noticias/details.aspx?i=13637",
        "https://www.ons.org.br/paginas/noticias/details.aspx?i=13628",
        "https://www.ons.org.br/paginas/noticias/details.aspx?i=13624",
    ]
    assert res["publicacoes"][0]["data"] == "2026-12-02" and res["publicacoes"][0]["hora"] == "21:17"
    assert res["publicacoes"][1]["data"] == "2026-12-01" and res["publicacoes"][1]["hora"] == "11:01"
    assert [p["na_janela"] for p in res["publicacoes"]] == [True, True, False]

    # Integrado ao pipeline sem consumir Firecrawl:
    cli_pipe = ClienteCoberturaFalso({cd.ONS_API_URL: (200, p1)})
    fc = FirecrawlFalso({}, {})
    material, _ = gb.coletar(fc, [fonte_ons], ini, fim, pausa=0, cliente=cli_pipe, historico={"ONS | Notícias": 10}, coletor=cd.coletar)
    assert not fc.coletas
    assert material[0]["metodo_usado"] == "ons" and material[0]["estruturado"] is True
    dossier, processadas = gb.montar_dossier(material)
    assert len(dossier) == 1 and processadas[0]["publicacoes_enviadas"] == 2


def teste_frente1_reproduz_07_12_e_retoma_lotes_com_modelo_recuperado():
    """
    Reproduz o incidente de 07/12/2026: os primeiros lotes sofrem 503 em todos
    os modelos, enquanto um lote posterior consegue resposta em gemini-3.1-flash-lite
    dentro de PRAZO_IA. A passagem de retomada classifica todos os lotes anteriores
    e limpa gemini-3.1-flash-lite de modelos_indisponiveis no resumo_cascata().
    """
    cont_lite = {"n": 0}

    class Cliente0712(ClienteFalso):
        def generate_content(self, model, contents, config):
            self.chamadas.append(model)
            if model == "gemini-3.1-flash-lite":
                cont_lite["n"] += 1
                if cont_lite["n"] <= 2:
                    raise ErroFalso(503, "UNAVAILABLE")
                return types.SimpleNamespace(
                    text=json.dumps({"itens": [{"fonte": "F", "titulo": "Recuperado", "boletins_confirmados": []}]}),
                    model_version="models/gemini-3.1-flash-lite",
                    candidates=[types.SimpleNamespace(finish_reason="STOP")],
                )
            raise ErroFalso(503, "UNAVAILABLE")

    catalogo = [
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ]
    cliente = Cliente0712({}, catalogo=catalogo)
    dossier = dossier_falso(36)  # 6 lotes
    anterior = os.environ.get("GEMINI_MODEL")
    os.environ["GEMINI_MODEL"] = "gemini-3.5-flash-lite"
    try:
        (unido, modelos, registro, falharam), _ = com_esperas_registradas(
            lambda: gb.classificar(cliente, "P", "\nC\n", dossier)
        )
    finally:
        if anterior is None:
            os.environ.pop("GEMINI_MODEL", None)
        else:
            os.environ["GEMINI_MODEL"] = anterior

    assert "gemini-flash-latest" not in cliente.chamadas
    assert falharam == [], falharam
    assert [r["situacao"] for r in registro] == ["classificado"] * 6, registro
    assert any(r.get("recuperado") for r in registro[:4])
    assert len(unido["itens"]) == 6
    resumo = gb.resumo_cascata(registro)
    assert resumo["lotes_sem_modelo"] == 0
    assert resumo["modelos_utilizados"] == ["gemini-3.1-flash-lite"]
    assert "gemini-3.1-flash-lite" not in (resumo.get("modelos_indisponiveis") or {})


def teste_frente1_http_404_inexistente_nao_chama_alias_e_nao_desperdica_espera():
    """
    Modelos inexistentes (404 / NOT_FOUND) sao classificados como 'inexistente',
    avancam sem espera, nunca voltam a ser chamados e modelos nao presentes
    no catalogo nao sao inventados em _model_candidates.
    """
    cliente = ClienteFalso(
        {
            "gemini-inexistente-config": [ErroFalso(404, "NOT_FOUND")],
            "gemini-9.5-flash": [ErroFalso(404, "MODEL_NOT_FOUND")],
            "gemini-3.8-flash": [{"itens": []}],
        },
        catalogo=["gemini-9.5-flash", "gemini-3.8-flash"],
    )
    anterior = os.environ.get("GEMINI_MODEL")
    os.environ["GEMINI_MODEL"] = "gemini-inexistente-config"
    try:
        orcamento = {"espera": 0}
        (dados, usado, logs), esperas = com_esperas_registradas(
            lambda: gb.gemini(cliente, "P", orcamento)
        )
    finally:
        if anterior is None:
            os.environ.pop("GEMINI_MODEL", None)
        else:
            os.environ["GEMINI_MODEL"] = anterior

    assert usado == "gemini-3.8-flash" and dados == {"itens": []}
    assert esperas == []
    assert cliente.chamadas == ["gemini-inexistente-config", "gemini-9.5-flash", "gemini-3.8-flash"]
    assert [t["tipo_erro"] for t in logs if t["status"] == "erro"] == ["inexistente", "inexistente"]
    assert all(t["http_code"] == 404 for t in logs if t["status"] == "erro")
    assert orcamento["modelos_indisponiveis"]["gemini-inexistente-config"] == "inexistente"
    assert orcamento["modelos_indisponiveis"]["gemini-9.5-flash"] == "inexistente"
    assert gemini_cascata.MODEL_ALIAS == "" and gemini_cascata.FALLBACK_LITE_MODEL == ""
    assert "gemini-3.5-flash-lite" not in cliente.chamadas


def teste_frente1_validacoes_http_200_motivos_especificos_sem_vazar_dados():
    """
    Respostas HTTP 200 rejeitadas por JSON invalido, truncamento MAX_TOKENS,
    resposta vazia, estrutura incompatível, item invalido ou bloqueio SAFETY
    registram motivo_rejeicao seguro sem vazar prompt ou resposta e fazem fallback.
    """
    casos = [
        ("json_invalido", types.SimpleNamespace(text="SEGREDO_TEXTO invalido", candidates=[types.SimpleNamespace(finish_reason="STOP")])),
        ("resposta_truncada", types.SimpleNamespace(text='{"itens":[{"titulo":"SEGREDO_CORTADO"}', candidates=[types.SimpleNamespace(finish_reason="MAX_TOKENS")])),
        ("resposta_truncada", types.SimpleNamespace(text='{"itens":[{"titulo":"SEGREDO_PARCIAL"}]}', candidates=[types.SimpleNamespace(finish_reason="LENGTH")])),
        ("resposta_vazia", types.SimpleNamespace(text="   ", candidates=[types.SimpleNamespace(finish_reason="STOP")])),
        ("estrutura_incompativel", types.SimpleNamespace(text='{"errado":"SEGREDO_CAMPO"}', candidates=[types.SimpleNamespace(finish_reason="STOP")])),
        ("item_invalido", types.SimpleNamespace(text='{"itens":["SEGREDO_STRING"]}', candidates=[types.SimpleNamespace(finish_reason="STOP")])),
        ("bloqueio_seguranca", types.SimpleNamespace(text="SEGREDO_BLOQ", candidates=[types.SimpleNamespace(finish_reason="SAFETY")])),
    ]
    for motivo_esperado, resp_invalida in casos:
        cliente = ClienteFalso(
            {
                MODELOS_TESTE[0]: [resp_invalida],
                MODELOS_TESTE[1]: [{"itens": [{"titulo": "Ok", "boletins_confirmados": []}]}],
            },
            catalogo=[MODELOS_TESTE[0], MODELOS_TESTE[1]],
        )
        orcamento = {"espera": 0}
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            (dados, usado, logs), _ = com_esperas_registradas(
                lambda: gb.gemini(cliente, "PROMPT_CONFIDENCIAL_TESTE", orcamento)
            )
        assert usado == MODELOS_TESTE[1], motivo_esperado
        assert dados["itens"][0]["titulo"] == "Ok"
        erros = [t for t in logs if t["status"] == "erro"]
        assert erros and all(t.get("http_code") == 200 for t in erros), erros
        assert all(t.get("motivo_rejeicao") == motivo_esperado for t in erros), erros
        assert motivo_esperado in saida.getvalue()
        assert "SEGREDO_" not in saida.getvalue()
        assert "PROMPT_CONFIDENCIAL" not in saida.getvalue()
        assert orcamento["modelos_indisponiveis"].get(MODELOS_TESTE[0]) == "resposta_invalida"


def teste_frente1_rotacao_entre_modelos_persistentes_sem_travar_em_unico_modelo():
    """
    Quando todos os modelos estaveis estao em 'persistente', lotes subsequentes
    alternam a sonda entre os candidatos distintos em vez de insistir sempre
    no ultimo item da lista.
    """
    cliente = ClienteFalso(
        {
            "gemini-3.8-flash": [ErroFalso(503, "UNAVAILABLE")],
            "gemini-3.7-flash": [ErroFalso(503, "UNAVAILABLE")],
            "gemini-3.5-flash-lite": [ErroFalso(503, "UNAVAILABLE")],
            "gemini-3.1-flash-lite": [ErroFalso(503, "UNAVAILABLE")],
        },
        catalogo=[
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ],
    )
    dossier = dossier_falso(36)  # 6 lotes
    (unido, modelos, registro, falharam), _ = com_esperas_registradas(
        lambda: gb.classificar(cliente, "P", "\nC\n", dossier)
    )
    assert unido is None
    assert len(falharam) == 36
    # Nos lotes 3..6, exatamente 1 sonda por lote, cobrindo modelos distintos nos dois pools.
    sondas_pos_persistente = cliente.chamadas[-4:]
    assert len(set(sondas_pos_persistente)) == 4, sondas_pos_persistente


def teste_frente1_prazo_esgotado_interrompe_retomada_e_preserva_nao_devolvidas():
    """
    Se PRAZO_IA ja expirou apos um lote posterior responder, lotes fora_do_prazo
    e a propria retomada sao interrompidos no prazo, preservando todas as fontes
    estruturadas via publicacoes_nao_devolvidas().
    """
    relogio = Relogio()

    class ClienteComLatencia(ClienteFalso):
        def __init__(self):
            super().__init__({}, catalogo=[MODELOS_TESTE[0], MODELOS_TESTE[1]])
            self.chamadas_m1 = 0

        def generate_content(self, model, contents, config):
            self.chamadas.append(model)
            if model == MODELOS_TESTE[0]:
                raise ErroFalso(503, "UNAVAILABLE")
            self.chamadas_m1 += 1
            if self.chamadas_m1 <= 2:
                # Lote 1 falha 2 vezes em m[1] consumindo o teto_espera_lote (15s)
                raise ErroFalso(503, "UNAVAILABLE")
            # Lote 2 responde em m[1] gastando 25 s -> t=105s, prazo restante 25s < MINIMO_CHAMADA (30s)
            relogio.agora += 25
            return types.SimpleNamespace(
                text=json.dumps({"itens": []}),
                model_version=MODELOS_TESTE[1],
                candidates=[types.SimpleNamespace(finish_reason="STOP")],
            )

    cliente = ClienteComLatencia()
    dossier = dossier_falso(18)  # 3 lotes de 6

    def _falso_sleep(seg):
        relogio.agora += seg

    orig_sleep = gb.time.sleep
    gb.time.sleep = _falso_sleep
    try:
        comeco = relogio.agora
        unido, modelos, registro, falharam = com_relogio(
            lambda: gb.classificar(cliente, "P", "\nC\n", dossier, limite=comeco + 130),
            relogio,
        )
    finally:
        gb.time.sleep = orig_sleep

    assert [r["situacao"] for r in registro] == ["falhou", "classificado", "fora_do_prazo"], registro
    assert len(falharam) == 12, falharam
    assert cliente.chamadas_m1 == 3, "retomada nao deve rodar sem tempo disponivel no prazo"
    material_falso = [{
        "fonte": falharam[0],
        "categoria": "Teste",
        "estruturado": True,
        "dou": False,
        "publicacoes": [{
            "titulo": "Ato preservado",
            "url": "https://exemplo.gov.br/ato-preservado",
            "data": "2026-12-07",
            "descricao": "Descricao integra",
            "na_janela": True,
            "enviar": True,
        }],
    }]
    novos, _ = gb.publicacoes_nao_devolvidas(material_falso, (unido or {}).get("itens") or [], "")
    assert len(novos) == 1 and novos[0]["titulo"] == "Ato preservado"


def teste_coleta_planalto_api_senado_datas_dou_urls_dedup_e_falha():
    """
    Valida o coletor 'planalto' (API Dados Abertos do Senado Federal):
    - prioriza a data de publicacao no DOU do detalhe e URL oficial normas.leg.br;
    - faz fallback seguro para legis.senado.leg.br/norma/{id} quando o detalhe falha;
    - descarta datas futuras espurias na catalogacao e marca fora da janela sem perder listadas;
    - deduplica IDs/URLs repetidos e consulta ambos os anos na virada de dezembro/janeiro;
    - levanta FalhaColeta(..., pular_firecrawl=True) em indisponibilidade total sem queimar Firecrawl;
    - mantem 43 fontes, URL mensal do Novo Portal e Filtro 1 intacto em fontes_execucao().
    """
    import datetime

    fonte_planalto = {
        "fonte": "Planalto | Resenha Diaria",
        "categoria": "Legislação Federal",
        "url": "https://portaldalegislacao.presidencia.gov.br/pages/resenha/2026-12-dezembro.html",
        "coleta": "planalto",
        "generica": True,
    }
    ini = datetime.date(2026, 12, 8)
    fim = datetime.date(2026, 12, 9)

    lista_dec = json.dumps({
        "ListaDocumento": {
            "documentos": {
                "documento": [
                    {
                        "id": "44598411",
                        "tipo": "DEC-n",
                        "numero": "13199",
                        "normaNome": "Decreto nº 13.199 de 08/12/2026",
                        "ementa": "Altera o Decreto nº 11.716.",
                        "dataassinatura": "08/12/2026",
                    },
                    {
                        "id": "44586083",
                        "tipo": "DEC-n",
                        "numero": "13198",
                        "normaNome": "Decreto nº 13.198 de 07/12/2026",
                        "ementa": "Institui a Política Nacional de Fomento da Borracha Natural.",
                        "dataassinatura": "07/12/2026",
                    },
                    {
                        "id": "44586083",
                        "tipo": "DEC-n",
                        "numero": "13198",
                        "normaNome": "Decreto nº 13.198 de 07/12/2026",
                        "ementa": "Duplicado por ID.",
                        "dataassinatura": "07/12/2026",
                    },
                    {
                        "id": "44392566",
                        "tipo": "DEC-n",
                        "numero": "13162",
                        "normaNome": "Decreto nº 13.162 de 13/12/2026",
                        "ementa": "Data futura espuria.",
                        "dataassinatura": "13/12/2026",
                    },
                ]
            }
        }
    })
    lista_lcp = json.dumps({
        "ListaDocumento": {
            "documentos": {
                "documento": [
                    {
                        "id": "44585780",
                        "tipo": "LCP",
                        "numero": "241",
                        "normaNome": "Lei Complementar nº 241 de 07/12/2026",
                        "ementa": "Dispõe sobre o acesso da ANP às informações fiscais.",
                        "dataassinatura": "07/12/2026",
                    },
                    {
                        "id": "44565132",
                        "tipo": "LCP",
                        "numero": "240",
                        "normaNome": "Lei Complementar nº 240 de 04/12/2026",
                        "ementa": "Altera a LRF.",
                        "dataassinatura": "04/12/2026",
                    },
                ]
            }
        }
    })
    lista_lei = json.dumps({
        "ListaDocumento": {
            "documentos": {
                "documento": {
                    "id": "44585600",
                    "tipo": "LEI-n",
                    "numero": "15574",
                    "normaNome": "Lei nº 15.574 de 07/12/2026",
                    "ementa": "Altera a Lei do ITR.",
                    "dataassinatura": "07/12/2026",
                }
            }
        }
    })
    lista_msv_dup = json.dumps({
        "ListaDocumento": {
            "documentos": {
                "documento": {
                    "id": "44599999",
                    "tipo": "MSVP",
                    "numero": "943",
                    "normaNome": "Decreto nº 13.199 de 08/12/2026 (espelho)",
                    "ementa": "Espelho de mesmo URN/URL.",
                    "dataassinatura": "07/12/2026",
                }
            }
        }
    })
    lista_vazia = json.dumps({"ListaDocumento": {"documentos": ""}})

    def _detalhe(doc_id, nome, url_doc, ementa, data_dou):
        return json.dumps({
            "DetalheDocumento": {
                "documentos": {
                    "documento": [{
                        "id": doc_id,
                        "identificacao": {"normaNome": nome, "urlDocumento": url_doc},
                        "publicacoes": {"publicacao": [{"tipo": "PUB", "siglaFonte": f"DOU-{data_dou}", "data": data_dou}]},
                        "ementa": ementa,
                    }]
                }
            }
        })

    rotas = {
        cd.SENADO_LEGIS_LISTA.format(ano=2026, tipo="EMC"): (200, lista_vazia),
        cd.SENADO_LEGIS_LISTA.format(ano=2026, tipo="LCP"): (200, lista_lcp),
        cd.SENADO_LEGIS_LISTA.format(ano=2026, tipo="LEI"): (200, lista_lei),
        cd.SENADO_LEGIS_LISTA.format(ano=2026, tipo="MPV"): (200, lista_vazia),
        cd.SENADO_LEGIS_LISTA.format(ano=2026, tipo="DEC"): (200, lista_dec),
        cd.SENADO_LEGIS_LISTA.format(ano=2026, tipo="MSV"): (200, lista_msv_dup),
        cd.SENADO_LEGIS_DETALHE.format(codigo="44598411"): (
            200,
            _detalhe("44598411", "Decreto nº 13.199 de 08/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-08;13199", "Altera o Decreto nº 11.716.", "09/12/2026"),
        ),
        cd.SENADO_LEGIS_DETALHE.format(codigo="44599999"): (
            200,
            _detalhe("44599999", "Decreto nº 13.199 de 08/12/2026 (espelho)", "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-08;13199", "Espelho.", "09/12/2026"),
        ),
        cd.SENADO_LEGIS_DETALHE.format(codigo="44586083"): (
            200,
            _detalhe("44586083", "Decreto nº 13.198 de 07/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:decreto:2026-12-07;13198", "Institui a Política Nacional de Fomento da Borracha Natural.", "08/12/2026"),
        ),
        cd.SENADO_LEGIS_DETALHE.format(codigo="44585780"): (
            200,
            _detalhe("44585780", "Lei Complementar nº 241 de 07/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:lei.complementar:2026-12-07;241", "Dispõe sobre o acesso da ANP às informações fiscais.", "08/12/2026"),
        ),
        # Detalhe 503 aciona fallback seguro para https://legis.senado.leg.br/norma/{codigo}:
        cd.SENADO_LEGIS_DETALHE.format(codigo="44585600"): (503, ""),
        cd.SENADO_LEGIS_DETALHE.format(codigo="44565132"): (
            200,
            _detalhe("44565132", "Lei Complementar nº 240 de 04/12/2026", "https://normas.leg.br/?urn=urn:lex:br:federal:lei.complementar:2026-12-04;240", "Altera a LRF.", "05/12/2026"),
        ),
    }

    cli = ClienteCoberturaFalso(rotas)
    res = cd.coletar(cli, fonte_planalto, ini, fim)
    assert res["listadas"] == 8, res["listadas"]
    pubs = res["publicacoes"]
    assert len(pubs) == 5, [(p["titulo"], p["data"]) for p in pubs]
    assert not any("13.162" in p["titulo"] for p in pubs), "data futura espuria deveria ser descartada"
    assert [p["titulo"] for p in pubs[:4]] == [
        "Decreto nº 13.199 de 08/12/2026",
        "Lei Complementar nº 241 de 07/12/2026",
        "Decreto nº 13.198 de 07/12/2026",
        "Lei nº 15.574 de 07/12/2026",
    ]
    assert pubs[0]["data"] == "2026-12-09" and "normas.leg.br/?urn=" in pubs[0]["url"]
    assert pubs[1]["data"] == "2026-12-08" and pubs[2]["data"] == "2026-12-08"
    # Lei 15.574 teve detalhe 503 -> usa URL segura do Senado e mantem ementa da lista.
    assert pubs[3]["url"] == "https://legis.senado.leg.br/norma/44585600"
    assert pubs[3]["data"] == "2026-12-07"
    assert pubs[3]["na_janela"] is False and pubs[3]["enviar"] is False
    # LCP 240 publicada no DOU em 05/12 -> fora da janela.
    assert pubs[4]["data"] == "2026-12-05" and pubs[4]["na_janela"] is False
    assert [p["na_janela"] for p in pubs[:3]] == [True, True, True]

    # Virada de ano (2026 -> 2027) e ausencia de publicacoes na janela (listadas > 0 -> sem falha):
    rotas_virada = {
        cd.SENADO_LEGIS_LISTA.format(ano=ano, tipo=tipo): (200, lista_dec if (ano == 2026 and tipo == "DEC") else lista_vazia)
        for ano in (2026, 2027)
        for tipo in cd.TIPOS_PLANALTO
    }
    cli_virada = ClienteCoberturaFalso(rotas_virada)
    res_virada = cd.coletar(cli_virada, fonte_planalto, datetime.date(2026, 12, 31), datetime.date(2027, 1, 2))
    assert any("ano=2026" in u for u in cli_virada.gets) and any("ano=2027" in u for u in cli_virada.gets)
    assert res_virada["listadas"] == 4 and res_virada["publicacoes"] == []

    # Indisponibilidade total da API do Senado nao deve queimar Firecrawl no portal com CAPTCHA:
    cli_off = ClienteCoberturaFalso({u: (503, "") for u in rotas})
    try:
        cd.coletar(cli_off, fonte_planalto, ini, fim)
    except cd.FalhaColeta as erro:
        assert erro.pular_firecrawl is True
    else:
        raise AssertionError("Esperava FalhaColeta com pular_firecrawl=True")

    # Pipeline completo sem consumir Firecrawl e invariancia do Filtro 1 em fontes_execucao():
    agora = datetime.datetime(2026, 12, 9, 9, 0, tzinfo=cd.FUSO)
    fontes = gb.fontes_execucao(datetime.datetime.combine(ini, datetime.time(), tzinfo=cd.FUSO), agora, fim)
    assert len(fontes) == 43
    pl_cfg = next(f for f in fontes if f["fonte"] == "Planalto | Resenha Diaria")
    assert pl_cfg["coleta"] == "planalto"
    assert pl_cfg["url"] == "https://portaldalegislacao.presidencia.gov.br/pages/resenha/2026-12-dezembro.html"
    assert gb.MAPA["Planalto | Resenha Diaria"] == gb.SLUGS

    fc = FirecrawlFalso({}, {})
    material, _ = gb.coletar(fc, [pl_cfg], ini, fim, pausa=0, cliente=ClienteCoberturaFalso(rotas), coletor=cd.coletar)
    assert not fc.coletas
    assert material[0]["metodo_usado"] == "planalto" and material[0]["estruturado"] is True
    dossier, processadas = gb.montar_dossier(material)
    assert len(dossier) == 1 and processadas[0]["publicacoes_enviadas"] == 3


TESTES = [
    teste_busca_sobrevive_em_pagina_grande,
    teste_sem_busca_o_comportamento_nao_muda,
    teste_pagina_pequena_cabe_inteira,
    teste_bloco_da_busca_tem_teto,
    teste_lotes_cobrem_todas_as_fontes,
    teste_lote_que_falha_nao_derruba_os_outros,
    teste_todos_os_lotes_falhando_devolve_nada,
    teste_piso_resgate_desativado,
    teste_resgate_nao_preenche_radar_vazio_nem_parcial,
    teste_resgate_preserva_candidatos_descartados_para_revisao_humana,
    teste_candidatos_revisao_respeitam_filtro_1,
    teste_candidatos_revisao_ignoram_recusa_do_filtro_1,
    teste_candidatos_revisao_ignoram_exclusao_institucional,
    teste_candidatos_revisao_mantem_ordem_dos_slugs_e_nao_altera_selecao,
    teste_auditoria_html_exibe_candidato_recuperavel,
    teste_503_espera_e_repete_no_mesmo_modelo,
    teste_503_persistente_desce_so_depois_das_esperas,
    teste_429_retrocede_com_espera_e_sucesso_no_mesmo_modelo,
    teste_teto_de_espera_faz_a_cascata_descer_sem_esperar,
    teste_teto_esgotado_nao_espera_em_modelo_nenhum,
    teste_lotes_seguintes_vao_direto_ao_modelo_que_respondeu,
    teste_primeiro_modelo_que_volta_desfaz_a_fixacao,
    teste_modelo_fixado_que_falha_desce_e_tenta_por_ultimo_os_que_pulou,
    teste_resposta_invalida_repete_uma_vez_e_desce,
    teste_modelo_de_variavel_e_prioritario_sem_consultar_catalogo,
    teste_alias_funciona_sem_consultar_catalogo,
    teste_alias_indisponivel_escolhe_flash_estavel_mais_recente,
    teste_nome_canonico_retornado_pela_api_e_o_registrado,
    teste_catalogo_sem_modelo_compativel_tem_erro_claro,
    teste_resumo_da_cascata_aponta_a_queda,
    teste_chamada_que_trava_desce_para_o_proximo_modelo,
    teste_tempo_esgotado_e_reconhecido_em_toda_forma,
    teste_cliente_do_gemini_sai_com_tempo_limite,
    teste_prazo_curto_corta_a_espera_por_sobrecarga,
    teste_sem_tempo_para_uma_chamada_nem_chama,
    teste_prazo_esgotado_manda_os_lotes_seguintes_para_as_regras,
    teste_etapa_da_ia_diz_o_que_seguiu_pelas_regras,
    teste_log_do_workflow_mostra_o_andamento,
    teste_busca_e_paga_uma_vez_por_escopo,
    teste_resultado_da_busca_vai_para_a_fonte_mais_especifica,
    teste_cada_publicacao_entra_uma_vez_no_dossier,
    teste_busca_nao_vai_para_pagina_com_erro,
    teste_escopo_todo_com_erro_nao_gasta_busca,
    teste_pagina_pequena_com_resultado_de_busca_nao_e_descartada,
    teste_dossier_guardado_refaz_o_mesmo_dossier,
    teste_receita_le_as_linhas_da_tabela,
    teste_receita_reconhece_linhas_sem_a_classe_antiga_e_linka_o_ato,
    teste_receita_segue_a_paginacao_ate_sair_da_janela,
    teste_b3_le_a_data_de_dois_digitos_e_o_pdf,
    teste_volto_usa_a_api_e_devolve_o_endereco_publico,
    teste_bc_sem_normativo_na_janela_confere_se_a_api_responde,
    teste_listagem_tira_menu_sem_data_e_respeita_o_padrao_de_link,
    teste_pagina_do_ano_da_anp_so_le_o_que_esta_dentro_do_ano,
    teste_coleta_email_usa_itens_ficticios_sem_url_de_fonte_ou_firecrawl,
    teste_entrada_email_ausente_ou_invalida_registra_motivo_sem_firecrawl,
    teste_entrada_email_vazia_nao_dispara_fallback_historico,
    teste_metodo_desconhecido_e_falha,
    teste_bloqueio_e_falha_sem_nova_tentativa,
    teste_fonte_gratuita_nao_gasta_firecrawl_e_a_que_falha_cai_para_ele,
    teste_zero_publicacoes_e_falha_quando_a_fonte_costuma_trazer,
    teste_dossier_leva_so_o_que_interessa_e_registra_fonte_sem_janela,
    teste_dossier_estruturado_se_refaz_do_disco,
    teste_busca_so_roda_onde_a_fonte_pede,
    teste_fonte_reativada_com_erro_vai_para_o_log,
    teste_coleta_do_fontes_json_e_valida,
    teste_publicacao_que_a_ia_nao_devolve_vai_ao_portal_sem_radar,
    teste_receita_so_manda_ao_gemini_os_orgaos_da_lista,
    teste_dossier_e_log_registram_os_atos_excluidos_pelo_orgao,
    teste_receita_do_fontes_json_filtra_por_orgao_central,
    teste_termos_do_prompt_descartam_o_que_nao_distingue_radar,
    teste_sugestao_segue_matriz_palavras_e_perfil_nessa_ordem,
    teste_fonte_generica_nunca_vai_para_todos_os_radares,
    teste_distribuir_poe_o_radar_sugerido_em_boletins,
    teste_distribuicao_so_le_os_templates_quando_ha_o_que_distribuir,
    teste_todo_radar_do_filtro1_tem_secao_no_template,
    teste_ato_interno_do_bc_vai_sem_radar_com_o_motivo,
    teste_resumo_perde_os_restos_da_pagina,
    teste_listagem_tira_data_tags_e_chapeu_e_mantem_os_acentos,
    teste_agricultura_registra_licitacoes_e_titulos_repetidos,
    teste_listagem_dinamica_vazia_nao_extrai_menus_nem_rodape,
    teste_cvm_carregando_com_busca_aproveita_descobertas,
    teste_pagina_legitima_sem_data_e_sem_marcador_dinamico_e_preservada,
    teste_extracao_de_data_ignora_lei_citada_antes_da_data_da_consulta,
    teste_deteccao_de_erros_de_origem_e_mma_sem_credito_firecrawl,
    teste_anp_ano_usa_url_do_ano_no_fallback_e_apara_menu_govbr,
    teste_receita_aceita_linhas_sem_href_e_fallback_filtra_orgaos,
    teste_relatorio_cobertura_separa_cinco_estados_e_auditoria_html,
    teste_cascata_pula_modelo_indisponivel_404_e_prioriza_funcional,
    teste_cascata_ultimo_recurso_tenta_modelo_transitorio_se_todos_falharem,
    teste_lotes_balanceados_por_volume_de_caracteres,
    teste_separacao_falhas_coleta_e_classificacao,
    teste_relevancia_editorial_apenas_informativa_nao_altera_selecao,
    teste_mme_coleta_preserva_id_paginacao_e_datas_ausentes,
    teste_mme_preserva_id_e_deduplica_na_classificacao_e_recuperacao,
    teste_seis_lotes_nao_esgotam_orcamento_no_primeiro_lote,
    teste_seis_lotes_evita_repeticao_de_modelos_404_504_e_persistentes,
    teste_fallback_gemini_3_5_flash_lite_em_sobrecarga_dos_flash,
    teste_classificar_ignora_fontes_com_erro_coleta_e_preserva_reprocessamento,
    teste_matriz_editorial_casos_sinteticos_e_ajuste_sistema,
    teste_matriz_editorial_bcb_rotineiro_ambiguos_e_atos_normativos,
    teste_fallback_sem_ia_nao_reintroduz_excluidos_editorialmente,
    teste_relevancia_baixa_nao_exclui_e_padroes_natureza_offline,
    teste_regressao_154_itens_reais_02_12_e_invariancia_filtro1,
    teste_api_receita_json_paginacao_coautores_e_janela_vazia,
    teste_volto_redirecionamento_paginacao_e_hora_iso,
    teste_paginacao_html_bcb_e_wordpress_sem_duplicar,
    teste_anp_pautas_atas_extrai_todos_pdfs_contexto_e_fora_de_ordem,
    teste_ons_sharepoint_vazio_vira_conteudo_nao_extraido_sem_falso_sem_novidades,
    teste_robots_txt_retenta_502_transitorio_e_respeita_disallow_post_e_get,
    teste_fatiamento_fonte_grande_reconciliacao_url_e_mesma_url_irmas,
    teste_fontes_json_43_fontes_configuracao_pos_auditoria_e_filtro1_intacto,
    teste_api_ons_odata_fuso_brasilia_skiptoken_e_fallback,
    teste_frente1_reproduz_07_12_e_retoma_lotes_com_modelo_recuperado,
    teste_frente1_http_404_inexistente_nao_chama_alias_e_nao_desperdica_espera,
    teste_frente1_validacoes_http_200_motivos_especificos_sem_vazar_dados,
    teste_frente1_rotacao_entre_modelos_persistentes_sem_travar_em_unico_modelo,
    teste_frente1_prazo_esgotado_interrompe_retomada_e_preserva_nao_devolvidas,
    teste_coleta_planalto_api_senado_datas_dou_urls_dedup_e_falha,
]


def main():
    falhas = 0
    modelo_ambiente = os.environ.pop("GEMINI_MODEL", None)
    try:
        for teste in TESTES:
            try:
                teste()
            except AssertionError as erro:
                falhas += 1
                print(f"FALHOU  {teste.__name__}: {erro}")
            except Exception as erro:  # pragma: no cover
                falhas += 1
                print(f"ERRO    {teste.__name__}: {erro!r}")
            else:
                print(f"ok      {teste.__name__}")
    finally:
        if modelo_ambiente is not None:
            os.environ["GEMINI_MODEL"] = modelo_ambiente

    print("-" * 60)
    if falhas:
        print(f"{falhas} de {len(TESTES)} testes falharam.")
        raise SystemExit(1)
    print(f"{len(TESTES)} testes passaram.")


if __name__ == "__main__":
    main()
