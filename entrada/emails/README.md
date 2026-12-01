# Entrada de itens de e-mail

Atualize `itens.json` por commit com `atualizado_em` e uma lista `itens`. Cada
item deve conter `fonte`, `titulo`, `url`, `data` e `descricao`; `fonte` deve
ser o nome exato de uma fonte com `"coleta": "email"` em `fontes.json`.

`data` deve ser a data em que o e-mail chegou, no formato `AAAA-MM-DD` — não a
data do ato mencionado. A coleta usa essa data para aplicar a janela normal.
Sem itens, mantenha `"itens": []`.
