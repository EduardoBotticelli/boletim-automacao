# Estratégia de Ampliação Inteligente do Firecrawl (Frente 2)

**Data de referência:** `08/12/2026`  
**Cota mensal de referência:** `1.000` créditos/mês (ciclo observado em `output/log_execucao.json` de `07/12/2026`: `2026-11-26` a `2026-12-26`, com **`929` créditos restantes**; consumo em `04/12`: `6` créditos; consumo em `07/12`: `5` créditos).  
**Implementação associada:** [`scripts/controle_firecrawl.py`](../scripts/controle_firecrawl.py), [`scripts/coleta_direta.py`](../scripts/coleta_direta.py), [`scripts/coleta_dou.py`](../scripts/coleta_dou.py) e [`scripts/gerar_boletim.py`](../scripts/gerar_boletim.py).

---

## 1. Diagnóstico: Por que o Firecrawl estava mal calibrado

O sistema não sofria de falta de créditos (restavam `929` de `1.000`), e sim de **desperdício recorrente combinado com ausência de camada 2 governada**:

1. **Desperdício diário de `5–6` créditos sem retorno líquido:**
   - `Planalto | Resenha Diaria`: consome `1` crédito por execução na URL legada `http://www4.planalto.gov.br/...`, que retorna `502 Bad Gateway` continuamente desde `25/11/2026`.
   - `CVM | Notícias` e `Ministério da Agricultura | Notícias`: consomem `2` créditos cada (`4` créditos/dia) em `busca_complementar` mesmo quando a coleta direta (`volto` na CVM e `html` paginado na Agricultura) já retorna a listagem completa e saudável.
2. **Risco comprovado de tempestade em cascata (`25/11` e `30/11`):**
   - Falhas transitórias de `robots.txt` em `www.gov.br` ou indisponibilidades simultâneas podiam empurrar `22+` fontes de uma só vez para o Firecrawl (`54` créditos em `25/11` e `32` créditos reais / `37` estimados em `30/11`), sem disjuntor por host, sem teto diário e sem reserva mensal.
3. **Lacunas específicas onde a coleta direta precisa do Firecrawl:**
   - Paginação truncada ou listagem HTML sem paginação completa (`paginacao_incompleta`) quando o volume da janela ultrapassa o limite direto;
   - Cascas JS/SPA vazias (`Carregando...`, `Nenhum item encontrado` sem filtro de data);
   - Quedas pontuais do INLABS (DOU) ou de portais governamentais em dias úteis;
   - Contabilização dupla pré-existente em `scripts/coleta_dou.py` (falha em `ler_leitura`/`ler_ato` após `_baixar` bem-sucedido somava `+1` crédito duas vezes).

---

## 2. Arquitetura em Duas Camadas

1. **Camada 1 — Coleta Direta Preferencial (custo `0` créditos Firecrawl):**
   - APIs JSON/OData/REST oficiais (`volto`, `api_bcb`, `receita`, `ons`, `mme_consultas`, `wordpress`, INLABS XML) e HTML estruturado com `robots.txt`, backoff e paginação (`html`, `b3`, `anp_ano`), além das newsletters (`email` em `entrada/emails/itens.json`).
2. **Camada 2 — Firecrawl Governado (`ControladorFirecrawl`):**
   - Acionado **somente** quando há necessidade comprovada de recuperação ou complemento, respeitando elegibilidade por fonte, prioridade (`P1`/`P2`/`P3`), cooldown de falhas inúteis (`2` dias), disjuntor por host (`4` quedas por host na execução), teto diário (`35` normal / `55` emergência P1) e reserva mensal de segurança (`150` créditos exclusivos para `P1`).

### 2.1 Quando ACIONAR o Firecrawl (Critérios A–H)

