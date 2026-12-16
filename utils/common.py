# utils/common.py
import os
import re
import streamlit as st
import pandas as pd
import io
try:
    import duckdb
    HAS_DUCKDB = True
except ImportError:
    HAS_DUCKDB = False
from dotenv import load_dotenv
import locale

load_dotenv()

# Configurar locale para números con punto de miles
# En la nube (Linux), es más seguro usar 'en_US.UTF-8' o manejarlo manualmente si falla
try:
    locale.setlocale(locale.LC_ALL, 'es_ES.UTF-8')
except:
    try:
        locale.setlocale(locale.LC_ALL, 'en_US.UTF-8')
    except:
        pass

def format_number(number, decimals=0):
    try:
        if pd.notnull(number) and isinstance(number, (int, float)):
            if decimals == 0:
                return f"{int(number):,}".replace(",", ".")
            else:
                # Formateo para decimales: 1.234,56
                formatted = f"{float(number):,.{decimals}f}"
                # Intercambiar comas y puntos
                # Usamos un placeholder temporal
                return formatted.replace(",", "TEMP").replace(".", ",").replace("TEMP", ".")
        return ''
    except (ValueError, TypeError):
        return str(number) if number is not None else ''

def style_argentina(styler, numeric_cols=None):
    """Aplica formato argentino (punto para miles, coma para decimales) a un Pandas Styler."""
    if numeric_cols is None:
        numeric_cols = styler.data.select_dtypes(include=['number']).columns.tolist()
    
    formats = {}
    for col in numeric_cols:
        # Si la columna es float y tiene valores decimales, usamos 2 decimales
        if styler.data[col].dtype == 'float64' and (styler.data[col] % 1 != 0).any():
             formats[col] = "{:,.2f}"
        else:
             formats[col] = "{:,.0f}"
             
    return styler.format(formats, thousands='.', decimal=',')

# --- DUCKDB / PARQUET HELPERS ---

def get_parquet_path(filename='base_semanal.parquet'):
    """
    Obtiene la ruta absoluta al archivo parquet dentro de la carpeta 'data'.
    Funciona correctamente en despliegues de Streamlit Cloud.
    """
    # Detecta la raíz del proyecto (un nivel arriba de /utils)
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, 'data', filename)

def check_parquet_exists(filename='base_semanal.parquet'):
    path = get_parquet_path(filename)
    if not os.path.exists(path):
        st.error(f"⚠️ No se encontró el archivo de datos (`data/{filename}`).")
        st.info("Asegúrate de que el archivo esté en el repositorio de GitHub dentro de la carpeta 'data'.")
        st.stop()
    return path

def _read_parquet(filename='base_semanal.parquet'):
    path = check_parquet_exists(filename)
    return pd.read_parquet(path)

