# Revisão PR #45 — Comparativo Antes × Depois (Edições de 23/12, 28/12 e 29/12/2026)

Evidência gerada offline sobre os commits `0096677` (23/12/2026), `9b42bfd` (28/12/2026) e `426f52c` (29/12/2026), sem alterar arquivos em `output/`.

## 1. Contagens do Item 3 — Fallback sem ementa (atos do DOU)

| Edição | Commit | Fallback via `trecho_do_ato` (1ª frase completa) | Preâmbulo preservado (sem `trecho_do_ato`) | Fallback mínimo | Total sem descrição após ajustes |
| --- | --- | ---: | ---: | ---: | ---: |
| 2026-12-23 | `0096677` | 0 | 3 | 0 | 0 |
| 2026-12-28 | `9b42bfd` | 0 | 0 | 0 | 0 |
| 2026-12-29 | `426f52c` | 0 | 4 | 0 | 0 |

> **Por que 0 itens usaram `trecho_do_ato` nas três edições reais?** Todos os atos do DOU que tinham `trecho_do_ato` preenchido em 23/12 (6), 28/12 (12) e 29/12 (15) já traziam ementa utilizável. Já os **7 atos/grupos** cujo `resumo` iniciava com preâmbulo burocrático (`SECEX`, `CVM`, `SIT`, `INCRA`) tinham `trecho_do_ato = null` no `boletim.json`; para não deixá-los sem descrição, o texto do preâmbulo é preservado com reticências tipográficas `…` quando truncado (sem `[...]`). Quando `trecho_do_ato` estiver presente e não houver ementa utilizável, o fallback promove a primeira frase completa do trecho em Arial 11pt sem o rótulo `"Trecho do ato"` (coberto em `test_08_fallback_sem_ementa_trecho_e_nunca_vazio_no_dou`).

Itens com preâmbulo preservado (sem `trecho_do_ato`):
- **2026-12-23**: `Ato Declaratório CVM Nº 26.328, de 21 de dezembro de 2026 (Comissão de Valores Mobiliários)`
- **2026-12-23**: `Secretaria de Comércio Exterior: 2 circulares de mesmo teor, nº 129, 130`
- **2026-12-23**: `Secretaria de Inspeção do Trabalho: 4 despachos na mesma edição`
- **2026-12-29**: `CIRCULAR Nº 133, DE 28 DE DEZEMBRO DE 2026 (Secretaria de Comércio Exterior)`
- **2026-12-29**: `Comissão de Valores Mobiliários: 4 atos declaratórios na mesma edição`
- **2026-12-29**: `Instituto Nacional de Colonização e Reforma Agrária: 4 resoluções na mesma edição, nº 35 a 38`
- **2026-12-29**: `Secretaria de Inspeção do Trabalho: 4 despachos na mesma edição`

## 2. Títulos em caixa alta fora do DOU/Destaques (Item 1)

Nas edições aprovadas de 23/12, 28/12 e 29/12, **0** título(s) de fontes não-DOU foram detectados em caixa alta. Nenhum deles é alterado no e-mail; quando presentes, são registrados em `resumo_geracao_final.json` sob a chave `titulos_caixa_alta_nao_dou`.

## 3. Exemplos reais Antes × Depois (29/12/2026)

### Radar vazio — Societário e M&A (F6)

**Antes:**
```text
Não foram identificadas atualizações para este Radar no período analisado.
```

**Depois:**
```text
Não foram identificadas atualizações para este Radar no período analisado.
```

### ANVISA — RDC nº 1.053/2026 (DOU Seção 1)

**Antes:**
```text
RESOLUÇÃO DA DIRETORIA COLEGIADA ANVISA Nº 1.053, DE 28 DE DEZEMBRO DE 2026 (Agência Nacional de Vigilância Sanitária) | Acesse a matéria
Altera a Resolução da Diretoria Colegiada - RDC n° 585, de 10 de dezembro de 2021, que aprova e promulga o Regimento Interno da Agência Nacional de Vigilância Sanitária - Anvisa. (+9 páginas de continuação no DOU, págs. 308–320)
Trecho do ato (DOU, Seção 1, p. 307): Art. 1º O Anexo I da Resolução da Diretoria Colegiada - RDC nº 585, de 10 de dezembro de 2021, publicada no Diário Oficial da União n° 235, de 15 de dezembro de 2021. seção 1, págs. 292 a 321, passa a vigorar com as seguintes alterações: "Art. 4º ... .... § 2º ... II - ... ... [...]
```

**Depois:**
```text
Resolução RDC nº 1.053/2026 – Anvisa | Acesse a matéria
Altera a Resolução da Diretoria Colegiada - RDC n° 585, de 10 de dezembro de 2021, que aprova e promulga o Regimento Interno da Agência Nacional de Vigilância Sanitária - Anvisa.
```

### MPA — Portaria nº 813/2026 (DOU Seção 1)