| Critério | Gatilho técnico | Tratamento implementado |
|---|---|---|
| **A. Falha técnica da coleta direta** | HTTP 5xx, timeout, reset de conexão, falha de TLS, erro de parsing na origem ou erro transitório (5xx/rede) ao consultar `robots.txt` | `queda_firecrawl=True`, sujeita a `ControladorFirecrawl.autorizar_coleta` |
| **B. Conteúdo não extraído** | Retorno direto sem publicações estruturadas legítimas (ex.: ausência de links parseáveis apesar de HTTP 200) | Marcação de `conteudo_nao_extraido` + fallback/busca se elegível |
| **C. HTTP 200 com casca vazia/erro JS** | `Carregando...`, `Nenhum item encontrado` sem filtro de data na URL, Cloudflare/WAF/manutenção detectada após coleta | `detectar_falha_conteudo` dispara fallback (ou `pular_firecrawl=True` em páginas de acesso restrito/WAF irreversível) |
| **D. Evidência de omissão oficial** | Listagem direta retorna `0` itens quando `historico_de_listagem()` indicava publicações anteriores (`!= 0`), salvo `vazio_legitimo` | Dispara fallback Firecrawl para evitar falso `sem_novidades` |
| **E. Paginação direta incompleta** | Coletor atinge `max_paginas` ainda dentro da janela temporal ou listagem HTML (`>= 10` itens) não expõe paginação (`paginacao_incompleta=True`) | Enriquecimento complementar em Camada 2 sem descartar itens diretos já extraídos |
| **F. Dependência de JavaScript sem API** | Portal sem API pública descoberta que depende de renderização JS | Fontes JS legadas ou sem API ativa permanecem elegíveis ao Firecrawl |
| **G. Extração incompleta de campos** | Metade ou mais das publicações diretas chega sem `data` ou `url` (em fontes não `indice_documentos` com `>= 3` itens) | Enriquecimento complementar em Camada 2 (`metadados_incompletos`) |
| **H. Perda silenciosa comprovada por comparação** | Auditoria/monitoramento externo identifica publicação oficial omitida pela coleta direta | Elegível a sonda/busca complementar ou revisão do coletor direto |

### 2.2 Quando NÃO ACIONAR o Firecrawl

- **Ausência legítima comprovada (`vazio_legitimo`):** Ex.: busca da CCEE com `?dtIni=...&dtFim=...` exibindo `Nenhum resultado foi encontrado` ou `0 resultados`. Mantém `publicacoes_listadas=0` e `0` créditos.
- **Fonte inativa ou em defeso eleitoral (`ativo=false` ou `suspenso=true` antes de `reativar_em`):** Bloqueada em `eh_elegivel_fallback`.
- **Fontes fora do escopo web (`email`) ou API/SPA comprovadamente inviáveis no Firecrawl (`receita`, `mme_consultas`):** `VIABILIDADE_FONTES == "inviavel"`.
- **Bloqueio explícito em `robots.txt` (`HTTP 200` com `Disallow` ou `HTTP 401/403` no `/robots.txt`):** `Cliente._exigir` marca `tipo="robots_explicito"` e `pular_firecrawl=True` (diferente de falha transitória `5xx`/rede no `robots.txt`, que permite fallback até o limite do disjuntor).
- **Busca complementar redundante:** Se todas as fontes de pé do escopo já têm coleta direta íntegra (`estruturado=True`, `status="ok"`, `not paginacao_incompleta`, e `metodo="volto"` ou `>= 10` itens), `autorizar_busca` dispensa a busca (`coleta_direta_integra_busca_dispensada`), economizando **`4` créditos/dia** (`CVM` + `Agricultura`).
- **Cooldown de tentativa recente inútil (`DIAS_COOLDOWN_RECENTE = 2`):** Se a mesma URL falhou com `credito > 0` e `0` itens nos últimos `2` dias, novas chamadas são bloqueadas até `forcar_sonda=True` ou troca de URL.
- **Orçamento mensal/diário esgotado ou erro HTTP `402` (`eh_erro_cota_firecrawl`):** Interrompe imediatamente novas chamadas sem contabilizar créditos falsos.

---

## 3. Auditoria Consolidada das 43 Fontes e Classificação de Viabilidade

Totais verificados sobre as **43 fontes configuradas** (`40` em `fontes.json` + `3` dinâmicas em `gerar_boletim.py:fontes_execucao()`), cruzando `output/log_execucao.json` (`07/12`), `output/boletim.json` (`07/12`) e `docs/auditoria_cobertura_fontes.md` (`02/12`):

- **VIÁVEL no Firecrawl:** **12** fontes
- **CONDICIONAL no Firecrawl:** **21** fontes
- **INVIÁVEL no Firecrawl:** **10** fontes (`2` portais/APIs web — `Receita Federal | Normas` e `MME | Consultas Públicas` — + `8` newsletters `email`, também marcadas como **NÃO VERIFICÁVEL** externamente quanto ao portal de origem)

