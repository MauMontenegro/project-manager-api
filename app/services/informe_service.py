"""Informe PDF de un dashboard completo.

- Los datos se calculan como en la app: con los filtros guardados del dashboard y el alcance de quien lo genera.
- El PDF respeta el tablero: mismo orden y mismo ancho (columnas de 12; los widgets se acomodan en filas igual
  que en la cuadrícula) y, si el widget tiene alto fijo, uno proporcional. Las tablas a todo lo ancho pueden
  continuar en la página siguiente.
- Las gráficas se dibujan con matplotlib usando la paleta de la app (orden fijo por valor, semáforo con colores de
  estado) y se maquetan con reportlab. Dibujar es trabajo de CPU: corre en un hilo para no frenar la API.
- Para compartirlo (Google Chat no acepta adjuntos por webhook) se guarda con un token largo y aleatorio que sirve de
  enlace y vence a los `INFORMES_DIAS` días.
"""
import asyncio
import calendar
import math
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import matplotlib
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BusinessRuleError
from app.core.security import Actor
from app.models.reporte import DashboardReporte, InformeReporte
from app.schemas.reporte import ConsultaReporte, FiltrosDashboard, ResultadoReporte, Widget
from app.services import calendario, reporte_service

MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

# Paleta de la app (index.css, tema claro).
SERIES = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948")
OTROS = "#9aa1ab"
ESTADO = {"Verde": "#15803d", "Amarillo": "#a15c07", "Rojo": "#c2261b"}
TINTA, SECUNDARIO, BORDE, CUADRICULA, EJE = "#101828", "#667085", "#e2e5ea", "#eceef1", "#c9ced6"

PAGINA = landscape(A4)
MARGEN = 30
ANCHO_UTIL = PAGINA[0] - 2 * MARGEN
HUECO = 8
RELLENO = 8
MAX_FILAS_CELDA = 15


# ---------- Formato ----------
def valor(v: float | None, unidad: str) -> str:
    if v is None:
        return "—"
    # Enteros sin decimales; valores chicos con hasta 2 (0.25 d), los demás con 1.
    n = f"{int(v):,}" if v == int(v) else f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 10 else f"{v:,.1f}"
    return {"n": n, "h": f"{n} h", "%": f"{n}%", "d": f"{n} d"}[unidad]


def grupo(temporal: str | None, g: str) -> str:
    try:
        if temporal == "mes":
            return f"{MESES[int(g[5:7]) - 1]} {g[:4]}"
        if temporal == "semana":
            d = date.fromisoformat(g)
            return f"{d.day} {MESES[d.month - 1]}"
    except (ValueError, IndexError):
        pass
    return g


def rango(f: FiltrosDashboard, hoy: date) -> tuple[date | None, date | None, str]:
    """El periodo del dashboard en fechas, igual que en la app."""
    a, m = hoy.year, hoy.month
    ultimo = lambda anio, mes: date(anio, mes, calendar.monthrange(anio, mes)[1])  # noqa: E731
    if f.periodo == "mes":
        return date(a, m, 1), ultimo(a, m), f"{MESES[m - 1]} {a}"
    if f.periodo == "trimestre":
        q = (m - 1) // 3 * 3 + 1
        return date(a, q, 1), ultimo(a, q + 2), f"T{(q + 2) // 3} {a}"
    if f.periodo == "anio":
        return date(a, 1, 1), date(a, 12, 31), str(a)
    if f.periodo in ("30d", "90d"):
        dias = int(f.periodo[:-1])
        return hoy - timedelta(days=dias), hoy, f"últimos {dias} días"
    if f.periodo == "personalizado" and f.desde and f.hasta:
        return f.desde, f.hasta, f"{f.desde:%d/%m/%Y} – {f.hasta:%d/%m/%Y}"
    return None, None, "todo el tiempo"


# ---------- Datos ----------
@dataclass
class Bloque:
    widget: Widget
    fuente: reporte_service.Fuente | None
    resultado: ResultadoReporte | None
    error: str | None = None


@dataclass
class DatosInforme:
    id_dashboard: int
    nombre: str
    descripcion: str | None
    alcance: str
    periodo: str
    fecha: datetime
    autor: str
    bloques: list[Bloque]

    @property
    def nombre_archivo(self) -> str:
        limpio = "".join(c for c in self.nombre if c.isalnum() or c in " -_").strip() or "Informe"
        return f"{limpio} {self.fecha:%Y-%m-%d}.pdf"