**Antes:**
```text
PORTARIA MPA Nº 813, DE 28 DE DEZEMBRO DE 2026 (Ministério da Pesca e Aquicultura) | Acesse a matéria
Altera a Portaria nº 788, de 11 de novembro de 2026, do Ministério da Pesca e Aquicultura, que submete à consulta pública proposta de ato normativo que estabelece procedimentos complementares para a cessão de uso de espaços físicos em corpos d'água de domínio da União para fins de aquicultura, e revoga a Portaria MPA nº 805, de 17 de dezembro de 2026.
Trecho do ato (DOU, Seção 1, p. 284): Art. 1º A Portaria nº 788, de 11 de novembro de 2026, do Ministério da Pesca e Aquicultura, passa a vigorar com as seguintes alterações: "Art. 2º Os interessados poderão apresentar manifestações destinadas ao aprimoramento da proposta de que trata o art. 1º, exclusivamente por [...]
```

**Depois:**
```text
Portaria nº 813/2026 – MPA | Acesse a matéria
Altera a Portaria nº 788, de 11 de novembro de 2026, do Ministério da Pesca e Aquicultura, que submete à consulta pública proposta de ato normativo que estabelece procedimentos complementares para a cessão de uso de espaços físicos em corpos d'água de domínio da União para fins de aquicultura, e revoga a Portaria MPA nº 805, de 17 de dezembro de 2026.
```

### CFA — Instrução Normativa nº 18/2026 (DOU Seção 1)

**Antes:**
```text
INSTRUÇÃO NORMATIVA CFA Nº 18, DE 22 DE DEZEMBRO DE 2026 (Conselho Federal de Administração) | Acesse a matéria
Dispõe sobre as diretrizes dos projetos, a classificação dos Conselhos Regionais de Administração, as contrapartidas e os repasses do Fundo PRODER para o exercício de 2027.
Trecho do ato (DOU, Seção 1, p. 341): Art. 1º Esta Instrução Normativa dispõe sobre as modalidades, as diretrizes e as orientações para apresentação dos projetos, a classificação dos Conselhos Regionais de Administração (CRAs), as contrapartidas financeira e institucional e os critérios de repasse de recursos do [...]
```

**Depois:**
```text
Instrução Normativa nº 18/2026 – CFA | Acesse a matéria
Dispõe sobre as diretrizes dos projetos, a classificação dos Conselhos Regionais de Administração, as contrapartidas e os repasses do Fundo PRODER para o exercício de 2027.
```

### STM — Grupo de 2 atos normativos (DOU Seção 1)

**Antes:**
```text
Superior Tribunal Militar: 2 atos normativos de mesmo teor, nº 1.036, 1.037 | Acesse a matéria
2 atos com o mesmo texto-base. Exemplo (nº 1.036): Abre crédito suplementar em favor da Justiça Militar da União, para reforço de dotações consignadas no orçamento do exercício de 2026.
Atos do grupo (2): nº 1.036 (Abre crédito suplementar em favor da Justiça); nº 1.037 (Abre crédito suplementar em favor da Justiça)
```

**Depois:**
```text
Superior Tribunal Militar: 2 atos normativos de crédito suplementar (nº 1.036 e nº 1.037) | Acesse a matéria
Abre crédito suplementar em favor da Justiça Militar da União, para reforço de dotações consignadas no orçamento do exercício de 2026.
Atos: nº 1.036 · nº 1.037
```

### Senado Federal | Notícias — Equoterapia (não-DOU, `[...]`)

**Antes:**
```text
Vetada inclusão de equoterapia entre práticas terapêuticas do SUS | Acesse a matéria
O presidente da República, Luiz Inácio Lula da Silva, decidiu por vetar integralmente projeto de lei que autorizava a inclusão da equoterapia entre as práticas terapêuticas do Sistema Único de Saúde (SUS). [...]
```

**Depois:**
```text
Vetada inclusão de equoterapia entre práticas terapêuticas do SUS | Acesse a matéria
O presidente da República, Luiz Inácio Lula da Silva, decidiu por vetar integralmente projeto de lei que autorizava a inclusão da equoterapia entre as práticas terapêuticas do Sistema Único de Saúde (SUS).
```

### SECEX — Circular nº 133/2026 (DOU Seção 1, preâmbulo sem `trecho_do_ato`)

**Antes:**
```text
CIRCULAR Nº 133, DE 28 DE DEZEMBRO DE 2026 (Secretaria de Comércio Exterior) | Acesse a matéria
O SECRETÁRIO DE COMÉRCIO EXTERIOR SUBSTITUTO, DO MINISTÉRIO DO DESENVOLVIMENTO, INDÚSTRIA, COMÉRCIO E SERVIÇOS, nos termos do Acordo sobre a Implementação do Artigo VI do Acordo Geral sobre Tarifas e Comércio - GATT 1994, aprovado pelo Decreto Legislativo nº 30, de 15 de dezembro de 1994, e promulgado pelo Decreto nº [...] (+4 páginas de continuação no DOU, págs. 48–60)
```

