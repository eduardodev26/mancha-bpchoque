import io
import os
import re
import unicodedata

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

# ---------- Configuração ----------
#https://docs.google.com/spreadsheets/d/1-I_NFtE9MIWdw5cqHXY4iygWnOQH8evq/edit?usp=sharing&ouid=109094311936623122566&rtpof=true&sd=true.
def _config(chave: str) -> str:
    try:
        if chave in st.secrets:
            return str(st.secrets[chave])
    except Exception:
        pass
    return os.environ.get(chave, "")


DATA_URL = _config("MANCHA_DATA_URL")
# Opcional: GeoJSON das zonas para mapa coroplético. Vazio = mapa em blocos.
GEOJSON_URL = _config("MANCHA_GEOJSON_URL")
GEOJSON_CAMPO = "name"  # propriedade do GeoJSON com o nome da zona
ABA = "Dados"
CENTRO_PALMAS = {"lat": -10.18, "lon": -48.33}
TEMPO_CACHE_S = 900  # 15 minutos

DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
FAIXAS = ["Madrugada (00-06h)", "Manhã (06-12h)", "Tarde (12-18h)", "Noite (18-24h)"]
COLUNAS = ["data_hora", "hora", "grupo", "zona_agrupada", "dia_da_semana", "faixa_horaria"]
NOMES_MES = {1: "Jan", 2: "Fev", 3: "Mar", 4: "Abr", 5: "Mai", 6: "Jun",
             7: "Jul", 8: "Ago", 9: "Set", 10: "Out", 11: "Nov", 12: "Dez"}

AVISO = (
    "Uso como subsídio, não como decisão automatizada. Os registros refletem onde a "
    "unidade atuou e como as ocorrências foram registradas, não a totalidade do crime. "
    "Não use estes dados para identificar ou abordar pessoas."
)


def normalizar(texto) -> str:
    s = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "_", s.lower()).strip("_")


@st.cache_data(ttl=TEMPO_CACHE_S, show_spinner="Lendo planilha da rede...")
def baixar_planilha(url: str) -> bytes:
    r = requests.get(url, timeout=60, allow_redirects=True)
    r.raise_for_status()
    if not r.content.startswith(b"PK"):  # .xlsx é um arquivo ZIP (começa com PK)
        raise ValueError("o link não devolveu um arquivo Excel. Confira se é o link de download direto.")
    return r.content


@st.cache_data(show_spinner=False)
def carregar(conteudo: bytes):
    df = pd.read_excel(io.BytesIO(conteudo), sheet_name=ABA)
    df.columns = [normalizar(c) for c in df.columns]
    faltando = [c for c in COLUNAS if c not in df.columns]
    if faltando:
        raise ValueError(f"colunas ausentes na aba '{ABA}': {', '.join(faltando)}")

    # Privacidade: carrega só campos agregáveis (sem endereço, quadra ou protocolo).
    df = df[COLUNAS].copy()
    df["data_hora"] = pd.to_datetime(df["data_hora"], errors="coerce")
    descartadas = int(df["data_hora"].isna().sum())
    df = df.dropna(subset=["data_hora"])
    df["data"] = df["data_hora"].dt.date
    df["mes"] = df["data_hora"].dt.month
    df = df.rename(columns={"grupo": "tipo", "zona_agrupada": "zona",
                            "dia_da_semana": "dia", "faixa_horaria": "faixa"})
    return df, descartadas


@st.cache_data(ttl=3600, show_spinner=False)
def baixar_geojson(url: str) -> dict:
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return r.json()


def mapa_zonas(f: pd.DataFrame, todas_zonas: list):
    contagem = f["zona"].value_counts().reindex(todas_zonas, fill_value=0)
    contagem = contagem.rename_axis("zona").reset_index(name="ocorrencias")

    if GEOJSON_URL:
        try:
            geo = baixar_geojson(GEOJSON_URL)
            return px.choropleth_mapbox(
                contagem, geojson=geo, locations="zona",
                featureidkey=f"properties.{GEOJSON_CAMPO}", color="ocorrencias",
                color_continuous_scale="Blues", opacity=0.65,
                mapbox_style="carto-positron", zoom=9.5, center=CENTRO_PALMAS,
                title="Concentração por zona (área oficial)",
                labels={"ocorrencias": "ocorrências"},
            )
        except Exception as e:
            st.warning(f"GeoJSON indisponível; exibindo mapa em blocos. ({e})")

    blocos = contagem[contagem["ocorrencias"] > 0]
    return px.treemap(blocos, path=["zona"], values="ocorrencias",
                      color="ocorrencias", color_continuous_scale="Blues",
                      title="Concentração por zona (blocos, não posição geográfica real)")


# ---------- Interface ----------
st.set_page_config(page_title="Mancha criminal – BPCHOQUE", layout="wide")
st.title("Mancha criminal – apoio ao planejamento de patrulhamento")
st.caption(AVISO)