| # | Fonte | URL configurada | Método / API direta | Firecrawl atual | Fallback / Camada 2 | Pubs `02/12` / `07/12` | Histórico de falhas e cobertura | Paginação e limites | Créditos | Perdas silenciosas / Risco | Viabilidade Firecrawl | Prioridade |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `Planalto \| Resenha Diaria` | `http://www4.planalto.gov.br/.../{mes}-resenha-diaria` | `firecrawl` (sem API direta; novo portal em `portaldalegislacao.presidencia.gov.br`) | Primário (`1` cr/dia) | Cooldown `2d` na URL `502` | `0` / `0` (`502` em 7 execuções) | Quebrada desde `25/11` por desativação do `www4.planalto.gov.br` | Página mensal única (`MAX_CHARS=30k`) | `1` cr | Sonda pendente de `1` cr no novo portal antes de trocar URL | **CONDICIONAL** | `P1` |
| 2 | `Banco Central \| Normas` | `https://www.bcb.gov.br/estabilidadefinanceira/buscanormas?...` | `api_bcb` (API SharePoint JSON BCB) | Não | Se API falhar | `25` / `6` (`07/12` manhã: janela pós-sexta) | Estável após paginação `startrow` (`02/12` e `07/12` 100%) | Até `5×100` (`500` itens) | `0` cr | Nenhuma em `02/12` ou `07/12`; `paginacao_incompleta` se `>= 500` | **CONDICIONAL** | `P1` |
| 3 | `CCEE \| Noticias` | `https://www.ccee.org.br/busca-ccee?q=&dtIni=...&dtFim=...` | `html` (busca filtrada por data) | Não | Só em erro técnico real (não em `vazio_legitimo`) | `1` / `0` (`vazio_legitimo`) | Queda indevida para Firecrawl em `30/11` e `04/12` (`1` cr desperdiçado) | Busca por janela + Plone (`max_paginas=4`) | `0` cr | Corrigido falso zero com `vazio_legitimo` | **CONDICIONAL** | `P2` |
| 4 | `Destaques do D.O.U.` | `https://www.in.gov.br/leiturajornal` | `inlabs` (`highlightType`) preferencial; `firecrawl` secundário | Só se INLABS falhar | Firecrawl `P1` | `0` (s/ creds) / `INLABS OK` (`07/12`) | `0` cr em `07/12` via INLABS; F5 WAF bloqueava `in.gov.br` em `02/12` | XML diário ou página única | `0` cr | Nenhuma com INLABS ativo | **CONDICIONAL** | `P1` |
| 5 | `Diário Oficial da União \| Seção 1` | `https://www.in.gov.br/leiturajornal?secao=dou1` | `dou` → INLABS ZIP/XML (`DO1.zip`) | Só se INLABS falhar | Firecrawl seção + até `20` atos | `0` (s/ creds) / `42+` grupos (`07/12`) | Em `07/12`, `INLABS` coletou 100% com `0` cr; em `02/12`, WAF rejeitou Firecrawl | ZIP diário completo (`DO1.zip`) | `0` cr | Bug de dupla contagem corrigido em `coleta_dou.py` | **CONDICIONAL** | `P1` |
| 6 | `Diário Oficial da União \| Seção 3` | `https://www.in.gov.br/leiturajornal?secao=dou3` | `dou` → INLABS ZIP/XML (`DO3.zip`) | Só se INLABS falhar | Firecrawl seção + cota `20` atos | `0` (s/ creds) / `3` itens CADE/MEC (`07/12`) | `0` cr em `07/12` via INLABS; mesmas condições WAF da Seção 1 | ZIP diário completo (`DO3.zip`) | `0` cr | Nenhuma com INLABS ativo | **CONDICIONAL** | `P1` |
| 7 | `Receita Federal \| Normas` | `https://normas.receita.fazenda.gov.br/pesquisa` | `receita` → API JSON Angular (`POST /api/indexacao/ato/pesquisar`) | Bloqueado (inelegível) | Nenhum via Firecrawl | `32` (`2` centrais) / `17` (`1` SC 228 em `07/12`) | Firecrawl falhava com HTTP `500` na SPA Angular; API JSON resolveu 100% | Até `6×100` (`600` atos) | `0` cr | Coautorias preservadas via `_raizes_orgao` | **INVIÁVEL** | `P3` |
| 8 | `Ministério da Fazenda \| Notícias` | `https://www.gov.br/fazenda/pt-br/assuntos/noticias` | `html` Plone clássico | Não | Se HTML falhar | `4` / `8` | 100% íntegra em `02/12` e `07/12` | Plone `?b_start:int=` (`4×30`) | `0` cr | Sujeita ao disjuntor `gov.br` em cascata | **VIÁVEL** | `P2` |
| 9 | `ANPD \| Notícias` | `https://www.gov.br/anpd/pt-br/assuntos/noticias` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `1` / `1` | 100% íntegra | `5×30` (`150` itens) | `0` cr | SPA JS; Firecrawl só funciona com hidratação | **CONDICIONAL** | `P2` |
| 10 | `CVM \| Notícias` | `https://www.gov.br/cvm/pt-br/assuntos/noticias` | `volto` (`++api++/@search`) | Busca (`2` cr/dia) | Só se Volto falhar ou falhar paginação | `15` / `14` | Estável após migração p/ `volto`; `busca` rendia `2` cr redundantes em `04/12` e `07/12` | `5×30` + busca opcional | `0` cr (antes `2` cr) | Busca dispensada quando Volto está íntegra | **CONDICIONAL** | `P1` |
| 11 | `B3 \| Ofícios e Comunicados` | `https://www.b3.com.br/pt_br/regulacao/oficios-e-comunicados/` | `b3` (HTTPS direto) | Não | Se HTTPS falhar | `2` / `0` | HTTP puro sofria Cloudflare `520`; HTTPS direto resolveu | Listagem única (`10` mais recentes) | `0` cr | Nenhuma dentro da janela diária | **CONDICIONAL** | `P2` |
| 12 | `CGU \| Notícias` | `https://www.gov.br/cgu/pt-br/assuntos/noticias/ultimas-noticias` | `html` Plone clássico | Não | Se HTML falhar | `6` / `4` | 100% íntegra em `02/12` e `07/12` | Plone `4×30` | `0` cr | Sujeita ao disjuntor `gov.br` | **VIÁVEL** | `P3` |
| 13 | `ANP \| Notícias` | `https://www.gov.br/anp/pt-br/canais_atendimento/imprensa/noticias-comunicados` | `html` (`pagina_inteira=true`) | Não | Se HTML falhar | `3` / `2` | 100% íntegra em `02/12` e `07/12` | Plone `4×30` | `0` cr | `pagina_inteira=true` obrigatória se cair p/ Firecrawl | **VIÁVEL** | `P2` |
| 14 | `ANP \| Consultas e Audiências Públicas` | `https://www.gov.br/anp/pt-br/assuntos/consultas-e-audiencias-publicas/consulta-audiencia-publica` | `anp_ano` (`/2026`, `pagina_inteira=true`) | Não | Se `/2026` falhar | `1` / `1` | 100% íntegra | Página anual completa | `0` cr | Preserva datas futuras de audiência | **VIÁVEL** | `P2` |
| 15 | `ANP \| Consultas Prévias` | `https://www.gov.br/anp/pt-br/assuntos/consultas-e-audiencias-publicas/consulta-previa` | `anp_ano` (`pagina_inteira=true`) | Não | Se `/2026` falhar | `0` / `0` | 100% íntegra (`sem_novidades`) | Página anual completa | `0` cr | Nenhuma | **VIÁVEL** | `P2` |
| 16 | `ANP \| Pautas e Atas da Diretoria Colegiada` | `https://www.gov.br/anp/pt-br/composicao/diretoria-colegiada/...` | `anp_ano` (`indice_documentos`) | Não | Se `/2026` falhar | `0` (`57` PDFs) / `0` | Corrigido descarte de `[Pauta]`/`[Ata]` em `02/12` | Página anual (`>30k` chars) | `0` cr | Truncamento em Firecrawl sem fatiamento | **CONDICIONAL** | `P3` |
| 17 | `MME \| Notícias` | `https://www.gov.br/mme/pt-br/assuntos/noticias` | `html` Plone clássico | Não | Se HTML falhar | `3` / `1` | 100% íntegra em `02/12` e `07/12` | Plone `4×30` | `0` cr | Disjuntor `gov.br` | **VIÁVEL** | `P2` |
| 18 | `MME \| Consultas Públicas` | `https://consultas-publicas.mme.gov.br/home` | `mme_consultas` (API REST pública POST) | Bloqueado | Nenhum via Firecrawl | `0` / `0` (`20` listadas) | Estável via API; detalhes retornam `403` | Até `10×20` (`200` consultas) | `0` cr | Preserva `id_consulta_mme` sem inventar URL | **INVIÁVEL** | `P3` |
| 19 | `ONS \| Notícias` | `https://www.ons.org.br/paginas/imprensa/noticias` | `ons` (API pública OData `Multicanais - Notícias`) | Não | Se OData falhar | `2` / `0` (`sem_novidades` em `07/12`) | Firecrawl antes falhava devolvendo `Nenhum item encontrado` | `$skiptoken`, `5×30` | `0` cr | SPA SharePoint pode vir vazia no Firecrawl | **CONDICIONAL** | `P2` |
| 20 | `ANEEL \| Últimas Notícias` | `https://www.gov.br/aneel/pt-br/assuntos/noticias` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `10` / `2` | 100% íntegra pós-migração p/ `volto` | `5×30` (`150` itens) | `0` cr | SPA JS | **CONDICIONAL** | `P2` |
| 21 | `Secretaria de Prêmios e Apostas \| Notícias` | `https://www.gov.br/fazenda/.../secretaria-de-premios-e-apostas/copy_of_noticias` | `html` | Não | Bloqueio por `P3`/reserva | `0` / `0` | Coleta funciona, mas `MAPA` no Filtro 1 possui `[]` (inelegível a Radar sem curadoria) | Plone `4×30` | `0` cr | Filtro 1 `[]` documentado e intocado | **CONDICIONAL** | `P3` |
| 22 | `Ministério do Meio Ambiente \| Notícias` | `https://www.gov.br/mma/pt-br/noticias` | `html` | Não | Se HTML falhar | `12` / `6` | 100% íntegra após correção da URL pública | Plone `4×30` | `0` cr | Disjuntor `gov.br` | **VIÁVEL** | `P2` |
| 23 | `Ministério da Agricultura \| Notícias` | `https://www.gov.br/agricultura/pt-br/assuntos/noticias` | `html` | Busca (`2` cr/dia) | Só se HTML falhar ou `paginacao_incompleta` | `1` / `1` | Em `07/12`, `busca` trouxe 10 resultados (`2` cr) com `0` aprovados após filtro | Plone `4×30` + busca | `0` cr (antes `2` cr) | Busca dispensada quando HTML traz `>= 10` itens sãos | **CONDICIONAL** | `P3` |
| 24 | `ANVISA \| Notícias` | `https://www.gov.br/anvisa/pt-br/assuntos/noticias-anvisa` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `3` / `1` | 100% íntegra | `5×30` | `0` cr | SPA JS | **CONDICIONAL** | `P2` |
| 25 | `INPI \| Notícias` | `https://www.gov.br/inpi/pt-br/central-de-conteudo/noticias/` | `html` | Não | Se HTML falhar | `4` / `2` | 100% íntegra | Plone `4×30` | `0` cr | Disjuntor `gov.br` | **VIÁVEL** | `P2` |
| 26 | `SENACON \| Notícias` | `https://www.gov.br/mj/.../noticias-senacon` | `html` | Não | Se HTML falhar | `1` / `2` | 100% íntegra | Plone `4×30` | `0` cr | Disjuntor `gov.br` | **VIÁVEL** | `P2` |
| 27 | `COAF \| Notícias` | `https://www.gov.br/coaf/pt-br/assuntos/noticias/ultimas-noticias` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `1` / `0` | Falso `sem_novidades` resolvido com `volto` | `5×30` | `0` cr | SPA JS | **CONDICIONAL** | `P2` |
| 28 | `ANM \| Notícias` | `https://www.gov.br/anm/pt-br/assuntos/noticias` | `html` | Não | Se HTML falhar | `2` / `3` | 100% íntegra | Plone `4×30` | `0` cr | Disjuntor `gov.br` | **VIÁVEL** | `P2` |
| 29 | `EPE \| Notícias` | `https://www.epe.gov.br/pt/imprensa/noticias` | `html` | Não | Se HTML falhar ou paginação truncar | `1` / `1` | Listagem fixa de `10` itens sem `?b_start:int=` | `10` itens (alerta se janela lotar página) | `0` cr | Camada 2 protege se `>=10` itens na mesma janela | **CONDICIONAL** | `P2` |
| 30 | `ANTAQ \| Notícias` | `https://www.gov.br/antaq/pt-br/central-de-conteudos/noticias` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `2` / `0` | Estável após correção da URL canônica e `volto` | `5×30` | `0` cr | SPA JS | **CONDICIONAL** | `P2` |
| 31 | `CNPE \| Comunicações` | `https://www.gov.br/mme/.../cnpe/comunicacoes` | `html` (`pagina_inteira=true`, `indice_documentos`) | Não | Se HTML falhar | `0` / `0` | Estável (`6` docs atemporais filtrados corretamente) | Índice único | `0` cr | Nenhuma | **VIÁVEL** | `P2` |
| 32 | `Kollemata \| Decretos` | `https://sinoreg-es.org.br/decretos/` | `wordpress` (HTML + `/wp-json/wp/v2/posts`) | Não | Se WP falhar | `3` / `1` | 100% íntegra com deduplicação HTML×WP | Até `5×50` (`250` posts) | `0` cr | `paginacao_incompleta` monitorada | **CONDICIONAL** | `P2` |
| 33 | `ANATEL \| Notícias` | `https://www.gov.br/anatel/pt-br/assuntos/noticias` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `3` / `3` | 100% íntegra | `5×30` | `0` cr | SPA JS | **CONDICIONAL** | `P2` |
| 34 | `SUSEP \| Notícias` | `https://www.gov.br/susep/pt-br/central-de-conteudos/noticias` | `volto` (`++api++/@search`) | Não | Se Volto falhar | `0` / `0` | 100% íntegra | `5×30` | `0` cr | SPA JS | **CONDICIONAL** | `P2` |
| 35 | `ANTT \| Notícias - Defeso Eleitoral` | `https://www.gov.br/antt/pt-br/assuntos/noticias-defeso-eleitoral` | `html` | Não | Se HTML falhar | `4` / `2` | 100% íntegra | Plone `4×30` | `0` cr | Disjuntor `gov.br` | **VIÁVEL** | `P2` |
| 36 | `RC Ambiental` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `0` / `0` | Fluxo íntegro via `boletim-entrada` | Integral via JSON | `0` cr | Origem externa: **NÃO VERIFICÁVEL** externamente | **INVIÁVEL** | `P3` |
| 37 | `Latin Lawyer` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `1` / `1` | Fluxo íntegro | Integral via JSON | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |
| 38 | `Agência iNFRA` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `4` / `4` | Fluxo íntegro | Integral via JSON | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |
| 39 | `iNFRA Energia` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `22` / `20` | Fluxo íntegro | Integral via JSON | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |
| 40 | `IRIB` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `0` / `0` | Fluxo íntegro | Integral via JSON | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |
| 41 | `Kollemata \| E-mails` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `0` / `0` | Fluxo íntegro | Integral via JSON | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |
| 42 | `Tributário.com` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `42` / `4` | Fatiamento por item inteiro impediu perda no `30k` | Fatiamento completo | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |
| 43 | `Portal da Reforma Tributária` | `""` (`entrada/emails/itens.json`) | `email` | Nunca | Nenhum (caixa de entrada) | `11` / `2` | Fluxo íntegro | Integral via JSON | `0` cr | Idem (**NÃO VERIFICÁVEL**) | **INVIÁVEL** | `P3` |