**Depois:**
```text
Circular nº 133/2026 – SECEX | Acesse a matéria
O SECRETÁRIO DE COMÉRCIO EXTERIOR SUBSTITUTO, DO MINISTÉRIO DO DESENVOLVIMENTO, INDÚSTRIA, COMÉRCIO E SERVIÇOS, nos termos do Acordo sobre a Implementação do Artigo VI do Acordo Geral sobre Tarifas e Comércio - GATT 1994, aprovado pelo Decreto Legislativo nº 30, de 15 de dezembro de 1994, e promulgado pelo Decreto nº…
```

## 4. Todos os grupos reais do período — Antes × Depois (18 grupos)

A auditoria anterior apontou **14 ocorrências** de grupos com distintivos iguais/truncados; o total de grupos únicos publicados nas três edições é **18** (`6` em 23/12, `4` em 28/12 e `8` em 29/12). Apenas grupos `serie` (`de mesmo teor`) recebem assunto no título quando há padrão de alta confiança (caso do STM); todos os demais usam o formato genérico `"Órgão: N <tipo> [(nº X e nº Y)]"`.

### Grupo 01 — 2026-12-23 · `trabalhista-empresarial` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Secretaria de Inspeção do Trabalho: 4 despachos na mesma edição | Secretaria de Inspeção do Trabalho: 4 despachos |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo: O Coordenadora-Geral de Recursos - Substituto da Secretaria de Inspeção do Trabalho/MTE, no uso de sua competência, prevista no art. 13, II, inciso "c" e "d", Anexo IX, da Portaria nº 1153, com amparo no art. 50, §1º, da Lei 9.784/99, acolho os fundamentos supracitasos para decidir. [...] | O Coordenadora-Geral de Recursos - Substituto da Secretaria de Inspeção do Trabalho/MTE, no uso de sua competência, prevista no art. 13, II, inciso "c" e "d", Anexo IX, da Portaria nº 1153, com amparo no art. 50, §1º, da Lei 9.784/99, acolho os fundamentos supracitasos para decidir. |
| **Atos** | Atos do grupo (4): DESPACHO DE 22 DE DEZEMBRO DE 2026 (nego-lhe provimento ao recurso); DESPACHO DE 22 DE DEZEMBRO DE 2026 (recurso); DESPACHO DE 22 DE DEZEMBRO DE 2026 (recurso); DESPACHO DE 22 DE DEZEMBRO DE 2026 (recurso) | Atos: Despacho 1 · Despacho 2 · Despacho 3 · Despacho 4 |

### Grupo 02 — 2026-12-23 · `direito-tributario` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Mineração: 4 despachos na mesma edição | Agência Nacional de Mineração: 4 despachos |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo: Fase de Requerimento de Pesquisa Indefere de plano o Requerimento de Autorização de Pesquisa(101) 48058.840439/2026-86-VITORIA MINING - MINERACAO IMPORTACAO E EXPORTACAO LTDA (Documento SEI: 21556778) Reinan Bispo Sobral Superintendente Substituto | Fase de Requerimento de Pesquisa Indefere de plano o Requerimento de Autorização de Pesquisa(101) 48058.840439/2026-86-VITORIA MINING - MINERACAO IMPORTACAO E EXPORTACAO LTDA (Documento SEI: 21556778) Reinan Bispo Sobral Superintendente Substituto |
| **Atos** | Atos do grupo (4): Despacho (Fase); DESPACHO (RELAÇÃO nº 681/2026 A Agência Nacional); DESPACHO (RELAÇÃO nº 671/2026 A Agência Nacional); DESPACHO (RELAÇÃO nº 673/2026 A Agência Nacional) | Atos: Despacho 1 · Despacho — Relação nº 681/2026 · Despacho — Relação nº 671/2026 · Despacho — Relação nº 673/2026 |

### Grupo 03 — 2026-12-23 · `regulatorio-oleo-gas` · `serie`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Secretaria de Comércio Exterior: 2 circulares de mesmo teor, nº 129, 130 | Secretaria de Comércio Exterior: 2 circulares (nº 129 e nº 130) |
| **Resumo** | 2 atos com o mesmo texto-base. Exemplo (nº 129): O SECRETÁRIO DE COMÉRCIO EXTERIOR SUBSTITUTO, DO MINISTÉRIO DESENVOLVIMENTO, INDÚSTRIA, COMÉRCIO E SERVIÇOS, nos termos do Acordo sobre a Implementação do Art. VI do Acordo Geral sobre Tarifas e Comércio - GATT 1994, aprovado pelo Decreto Legislativo nº 30, de 15 de dezembro de 1994 e promulgado pelo Decreto nº 1.355 [...] | O SECRETÁRIO DE COMÉRCIO EXTERIOR SUBSTITUTO, DO MINISTÉRIO DESENVOLVIMENTO, INDÚSTRIA, COMÉRCIO E SERVIÇOS, nos termos do Acordo sobre a Implementação do Art. VI do Acordo Geral sobre Tarifas e Comércio - GATT 1994, aprovado pelo Decreto Legislativo nº 30, de 15 de dezembro de 1994 e promulgado pelo Decreto nº 1.355… |
| **Atos** | Atos do grupo (2): nº 129; nº 130 | Atos: nº 129 · nº 130 |