if not DATA_URL.startswith("http"):
    st.error("Defina a variável de ambiente MANCHA_DATA_URL com o link direto da planilha.")
    st.stop()

try:
    base, descartadas = carregar(baixar_planilha(DATA_URL))
except Exception as e:
    st.error(f"Não foi possível ler a planilha da rede: {e}")
    st.stop()

if base.empty:
    st.warning("A planilha foi lida, mas não há registros válidos.")
    st.stop()

with st.sidebar:
    st.header("Dados")
    if st.button("Atualizar agora"):
        st.cache_data.clear()
        st.rerun()
    st.caption(f"Registros válidos: {len(base)} · sem data válida (descartados): {descartadas}")

    st.header("Filtros")
    data_min, data_max = base["data"].min(), base["data"].max()
    periodo = st.date_input("Período", value=(data_min, data_max),
                            min_value=data_min, max_value=data_max, format="DD/MM/YYYY")
    tipos = st.multiselect("Tipo de ocorrência", sorted(base["tipo"].dropna().unique()),
                           default=sorted(base["tipo"].dropna().unique()))
    todas_zonas = sorted(base["zona"].dropna().unique())
    zonas = st.multiselect("Região (zona)", todas_zonas, default=todas_zonas)
    faixas = st.multiselect("Faixa horária", FAIXAS, default=FAIXAS)
    dias = st.multiselect("Dia da semana", DIAS, default=DIAS)
    st.caption("Registros sem tipo, zona, faixa ou dia ficam fora dos filtros.")

ini, fim = periodo if isinstance(periodo, (list, tuple)) and len(periodo) == 2 else (data_min, data_max)

f = base[
    (base["data"] >= ini) & (base["data"] <= fim)
    & base["tipo"].isin(tipos) & base["zona"].isin(zonas)
    & base["faixa"].isin(faixas) & base["dia"].isin(dias)
]

if f.empty:
    st.warning("Nenhum registro com os filtros atuais.")
    st.stop()

# ---------- Indicadores ----------
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Registros no filtro", len(f))
k2.metric("Período", f"{min(f['data']):%d/%m/%Y} – {max(f['data']):%d/%m/%Y}")
k3.metric("Tipo mais frequente", f["tipo"].value_counts().idxmax())
k4.metric("Dia mais frequente", f["dia"].value_counts().idxmax())
k5.metric("Faixa mais frequente", f["faixa"].value_counts().idxmax())

# ---------- Mapa ----------
st.plotly_chart(mapa_zonas(f, todas_zonas), use_container_width=True)

# ---------- Gráficos ----------
g1, g2 = st.columns(2)
dia_cont = f["dia"].value_counts().reindex(DIAS, fill_value=0).rename_axis("dia").reset_index(name="ocorrências")
g1.plotly_chart(px.bar(dia_cont, x="dia", y="ocorrências", text_auto=True,
                       title="Distribuição por dia da semana"), use_container_width=True)

cruzada = pd.crosstab(f["dia"], f["faixa"]).reindex(index=DIAS, columns=FAIXAS, fill_value=0)
g2.plotly_chart(px.imshow(cruzada, text_auto=True, aspect="auto", color_continuous_scale="Blues",
                          title="Dia × faixa horária"), use_container_width=True)

g3, g4 = st.columns(2)
faixa_cont = f["faixa"].value_counts().reindex(FAIXAS, fill_value=0).rename_axis("faixa").reset_index(name="ocorrências")
g3.plotly_chart(px.bar(faixa_cont, x="faixa", y="ocorrências", text_auto=True,
                       title="Distribuição por faixa horária"), use_container_width=True)

meses = f.groupby("mes").size().reindex(range(int(f["mes"].min()), int(f["mes"].max()) + 1), fill_value=0)
mensal = meses.rename_axis("mes").reset_index(name="ocorrências")
mensal["mês"] = mensal["mes"].map(NOMES_MES)
g4.plotly_chart(px.bar(mensal, x="mês", y="ocorrências", text_auto=True,
                       title="Distribuição mensal (meses sem barra não têm registros)"),
                use_container_width=True)

# ---------- Avisos e exportação ----------
with st.expander("Limitações, vieses e privacidade", expanded=True):
    st.markdown(
        "- A base registra onde a unidade atuou: há viés de seleção e de registro.\n"
        "- Não há coordenadas; a análise é por zona administrativa.\n"
        "- Amostra pequena: diferenças pequenas não são confiáveis.\n"
        "- Os dados são agregados; endereços, quadras e protocolos não são carregados.\n"
        "- Decisão final: avaliação humana e conhecimento local."
    )

resumo = f.groupby(["zona", "tipo", "dia", "faixa"]).size().reset_index(name="ocorrências")
st.download_button("Baixar resumo agregado (CSV)",
                   resumo.to_csv(index=False).encode("utf-8-sig"),
                   file_name="resumo_agregado.csv", mime="text/csv")