async def recolectar(db: AsyncSession, actor: Actor, dashboard: DashboardReporte) -> DatosInforme:
    acceso = reporte_service.alcance(actor)
    filtros = FiltrosDashboard.model_validate(dashboard.filtros or {})
    desde, hasta, periodo = rango(filtros, calendario.hoy())
    departamento = filtros.departamento if acceso.global_ else acceso.departamento
    widgets = [Widget.model_validate(w) for w in dashboard.widgets]
    if not widgets:
        raise BusinessRuleError("El dashboard no tiene widgets: no hay nada que informar")
    bloques = []
    for w in widgets:
        c = w.consulta
        try:
            fuente = reporte_service.validar(c.fuente, c.medidas, c.agrupar_por, c.serie, c.filtros)
            r = await reporte_service.consultar(db, actor, ConsultaReporte(
                **c.model_dump(), departamento=departamento, id_equipo_trabajo=filtros.id_equipo_trabajo, desde=desde, hasta=hasta,
            ))
            bloques.append(Bloque(w, fuente, r))
        except BusinessRuleError as exc:
            bloques.append(Bloque(w, None, None, exc.detail))
    return DatosInforme(
        id_dashboard=dashboard.id_dashboard, nombre=dashboard.nombre, descripcion=dashboard.descripcion,
        alcance=f"Departamento de {departamento}" if departamento else "Toda la DTI", periodo=periodo,
        fecha=calendario.ahora(), autor=actor.nombre, bloques=bloques,
    )


# ---------- Gráficas (matplotlib) ----------
def _color(dim: reporte_service.Dimension | None, v: str | None, orden: list[str]) -> str:
    if v is None:
        return SERIES[0]
    if v == reporte_service.OTROS:
        return OTROS
    if dim is not None and dim.id == "semaforo" and v in ESTADO:
        return ESTADO[v]
    base = list(dim.valores) if dim is not None and dim.valores else orden
    i = base.index(v) if v in base else -1
    return SERIES[i] if 0 <= i < len(SERIES) else OTROS


def _corto(texto: str, n: int) -> str:
    return texto if len(texto) <= n else texto[: n - 1] + "…"


@dataclass
class _Modelo:
    etiquetas: list[str]
    series: list[tuple[str, str, list[float | None]]]  # (etiqueta, color, valores)
    unidad: str
    aditiva: bool


def _modelo(b: Bloque) -> _Modelo:
    r, f, c = b.resultado, b.fuente, b.widget.consulta
    dim = f.dimension(c.agrupar_por)
    sdim = f.dimension(c.serie) if c.serie else None
    celda = {(x.grupo, x.serie): x.valores[0] for x in r.filas}
    claves = r.series or [None]
    return _Modelo(
        etiquetas=[grupo(dim.temporal, g) for g in r.grupos],
        series=[(s or r.medidas[0].etiqueta, _color(sdim, s, r.series), [celda.get((g, s)) for g in r.grupos]) for s in claves],
        unidad=r.medidas[0].unidad, aditiva=r.medidas[0].aditiva,
    )


def _ejes(fig: Figure, valores_en: str):
    ax = fig.add_subplot()
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.spines["left" if valores_en == "x" else "bottom"].set_color(EJE)
    ax.spines["bottom" if valores_en == "x" else "left"].set_visible(False)
    ax.tick_params(colors=SECUNDARIO, labelsize=7, length=0)
    ax.grid(axis=valores_en, color=CUADRICULA, linewidth=0.7)
    ax.set_axisbelow(True)
    return ax


def _leyenda(fig: Figure, m: _Modelo) -> None:
    if len(m.series) < 2:
        return
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=c, label=_corto(e, 24)) for e, c, _ in m.series], loc="upper left", ncol=min(5, len(m.series)),
               fontsize=6.5, frameon=False, handlelength=1, handleheight=0.8, borderaxespad=0.2, labelcolor=SECUNDARIO)


def _formato(unidad: str):
    return FuncFormatter(lambda v, _: valor(v, unidad))