### Grupo 04 — 2026-12-23 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Instituto Nacional de Metrologia, Qualidade e Tecnologia: 17 portarias na mesma edição, nº 796 a 812 | Instituto Nacional de Metrologia, Qualidade e Tecnologia: 17 portarias (nº 796 a 812) |
| **Resumo** | 17 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 796): Atualizar a razão social e o CEP do Requerente na Portaria Inmetro/Dimel n.º 11/2020, e nas Portarias n.° 301/2025, n.° 268/2025 e n.° 552/2023, de acordo com condições especificadas, disponível no sítio do Inmetro: http://www.inmetro.gov.br/pam/. MARCIO ANDRE OLIVEIRA BRITO | Atualizar a razão social e o CEP do Requerente na Portaria Inmetro/Dimel n.º 11/2020, e nas Portarias n.° 301/2025, n.° 268/2025 e n.° 552/2023, de acordo com condições especificadas, disponível no sítio do Inmetro: http://www.inmetro.gov.br/pam/. MARCIO ANDRE OLIVEIRA BRITO |
| **Atos** | Atos do grupo (17): nº 796 (acordo); nº 805 (acordo); nº 806 (acordo); nº 807 (acordo); nº 808; nº 809 (as informações); nº 810 (as informações); nº 811 (as informações); nº 812 (acordo); nº 797 (acordo); nº 798 (acordo); nº 799 (acordo); nº 800 (acordo); nº 801 (acordo); nº 802 (acordo); nº 803 (acordo); nº 804 (acordo) | Atos: nº 796 · nº 797 · nº 798 · nº 799 · nº 800 · nº 801 · nº 802 · nº 803 · nº 804 · nº 805 · nº 806 · nº 807 · nº 808 · nº 809 · nº 810 · nº 811 · nº 812 |

### Grupo 05 — 2026-12-23 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Transportes Terrestres: 11 decisões na mesma edição | Agência Nacional de Transportes Terrestres: 11 decisões |
| **Resumo** | 11 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 1.650): Art. 1º Deferir o pedido da AGUIA BRANCA TRANSPORTES S/A, CNPJ nº 32.285.454/0001-42, para realizar operação simultânea das linhas interestaduais TERESOPOLIS/RJ-OSASCO/SP, prefixo nº RJSP0030029, e TERESOPOLIS/RJ-SAO PAULO/SP, prefixo nº RJSP0030026, no trecho de TERESOPOLIS/RJ para SAO PAULO/SP. Parágrafo único. [...] | Art. 1º Deferir o pedido da AGUIA BRANCA TRANSPORTES S/A, CNPJ nº 32.285.454/0001-42, para realizar operação simultânea das linhas interestaduais TERESOPOLIS/RJ-OSASCO/SP, prefixo nº RJSP0030029, e TERESOPOLIS/RJ-SAO PAULO/SP, prefixo nº RJSP0030026, no trecho de TERESOPOLIS/RJ para SAO PAULO/SP. Parágrafo único. |
| **Atos** | Atos do grupo (11): nº 1.650 (processo administrativo nº 50505.220561/2026-68); nº 745 (processo nº 50505.223177/2026-17); nº 747 (processo nº 50505.221676/2026-70); nº 1.651 (processo administrativo nº 50505.220569/2026-24); nº 1.652 (processo nº 50505.212860/2026-29); nº 1.654 (processo nº 50505.217230/2026-41); nº 1.655 (processo nº 50500.170825/2024-11); nº 1.656 (processo nº 50500.167274/2024-09); nº 1.657 (processo nº 50500.170037/2024-17); nº 740 (processo nº 50505.221677/2026-14); nº 742 (processo nº 50505.218796/2026-90) | Atos: nº 740 · nº 742 · nº 745 · nº 747 · nº 1.650 · nº 1.651 · nº 1.652 · nº 1.654 · nº 1.655 · nº 1.656 · nº 1.657 |

