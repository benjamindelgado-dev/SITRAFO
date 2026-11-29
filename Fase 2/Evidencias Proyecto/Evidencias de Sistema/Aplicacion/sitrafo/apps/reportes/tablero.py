"""
Tableros de indicadores (dashboards) para la toma de decisiones.

- tablero(desde, hasta): vista gerencial para la aplicacion de escritorio.
  Reune en una sola consulta los indicadores clave de los reportes de gestion
  (RF-REP-01 a RF-REP-05) y el estado actual de la operacion.
- resumen_cliente(cliente): lo que el cliente ve de su propia cuenta en el
  portal web (compras, pagos y pedidos por estado). Filtra siempre por el
  cliente recibido (RN-16).

Los indicadores reutilizan los mismos calculos de los reportes, de modo que
el tablero y el reporte detallado nunca muestran cifras distintas.
"""
import datetime
from collections import Counter
from decimal import Decimal

from django.db.models import Sum

from apps.comercial.models import OrdenCompra, OrdenCompraHistorial
from apps.inventario.models import MovimientoInventario
from apps.inventario.services import materiales_bajo_minimo
from apps.pagos.models import DocumentoCobro
from apps.produccion.models import OrdenTrabajo

from . import servicios

CERO = Decimal("0")
CENTESIMA = Decimal("0.01")


def _dos(valor) -> str:
    """Decimal con dos decimales, como texto (igual que la API de reportes)."""
    return str(Decimal(valor or 0).quantize(CENTESIMA))


def _pct(parte, total) -> Decimal | None:
    if not total:
        return None
    return (Decimal(parte) / Decimal(total) * 100).quantize(Decimal("0.1"))


def tablero(desde: datetime.date, hasta: datetime.date) -> dict:
    """Indicadores clave del periodo y estado actual de la operacion."""
    comercial = servicios.comercial(desde, hasta)
    costos = servicios.costos(desde, hasta)
    plazos = servicios.plazos(desde, hasta)

    # Embudo comercial: columnas Solicitudes, Emitidas, Aceptadas, %, Vendido
    _, solicitudes, emitidas, aceptadas, conversion, vendido = comercial["totales"]
    entregas = len(plazos["filas"])
    a_tiempo = sum(1 for fila in plazos["filas"] if fila[-1] == "A tiempo")
    estimado, real = costos["totales"][4], costos["totales"][5]

    # Estado actual (no depende del periodo)
    ordenes_abiertas = OrdenTrabajo.objects.filter(estado__es_final=False).count()
    por_cobrar = (DocumentoCobro.objects.filter(estado=DocumentoCobro.Estado.PENDIENTE)
                  .aggregate(t=Sum("monto_uf"))["t"] or CERO)
    criticos = materiales_bajo_minimo()

    ot_por_estado = Counter(
        OrdenTrabajo.objects
        .filter(creado_en__date__gte=desde, creado_en__date__lte=hasta)
        .exclude(estado__codigo="anulada")
        .values_list("estado__nombre", flat=True)
    )

    materiales = []
    for material in criticos:
        stock = MovimientoInventario.stock_actual(material)
        materiales.append({
            "codigo": material.codigo,
            "nombre": material.nombre,
            "unidad": material.unidad_medida,
            "stock": _dos(stock),
            "minimo": _dos(material.stock_minimo),
            # Mismo criterio de la API de disponibilidad de materiales
            "sugerido": _dos(max(material.stock_minimo * 2 - stock, CERO)),
        })
    materiales.sort(key=lambda m: Decimal(m["stock"]) - Decimal(m["minimo"]))

    return {
        "periodo": f"{desde:%d-%m-%Y} al {hasta:%d-%m-%Y}",
        "indicadores": {
            "vendido_uf": _dos(vendido),
            "conversion_pct": str(conversion) if emitidas else None,
            "cotizaciones_emitidas": emitidas,
            "entregas": entregas,
            "cumplimiento_plazos_pct": (str(_pct(a_tiempo, entregas))
                                        if entregas else None),
            "desviacion_costo_pct": str(costos["totales"][6]) if estimado else None,
            "costo_estimado_uf": _dos(estimado),
            "costo_real_uf": _dos(real),
            "ordenes_trabajo_abiertas": ordenes_abiertas,
            "por_cobrar_uf": _dos(por_cobrar),
            "materiales_bajo_minimo": len(criticos),
        },
        "ventas_por_mes": [{"mes": fila[0], "vendido_uf": _dos(fila[5])}
                           for fila in comercial["filas"]],
        "embudo": [
            {"etapa": "Solicitudes", "cantidad": solicitudes},
            {"etapa": "Cotizaciones emitidas", "cantidad": emitidas},
            {"etapa": "Aceptadas", "cantidad": aceptadas},
        ],
        "ordenes_trabajo_por_estado": [
            {"estado": estado, "cantidad": cantidad}
            for estado, cantidad in ot_por_estado.most_common()
        ],
        "materiales_bajo_minimo": materiales[:8],
    }


def resumen_cliente(cliente) -> dict:
    """
    Resumen de la cuenta para el portal web del cliente.

    Solo considera documentos del cliente recibido. Los anchos de las barras
    se calculan aqui (porcentaje de 0 a 100) para que la plantilla dibuje los
    graficos como SVG sin estilos en linea (la CSP del sitio los bloquea).
    """
    ordenes = OrdenCompra.objects.filter(cliente=cliente).exclude(estado__codigo="anulada")
    comprado = ordenes.aggregate(t=Sum("total_uf"))["t"] or CERO
    cobros = DocumentoCobro.objects.filter(orden_compra__cliente=cliente).exclude(
        estado=DocumentoCobro.Estado.ANULADO)
    pagado = cobros.filter(estado=DocumentoCobro.Estado.PAGADO).aggregate(
        t=Sum("monto_uf"))["t"] or CERO
    pendiente = cobros.filter(estado=DocumentoCobro.Estado.PENDIENTE).aggregate(
        t=Sum("monto_uf"))["t"] or CERO

    por_estado = Counter(ordenes.values_list("estado__nombre", flat=True))
    mayor = max(por_estado.values(), default=0)
    pedidos = [{"estado": estado, "cantidad": cantidad,
                "ancho": round(cantidad * 100 / mayor) if mayor else 0}
               for estado, cantidad in por_estado.most_common()]

    entregas = OrdenCompraHistorial.objects.filter(
        orden_compra__cliente=cliente, estado_nuevo__codigo="entregada"
    ).select_related("orden_compra__cotizacion")
    a_tiempo = total_entregas = 0
    for h in entregas:
        comprometida = h.orden_compra.cotizacion.fecha_entrega
        total_entregas += 1
        a_tiempo += int(bool(comprometida) and h.fecha_hora.date() <= comprometida)

    facturado = pagado + pendiente
    return {
        "comprado_uf": comprado,
        "pagado_uf": pagado,
        "pendiente_uf": pendiente,
        "pagado_ancho": round(pagado * 100 / facturado) if facturado else 0,
        "pedidos": ordenes.count(),
        "pedidos_por_estado": pedidos,
        "entregas": total_entregas,
        "entregas_a_tiempo_pct": _pct(a_tiempo, total_entregas),
    }