> **Nota sobre `Planalto | Resenha Diaria` (sonda pendente autorizada):** A URL sucessora identificada na Biblioteca da Presidência é `https://portaldalegislacao.presidencia.gov.br/pages/resenha-diaria.html`. Conforme a restrição da missão de não consumir créditos do Firecrawl durante a investigação, **nenhuma chamada Firecrawl foi executada** contra o novo endereço; recomenda-se uma única sonda autorizada de **`1` crédito** antes de atualizar `scripts/gerar_boletim.py:fontes_execucao()`. Enquanto a URL legada permanecer configurada, o cooldown automático (`2` dias) evita desperdício diário repetido em `502`.

---

## 4. Salvaguardas de Orçamento e Regras Operacionais Implementadas

As 12 salvaguardas implementadas em [`scripts/controle_firecrawl.py`](../scripts/controle_firecrawl.py) e integradas em [`scripts/gerar_boletim.py`](../scripts/gerar_boletim.py) e [`scripts/coleta_dou.py`](../scripts/coleta_dou.py):

1. **Teto diário normal (`TETO_DIARIO_NORMAL = 35` créditos):** limita gastos em dias comuns/parciais.
2. **Teto diário de emergência para `P1` (`TETO_DIARIO_EMERGENCIA = 55` créditos):** permite cobrir quedas simultâneas do DOU (INLABS indisponível) + fontes `P1`.
3. **Reserva mensal de segurança (`RESERVA_SEGURANCA_MENSAL = 150` créditos):** abaixo ou igual a `150` créditos no ciclo, somente fontes `P1` (`Planalto`, `BCB`, `DOU`, `CVM`) podem usar Firecrawl.
4. **Bloqueio rígido de saldo zero (`saldo_estimado_restante < custo`)** e detecção imediata de **HTTP `402` / `quota exceeded` (`eh_erro_cota_firecrawl`)**, sem cobrar crédito falso nem insistir em chamadas subsequentes.
5. **Disjuntor de cascata por host (`LIMITE_QUEDAS_MESMO_HOST = 4`):** se `www.gov.br` sofrer falha sistêmica (como `25/11` e `30/11`), o fallback bloqueia após `4` quedas no mesmo host em vez de gastar `22+` créditos.
6. **Cooldown de falha recente inútil (`DIAS_COOLDOWN_RECENTE = 2`):** suprime repetição diária na mesma URL quando a execução anterior gastou crédito e devolveu `0` publicações com erro (`502`, timeout, `erro_conteudo_origem`), liberando automaticamente se a URL mudar ou com `forcar_sonda=True`.
7. **Distinção de `robots.txt` explícito (`robots_explicito`) vs falha transitória (`5xx`/rede):** `Disallow` explícito (`200`/`401`/`403`) define `pular_firecrawl=True`; falha transitória permite fallback limitado pelo disjuntor.
8. **Distinção de ausência legítima (`vazio_legitimo`):** buscas filtradas por data na URL (`dtIni=...`) com marcador vazio legítimo (`0 documentos listados`, `Nenhum resultado foi encontrado`) retornam `estruturado=True` sem gastar fallback.
9. **Dispensa automática de `busca_complementar` redundante:** economiza `4` créditos/dia em `CVM` e `Agricultura` enquanto a coleta direta estiver íntegra, reativando automaticamente se a fonte cair para Firecrawl ou tiver `paginacao_incompleta=True`.
10. **Enriquecimento controlado em Camada 2 (`paginacao_incompleta` / `metadados_incompletos`):** acrescenta bloco `## Complemento Firecrawl (camada 2)` no dossier sem truncar nenhum item já coletado diretamente.
11. **Correção da dupla contagem de créditos no DOU (`coleta_dou.py`):** `_baixar` separado de `ler_leitura` e `ler_ato`, eliminando `+2` créditos para `1` chamada quando a página traz WAF ou HTML sem `texto-dou`.
12. **Auditoria completa no `log_execucao.json`:** bloco `controle_firecrawl` registra saldo inicial/restante, consumo por categoria, quedas por host, buscas dispensadas e cada decisão/bloqueio.

