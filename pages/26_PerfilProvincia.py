# pages/26_PerfilProvincia.py — Perfil provincial integrado (casos, tasa, corredor, alertas y calidad)
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent))

import json
import os
import unicodedata
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
import streamlit as st

from utils.common import (
    PALETA,
    canonical_province_name,
    download_excel,
    format_number,
    get_data_corte,
    get_distinct_departments,
    get_distinct_events,
    get_distinct_provinces,
    get_distinct_years,
    get_parquet_path,
    load_population_department,
    load_population_province,
    query_duckdb,
    show_data_corte,
    show_semana_actual,
    sql_provincia_filter,
    style_argentina,
    style_fig,
)

# Centros y zoom para enfocar el mapa cuando se elige una provincia.
# Se usa la misma lógica que en el tablero nacional con genómica.
PROVINCIA_COORDENADAS = {
    "CABA": {"lat": -34.6037, "lon": -58.439, "zoom": 10.5},
    "Buenos Aires": {"lat": -36.6, "lon": -60.3, "zoom": 5.4},
    "Catamarca": {"lat": -28.5, "lon": -66.8, "zoom": 6.0},
    "Chaco": {"lat": -27.0, "lon": -60.7, "zoom": 5.9},
    "Chubut": {"lat": -43.0, "lon": -68.0, "zoom": 5.2},
    "Córdoba": {"lat": -32.4, "lon": -64.2, "zoom": 6.0},
    "Corrientes": {"lat": -28.6, "lon": -57.5, "zoom": 6.2},
    "Entre Ríos": {"lat": -32.0, "lon": -59.3, "zoom": 6.7},
    "Formosa": {"lat": -24.5, "lon": -59.9, "zoom": 5.9},
    "Jujuy": {"lat": -23.3, "lon": -65.7, "zoom": 6.5},
    "La Pampa": {"lat": -36.5, "lon": -65.8, "zoom": 6.0},
    "La Rioja": {"lat": -29.7, "lon": -67.3, "zoom": 6.4},
    "Mendoza": {"lat": -34.4, "lon": -68.6, "zoom": 6.1},
    "Misiones": {"lat": -26.7, "lon": -54.8, "zoom": 7.0},
    "Neuquén": {"lat": -38.5, "lon": -70.1, "zoom": 6.2},
    "Río Negro": {"lat": -39.8, "lon": -67.2, "zoom": 5.0},
    "Salta": {"lat": -23.8, "lon": -65.4, "zoom": 5.6},
    "San Juan": {"lat": -30.5, "lon": -68.5, "zoom": 6.5},
    "San Luis": {"lat": -33.9, "lon": -66.3, "zoom": 6.8},
    "Santa Cruz": {"lat": -49.0, "lon": -69.5, "zoom": 5.3},
    "Santa Fe": {"lat": -31.1, "lon": -60.7, "zoom": 6.1},
    "Santiago del Estero": {"lat": -27.8, "lon": -63.4, "zoom": 6.5},
    "Tierra del Fuego": {"lat": -53.8, "lon": -66.7, "zoom": 6.0},
    "Tucumán": {"lat": -26.8, "lon": -65.3, "zoom": 7.5},
}