### Grupo 06 — 2026-12-23 · `imobiliario-infraestrutura` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Energia Elétrica: 6 despachos na mesma edição | Agência Nacional de Energia Elétrica: 6 despachos |
| **Resumo** | 6 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 4.913): Processo nº: 48500.029681/2026-21. Interessados: Câmara de Comercialização de Energia Elétrica - CCEE, Concessionárias de Distribuição Decisão: Fixar o Fator de Corte de Perdas Regulatórias (fc), a ser considerado no cálculo dos reembolsos mensais da Conta de Consumo de Combustíveis das concessionárias de [...] | Processo nº: 48500.029681/2026-21. Interessados: Câmara de Comercialização de Energia Elétrica - CCEE, Concessionárias de Distribuição Decisão: Fixar o Fator de Corte de Perdas Regulatórias (fc), a ser considerado no cálculo dos reembolsos mensais da Conta de Consumo de Combustíveis das concessionárias de… |
| **Atos** | Atos do grupo (6): nº 4.913 (48500.029681/2026-21. Interessados Câmara); nº 4.922 (48500.028099/2026-47. Interessado Celesc Distribuição S.A); nº 4.932 (48500.030391/2026-20. Interessados Concessionárias); nº 4.901 (48500.036907/2026-40. Interessado Cemig Distribuição S.A. CNPJ); nº 4.907 (48500.034728/2026-78. Interessada Grande Sertão II Transmissora); nº 4.912 (48500.034730/2026-47. Interessada Grande Sertão II Transmissora) | Atos: nº 4.901 (48500.036907/2026-40) · nº 4.907 (48500.034728/2026-78) · nº 4.912 (48500.034730/2026-47) · nº 4.913 (48500.029681/2026-21) · nº 4.922 (48500.028099/2026-47) · nº 4.932 (48500.030391/2026-20) |

### Grupo 07 — 2026-12-28 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Ministério da Saúde: 7 extratos de ajustes na mesma edição | Ministério da Saúde: 7 extratos de ajustes |
| **Resumo** | 7 atos do mesmo órgão e tipo nesta edição. Exemplo: TERMO DE AJUSTE Nº 3/2026 - Proadi-SUS. PROCESSO NUP: 25000.170361/2026-91. INTERESSADOS: A União, por intermédio do Ministério da Saúde - CNPJ nº 00.394.544/0001-85, e Associação Hospitalar Moinhos de Vento, inscrita no CNPJ nº 92.685.833/0001-51. TÍTULO DO PROJETO: Mais Médicos Especialistas: Aprimoramento em [...] | TERMO DE AJUSTE Nº 3/2026 - Proadi-SUS. PROCESSO NUP: 25000.170361/2026-91. INTERESSADOS: A União, por intermédio do Ministério da Saúde - CNPJ nº 00.394.544/0001-85, e Associação Hospitalar Moinhos de Vento, inscrita no CNPJ nº 92.685.833/0001-51. |
| **Atos** | Atos do grupo (7): EXTRATO DE AJUSTE (PROCESSO NUP: 25000.170361/2026-91); EXTRATO DE AJUSTE (PROCESSO NUP: 25000.171758/2026-08); EXTRATO DE AJUSTE (PROCESSO NUP: 25000.182836/2026-91); EXTRATO DE AJUSTE (PROCESSO NUP: 25000.184044/2026-51); EXTRATO DE AJUSTE (PROCESSO NUP: 25000.176744/2026-72); EXTRATO DE AJUSTE (PROCESSO NUP: 25000.176888/2026-29); EXTRATO DE AJUSTE (PROCESSO NUP: 25000.180534/2026-89) | Atos: Extrato de ajuste — 25000.170361/2026-91 · Extrato de ajuste — 25000.171758/2026-08 · Extrato de ajuste — 25000.182836/2026-91 · Extrato de ajuste — 25000.184044/2026-51 · Extrato de ajuste — 25000.176744/2026-72 · Extrato de ajuste — 25000.176888/2026-29 · Extrato de ajuste — 25000.180534/2026-89 |

### Grupo 08 — 2026-12-28 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Ministério das Cidades: 7 portarias na mesma edição, nº 1.830 a 1.835 e 1.837 | Ministério das Cidades: 7 portarias (nº 1.830 a 1.835 e nº 1.837) |
| **Resumo** | 7 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 1.830): Aprova o enquadramento, no Regime Especial de Incentivos para o Desenvolvimento da Infraestrutura - REIDI, do projeto de infraestrutura no setor de saneamento básico apresentado pela Companhia Águas de Joinville. | Aprova o enquadramento, no Regime Especial de Incentivos para o Desenvolvimento da Infraestrutura - REIDI, do projeto de infraestrutura no setor de saneamento básico apresentado pela Companhia Águas de Joinville. |
| **Atos** | Atos do grupo (7): nº 1.830 (Companhia Águas); nº 1.831 (Vita Sertão Concessionária); nº 1.832 (Companhia Águas); nº 1.833 (Companhia Águas); nº 1.834 (Companhia Águas); nº 1.835 (Companhia Águas); nº 1.837 (como prioritário) | Atos: nº 1.830 · nº 1.831 · nº 1.832 · nº 1.833 · nº 1.834 · nº 1.835 · nº 1.837 |