def _barras(fig: Figure, m: _Modelo, horizontal: bool, porcentaje: bool) -> None:
    ax = _ejes(fig, "x" if horizontal else "y")
    n = len(m.etiquetas)
    pos = list(range(n))
    apilar = porcentaje or (len(m.series) > 1 and m.aditiva)
    totales = [sum((s[2][i] or 0) for s in m.series) for i in range(n)]
    base = [0.0] * n
    grosor = 0.62 if apilar or len(m.series) == 1 else 0.8 / len(m.series)
    for k, (etiqueta, color, valores) in enumerate(m.series):
        vals = [(v or 0) for v in valores]
        if porcentaje:
            vals = [100 * v / t if t else 0 for v, t in zip(vals, totales)]
        if apilar:
            args = dict(left=base) if horizontal else dict(bottom=base)
            (ax.barh if horizontal else ax.bar)(pos, vals, grosor, color=color, edgecolor="white", linewidth=0.8, **args)
            base = [a + b for a, b in zip(base, vals)]
        else:
            desplazados = [p - 0.4 + grosor * (k + 0.5) if len(m.series) > 1 else p for p in pos]
            (ax.barh if horizontal else ax.bar)(desplazados, vals, grosor, color=color)
    tope = 100 if porcentaje else max([*(totales if apilar else [v or 0 for s in m.series for v in s[2]]), 0]) or 1
    if m.unidad == "%" and not porcentaje:
        tope = max(tope, 100)
    # Valor en la punta (solo una serie o totales apilados; el resto lo cuenta la leyenda).
    if len(m.series) == 1 or (apilar and not porcentaje):
        for i in range(n):
            v = totales[i] if apilar else m.series[0][2][i]
            if v is None:
                continue
            texto = valor(v, m.unidad)
            if horizontal:
                ax.text(base[i] if apilar else (v or 0), i, f" {texto}", va="center", ha="left", fontsize=6.5, color=TINTA)
            elif n <= 14:
                ax.text(i, base[i] if apilar else (v or 0), texto, va="bottom", ha="center", fontsize=6.5, color=TINTA)
    if horizontal:
        ax.set_yticks(pos, [_corto(e, 26) for e in m.etiquetas])
        ax.invert_yaxis()
        ax.set_xlim(0, tope * (1.0 if porcentaje else 1.15))
        ax.xaxis.set_major_formatter(_formato("%" if porcentaje else m.unidad))
        ax.xaxis.set_major_locator(MaxNLocator(5))
    else:
        paso = max(1, math.ceil(n / 12))
        ax.set_xticks(pos[::paso], [_corto(e, 12) for e in m.etiquetas[::paso]], rotation=30 if n > 6 else 0, ha="right" if n > 6 else "center")
        ax.set_ylim(0, tope * 1.12)
        ax.yaxis.set_major_formatter(_formato(m.unidad))
        ax.yaxis.set_major_locator(MaxNLocator(5))


def _lineas(fig: Figure, m: _Modelo) -> None:
    ax = _ejes(fig, "y")
    n = len(m.etiquetas)
    tope = max([v or 0 for s in m.series for v in s[2]] + [0]) or 1
    for _, color, valores in m.series:
        ys = [math.nan if v is None else v for v in valores]
        ax.plot(range(n), ys, color=color, linewidth=1.6, solid_capstyle="round")
        ultimos = [i for i, v in enumerate(valores) if v is not None]
        if ultimos:
            ax.plot([ultimos[-1]], [valores[ultimos[-1]]], "o", color=color, markersize=4, markeredgecolor="white", markeredgewidth=1)
    paso = max(1, math.ceil(n / 10))
    ax.set_xticks(range(n)[::paso], [m.etiquetas[i] for i in range(n)[::paso]])
    ax.set_ylim(0, max(tope, 100 if m.unidad == "%" else 0) * 1.12)
    ax.yaxis.set_major_formatter(_formato(m.unidad))
    ax.yaxis.set_major_locator(MaxNLocator(5))
    ax.set_xlim(-0.3, max(n - 1, 0) + 0.3)


