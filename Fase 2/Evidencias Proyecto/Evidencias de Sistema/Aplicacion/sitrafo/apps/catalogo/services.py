"""
Servicios del catalogo: alta y edicion de modelos y versionado de precios.

- RN-17: el precio base no se sobrescribe; cada cambio cierra la vigencia
  anterior y abre una nueva, de modo que las cotizaciones historicas siguen
  explicandose con el precio que regia entonces. Un cambio el mismo dia en
  que se fijo el precio se trata como correccion de ese registro.
- Los parametros tecnicos del modelo definen el formulario que el cliente
  completa al solicitar un presupuesto.
"""
import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.seguridad.models import Auditoria

from .models import ModeloParametro, ModeloProducto, ParametroTecnico, PrecioBaseModelo


class ErrorCatalogo(Exception):
    """Regla de negocio que impide guardar el modelo."""


def _auditar(usuario, modelo, accion, anterior, nuevo):
    Auditoria.objects.create(
        usuario=usuario, entidad="modelo_producto", id_registro=str(modelo.pk),
        accion=accion, valor_anterior=anterior, valor_nuevo=nuevo,
        origen=Auditoria.Origen.ESCRITORIO,
    )


def valores_para_familia(parametro: ParametroTecnico, familia) -> list[str]:
    """Valores vigentes de una lista que sirven para la familia indicada."""
    return [v.valor for v in parametro.valores.filter(activo=True).prefetch_related("familias")
            if v.admite_familia(familia)]


def error_de_familia(parametro: ParametroTecnico, texto: str, familia) -> str | None:
    """
    Un valor de lista restringido a ciertas familias no puede usarse en otra:
    un monofasico no lleva grupo de conexion Dyn11 (observacion de la comision,
    presentacion final).
    """
    if familia is None or parametro.tipo_dato != ParametroTecnico.TipoDato.LISTA:
        return None
    valor = parametro.valores.filter(valor=texto).prefetch_related("familias").first()
    if valor is None or valor.admite_familia(familia):
        return None
    validos = valores_para_familia(parametro, familia)
    detalle = (f"Valores validos: {', '.join(validos)}." if validos
               else "No hay valores definidos para esa familia.")
    return f"{texto} no corresponde a la familia {familia.nombre}. {detalle}"


def validar_valor(parametro: ParametroTecnico, valor: str, familia=None) -> str:
    """
    El valor por defecto debe ser coherente con el tipo del parametro y, si es
    de una lista, con la familia del modelo.
    """
    valor = (valor or "").strip()
    if not valor:
        return ""
    if parametro.tipo_dato == ParametroTecnico.TipoDato.NUMERICO:
        try:
            Decimal(valor.replace(",", "."))
        except ArithmeticError:
            raise ErrorCatalogo(f"{parametro.nombre}: el valor debe ser numerico.") from None
    if parametro.tipo_dato == ParametroTecnico.TipoDato.LISTA:
        permitidos = list(parametro.valores.filter(activo=True).values_list("valor", flat=True))
        if valor not in permitidos:
            raise ErrorCatalogo(
                f"{parametro.nombre}: el valor debe ser uno de {', '.join(permitidos)}."
            )
        error = error_de_familia(parametro, valor, familia)
        if error:
            raise ErrorCatalogo(f"{parametro.nombre}: {error}")
    return valor


def verificar_familia_del_modelo(modelo: ModeloProducto):
    """Los valores por defecto del modelo deben servir para su familia."""
    for asignado in modelo.parametros_asignados.select_related("parametro"):
        if asignado.valor_defecto:
            error = error_de_familia(asignado.parametro, asignado.valor_defecto.strip(),
                                     modelo.familia)
            if error:
                raise ErrorCatalogo(f"{asignado.parametro.nombre}: {error}")


def _guardar_parametros(modelo: ModeloProducto, parametros: list[dict]):
    vistos = set()
    for item in parametros:
        parametro = ParametroTecnico.objects.get(pk=item["parametro"])
        if parametro.pk in vistos:
            raise ErrorCatalogo(f"El parametro {parametro.nombre} esta repetido.")
        vistos.add(parametro.pk)
        ModeloParametro.objects.update_or_create(
            modelo=modelo, parametro=parametro,
            defaults={"valor_defecto": validar_valor(parametro, item.get("valor_defecto"),
                                                     modelo.familia),
                      "obligatorio": bool(item.get("obligatorio", parametro.obligatorio))},
        )
    modelo.parametros_asignados.exclude(parametro_id__in=vistos).delete()