### Grupo 09 — 2026-12-28 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Transportes Terrestres: 9 decisões na mesma edição, nº 709, 749, 750, 752 e 1.660 a 1.664 | Agência Nacional de Transportes Terrestres: 9 decisões (nº 709, nº 749, nº 750, nº 752 e nº 1.660 a 1.664) |
| **Resumo** | 9 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 1.660): Art. 1º Deferir o pedido da EXPRESSO PRINCESA DOS CAMPOS S/A, CNPJ nº 80.227.796/0001-59, para autorizar a operação da linha GUARAPUAVA/PR-FLORIANOPOLIS/SC, com as seções indicadas no anexo da Decisão, na condição sub judice. Art. 2º Esta Decisão entra em vigor na data de sua publicação. [...] | Art. 1º Deferir o pedido da EXPRESSO PRINCESA DOS CAMPOS S/A, CNPJ nº 80.227.796/0001-59, para autorizar a operação da linha GUARAPUAVA/PR-FLORIANOPOLIS/SC, com as seções indicadas no anexo da Decisão, na condição sub judice. Art. 2º Esta Decisão entra em vigor na data de sua publicação. |
| **Atos** | Atos do grupo (9): nº 1.660; nº 1.661 (processo nº 50500.073732/2026-01); nº 1.662 (processo nº 50500.164517/2024-49); nº 1.663 (processo nº 50500.171305/2024-18); nº 1.664 (processo nº 50500.167421/2024-32); nº 709 (processo nº 50505.204019/2026-68); nº 749 (processo nº 50505.213503/2026-88); nº 750 (processo nº 50505.221679/2026-11); nº 752 (processo nº 50505.221678/2026-69) | Atos: nº 709 · nº 749 · nº 750 · nº 752 · nº 1.660 · nº 1.661 · nº 1.662 · nº 1.663 · nº 1.664 |

### Grupo 10 — 2026-12-28 · `imobiliario-infraestrutura` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Energia Elétrica: 4 despachos na mesma edição, nº 4.957, 4.977, 4.979 e 4.981 | Agência Nacional de Energia Elétrica: 4 despachos (nº 4.957, nº 4.977, nº 4.979 e nº 4.981) |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 4.977): Processo nº: 48500.037489/2026-16. Interessado: RGE Sul Distribuidora de Energia S.A. - RGE, CNPJ nº 02.016.440/0001-62. Decisão: declarar de utilidade pública, para instituição de servidão administrativa, em favor da interessada, a área de terra necessária à passagem da LD 69 kV Taquari - Duratex, localizada no [...] | Processo nº: 48500.037489/2026-16. Interessado: RGE Sul Distribuidora de Energia S.A. - RGE, CNPJ nº 02.016.440/0001-62. |
| **Atos** | Atos do grupo (4): nº 4.977 (Processo nº: 48500.037489/2026-16. Interessado: RGE Sul); nº 4.957 (Processo nº: 48500.028316/2026-07. Interessado: Companhia); nº 4.979 (Processo nº: 48500.028321/2026-10. Interessado: Copel); nº 4.981 (Processo nº: 48500.028116/2026-46. Interessado: Força e Luz) | Atos: nº 4.957 (48500.028316/2026-07) · nº 4.977 (48500.037489/2026-16) · nº 4.979 (48500.028321/2026-10) · nº 4.981 (48500.028116/2026-46) |

### Grupo 11 — 2026-12-29 · `trabalhista-empresarial` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Secretaria de Inspeção do Trabalho: 4 despachos na mesma edição | Secretaria de Inspeção do Trabalho: 4 despachos |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo: O Coordenador-Geral de Recursos - Substituto da Secretaria de Inspeção do Trabalho/MTE, no uso de sua competência, prevista no art. 13, II, inciso "c" e "d", Anexo IX, da Portaria nº 1153, com amparo no art. 50, §1º, da Lei 9.784/99, acolho os fundamentos supracitasos para decidir. [...] | O Coordenador-Geral de Recursos - Substituto da Secretaria de Inspeção do Trabalho/MTE, no uso de sua competência, prevista no art. 13, II, inciso "c" e "d", Anexo IX, da Portaria nº 1153, com amparo no art. 50, §1º, da Lei 9.784/99, acolho os fundamentos supracitasos para decidir. |
| **Atos** | Atos do grupo (4): DESPACHO DE 28 DE DEZEMBRO DE 2026 (métito declaro); DESPACHO DE 28 DE DEZEMBRO DE 2026 (edo); DESPACHO DE 28 DE DEZEMBRO DE 2026 (Nego Provimento ao Recurso. Indefiro); DESPACHO DE 28 DE DEZEMBRO DE 2026 (Nego Provimento ao Recurso. Indefiro) | Atos: Despacho 1 · Despacho 2 · Despacho 3 · Despacho 4 |