---

## 5. Projeção Mensal para 22 Dias Úteis (Cota = `1.000` créditos)

| Cenário mensal (`22` dias úteis) | Coleta direta + INLABS | Busca complementar | Camada 2 / Fallbacks Web | DOU via Firecrawl (emergência INLABS) | Total mensal projetado | Saldo remanescente (`1.000`) | Reserva `150` cr intacta? |
|---|---|---|---|---|---|---|---|
| **Conservador** *(INLABS ativo, 0 quedas; `CVM`/`Agricultura` íntegras dispensam busca; Planalto em cooldown `*` ou novo portal validado)* | `0` cr (Planalto em cooldown `*` `~8` sondas/mês = `8` cr; ou novo portal validado `22 × 1 = 22` cr) | `0` cr (dispensada quando coleta direta íntegra) | `0–8` cr (eventuais sondas pontuais) | `0` cr | **`8` a `30` cr/mês** (`0,8%`–`3,0%`) | `970` a `992` cr | **Sim (`970+` > `150`)** |
| **Esperado** *(Planalto ativo + 2 quedas/enriquecimentos web/dia + ~1 busca em dias com falha + ~2 apoios pontuais DOU/mês)* | `22 × 1 = 22` cr (Planalto) | `~11 × 2 = 22` cr (só quando coleta direta falha/incompleta) | `22 × 2 = 44` cr (enriquecimento/fallbacks `P1`/`P2`) | `~20` cr (reabertura pontual DOU no mês) | **`108` cr/mês** (`10,8%`) | `892` cr | **Sim (`892` > `150`)** |
| **Intensivo** *(instabilidades recorrentes no INLABS e `gov.br`: `4` dias DOU completo `22` cr/dia + `3` dias limitados pelo teto `35` cr/dia + `15` dias esperados `~5` cr/dia)* | `22` cr | `15 × 2 = 30` cr | `3 × 35 = 105` cr *(limitados por disjuntor host `4` + teto `35`)* + `~45` cr nos 15 dias normais | `4 × 22 = 88` cr *(limitado pelo teto DOU + emergência `55`)* | **`290` cr/mês** *(máximo teórico com estresse extremo diário em `10d×35 + 5d×55 + 7d×5` = `660` cr/mês)* | `710` cr *(ou `340` cr sob estresse extremo contínuo)* | **Sim (`>= 340` > `150`)** |

