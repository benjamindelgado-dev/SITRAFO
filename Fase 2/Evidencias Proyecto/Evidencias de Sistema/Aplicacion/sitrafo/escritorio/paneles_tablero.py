"""
Tablero de indicadores (dashboard del administrador).

Resume en una pantalla lo que necesita quien decide: cuanto se vendio, cuantas
cotizaciones se convierten en pedidos, si se cumplen los plazos y los costos,
cuanto falta por cobrar y que materiales hay que reponer.

Como el resto del escritorio, solo muestra lo que calcula la API
(GET /api/v1/reportes/tablero/). Los graficos se dibujan con QPainter, sin
modulos adicionales, para que SITRAFO.exe no crezca.
"""
from cliente_api import ErrorAPI
from estilos import ACERO, COBRE, COBRE_MEDIO, CONFORME, FALLA, GRAFITO, LINEA
from paneles import PanelBase
from PySide6.QtCore import QDate, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QDateEdit,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


def miles(valor, decimales: int = 2) -> str:
    """Formato chileno: punto de miles y coma decimal."""
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return "-"
    texto = f"{numero:,.{decimales}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------------------
# Graficos
# ---------------------------------------------------------------------------
class GraficoColumnas(QWidget):
    """Columnas verticales con su valor encima (ventas por mes)."""

    def __init__(self, sufijo: str = ""):
        super().__init__()
        self.datos: list[tuple[str, float]] = []
        self.sufijo = sufijo
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def mostrar(self, datos: list[tuple[str, float]]):
        self.datos = datos
        self.update()

    def paintEvent(self, _evento):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ancho, alto = self.width(), self.height()
        if not self.datos:
            p.setPen(QColor(ACERO))
            p.drawText(self.rect(), Qt.AlignCenter, "Sin datos en el periodo")
            return
        margen_sup, margen_inf, margen_lat = 26, 26, 8
        base = alto - margen_inf
        util = base - margen_sup
        maximo = max(v for _, v in self.datos) or 1
        paso = (ancho - 2 * margen_lat) / len(self.datos)
        barra = min(paso * 0.6, 56)
        p.setPen(QPen(QColor(LINEA), 1))
        p.drawLine(margen_lat, base, ancho - margen_lat, base)
        chica = QFont(self.font())
        chica.setPointSizeF(max(chica.pointSizeF() - 1, 7))
        p.setFont(chica)
        for i, (etiqueta, valor) in enumerate(self.datos):
            centro = margen_lat + paso * i + paso / 2
            alto_barra = util * (valor / maximo)
            rect = QRectF(centro - barra / 2, base - alto_barra, barra, alto_barra)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COBRE_MEDIO))
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QColor(GRAFITO))
            p.drawText(QRectF(centro - paso / 2, rect.top() - 20, paso, 18),
                       Qt.AlignCenter, miles(valor, 0) + self.sufijo)
            p.setPen(QColor(ACERO))
            p.drawText(QRectF(centro - paso / 2, base + 4, paso, 18), Qt.AlignCenter, etiqueta)


class GraficoBarras(QWidget):
    """Barras horizontales: etiqueta, barra y valor (embudo, estados)."""

    def __init__(self, color: str = COBRE_MEDIO, vacio: str = "Sin datos en el periodo"):
        super().__init__()
        self.datos: list[tuple[str, float]] = []
        self.color = color
        self.vacio = vacio
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def mostrar(self, datos: list[tuple[str, float]]):
        self.datos = datos
        self.update()

    def paintEvent(self, _evento):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.datos:
            p.setPen(QColor(ACERO))
            p.drawText(self.rect(), Qt.AlignCenter, self.vacio)
            return
        ancho = self.width()
        etiqueta_ancho, valor_ancho = 150, 40
        fila = min(34, (self.height() - 8) / len(self.datos))
        alto_barra = min(16, fila * 0.55)
        maximo = max(v for _, v in self.datos) or 1
        largo = ancho - etiqueta_ancho - valor_ancho - 16
        for i, (etiqueta, valor) in enumerate(self.datos):
            y = 4 + i * fila
            p.setPen(QColor(GRAFITO))
            p.drawText(QRectF(0, y, etiqueta_ancho - 8, fila), Qt.AlignVCenter | Qt.AlignLeft,
                       etiqueta)
            fondo = QRectF(etiqueta_ancho, y + (fila - alto_barra) / 2, largo, alto_barra)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#eef0ed"))
            p.drawRoundedRect(fondo, 3, 3)
            p.setBrush(QColor(self.color))
            p.drawRoundedRect(QRectF(fondo.left(), fondo.top(),
                                     max(largo * valor / maximo, 2 if valor else 0),
                                     alto_barra), 3, 3)
            p.setPen(QColor(GRAFITO))
            p.drawText(QRectF(ancho - valor_ancho, y, valor_ancho, fila),
                       Qt.AlignVCenter | Qt.AlignRight, miles(valor, 0))


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------
class Indicador(QFrame):
    """Tarjeta con un indicador clave."""

    def __init__(self, nombre: str):
        super().__init__()
        self.setObjectName("indicador")
        self.setStyleSheet(
            f"QFrame#indicador {{ background: white; border: 1px solid {LINEA};"
            " border-radius: 11px; }")
        capa = QVBoxLayout(self)
        capa.setContentsMargins(14, 12, 14, 12)
        capa.setSpacing(2)
        titulo = QLabel(nombre.upper())
        titulo.setStyleSheet(f"color:{COBRE}; font-size:10px; font-weight:600;"
                             " letter-spacing:1.5px;")
        self.cifra = QLabel("-")
        self.cifra.setObjectName("cifra")
        self.nota = QLabel("")
        self.nota.setObjectName("nota")
        self.nota.setWordWrap(True)
        for widget in (titulo, self.cifra, self.nota):
            capa.addWidget(widget)

    def poner(self, cifra: str, nota: str = "", color: str = GRAFITO):
        self.cifra.setText(cifra)
        self.cifra.setStyleSheet(f"color:{color};")
        self.nota.setText(nota)