def _parse_sql(sql, df):
    """Traduce SQL básico a operaciones pandas. Maneja WHERE con strings, ORDER BY, GROUP BY, LIMIT."""
    import re
    q = sql.strip().rstrip(';')

    # --- Extraer cláusulas SQL ---
    def extract_clause(sql, keyword):
        m = re.search(rf'\b{keyword}\b', sql, re.IGNORECASE)
        if not m:
            return None, sql
        start = m.end()
        for kw in ['ORDER BY', 'GROUP BY', 'HAVING', 'LIMIT', 'UNION']:
            km = re.search(rf'\b{kw}\b', sql[start:], re.IGNORECASE)
            if km:
                # Se conserva un espacio al unir: sin él, "ORDER BY" + "LIMIT"
                # quedaban pegados ("ORDER BYLIMIT") y las siguientes
                # búsquedas de cláusulas fallaban.
                return (sql[start:start+km.start()].strip(),
                        sql[:start] + ' ' + sql[start+km.start():])
        return sql[start:].strip(), sql[:start]

    # Extraer en orden inverso para que cada cláusula no afecte a la siguiente
    limit_clause, q2 = extract_clause(q, 'LIMIT')
    order_clause, q3 = extract_clause(q2, 'ORDER BY')
    group_clause, q4 = extract_clause(q3, 'GROUP BY')
    where_clause, q5 = extract_clause(q4, 'WHERE')
    from_match = re.search(r'\bFROM\b', q5, re.IGNORECASE)
    if from_match:
        before_from = q5[:from_match.start()].strip()
        after_from = q5[from_match.end():].strip()
    else:
        before_from = q5.strip()
        after_from = ''

    # --- Detectar DISTINCT ---
    is_distinct = 'DISTINCT' in before_from.upper()
    select_part = re.sub(r'\bSELECT\b', '', before_from, flags=re.IGNORECASE)
    select_part = re.sub(r'\bDISTINCT\b', '', select_part, flags=re.IGNORECASE).strip()
    cols = [c.strip() for c in select_part.split(',')]

    # --- Función para convertir condición WHERE a boolean mask pandas ---
    def _eval_condition(cond_str, df):
        cond_str = cond_str.strip()
        # Soportar =, !=, <>, >, <, >=, <=
        m = re.match(r"(\w+)\s*(=|!=|<>|>=|<=|>|<)\s*'([^']*)'", cond_str)
        if m:
            col, op, val = m.group(1), m.group(2), m.group(3)
            if col not in df.columns:
                return pd.Series(True, index=df.index)
            if op == '=':
                return df[col].astype(str) == val
            elif op in ('!=', '<>'):
                return df[col].astype(str) != val
            elif op == '>':
                return df[col] > pd.to_numeric(val, errors='coerce')
            elif op == '<':
                return df[col] < pd.to_numeric(val, errors='coerce')
            elif op == '>=':
                return df[col] >= pd.to_numeric(val, errors='coerce')
            elif op == '<=':
                return df[col] <= pd.to_numeric(val, errors='coerce')

        m = re.match(r"(\w+)\s*(=|!=|<>|>=|<=|>|<)\s*(\d+(?:\.\d+)?)", cond_str)
        if m:
            col, op, val = m.group(1), m.group(2), float(m.group(3))
            if col not in df.columns:
                return pd.Series(True, index=df.index)
            val_int = int(val) if val == int(val) else val
            if op == '=':
                try:
                    return df[col].astype(int) == int(val)
                except (ValueError, TypeError):
                    return df[col] == val_int
            elif op in ('!=', '<>'):
                try:
                    return df[col].astype(int) != int(val)
                except (ValueError, TypeError):
                    return df[col] != val_int
            elif op == '>':
                return df[col] > val
            elif op == '<':
                return df[col] < val
            elif op == '>=':
                return df[col] >= val
            elif op == '<=':
                return df[col] <= val

        return pd.Series(True, index=df.index)

    def _apply_where(where_str, df):
        if not where_str:
            return df
        # Separar por AND (soporte básico, sin paréntesis anidados)
        conditions = re.split(r'\bAND\b', where_str, flags=re.IGNORECASE)
        mask = pd.Series(True, index=df.index)
        for cond in conditions:
            cond = cond.strip()
            if cond:
                mask = mask & _eval_condition(cond, df)
        return df[mask]

    # --- Aplicar filtros y operaciones ---
    result = df.copy()
    result = _apply_where(where_clause, result)

    # --- GROUP BY ---
    if group_clause:
        group_cols = [c.strip() for c in group_clause.split(',')]
        # Detectar funciones de agregación y alias en SELECT
        select_items = [s.strip() for s in select_part.split(',')]
        agg_col_name = 'CANTIDAD'
        agg_src = None
        for item in select_items:
            item_upper = item.upper().strip()
            alias_match = re.match(r'.*\bAS\s+(\w+)', item, re.IGNORECASE)
            if 'SUM(' in item_upper:
                col_match = re.search(r'SUM\((\w+)\)', item, re.IGNORECASE)
                if col_match:
                    agg_src = col_match.group(1)
                    agg_col_name = alias_match.group(1) if alias_match else f'SUM({agg_src})'
            elif 'COUNT(' in item_upper:
                agg_col_name = alias_match.group(1) if alias_match else 'CANTIDAD'

        if agg_src and agg_src in result.columns:
            grouped = result.groupby(group_cols, as_index=False)[agg_src].sum()
            grouped = grouped.rename(columns={agg_src: agg_col_name})
            result = grouped
        else:
            result = result.groupby(group_cols, as_index=False).size().rename(columns={'size': agg_col_name})

    # --- SELECT ---
    if is_distinct:
        result = result[cols].drop_duplicates()
    elif cols != ['*'] and all(c in result.columns for c in cols):
        result = result[cols]

    # --- ORDER BY ---
    if order_clause:
        order_cols = [c.strip() for c in order_clause.split(',')]
        asc_list = []
        sort_cols = []
        for oc in order_cols:
            desc = 'DESC' in oc.upper()
            col_name = oc.replace('DESC', '').replace('ASC', '').strip()
            sort_cols.append(col_name)
            asc_list.append(not desc)
        if all(c in result.columns for c in sort_cols):
            result = result.sort_values(sort_cols, ascending=asc_list)

    # --- LIMIT ---
    if limit_clause:
        try:
            result = result.head(int(limit_clause.strip()))
        except ValueError:
            pass

    return result