def normalizar(texto):
    """Compara nombres con o sin tilde (la base tiene 'Cordoba' y 'Córdoba')."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto))
        if not unicodedata.combining(ch)
    ).strip().lower()


def centro_zoom(provincia):
    for nombre, cfg in PROVINCIA_COORDENADAS.items():
        if normalizar(nombre) == normalizar(provincia):
            return {"lat": cfg["lat"], "lon": cfg["lon"]}, cfg["zoom"]
    return {"lat": -38.0, "lon": -63.0}, 5.0


st.set_page_config(page_title="Perfil Provincial", page_icon="🗺️", layout="wide")
show_semana_actual()

st.title("🗺️ Perfil provincial de situación semanal")
st.markdown(
    "Una sola pantalla con **casos, tasa, corredor endémico, alertas, retraso y calidad del dato** "
    "para la provincia elegida. Todo se calcula con la base semanal disponible; lo que no existe "
    "en la base se marca explícitamente como **Sin dato**."
)

st.info(
    "**Nota metodológica.** La semana epidemiológica se define con `FECHAREGISTROCLINICA` "
    "(semana de **registro**), no con la fecha de inicio del cuadro. Por eso el retraso que se "
    "muestra acá es de **registro**, no de ocurrencia. La semana corriente puede estar incompleta."
)


# ─────────────────────────────────────────────────────────────────────────────
# Utilidades
# ─────────────────────────────────────────────────────────────────────────────
def sql_lit(valor):
    """Literal SQL seguro para cadenas simples."""
    return "'" + str(valor).replace("'", "''") + "'"


def normalizar_provincias(df):
    """Unifica variantes con/sin tilde (Cordoba/Córdoba) para no duplicar filas."""
    if df is not None and not df.empty and "PROVINCIA" in df.columns:
        df = df.copy()
        df["PROVINCIA"] = df["PROVINCIA"].map(canonical_province_name)
    return df


def fmt_pct(valor, decimales=1):
    if valor is None or pd.isna(valor):
        return "—"
    return f"{float(valor):.{decimales}f}".replace(".", ",") + "%"


def fmt_num(valor, decimales=0):
    if valor is None or pd.isna(valor):
        return "—"
    if decimales == 0:
        return format_number(float(valor), 0)
    return f"{float(valor):,.{decimales}f}".replace(",", "TEMP").replace(".", ",").replace("TEMP", ".")


def clasificar_corredor(valor, q25, q50, q75):
    if valor is None or pd.isna(valor) or any(pd.isna(x) for x in (q25, q50, q75)):
        return "Sin histórico", "⚪"
    if valor >= q75:
        return "Brote", "🔴"
    if valor >= q50:
        return "Alerta", "🟠"
    if valor >= q25:
        return "Seguridad", "🟡"
    return "Éxito", "🟢"


@st.cache_data(ttl=3600)
def cargar_poblacion_provincia(anio):
    df = load_population_province(anio)
    if df.empty:
        return pd.DataFrame(columns=["juri", "poblacion"])
    df = df[df["sexo_nombre"] == "Ambos sexos"].copy()
    df["juri"] = df["juri"].astype(str).str.zfill(2)
    return df.groupby("juri", as_index=False)["poblacion"].sum()


@st.cache_data(ttl=3600)
def cargar_poblacion_departamento(anio):
    df = load_population_department(anio)
    if df.empty:
        return pd.DataFrame(columns=["juri", "poblacion"])
    df = df[df["sexo_nombre"] == "Ambos sexos"].copy()
    df["juri"] = df["juri"].astype(str).str.zfill(5)
    return df.groupby("juri", as_index=False)["poblacion"].sum()


@st.cache_data(ttl=3600)
def cargar_geojson(nombre):
    """Carga provincia.json o departamento.json desde /data."""
    ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", nombre)
    if not os.path.exists(ruta):
        return None
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def make_choropleth(df, geo, locations, hover_name, hover_data, color_col, escala,
                    titulo, center, zoom, featureidkey="properties.in1"):
    """Coropleth con fallback entre motores de Plotly (provincias, depts o regiones)."""
    if geo is None or df.empty:
        return None
    comun = dict(
        data_frame=df,
        geojson=geo,
        locations=locations,
        featureidkey=featureidkey,
        color=color_col,
        hover_name=hover_name,
        hover_data=hover_data,
        center=center,
        zoom=zoom,
        opacity=0.78,
        color_continuous_scale=escala,
        title=titulo,
    )
    try:
        if hasattr(px, "choropleth_map"):
            try:
                return px.choropleth_map(map_style="carto-positron", **comun)
            except TypeError:
                return px.choropleth_map(mapbox_style="carto-positron", **comun)
        return px.choropleth_mapbox(mapbox_style="carto-positron", **comun)
    except Exception:
        return None


@st.cache_data(ttl=3600)
def cargar_datos(anio, evento, semana, provincia, depts_tuple):
    """Consulta única y agregada para alimentar toda la página."""
    filtros = [f"NOMBREEVENTOAGRP = {sql_lit(evento)}", "SEMANA != 53"]
    if provincia != "Todas":
        filtros.append(sql_provincia_filter('PROVINCIA', provincia))
    if depts_tuple:
        depts = ", ".join(sql_lit(d) for d in depts_tuple)
        filtros.append(f"DEPARTAMENTO IN ({depts})")
    where = " AND ".join(filtros)

    # Serie por provincia (5 años + actual). Base de corredores, KPIs y tabla resumen.
    q_serie = f"""
    SELECT CODIGO_PROVINCIA, PROVINCIA, ANIO, SEMANA, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE ANIO BETWEEN {anio - 5} AND {anio}
      AND {where}
    GROUP BY CODIGO_PROVINCIA, PROVINCIA, ANIO, SEMANA
    """
    serie = normalizar_provincias(query_duckdb(q_serie))
    if not serie.empty:
        serie["CODIGO_PROVINCIA"] = serie["CODIGO_PROVINCIA"].astype(str).str.zfill(2)

    # Departamento × semana del año (para alertas y small multiples)
    q_depto_sem = f"""
    SELECT PROVINCIA, COD_DEPTO, DEPARTAMENTO, ANIO, SEMANA, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE ANIO BETWEEN {anio - 5} AND {anio}
      AND SEMANA = {semana}
      AND {where}
    GROUP BY PROVINCIA, COD_DEPTO, DEPARTAMENTO, ANIO, SEMANA
    """
    depto_sem = normalizar_provincias(query_duckdb(q_depto_sem))

    q_depto_serie = f"""
    SELECT PROVINCIA, COD_DEPTO, DEPARTAMENTO, SEMANA, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE ANIO = {anio}
      AND {where}
    GROUP BY PROVINCIA, COD_DEPTO, DEPARTAMENTO, SEMANA
    """
    depto_serie = normalizar_provincias(query_duckdb(q_depto_serie))

    # Grupo etario real (epitools sí tiene GRUPO con datos)
    q_edad = f"""
    SELECT GRUPO, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE ANIO = {anio} AND SEMANA = {semana}
      AND {where}
    GROUP BY GRUPO
    ORDER BY CANTIDAD DESC
    """
    edad = query_duckdb(q_edad)

    # Todos los eventos de la semana (perfil de eventos de la jurisdicción)
    filtros_eventos = ["ANIO = %d" % anio, "SEMANA = %d" % semana]
    if provincia != "Todas":
        filtros_eventos.append(sql_provincia_filter('PROVINCIA', provincia))
    if depts_tuple:
        depts = ", ".join(sql_lit(d) for d in depts_tuple)
        filtros_eventos.append(f"DEPARTAMENTO IN ({depts})")
    q_eventos = f"""
    SELECT NOMBREEVENTOAGRP, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE {' AND '.join(filtros_eventos)}
    GROUP BY NOMBREEVENTOAGRP
    ORDER BY CANTIDAD DESC
    """
    eventos_sem = query_duckdb(q_eventos)

    # Mapa nacional de la semana (sin filtro de provincia, para contexto)
    q_mapa = f"""
    SELECT CODIGO_PROVINCIA, PROVINCIA, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE ANIO = {anio} AND SEMANA = {semana}
      AND NOMBREEVENTOAGRP = {sql_lit(evento)}
    GROUP BY CODIGO_PROVINCIA, PROVINCIA
    """
    mapa = normalizar_provincias(query_duckdb(q_mapa))
    if not mapa.empty:
        mapa["CODIGO_PROVINCIA"] = mapa["CODIGO_PROVINCIA"].astype(str).str.zfill(2)
        mapa = (
            mapa.groupby("CODIGO_PROVINCIA", as_index=False)
            .agg({"PROVINCIA": "first", "CANTIDAD": "sum"})
        )

    # Última semana con datos por provincia (atraso de reporte)
    q_retraso = f"""
    SELECT PROVINCIA, MAX(SEMANA) AS ULTIMA_SE
    FROM {{parquet}}
    WHERE ANIO = {anio}
      AND NOMBREEVENTOAGRP = {sql_lit(evento)}
    GROUP BY PROVINCIA
    """
    retraso = normalizar_provincias(query_duckdb(q_retraso))
    if not retraso.empty:
        retraso = retraso.groupby("PROVINCIA", as_index=False, observed=True)["ULTIMA_SE"].max()

    # Monitoreo de notificación (archivo auxiliar propio de epitools)
    monitor = pd.DataFrame()
    ruta_monitor = get_parquet_path("monitor_clinica.parquet")
    if os.path.exists(ruta_monitor):
        filtros_mon = ["ANIO = %d" % anio]
        if provincia != "Todas":
            filtros_mon.append(sql_provincia_filter('PROVINCIA', provincia))
        q_mon = f"""
        SELECT ORIGEN, SEMANA, SUM(CANTIDAD) AS CANTIDAD
        FROM {{parquet}}
        WHERE {' AND '.join(filtros_mon)}
        GROUP BY ORIGEN, SEMANA
        """
        monitor = query_duckdb(q_mon, filename="monitor_clinica.parquet")

    return {
        "serie": serie,
        "depto_sem": depto_sem,
        "depto_serie": depto_serie,
        "edad": edad,
        "eventos_sem": eventos_sem,
        "mapa": mapa,
        "retraso": retraso,
        "monitor": monitor,
    }


@st.cache_data(ttl=3600)
def cargar_region_sanitaria(anio, semana, evento):
    """Región Sanitaria para Buenos Aires, usando RSPBA.csv cuando existe."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ruta_rs = None
    for nombre in ("RSPBA.csv", "RS.csv", "RegionesSanitarias.csv"):
        candidato = os.path.join(base, "data", nombre)
        if os.path.exists(candidato):
            ruta_rs = candidato
            break
    if ruta_rs is None:
        return pd.DataFrame()

    try:
        rs = pd.read_csv(ruta_rs, sep=";", dtype={"CODIGO_LOCALIDAD": str})
        rs["CODIGO_LOCALIDAD"] = rs["CODIGO_LOCALIDAD"].str.zfill(5)
    except Exception:
        return pd.DataFrame()

    q = f"""
    SELECT COD_DEPTO, DEPARTAMENTO, SUM(CANTIDAD) AS CANTIDAD
    FROM {{parquet}}
    WHERE ANIO = {anio} AND SEMANA = {semana}
      AND NOMBREEVENTOAGRP = {sql_lit(evento)}
      AND PROVINCIA = 'Buenos Aires'
    GROUP BY COD_DEPTO, DEPARTAMENTO
    """
    casos = query_duckdb(q)
    if casos.empty:
        return pd.DataFrame()
    casos["COD_DEPTO"] = casos["COD_DEPTO"].astype(str).str.zfill(5)

    poblacion = cargar_poblacion_departamento(anio)
    if poblacion.empty:
        return pd.DataFrame()

    casos_rs = casos.merge(rs[["CODIGO_LOCALIDAD", "RS"]], left_on="COD_DEPTO", right_on="CODIGO_LOCALIDAD", how="inner")
    pob_rs = poblacion.merge(rs[["CODIGO_LOCALIDAD", "RS"]], left_on="juri", right_on="CODIGO_LOCALIDAD", how="inner")

    if casos_rs.empty or pob_rs.empty:
        return pd.DataFrame()

    casos_rs = casos_rs.groupby("RS", as_index=False)["CANTIDAD"].sum()
    pob_rs = pob_rs.groupby("RS", as_index=False)["poblacion"].sum()
    salida = casos_rs.merge(pob_rs, on="RS", how="left")
    salida["Tasa x100k"] = salida["CANTIDAD"] / salida["poblacion"] * 100000
    salida = salida.sort_values("Tasa x100k", ascending=False)
    return salida.rename(columns={"RS": "Región Sanitaria", "CANTIDAD": "Casos", "poblacion": "Población"})