def _dona(fig: Figure, b: Bloque) -> None:
    r, f = b.resultado, b.fuente
    dim = f.dimension(b.widget.consulta.agrupar_por)
    partes = sorted(((g, x.valores[0] or 0) for g in r.grupos for x in r.filas if x.grupo == g), key=lambda p: -p[1])
    partes = [p for p in partes if p[1] > 0]
    if len(partes) > 6:
        partes = partes[:5] + [(reporte_service.OTROS, sum(v for _, v in partes[5:]))]
    total = sum(v for _, v in partes) or 1
    ax = fig.add_axes((0.02, 0.05, 0.45, 0.9))
    ax.pie([v for _, v in partes], colors=[_color(dim, g, r.grupos) for g, _ in partes], startangle=90, counterclock=False,
           wedgeprops={"width": 0.36, "edgecolor": "white", "linewidth": 1.2})
    ax.text(0, 0.06, valor(total, r.medidas[0].unidad), ha="center", va="center", fontsize=11, fontweight="bold", color=TINTA)
    ax.text(0, -0.2, "total", ha="center", va="center", fontsize=6.5, color=SECUNDARIO)
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=_color(dim, g, r.grupos), label=f"{_corto(grupo(dim.temporal, g), 26)}  {round(100 * v / total)}%") for g, v in partes],
               loc="center left", bbox_to_anchor=(0.5, 0.5), fontsize=7, frameon=False, labelcolor=TINTA)


def _png(b: Bloque, ancho: float, alto: float) -> BytesIO:
    fig = Figure(figsize=(ancho / 72, alto / 72), dpi=200)
    tipo = b.widget.tipo
    if tipo == "dona":
        _dona(fig, b)
    else:
        m = _modelo(b)
        if tipo == "linea":
            _lineas(fig, m)
        else:
            _barras(fig, m, horizontal=tipo in ("barras", "apiladas"), porcentaje=tipo == "apiladas")
        _leyenda(fig, m)
        fig.tight_layout(pad=0.3, rect=(0, 0, 1, 0.9 if len(m.series) > 1 else 1))
    salida = BytesIO()
    fig.savefig(salida, format="png", facecolor="white")
    salida.seek(0)
    return salida


# ---------- Maquetación (reportlab) ----------
_FUENTES_LISTAS = False


