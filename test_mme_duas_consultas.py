"""Teste de regressao: duas consultas MME com mesma URL devem sobreviver.

Execute no repositorio boletim-automacao:
    python -m unittest discover -s tests -p 'test_mme_duas_consultas.py' -v

Coloque este arquivo em tests/test_mme_duas_consultas.py.
Nao faz chamadas de rede, nao altera arquivos e nao usa IA.
"""
import ast
import datetime
import pathlib
import re
import unittest
import unicodedata


def carregar_funcao_real():
    """Extrai as funcoes reais sem executar o modulo de producao."""
    caminho = pathlib.Path(__file__).resolve().parents[1] / 'scripts' / 'gerar_boletim.py'
    arvore = ast.parse(caminho.read_text(encoding='utf-8'), filename=str(caminho))
    nomes = {'_chave_url', '_chave_titulo', 'publicacoes_nao_devolvidas'}
    funcoes = [no for no in arvore.body if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)) and no.name in nomes]
    if len(funcoes) != len(nomes):
        raise AssertionError('Funcoes esperadas nao encontradas em gerar_boletim.py')
    modulo = ast.Module(body=funcoes, type_ignores=[])
    ast.fix_missing_locations(modulo)
    def sem_acento(valor):
        return ''.join(c for c in unicodedata.normalize('NFD', valor) if unicodedata.category(c) != 'Mn')
    escopo = {'sem_acento': sem_acento, 're': re}
    exec(compile(modulo, str(caminho), 'exec'), escopo)
    return escopo['publicacoes_nao_devolvidas']


class TesteDuasConsultasMME(unittest.TestCase):
    def test_duas_consultas_com_mesma_url_nao_se_perdem(self):
        funcao = carregar_funcao_real()
        portal = 'https://consultas-publicas.mme.gov.br/home'
        material = [{
            'fonte': 'MME | Consultas Públicas',
            'categoria': 'Energia e Recursos',
            'estruturado': True,
            'dou': False,
            'publicacoes': [
                {'titulo': 'Consulta Pública MME nº 243: Flexibilidade operativa do SIN',
                 'url': portal, 'data': '2026-11-27', 'descricao': 'Proposta de metodologia.',
                 'enviar': True, 'na_janela': True, 'id_consulta_mme': 243},
                {'titulo': 'Consulta Pública MME nº 242: Revisão do Luz para Todos',
                 'url': portal, 'data': '2026-11-10', 'descricao': 'Revisão do manual.',
                 'enviar': True, 'na_janela': True, 'id_consulta_mme': 242},
            ],
        }]
        novos, registro = funcao(material, [], 'modelo-ficticio')
        self.assertEqual(len(novos), 2, 'As duas consultas distintas devem chegar a curadoria')
        self.assertEqual({i['titulo'] for i in novos}, {p['titulo'] for p in material[0]['publicacoes']})
        self.assertEqual(registro['MME | Consultas Públicas']['ao_portal'], 2)
        self.assertEqual({i['url'] for i in novos}, {portal})

    def test_uma_ja_classificada_nao_deve_ocultar_a_outra(self):
        funcao = carregar_funcao_real()
        portal = 'https://consultas-publicas.mme.gov.br/home'
        material = [{
            'fonte': 'MME | Consultas Públicas', 'categoria': 'Energia e Recursos',
            'estruturado': True, 'dou': False,
            'publicacoes': [
                {'titulo': 'Consulta Pública MME nº 243: Flexibilidade operativa do SIN',
                 'url': portal, 'data': '2026-11-27', 'descricao': 'Metodologia.',
                 'enviar': True, 'na_janela': True, 'id_consulta_mme': 243},
                {'titulo': 'Consulta Pública MME nº 242: Revisão do Luz para Todos',
                 'url': portal, 'data': '2026-11-10', 'descricao': 'Manual.',
                 'enviar': True, 'na_janela': True, 'id_consulta_mme': 242},
            ],
        }]
        classificados = [{'fonte': 'MME | Consultas Públicas',
                          'titulo': material[0]['publicacoes'][0]['titulo'], 'url': portal}]
        novos, _ = funcao(material, classificados, 'modelo-ficticio')
        self.assertEqual([item['titulo'] for item in novos],
                         [material[0]['publicacoes'][1]['titulo']],
                         'A consulta 242 nao pode sumir so porque 243 usa a mesma URL')

    def test_mesmo_id_nao_e_recuperado_duas_vezes(self):
        funcao = carregar_funcao_real()
        portal = 'https://consultas-publicas.mme.gov.br/home'
        material = [{'fonte': 'MME | Consultas Públicas', 'estruturado': True,
                     'publicacoes': [{'titulo': 'Consulta Pública MME nº 243: Outro titulo',
                                     'url': portal, 'id_consulta_mme': 243,
                                     'enviar': True, 'na_janela': True}]}]
        itens = [{'fonte': 'MME | Consultas Públicas',
                  'titulo': 'Consulta Pública MME nº 243: Flexibilidade operativa',
                  'url': portal, 'id_consulta_mme': 243}]
        novos, _ = funcao(material, itens, 'modelo-ficticio')
        self.assertEqual(novos, [])


if __name__ == '__main__':
    unittest.main()