@st.cache_data(ttl=3600)
def cargar_maestro_rs():
    """Maestro Partido -> Región Sanitaria (mismo CSV que usa epitoolspba)."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ruta = os.path.join(base, "data", "RSPBA.csv")
    if not os.path.exists(ruta):
        return pd.DataFrame()
    try:
        rs = pd.read_csv(ruta, sep=";", dtype={"CODIGO_LOCALIDAD": str})
        rs["CODIGO_LOCALIDAD"] = rs["CODIGO_LOCALIDAD"].str.zfill(5)
        return rs[["CODIGO_LOCALIDAD", "DEPARTAMENTO_CARGA", "RS"]]
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=3600)
def cargar_geo_regiones():
    """GeoJSON de Regiones Sanitarias uniendo partidos con RSPBA.csv (sin GDAL)."""
    rs = cargar_maestro_rs()
    geo_depto = cargar_geojson("departamento.json")
    if rs.empty or geo_depto is None:
        return None
    try:
        codigo_a_rs = dict(zip(rs["CODIGO_LOCALIDAD"], rs["RS"]))
        grupos = {}
        for feat in geo_depto.get("features", []):
            codigo = str(feat.get("properties", {}).get("in1", "")).zfill(5)
            region = codigo_a_rs.get(codigo)
            if region is None:
                continue
            try:
                geometria = shape(feat["geometry"])
            except Exception:
                continue
            grupos.setdefault(str(region), []).append(geometria)

        features = []
        for region, geometrias in sorted(grupos.items()):
            features.append({
                "type": "Feature",
                "id": region,
                "properties": {"RS": region},
                "geometry": mapping(unary_union(geometrias)),
            })
        if not features:
            return None
        return {"type": "FeatureCollection", "features": features}
    except Exception:
        return None


def armar_datos_regiones(depto_actual, rs, pob_depto, metrica):
    """Casos y tasa por Región Sanitaria a partir del detalle departamental."""
    if depto_actual.empty or rs.empty:
        return pd.DataFrame()
    casos = depto_actual[["COD_DEPTO", "CANTIDAD"]].copy()
    casos["id"] = casos["COD_DEPTO"].astype(str).str.zfill(5)
    casos = casos.merge(rs[["CODIGO_LOCALIDAD", "RS"]], left_on="id",
                        right_on="CODIGO_LOCALIDAD", how="inner")
    if casos.empty:
        return pd.DataFrame()
    rs_casos = casos.groupby("RS", as_index=False)["CANTIDAD"].sum()
    if pob_depto.empty:
        rs_casos["Población"] = np.nan
        rs_casos["Tasa x100k"] = np.nan
    else:
        pob_rs = pob_depto.merge(rs[["CODIGO_LOCALIDAD", "RS"]], left_on="juri",
                                 right_on="CODIGO_LOCALIDAD", how="inner")
        pob_rs = pob_rs.groupby("RS", as_index=False)["poblacion"].sum()
        rs_casos = rs_casos.merge(pob_rs, on="RS", how="left")
        rs_casos["Población"] = rs_casos["poblacion"]
        rs_casos["Tasa x100k"] = (
            rs_casos["CANTIDAD"] / rs_casos["poblacion"] * 100000
        ).replace([np.inf, -np.inf], np.nan)
    rs_casos["id"] = rs_casos["RS"].astype(str)
    rs_casos["VALOR"] = (
        rs_casos["CANTIDAD"] if metrica == "Casos" else rs_casos["Tasa x100k"]
    )
    return rs_casos.sort_values("VALOR", ascending=False)


def build_tabla_resumen(serie, anio, semana, pob_prov, retraso_df):
    """Una fila por provincia con todos los indicadores de la semana."""
    actual = (
        serie[(serie["ANIO"] == anio) & (serie["SEMANA"] == semana)]
        .groupby(["CODIGO_PROVINCIA", "PROVINCIA"], as_index=False, observed=True)["CANTIDAD"].sum()
    )
    if actual.empty:
        return pd.DataFrame()

    anterior = (
        serie[(serie["ANIO"] == anio) & (serie["SEMANA"] == semana - 1)]
        .groupby(["CODIGO_PROVINCIA", "PROVINCIA"], as_index=False, observed=True)["CANTIDAD"].sum()
    )
    anual = (
        serie[(serie["ANIO"] == anio - 1) & (serie["SEMANA"] == semana)]
        .groupby(["CODIGO_PROVINCIA", "PROVINCIA"], as_index=False, observed=True)["CANTIDAD"].sum()
    )
    historico = (
        serie[(serie["ANIO"] < anio) & (serie["SEMANA"] == semana)]
        .groupby(["CODIGO_PROVINCIA", "PROVINCIA", "ANIO"], as_index=False, observed=True)["CANTIDAD"].sum()
    )

    pob_map = dict(zip(pob_prov["juri"], pob_prov["poblacion"])) if not pob_prov.empty else {}
    corte_se = int(retraso_df["ULTIMA_SE"].max()) if not retraso_df.empty else semana
    atraso_map = {p: corte_se - int(u) for p, u in zip(retraso_df["PROVINCIA"], retraso_df["ULTIMA_SE"])} if not retraso_df.empty else {}

    filas = []
    for _, r in actual.iterrows():
        code, prov = r["CODIGO_PROVINCIA"], r["PROVINCIA"]
        valor = float(r["CANTIDAD"])
        prev = float(anual.loc[(anual["CODIGO_PROVINCIA"] == code) & (anual["PROVINCIA"] == prov), "CANTIDAD"].sum())
        sem_ant = float(anterior.loc[(anterior["CODIGO_PROVINCIA"] == code) & (anterior["PROVINCIA"] == prov), "CANTIDAD"].sum())
        hist = historico[(historico["CODIGO_PROVINCIA"] == code) & (historico["PROVINCIA"] == prov)]["CANTIDAD"]
        q25 = hist.quantile(0.25) if len(hist) >= 2 else np.nan
        q50 = hist.quantile(0.50) if len(hist) >= 2 else np.nan
        q75 = hist.quantile(0.75) if len(hist) >= 2 else np.nan
        estado, _ = clasificar_corredor(valor, q25, q50, q75)
        pob = pob_map.get(code, np.nan)

        filas.append({
            "PROVINCIA": prov,
            "CASOS_SE": int(valor),
            "POBLACION": int(pob) if pd.notna(pob) else np.nan,
            "TASA_X100K": round(valor / pob * 100000, 2) if pd.notna(pob) and pob > 0 else np.nan,
            "VAR_SEMANAL_PCT": round((valor - sem_ant) / sem_ant * 100, 1) if sem_ant > 0 else np.nan,
            "VAR_ANUAL_PCT": round((valor - prev) / prev * 100, 1) if prev > 0 else np.nan,
            "Q25": round(q25, 1) if pd.notna(q25) else np.nan,
            "Q50": round(q50, 1) if pd.notna(q50) else np.nan,
            "Q75": round(q75, 1) if pd.notna(q75) else np.nan,
            "CORREDOR": estado,
            "INDICE_EPIDEMICO": round(valor / q50, 2) if pd.notna(q50) and q50 > 0 else np.nan,
            "RETRASO_SE": atraso_map.get(prov, np.nan),
        })

    return pd.DataFrame(filas).sort_values("CASOS_SE", ascending=False).reset_index(drop=True)


def tabla_alertas(depto_sem, anio, min_casos=5):
    """Conteo de alertas por provincia/depto comparando con Q75 histórico de la misma SE."""
    if depto_sem.empty:
        return pd.DataFrame()
    hist = (
        depto_sem[depto_sem["ANIO"] < anio]
        .groupby(["PROVINCIA", "DEPARTAMENTO"], observed=True)["CANTIDAD"]
        .agg(q25=lambda x: x.quantile(0.25), q50=lambda x: x.quantile(0.50), q75=lambda x: x.quantile(0.75))
        .reset_index()
    )
    actual = depto_sem[depto_sem["ANIO"] == anio][["PROVINCIA", "DEPARTAMENTO", "CANTIDAD"]].copy()
    merged = actual.merge(hist, on=["PROVINCIA", "DEPARTAMENTO"], how="left")
    merged = merged[merged["CANTIDAD"] >= min_casos].copy()
    if merged.empty:
        return pd.DataFrame()
    merged["ESTADO"] = [
        clasificar_corredor(v, q25, q50, q75)[0]
        for v, q25, q50, q75 in zip(merged["CANTIDAD"], merged["q25"], merged["q50"], merged["q75"])
    ]
    merged["ESTADO"] = merged["ESTADO"].replace({"Éxito": "Normal", "Seguridad": "Normal", "Brote": "Alerta"})
    merged = merged.sort_values(["ESTADO", "CANTIDAD"], ascending=[True, False])
    return merged.rename(columns={
        "PROVINCIA": "Provincia", "DEPARTAMENTO": "Departamento",
        "CANTIDAD": "Casos", "q25": "Q25", "q50": "Q50", "q75": "Q75",
    })


def metricas_monitoreo(monitor, semana, provincia):
    """Regularidad, oportunidad, cobertura y notificación nula (estilo página 10)."""
    if monitor.empty:
        return None
    semana_ref = max(0, semana - 2)
    if semana_ref <= 0:
        return None
    m = monitor[monitor["SEMANA"] <= semana_ref]
    if m.empty:
        return None
    reg = m.groupby("ORIGEN", observed=True)["SEMANA"].nunique().astype(float)
    ult = m.groupby("ORIGEN", observed=True)["SEMANA"].max().astype(float)
    regularidad = (reg / semana_ref * 100).clip(upper=100)
    oportunidad = (semana_ref - ult).clip(lower=0)
    pivot = m.pivot_table(index="ORIGEN", columns="SEMANA", values="CANTIDAD", aggfunc="sum", fill_value=0)
    pivot = pivot.reindex(columns=range(1, semana_ref + 1), fill_value=0)
    total_celdas = pivot.shape[0] * pivot.shape[1]
    nula = float((pivot == 0).sum().sum()) / total_celdas * 100 if total_celdas else np.nan
    return {
        "regularidad": float(regularidad.median()),
        "oportunidad": float(oportunidad.median()),
        "cobertura": float((regularidad >= 50).mean() * 100),
        "notificacion_nula": nula,
        "origenes": int(len(reg)),
        "provincia": provincia,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Filtros
# ─────────────────────────────────────────────────────────────────────────────
years = get_distinct_years() or [2026]
events = get_distinct_events() or ["ETI/INFLUENZA"]
provincias = get_distinct_provinces()
corte = get_data_corte()

anio_default = corte["anio"] if corte and corte["anio"] in years else years[0]
sem_default = corte["semana"] if corte and corte["anio"] == anio_default else 52
sem_default = max(1, min(52, int(sem_default)))

c1, c2, c3, c4 = st.columns(4)
with c1:
    anio = st.selectbox("Año", years, index=years.index(anio_default) if anio_default in years else 0)
with c2:
    evento = st.selectbox("Evento", events)
with c3:
    semana = st.selectbox("Semana epidemiológica", list(range(1, 53)), index=sem_default - 1)
with c4:
    if "pending_provincia" in st.session_state:
        st.session_state["provincia_sel"] = st.session_state.pop("pending_provincia")
    provincia = st.selectbox("Provincia", ["Todas"] + provincias, key="provincia_sel")
if provincia != "Todas":
    provincia = canonical_province_name(provincia)

if provincia != "Todas":
    if st.button("🇦🇷 Volver a vista nacional"):
        st.session_state["pending_provincia"] = "Todas"
        st.rerun()

depts_sel = ()
if provincia != "Todas":
    disponibles = []
    # Departamentos reales de la provincia seleccionada (consulta ligera)
    q_depts = f"""
    SELECT DISTINCT DEPARTAMENTO FROM {{parquet}}
    WHERE {sql_provincia_filter('PROVINCIA', provincia)} AND ANIO = {anio}
    ORDER BY DEPARTAMENTO
    """
    df_depts = query_duckdb(q_depts)
    if not df_depts.empty:
        disponibles = df_depts["DEPARTAMENTO"].dropna().tolist()
    depts_tuple = tuple(st.multiselect("Departamento (opcional)", ["Todos"] + disponibles))
    depts_sel = tuple(d for d in depts_tuple if d != "Todos")

with st.spinner("Preparando indicadores..."):
    datos = cargar_datos(anio, evento, semana, provincia, depts_sel)

serie = datos["serie"]
if serie.empty:
    st.warning("No hay datos para los filtros seleccionados.")
    st.stop()

scope = serie.copy()
if provincia != "Todas":
    scope = scope[scope["PROVINCIA"] == provincia]
if depts_sel:
    # La serie está agregada por provincia; el filtro de depto impacta en las consultas de detalle.
    pass

pob_prov = cargar_poblacion_provincia(anio)
pob_depto = cargar_poblacion_departamento(anio)
geo_prov = cargar_geojson("provincia.json")
geo_depto = cargar_geojson("departamento.json")

tabla_resumen = build_tabla_resumen(serie, anio, semana, pob_prov, datos["retraso"])
tabla_alertas_df = tabla_alertas(datos["depto_sem"], anio)

# ── KPIs de la jurisdicción seleccionada ─────────────────────────────────────
casos_actual = float(scope[(scope["ANIO"] == anio) & (scope["SEMANA"] == semana)]["CANTIDAD"].sum())
casos_prev = float(scope[(scope["ANIO"] == anio) & (scope["SEMANA"] == semana - 1)]["CANTIDAD"].sum())
casos_anual = float(scope[(scope["ANIO"] == anio - 1) & (scope["SEMANA"] == semana)]["CANTIDAD"].sum())
hist_anual = (
    scope[(scope["ANIO"] < anio) & (scope["SEMANA"] == semana)]
    .groupby("ANIO", as_index=False)["CANTIDAD"].sum()["CANTIDAD"]
)
q25 = hist_anual.quantile(0.25) if len(hist_anual) >= 2 else np.nan
q50 = hist_anual.quantile(0.50) if len(hist_anual) >= 2 else np.nan
q75 = hist_anual.quantile(0.75) if len(hist_anual) >= 2 else np.nan
estado, emoji = clasificar_corredor(casos_actual, q25, q50, q75)

if provincia != "Todas":
    codigo_prov = scope["CODIGO_PROVINCIA"].iloc[0] if not scope.empty else None
    pob = float(pob_prov.loc[pob_prov["juri"] == codigo_prov, "poblacion"].sum()) if codigo_prov else np.nan
else:
    pob = float(pob_prov["poblacion"].sum()) if not pob_prov.empty else np.nan
tasa = casos_actual / pob * 100000 if pd.notna(pob) and pob > 0 else np.nan

var_sem = (casos_actual - casos_prev) / casos_prev * 100 if casos_prev > 0 else np.nan
var_anual = (casos_actual - casos_anual) / casos_anual * 100 if casos_anual > 0 else np.nan
indice = casos_actual / q50 if pd.notna(q50) and q50 > 0 else np.nan

retraso_df = datos["retraso"]
if not retraso_df.empty:
    corte_se = int(retraso_df["ULTIMA_SE"].max())
    if provincia != "Todas":
        val = retraso_df.loc[retraso_df["PROVINCIA"] == provincia, "ULTIMA_SE"]
        atraso_medio = corte_se - float(val.iloc[0]) if len(val) else np.nan
    else:
        atraso_medio = float((corte_se - retraso_df["ULTIMA_SE"]).median())
else:
    atraso_medio = np.nan

mon = metricas_monitoreo(datos["monitor"], semana, provincia)

k1, k2, k3, k4, k5, k6 = st.columns(6)
k1.metric("Casos SE", fmt_num(casos_actual), f"SE {semana} · {anio}")
k2.metric("Tasa x100k", fmt_num(tasa, 1), f"denominador {fmt_num(pob)}" if pd.notna(pob) else "Sin denominador")
k3.metric("Variación semanal", fmt_pct(var_sem), f"vs SE {semana - 1 if semana > 1 else 52}")
k4.metric("Variación anual", fmt_pct(var_anual), f"vs SE {semana}/{anio - 1}")
k5.metric("Corredor", f"{emoji} {estado}", f"Q75 = {fmt_num(q75)}" if pd.notna(q75) else "Sin histórico")
k6.metric("Índice epidémico", fmt_num(indice, 2), "casos / mediana 5 años" if pd.notna(indice) else "Sin histórico")

st.markdown("")
d1, d2, d3, d4, d5 = st.columns(5)
d1.metric("Alertas activas", int((tabla_alertas_df["ESTADO"] == "Alerta").sum()) if not tabla_alertas_df.empty else 0, "evento × departamento")
d2.metric("Atraso de reporte", fmt_num(atraso_medio), "semanas vs corte" if pd.notna(atraso_medio) else "Sin dato")
d3.metric("Regularidad", fmt_pct(mon["regularidad"]) if mon else "Sin dato", "notificación")
d4.metric("Cobertura", fmt_pct(mon["cobertura"]) if mon else "Sin dato", "efectores ≥ 50%")
d5.metric("Notificación nula", fmt_pct(mon["notificacion_nula"]) if mon else "Sin dato", "celdas vacías")

if corte and semana == corte["semana"] and anio == corte["anio"]:
    st.caption("⚠️ La última semana puede estar incompleta. El rango de completitud se muestra en la página *Nowcasting*.")


# ─────────────────────────────────────────────────────────────────────────────
# Tabs
# ─────────────────────────────────────────────────────────────────────────────
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "📍 Mapa y resumen",
    "📈 Curva y corredor",
    "🏘️ Perfil interno",
    "🚨 Calidad y alertas",
    "ℹ️ Sin dato / alcance",
])

with tab1:
    metrica = st.radio("Color del mapa", ["Casos", "Tasa x100k"], horizontal=True, key="mapa_metrica")
    escala = "Blues" if metrica == "Tasa x100k" else "Reds"
    color_label = "Tasa cada 100.000 habitantes" if metrica == "Tasa x100k" else "Casos"

    depto_actual = datos["depto_sem"][datos["depto_sem"]["ANIO"] == anio].copy()
    if depts_sel:
        depto_actual = depto_actual[depto_actual["DEPARTAMENTO"].isin(depts_sel)]

    if provincia == "Todas":
        st.subheader("Mapa nacional de la semana (clic en una provincia para verla)")
        mapa = datos["mapa"].copy()
        if not mapa.empty:
            mapa["id"] = mapa["CODIGO_PROVINCIA"].astype(str).str.zfill(2)
            if metrica == "Tasa x100k" and not pob_prov.empty:
                mapa = mapa.merge(pob_prov[["juri", "poblacion"]], left_on="id", right_on="juri", how="left")
                mapa["VALOR"] = mapa["CANTIDAD"] / mapa["poblacion"] * 100000
            else:
                mapa["VALOR"] = mapa["CANTIDAD"]

            hover = {"VALOR": ":.2f", "CANTIDAD": True, "PROVINCIA": True}
            fig_map = make_choropleth(
                mapa, geo_prov, "id", "PROVINCIA", hover, "VALOR", escala, color_label,
                {"lat": -40.0, "lon": -63.0}, 2.7,
            )
            if fig_map is not None:
                fig_map.update_layout(height=520, margin=dict(l=0, r=0, t=45, b=0))
                sel = st.plotly_chart(
                    fig_map, width="stretch", config={"displayModeBar": False},
                    on_select="rerun", selection_mode="points", key="mapa_nacional_perfil",
                )
                puntos = (sel or {}).get("selection", {}).get("points", [])
                if puntos:
                    clicked_id = puntos[0].get("location")
                    matched = mapa[mapa["id"] == clicked_id]
                    if not matched.empty:
                        clicked_name = matched.iloc[0]["PROVINCIA"]
                        if clicked_name in provincias:
                            st.session_state["pending_provincia"] = clicked_name
                            st.rerun()
            else:
                st.info("No se pudo dibujar el coropleth con el motor disponible. Se muestra el ranking en barras.")
                top = mapa.sort_values("VALOR", ascending=False).head(15)
                fig_bar = px.bar(top, x="VALOR", y="PROVINCIA", orientation="h", title=color_label, color="VALOR")
                style_fig(fig_bar, height=480, hovermode="closest", mostrar_leyenda=False)
                st.plotly_chart(fig_bar, width="stretch")
        else:
            st.warning("No hay datos para el mapa.")
    else:
        es_ba = normalizar(provincia) == "buenos aires"
        centro, zoom = centro_zoom(provincia)

        if es_ba:
            st.subheader(f"Mapas de {provincia}: departamentos y regiones sanitarias")
            col_dep, col_rs = st.columns(2)
        else:
            st.subheader(f"Mapa de departamentos — {provincia}")
            col_dep, col_rs = st.container(), None

        depto_map = depto_actual.copy()
        if not depto_map.empty:
            depto_map["id"] = depto_map["COD_DEPTO"].astype(str).str.zfill(5)
            if metrica == "Tasa x100k" and not pob_depto.empty:
                depto_map = depto_map.merge(
                    pob_depto[["juri", "poblacion"]], left_on="id", right_on="juri", how="left"
                )
                depto_map["VALOR"] = depto_map["CANTIDAD"] / depto_map["poblacion"] * 100000
            else:
                depto_map["VALOR"] = depto_map["CANTIDAD"]

        # Si la semana no tiene casos, igual dibujamos el contorno de la provincia.
        if depto_map.empty and geo_depto is not None:
            codigo = serie.loc[serie["PROVINCIA"] == provincia, "CODIGO_PROVINCIA"]
            if not codigo.empty:
                codigo = str(codigo.iloc[0]).zfill(2)
                filas = [
                    {
                        "id": str(f["properties"]["in1"]).zfill(5),
                        "DEPARTAMENTO": f["properties"].get("nam", ""),
                        "CANTIDAD": 0,
                        "VALOR": 0.0,
                    }
                    for f in geo_depto.get("features", [])
                    if str(f["properties"]["in1"]).zfill(5).startswith(codigo)
                ]
                depto_map = pd.DataFrame(filas)

        fig_depto = make_choropleth(
            depto_map, geo_depto, "id", "DEPARTAMENTO",
            {"VALOR": ":.2f", "CANTIDAD": True}, "VALOR", escala,
            f"{color_label} — departamentos", centro, zoom,
        )

        with col_dep:
            if fig_depto is not None:
                fig_depto.update_layout(height=470, margin=dict(l=0, r=0, t=45, b=0))
                st.plotly_chart(fig_depto, width="stretch", config={"displayModeBar": False})
            else:
                st.info("No se pudo dibujar el mapa departamental. Se muestra el ranking en barras.")
            if not depto_map.empty:
                tabla_depto = depto_map[["DEPARTAMENTO", "CANTIDAD", "VALOR"]].copy()
                tabla_depto.columns = ["Departamento", "Casos", "Valor"]
                tabla_depto = tabla_depto.sort_values("Valor", ascending=False).head(12)
                st.dataframe(style_argentina(tabla_depto.style), width="stretch", hide_index=True)
            else:
                st.info("No hay datos departamentales para la selección.")

        if col_rs is not None:
            with col_rs:
                st.markdown("**Regiones Sanitarias**")
                rs = cargar_maestro_rs()
                geo_rs = cargar_geo_regiones()
                datos_rs = armar_datos_regiones(depto_actual, rs, pob_depto, metrica)
                if datos_rs.empty and not rs.empty and geo_rs is not None:
                    datos_rs = pd.DataFrame([
                        {
                            "id": str(f["id"]), "RS": str(f["properties"]["RS"]),
                            "CANTIDAD": 0, "Población": np.nan,
                            "Tasa x100k": np.nan, "VALOR": 0.0,
                        }
                        for f in geo_rs.get("features", [])
                    ])
                if rs.empty or geo_rs is None:
                    st.info("No se pudo preparar el mapa de Regiones Sanitarias (`RSPBA.csv` / geometrías).")
                else:
                    fig_rs = make_choropleth(
                        datos_rs, geo_rs, "id", "RS",
                        {"VALOR": ":.2f", "CANTIDAD": True}, "VALOR", "Blues",
                        f"{color_label} — Región Sanitaria", centro, zoom, featureidkey="id",
                    )
                    if fig_rs is not None:
                        fig_rs.update_layout(height=470, margin=dict(l=0, r=0, t=45, b=0))
                        st.plotly_chart(fig_rs, width="stretch", config={"displayModeBar": False})
                    else:
                        st.info("No se pudo dibujar el mapa de regiones.")
                    tabla_rs = datos_rs[["RS", "CANTIDAD", "Población", "Tasa x100k"]].copy()
                    tabla_rs.columns = ["Región Sanitaria", "Casos", "Población", "Tasa x100k"]
                    st.dataframe(style_argentina(tabla_rs.style), width="stretch", hide_index=True)

    st.subheader("Resumen por provincia")
    if not tabla_resumen.empty:
        mostrar = tabla_resumen[[
            "PROVINCIA", "CASOS_SE", "POBLACION", "TASA_X100K",
            "VAR_SEMANAL_PCT", "VAR_ANUAL_PCT", "CORREDOR", "INDICE_EPIDEMICO", "RETRASO_SE",
        ]].copy()
        mostrar["PROVINCIA"] = mostrar["PROVINCIA"].str.title()
        st.dataframe(style_argentina(mostrar.style), width="stretch", hide_index=True)
        csv = tabla_resumen.to_csv(index=False).encode("utf-8-sig")
        st.download_button("📥 Descargar resumen por provincia (CSV)", csv, f"perfil_provincial_{evento}_{anio}_SE{semana}.csv", "text/csv")
    else:
        st.warning("No se pudo armar el resumen por provincia.")

with tab2:
    st.subheader(f"Evolución semanal y corredor endémico — {evento}")
    semanas = list(range(1, 53))
    serie_anio = (
        scope[scope["ANIO"] == anio].groupby("SEMANA", as_index=False)["CANTIDAD"].sum()
        .reindex(semanas, fill_value=0)["CANTIDAD"].values
    )
    hist = (
        scope[(scope["ANIO"] >= anio - 5) & (scope["ANIO"] < anio)]
        .groupby(["ANIO", "SEMANA"], as_index=False)["CANTIDAD"].sum()
        .pivot(index="ANIO", columns="SEMANA", values="CANTIDAD")
        .reindex(columns=semanas)
    )

    fig = go.Figure()
    if not hist.empty and len(hist) >= 2:
        q25_s = hist.quantile(0.25)
        q50_s = hist.quantile(0.50)
        q75_s = hist.quantile(0.75)
        fig.add_trace(go.Scatter(x=semanas, y=q75_s, mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=semanas, y=q25_s, mode="lines", line=dict(width=0), fill="tonexty",
                                 fillcolor="rgba(31,119,180,0.16)", name="Corredor Q25–Q75", hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=semanas, y=q50_s, mode="lines", line=dict(color="#7f7f7f", dash="dot"),
                                 name="Mediana 5 años"))
    fig.add_trace(go.Scatter(
        x=semanas, y=serie_anio, mode="lines+markers",
        line=dict(color="#e94560", width=2.6), marker=dict(size=5),
        name=f"{anio} (registro)",
    ))
    fig.add_vline(x=semana, line_dash="dash", line_color="#ff7f0e")
    style_fig(fig, height=470, titulo=f"Corredor endémico — {evento} {anio}",
              x_title="Semana epidemiológica", y_title="Casos", hovermode="x unified")
    st.plotly_chart(fig, width="stretch")
    st.caption(
        "El corredor usa Q25/Q50/Q75 de los 5 años anteriores para la misma jurisdicción y evento. "
        "La línea roja es el año seleccionado; la línea punteada naranja marca la semana elegida."
    )

    st.subheader("Heatmap provincia × semana")
    n_sem = st.slider("Semanas a mostrar", 6, 26, 12, key="heat_sem")
    semanas_heat = list(range(max(1, semana - n_sem + 1), semana + 1))
    piv = (
        serie[serie["SEMANA"].isin(semanas_heat)]
        .pivot_table(index="PROVINCIA", columns="SEMANA", values="CANTIDAD", aggfunc="sum", fill_value=0)
        .reindex(columns=semanas_heat, fill_value=0)
    )
    if not piv.empty:
        orden = (semana - serie[serie["ANIO"] == anio].groupby("PROVINCIA", observed=True)["SEMANA"].max()).sort_values(ascending=False)
        piv = piv.reindex([p for p in orden.index if p in piv.index])
        fig_heat = go.Figure(go.Heatmap(
            z=piv.values, x=[f"SE{s}" for s in piv.columns],
            y=[p.title() for p in piv.index], colorscale="Blues",
            hovertemplate="<b>%{y}</b><br>%{x}<br>Casos: %{z}<extra></extra>",
            colorbar=dict(title="Casos"),
        ))
        style_fig(fig_heat, height=max(430, 24 * len(piv) + 110), hovermode="closest", mostrar_leyenda=False)
        fig_heat.update_yaxes(autorange="reversed", tickfont=dict(size=10))
        st.plotly_chart(fig_heat, width="stretch")
        st.caption("Las celdas vacías pueden ser semanas sin casos o sin reporte; crucelas con el panel de calidad.")

with tab3:
    if provincia != "Todas":
        st.subheader(f"Departamentos de {provincia}")
        depto_serie = datos["depto_serie"].copy()
        if not depto_serie.empty:
            top_deptos = (
                depto_serie.groupby("DEPARTAMENTO", as_index=False, observed=True)["CANTIDAD"].sum()
                .sort_values("CANTIDAD", ascending=False).head(6)["DEPARTAMENTO"].tolist()
            )
            if top_deptos:
                fig_sm = make_subplots(rows=2, cols=3, subplot_titles=[d.title() for d in top_deptos],
                                       shared_yaxes=True, vertical_spacing=0.12, horizontal_spacing=0.06)
                for i, depto in enumerate(top_deptos):
                    s = depto_serie[depto_serie["DEPARTAMENTO"] == depto]
                    s = s.groupby("SEMANA", as_index=False)["CANTIDAD"].sum()
                    r, c = divmod(i, 3)
                    fig_sm.add_trace(go.Scatter(x=s["SEMANA"], y=s["CANTIDAD"], mode="lines+markers",
                                                line=dict(color=PALETA[i % len(PALETA)], width=2),
                                                marker=dict(size=4), showlegend=False,
                                                hovertemplate=f"<b>{depto}</b><br>SE %{{x}}<br>Casos: %{{y}}<extra></extra>"),
                                     row=r + 1, col=c + 1)
                fig_sm.update_layout(title_text=f"Small multiples — {evento} {anio}", height=520, template="plotly_white",
                                     margin=dict(l=20, r=20, t=70, b=20))
                fig_sm.update_xaxes(title_text="SE")
                st.plotly_chart(fig_sm, width="stretch")

        # Top departamentos con tasa
        casos_depto = (
            datos["depto_sem"][datos["depto_sem"]["ANIO"] == anio]
            .groupby(["DEPARTAMENTO", "COD_DEPTO"], as_index=False, observed=True)["CANTIDAD"].sum()
            if "COD_DEPTO" in datos["depto_sem"].columns else pd.DataFrame()
        )
        if casos_depto.empty and not datos["depto_sem"].empty:
            q_top = f"""
            SELECT COD_DEPTO, DEPARTAMENTO, SUM(CANTIDAD) AS CANTIDAD
            FROM {{parquet}}
            WHERE ANIO = {anio} AND SEMANA = {semana}
              AND NOMBREEVENTOAGRP = {sql_lit(evento)}
              AND {sql_provincia_filter('PROVINCIA', provincia)}
            GROUP BY COD_DEPTO, DEPARTAMENTO
            ORDER BY CANTIDAD DESC LIMIT 10
            """
            casos_depto = query_duckdb(q_top)
        if not casos_depto.empty:
            casos_depto["id"] = casos_depto["COD_DEPTO"].astype(str).str.zfill(5)
            if not pob_depto.empty:
                casos_depto = casos_depto.merge(pob_depto[["juri", "poblacion"]], left_on="id", right_on="juri", how="left")
                casos_depto["Tasa x100k"] = casos_depto["CANTIDAD"] / casos_depto["poblacion"] * 100000
            else:
                casos_depto["Tasa x100k"] = np.nan
            top = casos_depto.sort_values("CANTIDAD", ascending=False).head(10)[["DEPARTAMENTO", "CANTIDAD", "Tasa x100k"]].copy()
            top.columns = ["Departamento", "Casos", "Tasa x100k"]
            st.dataframe(style_argentina(top.style), width="stretch", hide_index=True)

        if provincia.strip().lower() == "buenos aires":
            st.subheader("Región Sanitaria (Buenos Aires)")
            rs = cargar_region_sanitaria(anio, semana, evento)
            if rs.empty:
                st.info("No se encontró `RSPBA.csv` o no hay datos para cruzar con Región Sanitaria.")
            else:
                st.dataframe(style_argentina(rs.style), width="stretch", hide_index=True)
                excel, nombre = download_excel(rs, f"region_sanitaria_{anio}_SE{semana}.xlsx")
                st.download_button("📥 Descargar Región Sanitaria", excel, nombre)
    else:
        st.subheader("Principales departamentos del país")
        q_top = f"""
        SELECT PROVINCIA, DEPARTAMENTO, SUM(CANTIDAD) AS CANTIDAD
        FROM {{parquet}}
        WHERE ANIO = {anio} AND SEMANA = {semana}
          AND NOMBREEVENTOAGRP = {sql_lit(evento)}
        GROUP BY PROVINCIA, DEPARTAMENTO
        ORDER BY CANTIDAD DESC LIMIT 15
        """
        top = query_duckdb(q_top)
        if not top.empty:
            fig_top = px.bar(top, x="CANTIDAD", y="DEPARTAMENTO", orientation="h", color="CANTIDAD",
                             hover_data=["PROVINCIA"], title=f"Top departamentos — {evento} SE{semana}")
            style_fig(fig_top, height=520, hovermode="closest", mostrar_leyenda=False)
            fig_top.update_yaxes(autorange="reversed")
            st.plotly_chart(fig_top, width="stretch")
        else:
            st.info("No hay datos departamentales para la selección.")

    st.subheader("Distribución por grupo etario (real)")
    if not datos["edad"].empty:
        edad = datos["edad"].copy()
        # GRUPO puede llegar como categoría: hay que habilitar el valor antes.
        if isinstance(edad["GRUPO"].dtype, pd.CategoricalDtype):
            edad["GRUPO"] = (
                edad["GRUPO"].cat.add_categories("Sin dato").fillna("Sin dato")
            )
        else:
            edad["GRUPO"] = edad["GRUPO"].fillna("Sin dato")
        fig_edad = px.bar(edad.sort_values("CANTIDAD", ascending=False), x="GRUPO", y="CANTIDAD",
                          color="CANTIDAD", color_continuous_scale="Viridis", text="CANTIDAD",
                          title=f"Grupos etarios — {evento} SE{semana}/{anio}")
        fig_edad.update_traces(textposition="outside")
        fig_edad.update_layout(xaxis_tickangle=-45)
        style_fig(fig_edad, height=420, mostrar_leyenda=False)
        st.plotly_chart(fig_edad, width="stretch")
    else:
        st.info("No hay datos etarios para la selección.")

    st.subheader("Eventos de la semana en la jurisdicción")
    if not datos["eventos_sem"].empty:
        ev = datos["eventos_sem"].head(10).copy()
        fig_ev = px.bar(ev, x="CANTIDAD", y="NOMBREEVENTOAGRP", orientation="h", color="CANTIDAD",
                        title=f"Todos los eventos notificados — SE{semana}/{anio}")
        style_fig(fig_ev, height=420, hovermode="closest", mostrar_leyenda=False)
        fig_ev.update_yaxes(autorange="reversed")
        st.plotly_chart(fig_ev, width="stretch")

with tab4:
    st.subheader("Alertas automáticas (evento × departamento)")
    st.caption("Se compara cada departamento con el Q75 de la misma semana en los 5 años previos. Se muestran solo casos ≥ 5.")
    if not tabla_alertas_df.empty:
        alertas_show = tabla_alertas_df[["Provincia", "Departamento", "Casos", "Q50", "Q75", "ESTADO"]].copy()
        alertas_show["Provincia"] = alertas_show["Provincia"].str.title()
        alertas_show["Departamento"] = alertas_show["Departamento"].str.title()
        st.dataframe(alertas_show, width="stretch", hide_index=True)
        csv_alertas = tabla_alertas_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button("📥 Descargar alertas (CSV)", csv_alertas, f"alertas_{anio}_SE{semana}.csv", "text/csv")
    else:
        st.success("No hay situaciones con ≥ 5 casos y comparación histórica suficiente.")

    st.subheader("Atraso de reporte por provincia")
    if not datos["retraso"].empty:
        corte_se = int(datos["retraso"]["ULTIMA_SE"].max())
        atraso_tbl = datos["retraso"].copy()
        atraso_tbl["Atraso (SE)"] = corte_se - atraso_tbl["ULTIMA_SE"]
        atraso_tbl["Provincia"] = atraso_tbl["PROVINCIA"].str.title()
        atraso_tbl = atraso_tbl[["Provincia", "ULTIMA_SE", "Atraso (SE)"]].rename(columns={"ULTIMA_SE": "Última SE con datos"})
        atraso_tbl = atraso_tbl.sort_values("Atraso (SE)", ascending=False)
        colores = ["#2ca02c" if a <= 1 else "#ff7f0e" if a <= 2 else "#d62728" for a in atraso_tbl["Atraso (SE)"]]
        fig_atraso = go.Figure(go.Bar(
            x=atraso_tbl["Atraso (SE)"], y=atraso_tbl["Provincia"], orientation="h",
            marker_color=colores, text=atraso_tbl["Atraso (SE)"], textposition="outside",
        ))
        style_fig(fig_atraso, height=max(400, 26 * len(atraso_tbl) + 90),
                  titulo=f"Atraso de reporte — {evento} {anio}", x_title="Semanas de atraso",
                  hovermode="closest", mostrar_leyenda=False)
        fig_atraso.update_yaxes(autorange="reversed", tickfont=dict(size=10))
        st.plotly_chart(fig_atraso, width="stretch")
    else:
        st.info("No se pudo calcular el atraso de reporte.")

    st.subheader("Monitoreo de notificación")
    if mon:
        st.markdown(
            f"**{mon['provincia']}** · {mon['origenes']} efectores · "
            f"Regularidad mediana **{fmt_pct(mon['regularidad'])}** · "
            f"Oportunidad mediana **{fmt_num(mon['oportunidad'], 1)} SE** · "
            f"Cobertura **{fmt_pct(mon['cobertura'])}** · "
            f"Notificación nula **{fmt_pct(mon['notificacion_nula'])}**"
        )
        st.caption("Regularidad = semanas informadas / semanas esperadas. Oportunidad = semanas de atraso del último dato. Cobertura = % de efectores con regularidad ≥ 50%.")
    else:
        st.info("No hay datos de `monitor_clinica.parquet` para los filtros seleccionados.")

with tab5:
    st.subheader("Lo que esta base NO contiene")
    st.warning("""
    - **Letalidad / muertes:** sin dato. No hay columna de fallecidos en `base_semanal.parquet`.
    - **Internación / UCI / asistencia respiratoria:** sin dato. No hay columna de internación.
    - **Sexo de los casos:** sin dato. El sexo aparece solo en las proyecciones poblacionales, no en los casos.
    - **Fecha del evento:** sin dato. Solo existe `FECHAREGISTROCLINICA`; por eso no se reconstruye el triángulo clásico de backfill.
    - **Localidad:** sin dato útil en esta base (viene como “Sin especificar”).
    - **Genómica / linajes / variantes:** sin dato aquí. Está en el módulo genómico separado.
    - **Vacunación / comorbilidades:** sin dato en este tablero.
    - **Dengue, COVID e influenza confirmada:** no figuran como eventos propios en esta base; sí aparece `ETI/INFLUENZA`.
    """)
    st.info("""
    **Eventos disponibles en esta base:** los que devuelve el campo `NOMBREEVENTOAGRP`
    (bronquiolitis, diarreas, ETI/influenza, IRAG y neumonía en el corte actual).

    **Contexto climático:** se analiza en la página *Correlación Climática*.
    **Predicción e incertidumbre:** se analiza en *Tendencias* y *Nowcasting*.
    **Boletín descargable:** se genera en *Reporte Semanal*.
    """)

show_data_corte()