# Resúmenes precalculados por el ETL. La base detallada sólo se usa cuando la
# consulta necesita columnas que no están en ningún resumen.
_SUMMARY_PROVINCIA = 'resumen_provincia.parquet'
_SUMMARY_DEPARTAMENTO = 'resumen_departamento.parquet'
_SUMMARY_EDAD = 'resumen_edad.parquet'
_BASE_DETALLE = 'base_semanal.parquet'

# Columnas de texto con pocos valores distintos: guardarlas como "category"
# reduce la memoria al pasarlas a pandas. Sólo se aplica en cargas grandes.
_COLUMNAS_CATEGORIA = {
    'CODIGO_PROVINCIA', 'PROVINCIA', 'COD_DEPTO', 'DEPARTAMENTO',
    'LOCALIDAD', 'NOMBREEVENTOAGRP', 'GRUPO', 'ESTADO', 'ORIGEN',
}
_COLUMNAS_FECHA = {'FECHAREGISTROCLINICA', 'FECHAREGISTROENCABEZADO'}


def _optimizar_dtypes(df: pd.DataFrame) -> pd.DataFrame:
    """Reduce el peso en memoria sin cambiar los datos."""
    if df is None or df.empty:
        return df
    # Las categorías sólo se aprovechan en las cargas grandes (base completa).
    # En resultados chicos no ahorran nada y complican algunos agrupamientos
    # en versiones anteriores de pandas (las que usa Streamlit Cloud).
    usar_categorias = len(df) >= 1_000_000
    for col in df.columns:
        if usar_categorias and col in _COLUMNAS_CATEGORIA and df[col].dtype == object:
            if df[col].nunique(dropna=True) <= 5000:
                df[col] = df[col].astype('category')
        elif col in _COLUMNAS_FECHA and df[col].dtype == object:
            df[col] = pd.to_datetime(df[col], errors='coerce')
    return df


def _menciona(query: str, *palabras: str) -> bool:
    # Sin \b final: así "fecharegistro" también detecta FECHAREGISTROCLINICA.
    return any(re.search(rf'\b{palabra}', query) for palabra in palabras)


def _archivo_resumen(query: str) -> str:
    """Devuelve el resumen más chico que puede resolver la consulta."""
    q = query.lower()
    necesita_fecha = _menciona(q, 'fecharegistro', 'localidad', 'origen', 'estado')
    necesita_depto = _menciona(q, 'departamento', 'cod_depto')
    necesita_edad = _menciona(q, 'grupo', 'idedad')

    if necesita_fecha or (necesita_depto and necesita_edad):
        return _BASE_DETALLE
    if necesita_depto:
        return _SUMMARY_DEPARTAMENTO
    if necesita_edad:
        return _SUMMARY_EDAD
    return _SUMMARY_PROVINCIA