@transaction.atomic
def fijar_precio(modelo: ModeloProducto, monto: Decimal, usuario) -> PrecioBaseModelo:
    """Versiona el precio base (RN-17)."""
    monto = Decimal(str(monto))
    if monto < 0:
        raise ErrorCatalogo("El precio no puede ser negativo.")
    hoy = timezone.localdate()
    vigente = modelo.precios.filter(vigente_hasta__isnull=True).first()
    if vigente and vigente.monto_uf == monto:
        return vigente

    anterior = str(vigente.monto_uf) if vigente else None
    if vigente and vigente.vigente_desde >= hoy:
        # Correccion el mismo dia: no hay periodo que preservar
        vigente.monto_uf = monto
        vigente.usuario = usuario
        vigente.save(update_fields=["monto_uf", "usuario"])
        precio = vigente
    else:
        if vigente:
            vigente.vigente_hasta = hoy - datetime.timedelta(days=1)
            vigente.save(update_fields=["vigente_hasta"])
        precio = PrecioBaseModelo.objects.create(
            modelo=modelo, monto_uf=monto, vigente_desde=hoy, usuario=usuario
        )
    _auditar(usuario, modelo, Auditoria.Accion.MODIFICACION,
             {"precio_base_uf": anterior}, {"precio_base_uf": str(monto)})
    return precio


@transaction.atomic
def guardar_modelo(datos: dict, usuario, modelo: ModeloProducto | None = None
                   ) -> ModeloProducto:
    """Crea o actualiza un modelo con sus parametros y, si viene, su precio."""
    parametros = datos.pop("parametros", None)
    precio = datos.pop("precio_base_uf", None)

    if modelo is None:
        modelo = ModeloProducto.objects.create(**datos)
        _auditar(usuario, modelo, Auditoria.Accion.CREACION, None,
                 {"codigo": modelo.codigo, "nombre": modelo.nombre})
    else:
        anterior = {campo: str(getattr(modelo, campo)) for campo in datos}
        for campo, valor in datos.items():
            setattr(modelo, campo, valor)
        modelo.save()
        cambios = {c: str(v) for c, v in datos.items() if anterior[c] != str(v)}
        if cambios:
            _auditar(usuario, modelo, Auditoria.Accion.MODIFICACION,
                     {c: anterior[c] for c in cambios}, cambios)

    if parametros is not None:
        _guardar_parametros(modelo, parametros)
    # Cubre tambien el cambio de familia de un modelo que ya tenia valores
    verificar_familia_del_modelo(modelo)
    if precio is not None:
        fijar_precio(modelo, precio, usuario)
    return modelo


# ----------------------------------------------------------------------
# Receta del modelo: lista de materiales y tareas estandar (RF-CAT-04, 05)
# ----------------------------------------------------------------------
MAXIMO_HORAS_TAREA = Decimal("200")


@transaction.atomic
def guardar_receta(modelo: ModeloProducto, usuario, *, materiales: list[dict],
                   tareas: list[dict]) -> ModeloProducto:
    """
    Reemplaza la lista de materiales y las tareas estandar del modelo.

    Es la base del costeo de cotizaciones (RF-COM-04) y de las tareas que se
    copian a cada orden de trabajo (CU-OT-01). Las ordenes ya generadas no
    cambian: conservan la copia que se hizo al crearlas.
    """
    from apps.inventario.models import Material

    from .models import BomModelo, TareaEstandarModelo

    vistos = set()
    for item in materiales:
        material = Material.objects.filter(pk=item["material"], activo=True).first()
        if material is None:
            raise ErrorCatalogo("Uno de los materiales no existe o esta inactivo.")
        if material.pk in vistos:
            raise ErrorCatalogo(f"{material.nombre} esta repetido en la lista de materiales.")
        vistos.add(material.pk)
        if Decimal(str(item["cantidad"])) <= 0:
            raise ErrorCatalogo(f"La cantidad de {material.nombre} debe ser mayor que cero.")
    nombres = [str(t.get("nombre", "")).strip() for t in tareas]
    if any(not n for n in nombres):
        raise ErrorCatalogo("Todas las tareas deben tener nombre.")
    for t in tareas:
        horas = Decimal(str(t["horas_estimadas"]))
        if horas <= 0 or horas > MAXIMO_HORAS_TAREA:
            raise ErrorCatalogo(f"«{t['nombre']}»: las horas deben estar entre 0 y "
                                f"{MAXIMO_HORAS_TAREA}.")

    anterior = {"materiales": modelo.materiales.count(),
                "tareas": modelo.tareas_estandar.count()}
    modelo.materiales.all().delete()
    modelo.tareas_estandar.all().delete()
    for item in materiales:
        BomModelo.objects.create(modelo=modelo, material_id=item["material"],
                                 cantidad=Decimal(str(item["cantidad"])),
                                 observacion=str(item.get("observacion", ""))[:200])
    for secuencia, t in enumerate(tareas, start=1):
        TareaEstandarModelo.objects.create(modelo=modelo, nombre=t["nombre"].strip()[:120],
                                           secuencia=secuencia,
                                           horas_estimadas=Decimal(str(t["horas_estimadas"])),
                                           empleado_sugerido_id=t.get("empleado_sugerido") or None)
    _auditar(usuario, modelo, Auditoria.Accion.MODIFICACION, anterior,
             {"materiales": len(materiales), "tareas": len(tareas)})
    return modelo
