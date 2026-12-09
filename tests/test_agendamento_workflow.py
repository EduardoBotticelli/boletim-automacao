"""Testes offline para o agendamento de coleta geral em .github/workflows/boletim.yml."""

from __future__ import annotations

import datetime as dt
import re
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_COLETA = ROOT / ".github" / "workflows" / "boletim.yml"
WORKFLOW_FINAL = ROOT / ".github" / "workflows" / "gerar_boletim_final.yml"


def _tokenizar_expr(expr: str) -> list[str]:
    padrao = re.compile(
        r"\s*(\|\||&&|==|!=|[()!]|'[^']*'|[A-Za-z_][A-Za-z0-9_.-]*(?:\(\))?)"
    )
    tokens: list[str] = []
    pos = 0
    while pos < len(expr):
        if expr[pos].isspace():
            pos += 1
            continue
        m = padrao.match(expr, pos)
        if not m:
            raise ValueError(f"Token inesperado em '{expr[pos:]}'")
        tokens.append(m.group(1))
        pos = m.end()
    return tokens


def _avaliar_expr_gha(expr: str, event_name: str, inputs: dict[str, object]) -> bool:
    limpo = expr.strip()
    if limpo.startswith("${{") and limpo.endswith("}}"):
        limpo = limpo[3:-2].strip()
    tokens = _tokenizar_expr(limpo)
    pos = 0

    def espiar() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def consumir() -> str:
        nonlocal pos
        tok = tokens[pos]
        pos += 1
        return tok

    def ler_valor(tok: str):
        if tok.startswith("'") and tok.endswith("'"):
            return tok[1:-1]
        if tok == "always()":
            return True
        if tok == "true":
            return True
        if tok == "false":
            return False
        if tok == "github.event_name":
            return event_name
        if tok.startswith("inputs."):
            return inputs.get(tok[len("inputs."):], "")
        raise ValueError(f"Identificador não suportado: {tok}")

    def parse_or():
        val = bool(parse_and())
        while espiar() == "||":
            consumir()
            rhs = bool(parse_and())
            val = val or rhs
        return val

    def parse_and():
        val = bool(parse_not())
        while espiar() == "&&":
            consumir()
            rhs = bool(parse_not())
            val = val and rhs
        return val

    def parse_not():
        if espiar() == "!":
            consumir()
            return not bool(parse_not())
        return parse_cmp()

    def parse_cmp():
        esq = parse_atom()
        op = espiar()
        if op in ("==", "!="):
            consumir()
            dir_ = parse_atom()
            return (esq == dir_) if op == "==" else (esq != dir_)
        return esq

    def parse_atom():
        tok = espiar()
        if tok == "(":
            consumir()
            v = parse_or()
            assert consumir() == ")"
            return v
        return ler_valor(consumir())

    resultado = bool(parse_or())
    assert pos == len(tokens), f"Tokens restantes: {tokens[pos:]}"
    return resultado


def _extrair_passos(texto: str) -> list[dict[str, str]]:
    linhas = texto.splitlines()
    passos: list[dict[str, str]] = []
    atual: dict[str, str] | None = None
    em_steps = False
    for linha in linhas:
        if re.match(r"^    steps:\s*$", linha):
            em_steps = True
            continue
        if not em_steps:
            continue
        m_inicio = re.match(r"^      - (name|uses):\s*(.+?)\s*$", linha)
        if m_inicio:
            if atual is not None:
                passos.append(atual)
            chave, val = m_inicio.groups()
            atual = {"rotulo": val if chave == "name" else f"uses:{val}", "if": ""}
            continue
        if atual is not None:
            m_if = re.match(r"^        if:\s*(.+?)\s*$", linha)
            if m_if and not atual["if"]:
                atual["if"] = m_if.group(1)
            m_art = re.match(r"^          name:\s*(.+?)\s*$", linha)
            if m_art and atual["rotulo"].startswith("uses:actions/upload-artifact"):
                atual["rotulo"] = f"artifact:{m_art.group(1)}"
    if atual is not None:
        passos.append(atual)
    return passos


class TesteAgendamentoWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.coleta_txt = WORKFLOW_COLETA.read_text(encoding="utf-8")
        cls.final_txt = WORKFLOW_FINAL.read_text(encoding="utf-8")
        cls.passos = _extrair_passos(cls.coleta_txt)

    def test_01_cron_segunda_a_sexta_08h30_brasilia_em_utc(self) -> None:
        m = re.search(r"^\s*-\s*cron:\s*['\"]([^'\"]+)['\"]", self.coleta_txt, re.M)
        self.assertIsNotNone(m, "Gatilho schedule/cron não encontrado em boletim.yml")
        cron = m.group(1)
        self.assertEqual(cron, "30 11 * * 1-5")

        minuto, hora_utc, dom, mes, dow = cron.split()
        self.assertEqual((minuto, hora_utc, dom, mes, dow), ("30", "11", "*", "*", "1-5"))

        utc = ZoneInfo("UTC")
        sp = ZoneInfo("America/Sao_Paulo")
        for dia in range(7, 14):  # 07/12/2026 (seg) .. 13/12/2026 (dom)
            momento_utc = dt.datetime(2026, 12, dia, int(hora_utc), int(minuto), tzinfo=utc)
            momento_sp = momento_utc.astimezone(sp)
            self.assertEqual(momento_sp.hour, 8)
            self.assertEqual(momento_sp.minute, 30)
            iso_wd = momento_utc.isoweekday()  # 1..7
            dispara = 1 <= iso_wd <= 5
            self.assertEqual(dispara, momento_sp.weekday() < 5)

    def test_02_preserva_workflow_dispatch_inputs_e_concorrencia(self) -> None:
        self.assertRegex(self.coleta_txt, r"(?m)^  workflow_dispatch:\s*$")
        for campo in ("etapa:", "fontes_cobertura:", "urls_candidatas:", "executar_teste_dou:", "dou_data:"):
            self.assertIn(f"      {campo}", self.coleta_txt)
        self.assertRegex(self.coleta_txt, r"(?m)^      etapa:\n(?:.+\n)*?        default: coleta\s*$")
        self.assertRegex(
            self.coleta_txt,
            r"(?ms)^concurrency:\s*\n  group: gerar-radares-juridicos\s*\n  cancel-in-progress: false\s*$",
        )
        for segredo in (
            "FIRECRAWL_API_KEY: ${{ secrets.FIRECRAWL_API_KEY }}",
            "GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}",
            "GEMINI_MODEL: ${{ vars.GEMINI_MODEL }}",
            "INLABS_EMAIL: ${{ secrets.INLABS_EMAIL }}",
            "INLABS_SENHA: ${{ secrets.INLABS_SENHA }}",
        ):
            self.assertIn(segredo, self.coleta_txt)

    def test_03_schedule_executa_apenas_coleta_geral_e_preserva_etapas_manuais(self) -> None:
        def executa(rotulo_prefixo: str, event_name: str, inputs: dict[str, object]) -> bool:
            encontrados = [p for p in self.passos if p["rotulo"].startswith(rotulo_prefixo)]
            self.assertEqual(len(encontrados), 1, f"Passo '{rotulo_prefixo}' não encontrado univocamente: {encontrados}")
            cond = encontrados[0]["if"]
            return True if not cond else _avaliar_expr_gha(cond, event_name, inputs)

        # Em evento schedule, inputs.* chegam vazios / falsos.
        sched_inputs: dict[str, object] = {}
        devem_rodar_schedule = [
            "Validar arquivos",
            "Testar a coleta",
            "Gerar Radares",
            "Guardar o dossier da coleta",
            "artifact:radares-validacao-",
            "Commit oficial",
        ]
        devem_pular_schedule = [
            "Conferir cobertura das fontes",
            "Comparar as duas formas de extracao",
            "Investigar coleta sem Firecrawl",
            "Registrar o resultado da investigacao",
            "Demonstracao do DOU em quatro modelos",
            "Investigar o DOU pela leitura do jornal",
            "Ensaio da coleta do DOU",
            "artifact:investigacao-dou-",
            "artifact:demo-dou-",
            "Mostrar o detalhe da cobertura",
            "Reprocessar o dossier guardado",
            "Testar DOU",
            "artifact:cobertura-",
            "artifact:teste-dou-regulatorio-",
        ]
        for nome in devem_rodar_schedule:
            self.assertTrue(executa(nome, "schedule", sched_inputs), f"Deveria rodar no schedule: {nome}")
        for nome in devem_pular_schedule:
            self.assertFalse(executa(nome, "schedule", sched_inputs), f"Não deveria rodar no schedule: {nome}")

        # Coleta manual com default etapa=coleta e cobertura preservam exatamente o comportamento anterior.
        self.assertTrue(executa("Gerar Radares", "workflow_dispatch", {"etapa": "coleta"}))
        self.assertFalse(executa("Conferir cobertura das fontes", "workflow_dispatch", {"etapa": "coleta"}))
        self.assertFalse(executa("Mostrar o detalhe da cobertura", "workflow_dispatch", {"etapa": "coleta"}))

        self.assertTrue(executa("Conferir cobertura das fontes", "workflow_dispatch", {"etapa": "cobertura"}))
        self.assertTrue(executa("Mostrar o detalhe da cobertura", "workflow_dispatch", {"etapa": "cobertura"}))
        self.assertFalse(executa("Gerar Radares", "workflow_dispatch", {"etapa": "cobertura"}))
        self.assertFalse(executa("Commit oficial", "workflow_dispatch", {"etapa": "cobertura"}))

        self.assertTrue(executa("Reprocessar o dossier guardado", "workflow_dispatch", {"etapa": "reprocessar"}))
        self.assertTrue(executa("Commit oficial", "workflow_dispatch", {"etapa": "reprocessar"}))
        self.assertFalse(executa("Gerar Radares", "workflow_dispatch", {"etapa": "reprocessar"}))

    def test_04_agendamento_nao_dispara_geracao_final_dos_emls(self) -> None:
        self.assertNotIn("schedule:", self.final_txt)
        self.assertNotRegex(self.final_txt, r"(?m)^  push:")
        self.assertIn("workflow_dispatch:", self.final_txt)
        self.assertIn("confirmar-revisao", self.final_txt)
        self.assertNotIn("python scripts/gerar_boletim_final.py", self.coleta_txt)
        self.assertNotIn("testar_decisoes_portal", self.final_txt.replace("python scripts/testar_decisoes_portal.py", ""))


if __name__ == "__main__":
    unittest.main()