def _archivo_mas_chico(*nombres: str) -> str:
    """Primer archivo que exista; si no hay resúmenes, usa la base detallada."""
    for nombre in nombres:
        if os.path.exists(get_parquet_path(nombre)):
            return nombre
    return _BASE_DETALLE


@st.cache_data(ttl=3600, max_entries=48, show_spinner=False)
def _ejecutar_consulta(path: str, formatted_query: str, use_duckdb: bool) -> pd.DataFrame:
    """Núcleo de consulta cacheado: la misma query se resuelve una sola vez por hora."""
    if use_duckdb:
        with duckdb.connect() as con:
            df = con.execute(formatted_query).df()
    else:
        df = _parse_sql(formatted_query, pd.read_parquet(path))
    return _optimizar_dtypes(df)


def query_duckdb(query, filename='base_semanal.parquet', use_cache=True):
    """
    Ejecuta consulta SQL sobre Parquet usando DuckDB (o pandas si falta DuckDB).

    - Cachea el resultado (1 hora) para no repetir el trabajo en cada interacción.
    - Si se consulta la base detallada y la consulta no necesita detalle, usa
      automáticamente el resumen precalculado más chico (provincia/depto/edad).
    - use_cache=False para páginas que ya cachean su propio DataFrame grande.
    """
    if filename == _BASE_DETALLE:
        nombre = _archivo_resumen(query)
        if not os.path.exists(get_parquet_path(nombre)):
            nombre = _BASE_DETALLE
        filename = nombre
    path = check_parquet_exists(filename).replace('\\', '/')
    try:
        formatted_query = query.replace('{parquet}', f"'{path}'")
        if use_cache:
            return _ejecutar_consulta(path, formatted_query, HAS_DUCKDB)
        if HAS_DUCKDB:
            with duckdb.connect() as con:
                df = con.execute(formatted_query).df()
        else:
            df = _parse_sql(formatted_query, pd.read_parquet(path))
        return _optimizar_dtypes(df)
    except Exception as e:
        st.error(f"Error consultando datos: {e}")
        return pd.DataFrame()

@st.cache_data(ttl=3600)
def get_distinct_years():
    try:
        archivo = _archivo_mas_chico(_SUMMARY_PROVINCIA, _BASE_DETALLE)
        df = query_duckdb(
            "SELECT DISTINCT ANIO FROM {parquet} WHERE ANIO IS NOT NULL ORDER BY ANIO DESC",
            filename=archivo,
        )
        if not df.empty:
            return df['ANIO'].astype(int).tolist()
    except Exception:
        pass
    return []

@st.cache_data(ttl=3600)
def get_distinct_events():
    try:
        archivo = _archivo_mas_chico(_SUMMARY_PROVINCIA, _BASE_DETALLE)
        df = query_duckdb(
            "SELECT DISTINCT NOMBREEVENTOAGRP FROM {parquet} WHERE NOMBREEVENTOAGRP IS NOT NULL ORDER BY NOMBREEVENTOAGRP",
            filename=archivo,
        )
        if not df.empty:
            return df['NOMBREEVENTOAGRP'].tolist()
    except Exception:
        pass
    return []

def _norm_provincia(nombre):
    import unicodedata
    txt = str(nombre or "").strip()
    return "".join(ch for ch in unicodedata.normalize("NFKD", txt) if not unicodedata.combining(ch)).lower()