### Grupo 12 — 2026-12-29 · `direito-tributario` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Mineração: 4 despachos na mesma edição | Agência Nacional de Mineração: 4 despachos |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo: Relação nº 287/2026 Fase de Autorização de Pesquisa Determina cumprimento de exigência - Prazo 60 dias (250) 851.851/2013-EAGLE COMERCIO, IMPORTACAO E EXPORTACAO DE MINERAIS LTDA-OF. N°70602/2026/DIVFIS-PA/AP/ANM PAULO SÉRGIO CUNHA MORAES Gerente | Relação nº 287/2026 Fase de Autorização de Pesquisa Determina cumprimento de exigência - Prazo 60 dias (250) 851.851/2013-EAGLE COMERCIO, IMPORTACAO E EXPORTACAO DE MINERAIS LTDA-OF. N°70602/2026/DIVFIS-PA/AP/ANM PAULO SÉRGIO CUNHA MORAES Gerente |
| **Atos** | Atos do grupo (4): Despacho (nº 287/2026 Fase); Despacho (nº 127/2026 Fase); Despacho (nº 103/2026 Fase); RELAÇÃO 682/2026 (A Agência Nacional) | Atos: Despacho — nº 287/2026 · Despacho — nº 127/2026 · Despacho — nº 103/2026 · Relação 682/2026 |

### Grupo 13 — 2026-12-29 · `mercado-capitais-fundos` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Comissão de Valores Mobiliários: 4 atos declaratórios na mesma edição | Comissão de Valores Mobiliários: 4 atos declaratórios |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 26.325): O Superintendente de Normas Contábeis e de Auditoria da Comissão de Valores Mobiliários, no uso da competência que lhe foi delegada através da Deliberação CVM Nº 176, de 03 de fevereiro de 1995, tendo em vista o disposto no Art. 38 da Resolução CVM Nº 23, de 25 de fevereiro de 2021, e de acordo com o que determina o [...] | O Superintendente de Normas Contábeis e de Auditoria da Comissão de Valores Mobiliários, no uso da competência que lhe foi delegada através da Deliberação CVM Nº 176, de 03 de fevereiro de 1995, tendo em vista o disposto no Art. 38 da Resolução CVM Nº 23, de 25 de fevereiro de 2021, e de acordo com o que determina o… |
| **Atos** | Atos do grupo (4): nº 26.325 (Superintendente); nº 26.348 (Superintendente); ATOS DECLARATÓRIOS CVM DE 28 DE DEZEMBRO DE 2026 (Nº 26.345 - O Gerente de Acompanhamento de Investidores); nº 26.344 (SUPERINTENDENTE) | Atos: nº 26.325 · nº 26.344 · nº 26.348 · Atos declaratórios CVM |

### Grupo 14 — 2026-12-29 · `regulatorio-oleo-gas` · `serie`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Superior Tribunal Militar: 2 atos normativos de mesmo teor, nº 1.036, 1.037 | Superior Tribunal Militar: 2 atos normativos de crédito suplementar (nº 1.036 e nº 1.037) |
| **Resumo** | 2 atos com o mesmo texto-base. Exemplo (nº 1.036): Abre crédito suplementar em favor da Justiça Militar da União, para reforço de dotações consignadas no orçamento do exercício de 2026. | Abre crédito suplementar em favor da Justiça Militar da União, para reforço de dotações consignadas no orçamento do exercício de 2026. |
| **Atos** | Atos do grupo (2): nº 1.036 (Abre crédito suplementar em favor da Justiça Militar da União); nº 1.037 (Abre crédito suplementar em favor da Justiça Militar da União) | Atos: nº 1.036 · nº 1.037 |

### Grupo 15 — 2026-12-29 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Ministério do Desenvolvimento, Indústria, Comércio e Serviços: 4 portarias na mesma edição | Ministério do Desenvolvimento, Indústria, Comércio e Serviços: 4 portarias |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 380): Aprova o Orçamento-Programa da Agência Brasileira de Promoção de Exportações e Investimentos (APEX-BRASIL) para o ano de 2027. | Aprova o Orçamento-Programa da Agência Brasileira de Promoção de Exportações e Investimentos (APEX-BRASIL) para o ano de 2027. |
| **Atos** | Atos do grupo (4): nº 380 (Aprova o Orçamento-Programa); PORTARIA GM-MDIC NA 380 - Orcame (ANEXO IV - NATUREZA); nº 379 (Aprova o Plano); PORTARIA GM-MDIC NA 379 - Orcame (4. GRUPO) | Atos: nº 379 · nº 380 · Anexo (nº 380) · Anexo (nº 379) |