**Conclusão operacional:** a cota de **`1.000` créditos/mês** passa de um regime que oscilava entre desperdício diário cego (`5–6` cr/dia inúteis) e tempestades de `32–54` créditos para um regime previsível (`~8–30` cr/mês em operação nominal e `~108` cr/mês no cenário esperado), liberando orçamento real para recuperar quedas legítimas e páginas truncadas sem jamais comprometer a reserva mensal de emergência (`150` créditos) do núcleo `P1`.

---

## 6. Contabilização Real vs. Estimada, Bloqueios Pré-API e Concorrência

Para eliminar o falso consumo identificado na validação de `08/12/2026` (em que `Destaques do D.O.U.` registrou `1` crédito estimado apesar de bloqueado antes da API, enquanto o DOU registrou `0`) e proteger a cota entre execuções no GitHub Actions:

1. **Modelo de cobrança da API v2 do Firecrawl (`estimar_custo_operacao_firecrawl` e `creditos_resposta_firecrawl`):**
   - `get_credit_usage` (`saldo` / `uso_saldo`): `0` créditos;
   - `scrape` (`coleta` / `fallback` / `complemento` / `dou`): `max(1, num_pages)` + `4` se `proxy == "stealth"` + `4` se houver formato `json`/`extract` (nunca abaixo de `credits_used` quando informado em `metadata`);
   - `search` (`busca`): `2` créditos a cada `10` resultados solicitados (mínimo `2`).