_PROVINCIAS_CANONICAS = {
    "buenos aires": "Buenos Aires",
    "caba": "CABA",
    "capital federal": "CABA",
    "ciudad autonoma de buenos aires": "CABA",
    "ciudad de buenos aires": "CABA",
    "catamarca": "Catamarca",
    "chaco": "Chaco",
    "chubut": "Chubut",
    "cordoba": "Córdoba",
    "corrientes": "Corrientes",
    "entre rios": "Entre Ríos",
    "formosa": "Formosa",
    "jujuy": "Jujuy",
    "la pampa": "La Pampa",
    "la rioja": "La Rioja",
    "mendoza": "Mendoza",
    "misiones": "Misiones",
    "neuquen": "Neuquén",
    "rio negro": "Río Negro",
    "salta": "Salta",
    "san juan": "San Juan",
    "san luis": "San Luis",
    "santa cruz": "Santa Cruz",
    "santa fe": "Santa Fe",
    "sante fe": "Santa Fe",
    "santiago del estero": "Santiago del Estero",
    "tierra del fuego": "Tierra del Fuego",
    "tierra del fuego, antartida e islas del atlantico sur": "Tierra del Fuego",
    "tucuman": "Tucumán",
}


def canonical_province_name(nombre):
    """Devuelve un nombre canónico (con tilde) para provincias con variantes."""
    key = _norm_provincia(nombre)
    return _PROVINCIAS_CANONICAS.get(key, str(nombre).strip())


def sql_provincia_filter(columna, valor):
    """Filtro SQL tolerante a variantes con/sin tilde (Cordoba/Córdoba)."""
    safe = str(valor).replace("'", "''")
    return f"strip_accents(lower({columna})) = strip_accents(lower('{safe}'))"


@st.cache_data(ttl=3600)
def get_distinct_provinces():
    try:
        archivo = _archivo_mas_chico(_SUMMARY_PROVINCIA, _BASE_DETALLE)
        df = query_duckdb(
            "SELECT DISTINCT PROVINCIA FROM {parquet} WHERE PROVINCIA IS NOT NULL ORDER BY PROVINCIA",
            filename=archivo,
        )
        seen = set()
        for prov in df['PROVINCIA'].tolist():
            seen.add(canonical_province_name(prov))
        return sorted(seen)
    except Exception:
        pass
    return []

@st.cache_data(ttl=3600)
def get_distinct_departments():
    try:
        archivo = _archivo_mas_chico(_SUMMARY_DEPARTAMENTO, _BASE_DETALLE)
        df = query_duckdb(
            "SELECT DISTINCT DEPARTAMENTO FROM {parquet} WHERE DEPARTAMENTO IS NOT NULL ORDER BY DEPARTAMENTO",
            filename=archivo,
        )
        if not df.empty:
            return df['DEPARTAMENTO'].tolist()
    except Exception:
        pass
    return []

# --- BASE NOMINAL (Consultas IA) ---

def get_nominal_parquet_path(filename='base_nominal.parquet'):
    """Ruta al parquet nominal de consultas IA (evento = EVENTO)."""
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, 'data', filename)

def check_nominal_parquet_exists(filename='base_nominal.parquet'):
    path = get_nominal_parquet_path(filename)
    if not os.path.exists(path):
        st.error(f"⚠️ No se encontró el archivo de datos nominal (`data/{filename}`).")
        st.info("La página de Consultas IA necesita el parquet nominal (evento = EVENTO).")
        st.stop()
    return path

@st.cache_data(ttl=3600)
def get_nominal_distinct_events():
    try:
        path = get_nominal_parquet_path().replace('\\', '/')
        if os.path.exists(path):
            df = pd.read_parquet(path)
            return sorted(df['EVENTO'].dropna().unique().tolist())
    except Exception:
        pass
    return []

@st.cache_data(ttl=3600)
def get_nominal_distinct_provinces():
    try:
        path = get_nominal_parquet_path().replace('\\', '/')
        if os.path.exists(path):
            df = pd.read_parquet(path)
            return sorted(df['PROVINCIA'].dropna().unique().tolist())
    except Exception:
        pass
    return []

