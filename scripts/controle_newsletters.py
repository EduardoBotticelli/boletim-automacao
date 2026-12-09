"""Controle de elegibilidade e historico entre edicoes para fontes de newsletter (coleta=email)."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

FUSO = ZoneInfo("America/Sao_Paulo")
JANELA_RETENCAO_HISTORICO_DIAS = 30
MAX_ATRASO_NEWSLETTER_DIAS = 15

ESTADOS_VALIDOS = (
    "coletada",
    "sugerida",
    "rejeitada",
    "aprovada",
    "incluida_no_eml",
)
ESTADOS_PUBLICADOS = ("incluida_no_eml", "aprovada")
PRIORIDADE_ESTADO = {
    "coletada": 1,
    "sugerida": 2,
    "rejeitada": 3,
    "aprovada": 4,
    "incluida_no_eml": 5,
}

CAMPOS_RASTREIO_OPCIONAIS = (
    "disponibilizado_em",
    "recebido_em",
    "elegivel_atrasada",
    "suprimida_ja_publicada",
    "estado_historico_anterior",
    "motivo_elegibilidade",
    "newsletter_atrasada",
)


def normalizar_texto(valor: Any) -> str:
    return " ".join(str(valor or "").casefold().split())


def normalizar_url(url: Any) -> str:
    return str(url or "").strip().split("#")[0].rstrip("/").casefold()


def parse_iso_datetime(valor: Any) -> dt.datetime | None:
    if not isinstance(valor, str) or not valor.strip():
        return None
    texto = valor.strip()
    try:
        momento = dt.datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None
    if momento.tzinfo is None:
        return momento.replace(tzinfo=FUSO)
    return momento.astimezone(FUSO)


def _parse_date(valor: Any) -> dt.date | None:
    texto = str(valor or "").strip()[:10]
    if not texto:
        return None
    try:
        return dt.date.fromisoformat(texto)
    except ValueError:
        return None


def chave_item(fonte: Any, url: Any, titulo: Any) -> str:
    return f"{normalizar_texto(fonte)}||{normalizar_url(url)}||{normalizar_texto(titulo)}"


def chave_url(fonte: Any, url: Any) -> str:
    return f"{normalizar_texto(fonte)}||{normalizar_url(url)}"


def _eh_item_email(item: dict[str, Any], fontes_email: set[str] | None) -> bool:
    if not isinstance(item, dict):
        return False
    fonte_norm = normalizar_texto(item.get("fonte"))
    if not fonte_norm:
        return False
    if fontes_email is None:
        return True
    return fonte_norm in fontes_email


def _flags_estado(estado: str) -> dict[str, bool]:
    return {
        "publicada": estado in ESTADOS_PUBLICADOS,
        "em_eml": estado == "incluida_no_eml",
        "rejeitada": estado == "rejeitada",
    }


def _combinar_registro(
    mapa: dict[str, dict[str, Any]],
    *,
    fonte: str,
    url: str,
    titulo: str,
    estado: str,
    data_recebimento: str = "",
    disponibilizado_em: str = "",
    data_edicao: str = "",
) -> None:
    if estado not in PRIORIDADE_ESTADO:
        return
    fonte_limpa = str(fonte or "").strip()
    url_limpa = str(url or "").strip()
    titulo_limpo = str(titulo or "").strip()
    if not fonte_limpa or (not url_limpa and not titulo_limpo):
        return

    ch = chave_item(fonte_limpa, url_limpa, titulo_limpo)
    existente = mapa.get(ch)
    if existente is None:
        flags = _flags_estado(estado)
        mapa[ch] = {
            "fonte": fonte_limpa,
            "url": url_limpa,
            "titulo": titulo_limpo,
            "data": str(data_recebimento or "")[:10],
            "disponibilizado_em": str(disponibilizado_em or ""),
            "estado": estado,
            "ultima_edicao": str(data_edicao or "")[:10],
            **flags,
        }
        return

    prio_atual = PRIORIDADE_ESTADO.get(existente.get("estado", ""), 0)
    prio_novo = PRIORIDADE_ESTADO[estado]
    if prio_novo > prio_atual or (
        prio_novo == prio_atual and str(data_edicao or "")[:10] > str(existente.get("ultima_edicao") or "")
    ):
        existente["estado"] = estado
        existente.update(_flags_estado(estado))
    if not existente.get("data") and data_recebimento:
        existente["data"] = str(data_recebimento)[:10]
    if not existente.get("disponibilizado_em") and disponibilizado_em:
        existente["disponibilizado_em"] = str(disponibilizado_em)
    if str(data_edicao or "")[:10] > str(existente.get("ultima_edicao") or ""):
        existente["ultima_edicao"] = str(data_edicao)[:10]


def _normalizar_mapa_anterior(
    historico_anterior: Any,
    *,
    fontes_norm: set[str] | None,
) -> dict[str, dict[str, Any]]:
    mapa: dict[str, dict[str, Any]] = {}
    if not isinstance(historico_anterior, dict):
        return mapa
    bruto = historico_anterior.get("itens", historico_anterior)
    if not isinstance(bruto, dict):
        return mapa
    for reg in bruto.values():
        if not isinstance(reg, dict) or not _eh_item_email(reg, fontes_norm):
            continue
        _combinar_registro(
            mapa,
            fonte=reg.get("fonte", ""),
            url=reg.get("url", ""),
            titulo=reg.get("titulo", ""),
            estado=str(reg.get("estado") or ""),
            data_recebimento=reg.get("data", ""),
            disponibilizado_em=reg.get("disponibilizado_em", ""),
            data_edicao=reg.get("ultima_edicao", ""),
        )
    return mapa


def atualizar_historico_newsletters(
    historico_anterior: Any = None,
    *,
    boletim_anterior: Any = None,
    decisoes_anteriores: Any = None,
    resumo_final_anterior: Any = None,
    fontes_email: list[str] | tuple[str, ...] | set[str] | None = None,
    hoje: dt.date | None = None,
) -> dict[str, Any]:
    """
    Consolida o historico persistido entre execucoes diferenciando:
    coletada, sugerida, rejeitada, aprovada e incluida_no_eml.
    """
    data_ref = hoje or dt.datetime.now(FUSO).date()
    corte = data_ref - dt.timedelta(days=JANELA_RETENCAO_HISTORICO_DIAS)
    fontes_norm = {normalizar_texto(f) for f in fontes_email} if fontes_email is not None else None
    mapa = _normalizar_mapa_anterior(historico_anterior, fontes_norm=fontes_norm)

    data_boletim_ant = ""
    if isinstance(boletim_anterior, dict):
        data_boletim_ant = str(boletim_anterior.get("data_execucao") or "")[:10]
        for item in boletim_anterior.get("itens") or []:
            if not _eh_item_email(item, fontes_norm):
                continue
            boletins = item.get("boletins")
            if boletins is None:
                boletins = item.get("boletins_confirmados")
            estado = "sugerida" if isinstance(boletins, list) and len(boletins) > 0 else "coletada"
            _combinar_registro(
                mapa,
                fonte=item.get("fonte", ""),
                url=item.get("url", ""),
                titulo=item.get("titulo", ""),
                estado=estado,
                data_recebimento=item.get("data_publicacao", ""),
                disponibilizado_em=item.get("disponibilizado_em", ""),
                data_edicao=data_boletim_ant or str(item.get("data_publicacao") or ""),
            )

    if isinstance(decisoes_anteriores, dict) and decisoes_anteriores.get("revisao_concluida") is True:
        data_dec = str(decisoes_anteriores.get("data_execucao") or data_boletim_ant)[:10]
        lista_dec = decisoes_anteriores.get("decisoes") or []
        resumo_sucesso = (
            isinstance(resumo_final_anterior, dict)
            and resumo_final_anterior.get("status") == "sucesso"
            and str(resumo_final_anterior.get("data_edicao") or "")[:10] == data_dec
        )
        tem_lista_eml = isinstance(resumo_final_anterior, dict) and isinstance(
            resumo_final_anterior.get("publicadas_no_eml"), list
        )
        for dec in lista_dec:
            if not _eh_item_email(dec, fontes_norm):
                continue
            status = str(dec.get("status") or "").strip().lower()
            radares = dec.get("radares_finais")
            if not isinstance(radares, list):
                radares = dec.get("boletins") or []
            if status in ("aprovado", "aprovada", "aprovar") and radares:
                estado = "incluida_no_eml" if (resumo_sucesso and not tem_lista_eml) else "aprovada"
            elif status in ("rejeitado", "rejeitada", "rejeitar", "descartado", "descartada"):
                estado = "rejeitada"
            else:
                continue
            _combinar_registro(
                mapa,
                fonte=dec.get("fonte", ""),
                url=dec.get("url", ""),
                titulo=dec.get("titulo", ""),
                estado=estado,
                data_edicao=data_dec,
            )

    if isinstance(resumo_final_anterior, dict) and resumo_final_anterior.get("status") == "sucesso":
        data_res = str(resumo_final_anterior.get("data_edicao") or data_boletim_ant)[:10]
        for pub in resumo_final_anterior.get("publicadas_no_eml") or []:
            if not _eh_item_email(pub, fontes_norm):
                continue
            _combinar_registro(
                mapa,
                fonte=pub.get("fonte", ""),
                url=pub.get("url", ""),
                titulo=pub.get("titulo", ""),
                estado="incluida_no_eml",
                data_recebimento=pub.get("data_publicacao", ""),
                data_edicao=data_res,
            )
        for rej in resumo_final_anterior.get("fora_do_email") or []:
            if not _eh_item_email(rej, fontes_norm):
                continue
            _combinar_registro(
                mapa,
                fonte=rej.get("fonte", ""),
                url=rej.get("url", ""),
                titulo=rej.get("titulo", ""),
                estado="rejeitada",
                data_edicao=data_res,
            )

    filtrados: dict[str, dict[str, Any]] = {}
    for ch, reg in mapa.items():
        datas_ref = [
            d
            for d in (
                _parse_date(reg.get("ultima_edicao")),
                _parse_date(reg.get("data")),
                (_parse_iso_date_local(reg.get("disponibilizado_em"))),
            )
            if d is not None
        ]
        if datas_ref and max(datas_ref) < corte:
            continue
        filtrados[ch] = reg

    return {
        "versao": 1,
        "atualizado_em": dt.datetime.now(FUSO).isoformat(timespec="seconds"),
        "itens": filtrados,
    }


def _parse_iso_date_local(valor: Any) -> dt.date | None:
    momento = parse_iso_datetime(valor)
    return momento.date() if momento is not None else None


def registrar_coleta_edicao(
    historico: dict[str, Any] | None,
    itens_boletim: list[dict[str, Any]],
    data_edicao: str,
    *,
    fontes_email: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, Any]:
    """
    Atualiza o historico ao final da coleta com os itens que entraram no boletim.json,
    registrando-os apenas como 'sugerida' ou 'coletada' (nunca como publicados).
    """
    fontes_norm = {normalizar_texto(f) for f in fontes_email} if fontes_email is not None else None
    mapa = _normalizar_mapa_anterior(historico, fontes_norm=fontes_norm)
    for item in itens_boletim or []:
        if not _eh_item_email(item, fontes_norm):
            continue
        boletins = item.get("boletins")
        estado = "sugerida" if isinstance(boletins, list) and len(boletins) > 0 else "coletada"
        _combinar_registro(
            mapa,
            fonte=item.get("fonte", ""),
            url=item.get("url", ""),
            titulo=item.get("titulo", ""),
            estado=estado,
            data_recebimento=item.get("data_publicacao", ""),
            disponibilizado_em=item.get("disponibilizado_em", ""),
            data_edicao=data_edicao,
        )
    return {
        "versao": 1,
        "atualizado_em": dt.datetime.now(FUSO).isoformat(timespec="seconds"),
        "itens": mapa,
    }


def _contagem_urls_historico(historico_itens: dict[str, dict[str, Any]]) -> dict[str, set[str]]:
    titulos_por_url: dict[str, set[str]] = {}
    for reg in historico_itens.values():
        ch_u = chave_url(reg.get("fonte"), reg.get("url"))
        if not ch_u or not normalizar_url(reg.get("url")):
            continue
        titulos_por_url.setdefault(ch_u, set()).add(normalizar_texto(reg.get("titulo")))
    return titulos_por_url


def _indice_url_historico(historico_itens: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    por_url: dict[str, dict[str, Any]] = {}
    for reg in historico_itens.values():
        ch_u = chave_url(reg.get("fonte"), reg.get("url"))
        if not ch_u or not normalizar_url(reg.get("url")):
            continue
        atual = por_url.get(ch_u)
        if atual is None or PRIORIDADE_ESTADO.get(reg.get("estado", ""), 0) > PRIORIDADE_ESTADO.get(atual.get("estado", ""), 0):
            por_url[ch_u] = reg
    return por_url


def avaliar_elegibilidade_email(
    itens_fonte: list[dict[str, Any]],
    inicio: dt.date,
    fim: dt.date,
    *,
    ultima_coleta_em: dt.datetime | str | None = None,
    historico: dict[str, Any] | None = None,
    max_atraso_dias: int = MAX_ATRASO_NEWSLETTER_DIAS,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Define elegibilidade de itens de newsletter preservando o campo 'data' original.
    """
    hist_itens = (
        historico.get("itens", historico)
        if isinstance(historico, dict)
        else {}
    )
    if not isinstance(hist_itens, dict):
        hist_itens = {}

    titulos_lote_por_url: dict[str, set[str]] = {}
    for item in itens_fonte:
        ch_u = chave_url(item.get("fonte"), item.get("url"))
        if ch_u and normalizar_url(item.get("url")):
            titulos_lote_por_url.setdefault(ch_u, set()).add(normalizar_texto(item.get("titulo")))

    titulos_hist_por_url = _contagem_urls_historico(hist_itens)
    hist_por_url = _indice_url_historico(hist_itens)
    ultima_coleta = parse_iso_datetime(ultima_coleta_em) if isinstance(ultima_coleta_em, str) else ultima_coleta_em
    if ultima_coleta is not None:
        ultima_coleta = ultima_coleta.astimezone(FUSO) if ultima_coleta.tzinfo else ultima_coleta.replace(tzinfo=FUSO)

    publicacoes: list[dict[str, Any]] = []
    resumo = {
        "total_lidas": len(itens_fonte),
        "janela_normal": 0,
        "atrasadas_elegiveis": 0,
        "suprimidas_ja_publicadas": 0,
        "rejeitadas_nao_publicadas": 0,
        "reavaliadas_rejeitadas": 0,
        "fora_da_janela": 0,
    }

    for item in itens_fonte:
        fonte = item.get("fonte", "")
        url = item.get("url", "")
        titulo = item.get("titulo", "")
        data_str = str(item.get("data") or "")[:10]
        data_rec = _parse_date(data_str)
        disp_str = str(item.get("disponibilizado_em") or "").strip()
        disp_dt = parse_iso_datetime(disp_str)

        ch_item = chave_item(fonte, url, titulo)
        ch_u = chave_url(fonte, url)
        url_compartilhada = (
            len(titulos_lote_por_url.get(ch_u, set())) > 1
            or len(titulos_hist_por_url.get(ch_u, set())) > 1
        )
        reg_ant = hist_itens.get(ch_item)
        if reg_ant is None and not url_compartilhada and ch_u in hist_por_url:
            reg_ant = hist_por_url[ch_u]

        estado_ant = str(reg_ant.get("estado") or "") if isinstance(reg_ant, dict) else ""
        if estado_ant == "rejeitada":
            resumo["rejeitadas_nao_publicadas"] += 1

        na_janela = bool(data_rec) and inicio <= data_rec <= fim
        elegivel_atrasada = False
        suprimida_ja_publicada = False
        motivo = "fora_da_janela"

        if estado_ant in ESTADOS_PUBLICADOS:
            suprimida_ja_publicada = True
            motivo = f"suprimida_{estado_ant}"
            resumo["suprimidas_ja_publicadas"] += 1
        elif na_janela:
            if estado_ant == "rejeitada":
                motivo = "janela_normal_reavaliacao_rejeitada"
                resumo["reavaliadas_rejeitadas"] += 1
            else:
                motivo = "janela_normal"
            resumo["janela_normal"] += 1
        elif data_rec is not None and data_rec < inicio and (fim - data_rec).days <= max_atraso_dias and not estado_ant:
            if disp_dt is not None:
                if (ultima_coleta is not None and disp_dt > ultima_coleta) or (
                    ultima_coleta is None and disp_dt.date() >= inicio
                ):
                    elegivel_atrasada = True
                    motivo = "atrasada_disponibilizada_pos_coleta"
            elif ultima_coleta is not None:
                data_ult = ultima_coleta.date()
                if data_ult < inicio and data_ult <= data_rec < inicio:
                    elegivel_atrasada = True
                    motivo = "atrasada_pos_lacuna_ou_feriado"

            if elegivel_atrasada:
                resumo["atrasadas_elegiveis"] += 1
            else:
                resumo["fora_da_janela"] += 1
        else:
            resumo["fora_da_janela"] += 1

        pub = {
            "titulo": titulo,
            "url": url,
            "data": data_str,
            "hora": "",
            "descricao": item.get("descricao", ""),
            "na_janela": na_janela,
            "elegivel_atrasada": elegivel_atrasada,
            "suprimida_ja_publicada": suprimida_ja_publicada,
            "enviar": bool(not suprimida_ja_publicada and (na_janela or elegivel_atrasada or not data_str)),
            "motivo_elegibilidade": motivo,
        }
        if disp_str:
            pub["disponibilizado_em"] = disp_str
        if item.get("recebido_em"):
            pub["recebido_em"] = str(item["recebido_em"]).strip()
        if estado_ant:
            pub["estado_historico_anterior"] = estado_ant
        if elegivel_atrasada:
            pub["newsletter_atrasada"] = True
        publicacoes.append(pub)

    return publicacoes, resumo