def _fuentes() -> None:
    """DejaVu (incluida en matplotlib): acentos, «», —, … sin sorpresas."""
    global _FUENTES_LISTAS
    if _FUENTES_LISTAS:
        return
    carpeta = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    pdfmetrics.registerFont(TTFont("DejaVu", str(carpeta / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(carpeta / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily("DejaVu", normal="DejaVu", bold="DejaVu-Bold", italic="DejaVu", boldItalic="DejaVu-Bold")
    _FUENTES_LISTAS = True


def _estilos() -> dict[str, ParagraphStyle]:
    def e(nombre: str, **k) -> ParagraphStyle:
        return ParagraphStyle(nombre, **{"fontName": "DejaVu", "textColor": colors.HexColor(TINTA), **k})
    return {
        "titulo": e("titulo", fontName="DejaVu-Bold", fontSize=18, leading=22),
        "sub": e("sub", fontSize=8.5, leading=12, textColor=colors.HexColor(SECUNDARIO)),
        "widget": e("widget", fontName="DejaVu-Bold", fontSize=9.5, leading=12),
        "nota": e("nota", fontSize=7, leading=9, textColor=colors.HexColor(SECUNDARIO)),
        "kpi": e("kpi", fontName="DejaVu-Bold", fontSize=22, leading=26),
        "celda": e("celda", fontSize=7, leading=9),
        "celda_der": e("celda_der", fontSize=7, leading=9, alignment=2),
        "encabezado": e("encabezado", fontName="DejaVu-Bold", fontSize=6.5, leading=8, textColor=colors.HexColor(SECUNDARIO)),
        "encabezado_der": e("encabezado_der", fontName="DejaVu-Bold", fontSize=6.5, leading=8, alignment=2, textColor=colors.HexColor(SECUNDARIO)),
    }


def _alto_grafica(b: Bloque) -> float:
    """Alto proporcional al del widget en la app; si es automático, según el tipo y la cantidad de grupos."""
    if b.widget.alto:
        return max(110, min(380, b.widget.alto * 0.6 - 30))
    n = len(b.resultado.grupos) if b.resultado else 0
    if b.widget.tipo in ("barras", "apiladas"):
        series = max(1, len(b.resultado.series)) if b.resultado and not b.resultado.medidas[0].aditiva else 1
        return max(90, min(360, 16 * n * (1 + 0.5 * (series - 1)) + 40))
    return 150 if b.widget.tipo == "dona" else 175


def _tabla(b: Bloque, ancho: float, est: dict, max_filas: int | None) -> Table:
    r, f = b.resultado, b.fuente
    dim = f.dimension(b.widget.consulta.agrupar_por) if b.widget.consulta.agrupar_por else None
    grupos = r.grupos[:max_filas] if max_filas else r.grupos
    if r.series:
        cab = [dim.etiqueta if dim else "", *r.series]
        celda = {(x.grupo, x.serie): x.valores[0] for x in r.filas}
        filas = [[grupo(dim.temporal if dim else None, g), *(valor(celda.get((g, s)), r.medidas[0].unidad) for s in r.series)] for g in grupos]
    else:
        cab = [dim.etiqueta if dim else "", *(m.etiqueta for m in r.medidas)]
        por = {x.grupo: x.valores for x in r.filas}
        filas = [[grupo(dim.temporal if dim else None, g), *(valor(por[g][i], m.unidad) for i, m in enumerate(r.medidas))] for g in grupos]
        if len(r.grupos) > 1 and (not max_filas or len(r.grupos) <= max_filas):
            filas.append(["Total", *(valor(r.totales[i], m.unidad) for i, m in enumerate(r.medidas))])
    datos = [[Paragraph(escape(str(c)), est["encabezado" if i == 0 else "encabezado_der"]) for i, c in enumerate(cab)]]
    datos += [[Paragraph(escape(str(c)), est["celda" if i == 0 else "celda_der"]) for i, c in enumerate(fila)] for fila in filas]
    primera = min(ancho * 0.42, 200)
    resto = (ancho - primera) / max(1, len(cab) - 1)
    t = Table(datos, colWidths=[primera] + [resto] * (len(cab) - 1), repeatRows=1)
    estilo = [
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor(BORDE)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    if not r.series and len(r.grupos) > 1 and (not max_filas or len(r.grupos) <= max_filas):
        estilo.append(("FONTNAME", (0, -1), (-1, -1), "DejaVu-Bold"))
    t.setStyle(TableStyle(estilo))
    return t


def _contenido(b: Bloque, ancho: float, est: dict) -> list:
    """Lo que va dentro de la tarjeta del widget, debajo del título."""
    if b.error:
        return [Paragraph(f"<i>No se pudo calcular: {escape(b.error)}</i>", est["nota"])]
    r, w = b.resultado, b.widget
    if w.tipo == "kpi" or not w.consulta.agrupar_por:
        partes = [Paragraph(escape(valor(r.totales[0], r.medidas[0].unidad)), est["kpi"])]
        extra = " · ".join(f"{escape(m.etiqueta)}: <b>{escape(valor(r.totales[i + 1], m.unidad))}</b>" for i, m in enumerate(r.medidas[1:]))
        if extra:
            partes.append(Paragraph(extra, est["nota"]))
        return partes
    if not r.grupos:
        return [Paragraph("Sin datos con estos filtros.", est["nota"])]
    if w.tipo == "tabla":
        partes = [_tabla(b, ancho, est, MAX_FILAS_CELDA)]
        if len(r.grupos) > MAX_FILAS_CELDA:
            partes.append(Paragraph(f"… y {len(r.grupos) - MAX_FILAS_CELDA} filas más (ver en la app).", est["nota"]))
        return partes
    alto = _alto_grafica(b)
    partes = [Image(_png(b, ancho, alto), width=ancho, height=alto)]
    if r.recortado:
        partes.append(Paragraph(f"Se muestran los {len(r.grupos) - 1} de mayor valor; el resto está en «Otros».", est["nota"]))
    return partes


def _tarjeta(b: Bloque, ancho: float, est: dict) -> list:
    interior = ancho - 2 * RELLENO
    partes = [Paragraph(escape(b.widget.titulo), est["widget"])]
    if b.widget.descripcion:
        partes.append(Paragraph(escape(b.widget.descripcion), est["nota"]))
    partes.append(Spacer(1, 5))
    return partes + _contenido(b, interior, est)


def _fila(bloques: list[Bloque], est: dict) -> Table:
    """Una fila de la cuadrícula: celdas del ancho de su widget, separadas por un hueco."""
    unidad = (ANCHO_UTIL + HUECO) / 12
    usadas = sum(b.widget.ancho for b in bloques)
    celdas, anchos, cajas = [], [], []
    for i, b in enumerate(bloques):
        if i:
            celdas.append("")
            anchos.append(HUECO)
        ancho = unidad * b.widget.ancho - HUECO
        cajas.append(len(celdas))
        celdas.append(_tarjeta(b, ancho, est))
        anchos.append(ancho)
    if usadas < 12:
        celdas += ["", ""]
        anchos += [HUECO, unidad * (12 - usadas) - HUECO]
    t = Table([celdas], colWidths=anchos)
    estilo = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
              ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]
    for c in cajas:
        estilo += [
            ("BOX", (c, 0), (c, 0), 0.6, colors.HexColor(BORDE)),
            ("LEFTPADDING", (c, 0), (c, 0), RELLENO), ("RIGHTPADDING", (c, 0), (c, 0), RELLENO),
            ("TOPPADDING", (c, 0), (c, 0), RELLENO), ("BOTTOMPADDING", (c, 0), (c, 0), RELLENO),
        ]
    t.setStyle(TableStyle(estilo))
    return t


def render(d: DatosInforme) -> bytes:
    _fuentes()
    est = _estilos()
    salida = BytesIO()

    def pie(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("DejaVu", 7)
        canvas.setFillColor(colors.HexColor(SECUNDARIO))
        canvas.drawString(MARGEN, 16, f"Petroil · Gestión de proyectos DTI · {d.nombre} · {d.alcance}")
        canvas.drawRightString(PAGINA[0] - MARGEN, 16, f"Página {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(salida, pagesize=PAGINA, leftMargin=MARGEN, rightMargin=MARGEN, topMargin=MARGEN, bottomMargin=34,
                            title=d.nombre, author=d.autor, subject=f"Informe · {d.alcance}")
    historia: list = [
        Paragraph(escape(d.nombre), est["titulo"]),
        Paragraph(escape(f"{d.alcance} · Periodo: {d.periodo} · Generado el {d.fecha:%d/%m/%Y %H:%M} por {d.autor}"), est["sub"]),
    ]
    if d.descripcion:
        historia.append(Paragraph(escape(d.descripcion), est["sub"]))
    historia.append(Spacer(1, 12))

    # Mismo flujo que la cuadrícula de la app: se llena la fila hasta 12 columnas.
    fila: list[Bloque] = []
    def cerrar_fila() -> None:
        if fila:
            historia.extend([_fila(list(fila), est), Spacer(1, HUECO)])
            fila.clear()

    for b in d.bloques:
        # Una tabla a todo lo ancho va suelta para poder continuar en la página siguiente.
        if b.widget.tipo == "tabla" and b.widget.ancho == 12 and b.resultado and b.resultado.grupos:
            cerrar_fila()
            historia += [Paragraph(escape(b.widget.titulo), est["widget"]), Spacer(1, 4), _tabla(b, ANCHO_UTIL, est, None), Spacer(1, HUECO * 2)]
            continue
        if sum(x.widget.ancho for x in fila) + b.widget.ancho > 12:
            cerrar_fila()
        fila.append(b)
    cerrar_fila()

    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return salida.getvalue()


async def generar(db: AsyncSession, actor: Actor, dashboard: DashboardReporte) -> tuple[bytes, DatosInforme]:
    datos = await recolectar(db, actor, dashboard)
    return await asyncio.to_thread(render, datos), datos


# ---------- Enlace para compartir ----------
async def publicar(db: AsyncSession, pdf: bytes, datos: DatosInforme) -> tuple[str, datetime]:
    """Guarda el PDF y devuelve su enlace público y cuándo vence. De paso, borra los vencidos."""
    ahora = calendario.ahora()
    await db.execute(delete(InformeReporte).where(InformeReporte.expira < ahora))
    informe = InformeReporte(
        token=secrets.token_urlsafe(32), id_dashboard=datos.id_dashboard, nombre_archivo=datos.nombre_archivo, contenido=pdf,
        expira=ahora + timedelta(days=settings.INFORMES_DIAS),
    )
    db.add(informe)
    await db.commit()
    base = (settings.API_URL_PUBLICA or "http://localhost:8000").rstrip("/")
    return f"{base}{settings.API_V1_PREFIX}/informes/{informe.token}", informe.expira


async def obtener_publico(db: AsyncSession, token: str) -> InformeReporte | None:
    informe = await db.scalar(select(InformeReporte).where(InformeReporte.token == token))
    if informe is None or informe.expira < calendario.ahora():
        return None
    return informe