@st.cache_data(ttl=3600)
def get_nominal_distinct_departments():
    try:
        path = get_nominal_parquet_path().replace('\\', '/')
        if os.path.exists(path):
            df = pd.read_parquet(path)
            return sorted(df['DEPARTAMENTO'].dropna().unique().tolist())
    except Exception:
        pass
    return []

@st.cache_data(ttl=3600)
def load_population_province(year: int | None = None):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base_dir, 'data')
    candidates = [
        os.path.join(data_dir, 'poblacionxprovinciaindec.parquet'),
        os.path.join(data_dir, 'parquet', 'poblacionxprovinciaindec.parquet')
    ]
    
    for p in candidates:
        if os.path.exists(p):
            try:
                df = pd.read_parquet(p)
                # Normalización básica
                if 'ano' in df.columns:
                    df['ano'] = df['ano'].astype(int)
                    if year:
                        df = df[df['ano'] == int(year)]
                return df
            except:
                continue
    return pd.DataFrame()

@st.cache_data(ttl=3600)
def load_population_department(year: int | None = None):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base_dir, 'data')
    p = os.path.join(data_dir, 'proyecciones_depto_indec.parquet')
    
    if os.path.exists(p):
        try:
            df = pd.read_parquet(p)
            if year and 'ano' in df.columns:
                df = df[df['ano'] == int(year)]
            return df
        except:
            pass
    return pd.DataFrame()

def style_table(df, cmap="Blues"):
    return df.style.background_gradient(cmap=cmap)

def download_csv(df, filename):
    csv = df.to_csv(index=False).encode('utf-8')
    return csv, filename

def download_excel(df, filename):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Datos')
    return output.getvalue(), filename

# --- SEMANA EPIDEMIOLÓGICA Y CORTE DE DATOS ---
# (helpers centralizados: antes estaban copiados en 7 páginas distintas)

from datetime import date, timedelta