class PanelTablero(PanelBase):
    titulo = "Tablero"
    subtitulo = ("Indicadores para la toma de decisiones. Las cifras salen de los mismos "
                 "calculos de los reportes, que permiten ver el detalle y exportarlo.")

    def construir(self):
        barra = QHBoxLayout()
        hoy = QDate.currentDate()
        self.desde = QDateEdit(QDate(hoy.year(), 1, 1))
        self.hasta = QDateEdit(hoy)
        for campo in (self.desde, self.hasta):
            campo.setCalendarPopup(True)
            campo.setDisplayFormat("dd-MM-yyyy")
        actualizar = QPushButton("Actualizar")
        actualizar.clicked.connect(self.refrescar)
        barra.addWidget(QLabel("Desde"))
        barra.addWidget(self.desde)
        barra.addWidget(QLabel("Hasta"))
        barra.addWidget(self.hasta)
        barra.addWidget(actualizar)
        barra.addStretch()
        self.periodo = QLabel("")
        self.periodo.setObjectName("nota")
        barra.addWidget(self.periodo)
        self.contenedor.addLayout(barra)

        tarjetas = QGridLayout()
        tarjetas.setSpacing(12)
        nombres = [("vendido", "Vendido"), ("conversion", "Conversion"),
                   ("plazos", "Entregas a tiempo"), ("costo", "Desviacion de costo"),
                   ("cobrar", "Por cobrar"), ("reponer", "Materiales a reponer")]
        self.indicadores = {}
        for i, (clave, nombre) in enumerate(nombres):
            self.indicadores[clave] = Indicador(nombre)
            tarjetas.addWidget(self.indicadores[clave], 0, i)
        self.contenedor.addLayout(tarjetas)

        graficos = QGridLayout()
        graficos.setSpacing(12)
        self.ventas = GraficoColumnas()
        self.embudo = GraficoBarras(COBRE_MEDIO)
        self.estados = GraficoBarras(GRAFITO)
        self.materiales = GraficoBarras(FALLA, "Ningun material bajo el minimo")
        for i, (titulo, grafico) in enumerate([
                ("Ventas por mes (UF)", self.ventas),
                ("Embudo comercial", self.embudo),
                ("Ordenes de trabajo por estado", self.estados),
                ("Materiales bajo el minimo (falta para el minimo)", self.materiales)]):
            grupo = QGroupBox(titulo)
            capa = QVBoxLayout(grupo)
            capa.addWidget(grafico)
            graficos.addWidget(grupo, i // 2, i % 2)
        self.contenedor.addLayout(graficos, 1)

    def refrescar(self):
        desde = self.desde.date().toString("yyyy-MM-dd")
        hasta = self.hasta.date().toString("yyyy-MM-dd")
        try:
            datos = self.cliente.tablero(desde, hasta)
        except ErrorAPI as error:
            return self.manejar_error(error)
        self.mostrar(datos)

    def mostrar(self, datos: dict):
        ind = datos["indicadores"]
        self.periodo.setText(f"Periodo: {datos['periodo']}")
        self.indicadores["vendido"].poner(
            f"{miles(ind['vendido_uf'])} UF", "Ordenes de compra no anuladas")
        if ind["conversion_pct"] is None:
            self.indicadores["conversion"].poner("-", "Sin cotizaciones emitidas")
        else:
            self.indicadores["conversion"].poner(
                f"{miles(ind['conversion_pct'], 1)} %",
                f"de {ind['cotizaciones_emitidas']} cotizaciones emitidas")
        if ind["cumplimiento_plazos_pct"] is None:
            self.indicadores["plazos"].poner("-", "Sin entregas en el periodo")
        else:
            pct = float(ind["cumplimiento_plazos_pct"])
            self.indicadores["plazos"].poner(
                f"{miles(pct, 1)} %", f"de {ind['entregas']} entregas",
                CONFORME if pct >= 90 else FALLA)
        if ind["desviacion_costo_pct"] is None:
            self.indicadores["costo"].poner("-", "Sin ordenes de trabajo")
        else:
            desviacion = float(ind["desviacion_costo_pct"])
            self.indicadores["costo"].poner(
                f"{'+' if desviacion > 0 else ''}{miles(desviacion, 1)} %",
                f"Real {miles(ind['costo_real_uf'])} de {miles(ind['costo_estimado_uf'])} UF",
                FALLA if desviacion > 5 else CONFORME)
        self.indicadores["cobrar"].poner(
            f"{miles(ind['por_cobrar_uf'])} UF", "Anticipos y saldos pendientes",
            COBRE if float(ind["por_cobrar_uf"]) else GRAFITO)
        criticos = ind["materiales_bajo_minimo"]
        self.indicadores["reponer"].poner(
            str(criticos), f"{ind['ordenes_trabajo_abiertas']} ordenes de trabajo abiertas",
            FALLA if criticos else CONFORME)

        self.ventas.mostrar([(f["mes"][5:] + "/" + f["mes"][2:4], float(f["vendido_uf"]))
                             for f in datos["ventas_por_mes"]])
        self.embudo.mostrar([(e["etapa"], e["cantidad"]) for e in datos["embudo"]])
        self.estados.mostrar([(e["estado"], e["cantidad"])
                              for e in datos["ordenes_trabajo_por_estado"]])
        self.materiales.mostrar([
            (f"{m['codigo']} {m['nombre']}",
             max(float(m["minimo"]) - float(m["stock"]), 0))
            for m in datos["materiales_bajo_minimo"]])