### Grupo 16 — 2026-12-29 · `regulatorio-oleo-gas` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Ministério da Educação: 6 portarias interministeriais na mesma edição | Ministério da Educação: 6 portarias interministeriais |
| **Resumo** | 6 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 12): Altera a Portaria Interministerial MEC/MF nº 14, de 29 de dezembro de 2025, que estabelece as estimativas, os valores, as aplicações e os cronogramas de desembolso das complementações da União ao Fundo de Manutenção e Desenvolvimento da Educação Básica e de Valorização dos Profissionais da Educação - Fundeb para o exercício de 2026, nas modalidades Valor Anual por Aluno - VAAF, Valor Anual Total por Aluno - VAAT e Valor Aluno Ano por Resultado - VAAR. | Altera a Portaria Interministerial MEC/MF nº 14, de 29 de dezembro de 2025, que estabelece as estimativas, os valores, as aplicações e os cronogramas de desembolso das complementações da União ao Fundo de Manutenção e Desenvolvimento da Educação Básica e de Valorização dos Profissionais da Educação - Fundeb para o exercício de 2026, nas modalidades Valor Anual por Aluno - VAAF, Valor Anual Total por Aluno - VAAT e Valor Aluno Ano por Resultado - VAAR. |
| **Atos** | Atos do grupo (6): nº 12 (Altera a Portaria Interministerial MEC/MF); ANEXO I (Valor anual por aluno); ANEXO II (Cronograma); Portaria Interministerial (p. 138) (V Cronograma); Portaria Interministerial (p. 166) (VI Redes); Portaria Interministerial (p. 195) (VII Cronograma) | Atos: nº 12 · Anexo I · Anexo II · Anexo V · Anexo VI · Anexo VII |

### Grupo 17 — 2026-12-29 · `imobiliario-infraestrutura` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Instituto Nacional de Colonização e Reforma Agrária: 4 resoluções na mesma edição, nº 35 a 38 | Instituto Nacional de Colonização e Reforma Agrária: 4 resoluções (nº 35 a 38) |
| **Resumo** | 4 atos do mesmo órgão e tipo nesta edição. Exemplo (nº 35): O COMITÊ DE DECISÃO REGIONAL (CDR), considerando o contido no Decreto nº 12.171, de 09 de setembro de 2024, que aprovou a Estrutura Regimental do INCRA, com suporte no art. 9º c/c art. 168, do Regimento Interno da Autarquia, aprovado pela PORTARIA/INCRA/P/Nº 2.344, de 23 de novembro de 2026, e: Considerando a reunião [...] | O COMITÊ DE DECISÃO REGIONAL (CDR), considerando o contido no Decreto nº 12.171, de 09 de setembro de 2024, que aprovou a Estrutura Regimental do INCRA, com suporte no art. 9º c/c art. 168, do Regimento Interno da Autarquia, aprovado pela PORTARIA/INCRA/P/Nº 2.344, de 23 de novembro de 2026, e: Considerando a reunião… |
| **Atos** | Atos do grupo (4): nº 35 (Processo nº 54700.001829/2005-84); nº 36 (Processo nº 54000.020873/2025-24); nº 37 (Processo nº 54700.000528/2001-18); nº 38 (Processo nº 54700.000309/2014-45) | Atos: nº 35 (54700.001829/2005-84) · nº 36 (54000.020873/2025-24) · nº 37 (54700.000528/2001-18) · nº 38 (54700.000309/2014-45) |

### Grupo 18 — 2026-12-29 · `imobiliario-infraestrutura` · `lote`

| Campo | Antes | Depois |
| --- | --- | --- |
| **Título** | Agência Nacional de Mineração: 6 despachos na mesma edição | Agência Nacional de Mineração: 6 despachos |
| **Resumo** | 6 atos do mesmo órgão e tipo nesta edição. Exemplo: Relação nº 46/2026 Fase de Aprovo o Plano de Fechamento de Mina (3057) 880.008/2025 - ANTONIO CARLOS SILVA FREITAS 880.063/2022 - JOSE FAÇANHA DE SA 880.210/2016 - JOSÉ SOUSA DOS SANTOS Fase de Concessão de Lavra Determina cumprimento de exigência - Prazo 60 dias (470) 880.234/1997-BRITAMAZON INDUSTRIA COMERCIO E [...] | Relação nº 46/2026 Fase de Aprovo o Plano de Fechamento de Mina (3057) 880.008/2025 - ANTONIO CARLOS SILVA FREITAS 880.063/2022 - JOSE FAÇANHA DE SA 880.210/2016 - JOSÉ SOUSA DOS SANTOS Fase de Concessão de Lavra Determina cumprimento de exigência - Prazo 60 dias (470) 880.234/1997-BRITAMAZON INDUSTRIA COMERCIO E… |
| **Atos** | Atos do grupo (6): Despacho (Relação nº 46/2026 Fase de Aprovo o Plano de Fechamento de Mina); Despacho (Relação nº 259/2026 Fase de Autorização de Pesquisa Determina); Despacho (Relação nº 207/2026 Fase de Concessão de Lavra Determina); Despacho (nº263/2026); Despacho (Relação nº 348/2026 Fase de Concessão de Lavra Determina); Despacho (nº734/2026) | Atos: Despacho — Relação nº 46/2026 · Despacho — Relação nº 259/2026 · Despacho — Relação nº 207/2026 · Despacho — nº 263/2026 · Despacho — Relação nº 348/2026 · Despacho — nº 734/2026 |