def get_epi_week(fecha):
    """Semana epidemiológica (semanas inician en domingo; la SE1 contiene el 4 de enero)."""
    anio = fecha.year

    def inicio_se_1(year):
        cuatro_enero = date(year, 1, 4)
        retroceso = (cuatro_enero.weekday() + 1) % 7
        return cuatro_enero - timedelta(days=retroceso)

    inicio_actual = inicio_se_1(anio)
    if fecha < inicio_actual:
        inicio_anterior = inicio_se_1(anio - 1)
        return ((fecha - inicio_anterior).days // 7) + 1
    inicio_proximo = inicio_se_1(anio + 1)
    if fecha >= inicio_proximo:
        return 1
    return ((fecha - inicio_actual).days // 7) + 1

def get_epi_week_data(fecha):
    """Devuelve (semana, año epidemiológico) para una fecha."""
    anio = fecha.year

    def inicio_se_1(year):
        cuatro_enero = date(year, 1, 4)
        retroceso = (cuatro_enero.weekday() + 1) % 7
        return cuatro_enero - timedelta(days=retroceso)

    inicio_actual = inicio_se_1(anio)
    if fecha < inicio_actual:
        inicio_anterior = inicio_se_1(anio - 1)
        dias = (fecha - inicio_anterior).days
        return (dias // 7) + 1, anio - 1
    inicio_proximo = inicio_se_1(anio + 1)
    if fecha >= inicio_proximo:
        return 1, anio + 1
    dias = (fecha - inicio_actual).days
    return (dias // 7) + 1, anio

def epiweek_to_date(anio, semana):
    """Fecha de inicio (domingo) de la semana epidemiológica."""
    four_jan = date(anio, 1, 4)
    start_se1 = four_jan - timedelta(days=(four_jan.weekday() + 1) % 7)
    return start_se1 + timedelta(weeks=semana - 1)

@st.cache_data(ttl=3600)
def get_data_corte(filename='base_semanal.parquet'):
    """Último corte disponible en la base:
    {'anio', 'semana', 'fecha_inicio', 'fecha_fin'} o None si no hay datos."""
    try:
        path = get_parquet_path(filename)
        # Para el corte alcanza con el resumen (evita leer la base completa).
        if filename == 'base_semanal.parquet':
            resumen = get_parquet_path(_SUMMARY_PROVINCIA)
            if os.path.exists(resumen):
                path = resumen
        if not os.path.exists(path):
            return None
        df = pd.read_parquet(path, columns=['ANIO', 'SEMANA'])
        if df.empty:
            return None
        anio = int(df['ANIO'].max())
        semana = int(df.loc[df['ANIO'] == anio, 'SEMANA'].max())
        inicio = epiweek_to_date(anio, semana)
        return {
            'anio': anio,
            'semana': semana,
            'fecha_inicio': inicio,
            'fecha_fin': inicio + timedelta(days=6),  # sábado = fin de la SE
        }
    except Exception:
        return None

def show_data_corte(prefix='📊 Datos hasta'):
    """Muestra el corte de datos como pie de página en cualquier página."""
    c = get_data_corte()
    if c:
        st.caption(f"{prefix} {c['fecha_fin'].strftime('%d/%m/%Y')} · "
                   f"semana epidemiológica {c['semana']} de {c['anio']}")
    else:
        st.caption("⚠️ No se pudo determinar el corte de datos.")

# --- ESTILO VISUAL COMPARTIDO ---
# Paleta y helpers para que todos los gráficos nuevos tengan la misma
# identidad visual (referencias: OWID, CDC, ECDC).

PALETA = [
    "#1f77b4", "#e94560", "#2ca02c", "#ff7f0e", "#9467bd",
    "#17becf", "#8c564b", "#bcbd22", "#7f7f7f", "#d62728",
]

# Escala bivariada 3x3 (filas = incidencia, columnas = tendencia).
BIVAR_COLORS = {
    "Inc. baja · Tend. baja": "#e8e8e8",
    "Inc. baja · Tend. estable": "#b5c0da",
    "Inc. baja · Tend. alta": "#6c83b5",
    "Inc. media · Tend. baja": "#b8d6be",
    "Inc. media · Tend. estable": "#90b2b3",
    "Inc. media · Tend. alta": "#567994",
    "Inc. alta · Tend. baja": "#73ae80",
    "Inc. alta · Tend. estable": "#5a9178",
    "Inc. alta · Tend. alta": "#2a5a5b",
}

def show_semana_actual():
    """Banner uniforme con la semana epidemiológica actual.

    Se muestra en todas las páginas justo debajo del título, con el mismo
    estilo que ya usaban algunas (fondo oscuro, texto amarillo).
    """
    hoy = date.today()
    semana, anio_epi = get_epi_week_data(hoy)
    st.markdown(
        f"""<div style="background-color: #1a1a2e; color: #ffeb3b;
        padding: 10px 14px; border-radius: 8px; margin-bottom: 18px;
        border: 1px solid #4a6fa5; text-align: center; font-weight: 600;
        font-size: 1.05rem;">
        📅 Semana Epidemiológica Actual: <b>{semana}</b> del {anio_epi}
        </div>""",
        unsafe_allow_html=True,
    )

def style_fig(fig, height=420, titulo=None, x_title=None, y_title=None,
              hovermode="x unified", mostrar_leyenda=True):
    """Aplica el estilo visual común a una figura Plotly (tema claro, paleta fija)."""
    fig.update_layout(
        template="plotly_white",
        colorway=PALETA,
        height=height,
        margin=dict(l=10, r=10, t=60 if titulo else 25, b=10),
        font=dict(family="sans-serif", size=12),
        hovermode=hovermode,
        showlegend=mostrar_leyenda,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )
    if titulo:
        fig.update_layout(title=dict(text=titulo, x=0.5, xanchor="center"))
    if x_title:
        fig.update_xaxes(title_text=x_title)
    if y_title:
        fig.update_yaxes(title_text=y_title)
    return fig