2. **Separação estrita entre consumo real e estimado (`registrar_uso`, `resumo`, `creditos_da_execucao`):**
   - **Consumo real:** `consumo_real.api_delta` (`saldo_inicial - saldo_final_real`, quando ambos vêm de `api_real`) e `consumo_real.medido_respostas` (`creditos_medidos_resposta`, vindo diretamente de `metadata.credits_used` / resposta do SDK);
   - **Consumo estimado:** `consumo_estimado.nao_medido` (`creditos_estimados_nao_medidos`, aplicado somente quando a chamada retorna sem `credits_used` ou sofre *timeout* em voo sem prova de não cobrança) e `creditos_estimados(material, buscas)` separado por `creditos_coletas`, `creditos_buscas` e `dou`.
3. **Bloqueios pré-API e erros sem cobrança (`eh_bloqueio_pre_api_firecrawl`, `eh_erro_api_sem_cobranca_firecrawl`, `creditos_erro_firecrawl`):**
   - Exceções locais pré-API (`ConnectionError`, `ValueError`, credencial ausente, URL inválida ou bloqueio do controlador antes da requisição) e erros HTTP/API do Firecrawl sem `charge_id` (incluindo `402` / `quota exceeded`, `401`, `403`, `429`, `5xx`) registram `0` créditos, não alimentam `creditos_estimados_nao_medidos` e não contaminam `historico_falhas` nem `quedas_por_host`. Contadores dedicados (`chamadas_bloqueadas_pre_api` e `chamadas_erro_api_sem_cobranca`) rastreiam essas ocorrências separadamente.
4. **Persistência entre execuções e recuperação de falhas:**
   - O orçamento mensal e o histórico de falhas são salvos em `output/dossier/indice.json` logo após a coleta (`salvar_dossier`) e novamente em `output/log_execucao.json` ao final do pipeline. Na execução seguinte, `_escolher_fonte_persistencia` seleciona o arquivo com timestamp mais recente, preservando o saldo e os cooldowns mesmo se a etapa posterior (Gemini) for interrompida antes de gravar `log_execucao.json`.
5. **Proteção contra concorrência e limitação documentada entre runners:**
   - **No mesmo processo / host:** `ControladorFirecrawl` protege leitura, autorização e contabilização com `threading.RLock`, mantém reservas em voo (`_reservas_em_voo` incluídas em `_creditos_comprometidos()` e `_saldo_comprometido_restante()`) até a conclusão/falha da chamada, serializa o acesso em disco via `trava_orcamento_local` (`fcntl.flock`) e ressincroniza o saldo gratuitamente pela API (`sincronizar_saldo_api`) antes do DOU e das buscas complementares;
   - **No workflow de produção:** `.github/workflows/boletim.yml` serializa execuções simultâneas via `concurrency: group: gerar-radares-juridicos` (`cancel-in-progress: false`);
   - **Limitação residual entre runners independentes:** a API v2 do Firecrawl não oferece débito atômico com reserva prévia no servidor, e runners efêmeros distintos (por exemplo, um workflow manual separado ou execução externa usando a mesma `FIRECRAWL_API_KEY`) não compartilham memória nem `fcntl.flock`. Nessa hipótese excepcional, a ressincronização gratuita antes de cada etapa reduz a janela de corrida, mas não elimina a possibilidade teórica de ultrapassagem de alguns créditos caso duas execuções disparem ao mesmo tempo fora do mesmo grupo `concurrency`.
