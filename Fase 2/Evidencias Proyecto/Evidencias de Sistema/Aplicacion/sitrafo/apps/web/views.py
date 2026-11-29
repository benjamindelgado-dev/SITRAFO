"""
Vistas de la aplicacion web orientada al cliente.

Todas las consultas se restringen al cliente de la cuenta autenticada
(RN-16). El filtro se aplica aqui, en la capa de vista y servicio, y nunca
en la plantilla.
"""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_POST, require_safe
from django.views.generic import FormView

from apps.api_publica.codigos import codigo_seguimiento
from apps.catalogo.models import ModeloProducto
from apps.comercial import services as comercial_services
from apps.comercial.models import (
    Cotizacion,
    CotizacionHistorial,
    EstadoDocumento,
    OrdenCompra,
    SolicitudEspecificacion,
    SolicitudHistorial,
    SolicitudPresupuesto,
)
from apps.configuracion.models import AvisoSitio, ParametroSistema
from apps.configuracion.services import notificaciones
from apps.pagos.models import DocumentoCobro, TransaccionPago
from apps.pagos.services import cobros
from apps.produccion.models import OrdenTrabajo
from apps.reportes.tablero import resumen_cliente

from .forms import (
    CambiarClaveForm,
    DireccionForm,
    EmpresaForm,
    LoginForm,
    NuevaClaveForm,
    RecuperarClaveForm,
    RegistroClienteForm,
    SolicitudPresupuestoForm,
)

# Estados de trabajo interno: el cliente no ve estas cotizaciones
ESTADOS_INTERNOS_COTIZACION = ("borrador", "en_aprobacion")


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _cliente_de(request):
    """Cliente asociado a la cuenta autenticada."""
    return request.user.cliente


def _contexto_base(request):
    return {
        "avisos": AvisoSitio.vigentes(),
        "pago_habilitado": ParametroSistema.obtener(
            "web.pago_en_linea_habilitado", True
        ),
    }


# ---------------------------------------------------------------------------
# Acceso
# ---------------------------------------------------------------------------
class LoginClienteView(LoginView):
    template_name = "web/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(_contexto_base(self.request))
        contexto["autorregistro"] = ParametroSistema.obtener(
            "web.autorregistro_habilitado", True
        )
        return contexto


class LogoutClienteView(LogoutView):
    next_page = reverse_lazy("web:login")


class RegistroView(FormView):
    """Autorregistro de cliente (RF-CLI-06)."""

    template_name = "web/registro.html"
    form_class = RegistroClienteForm
    success_url = reverse_lazy("web:inicio")

    def dispatch(self, request, *args, **kwargs):
        if not ParametroSistema.obtener("web.autorregistro_habilitado", True):
            messages.warning(
                request,
                "El registro en linea se encuentra deshabilitado. "
                "Contacte al area comercial.",
            )
            return redirect("web:login")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        usuario = form.guardar()
        login(self.request, usuario)
        messages.success(
            self.request,
            f"Cuenta creada correctamente. Bienvenido, {usuario.username}.",
        )
        return super().form_valid(form)


# ---------------------------------------------------------------------------
# Inicio
# ---------------------------------------------------------------------------
@require_safe
@login_required
def inicio(request):
    cliente = _cliente_de(request)
    contexto = _contexto_base(request)

    if cliente is None:
        contexto["sin_cliente"] = True
        return render(request, "web/inicio.html", contexto)

    contexto.update(
        {
            "cliente": cliente,
            "solicitudes_abiertas": SolicitudPresupuesto.objects.filter(
                cliente=cliente, estado__es_final=False
            ).count(),
            "cotizaciones_por_responder": Cotizacion.objects.filter(
                cliente=cliente, estado__codigo="emitida"
            ).count(),
            "ordenes_activas": OrdenCompra.objects.filter(
                cliente=cliente, estado__es_final=False
            ).count(),
            "en_fabricacion": OrdenTrabajo.objects.filter(
                orden_compra__cliente=cliente, estado__es_final=False
            ).count(),
            "terminados": OrdenTrabajo.objects.filter(
                orden_compra__cliente=cliente, estado__es_final=True
            ).count(),
            "ultimas_cotizaciones": Cotizacion.objects.filter(cliente=cliente)
            .select_related("estado")
            .order_by("-creado_en")[:5],
            # Dashboard del cliente: compras, pagos y pedidos por estado
            "resumen": resumen_cliente(cliente),
        }
    )
    return render(request, "web/inicio.html", contexto)


# ---------------------------------------------------------------------------
# Catalogo
# ---------------------------------------------------------------------------
@require_safe
@login_required
def catalogo(request):
    """Solo modelos publicados desde la aplicacion de escritorio (RF-ADM-06)."""
    modelos = (
        ModeloProducto.objects.filter(publicado=True, activo=True)
        .select_related("familia")
        .prefetch_related("precios")
    )

    busqueda = request.GET.get("q", "").strip()
    if busqueda:
        modelos = modelos.filter(nombre__icontains=busqueda)

    familia = request.GET.get("familia")
    if familia:
        modelos = modelos.filter(familia_id=familia)

    from apps.catalogo.models import FamiliaProducto, ParametroTecnico

    # Filtros por especificacion (RF-CAT-08): cada parametro de lista usado en
    # modelos publicados (potencia, tension, refrigeracion...) es un filtro
    filtros = []
    for parametro in (ParametroTecnico.objects
                      .filter(tipo_dato="lista",
                              modelos_asignados__modelo__publicado=True)
                      .distinct().order_by("nombre")):
        valores = sorted(set(parametro.modelos_asignados.filter(modelo__publicado=True)
                             .exclude(valor_defecto="")
                             .values_list("valor_defecto", flat=True)))
        if not valores:
            continue
        elegido = request.GET.get(f"p_{parametro.codigo}", "")
        if elegido:
            modelos = modelos.filter(parametros_asignados__parametro=parametro,
                                     parametros_asignados__valor_defecto=elegido)
        filtros.append({"codigo": parametro.codigo, "nombre": parametro.nombre,
                        "unidad": parametro.unidad, "valores": valores, "elegido": elegido})

    contexto = _contexto_base(request)
    contexto.update(
        {
            "modelos": modelos,
            "familias": FamiliaProducto.objects.filter(activo=True),
            "busqueda": busqueda,
            "familia_seleccionada": familia,
            "filtros": filtros,
        }
    )
    return render(request, "web/catalogo.html", contexto)


@require_safe
@login_required
def ficha_modelo(request, pk):
    modelo = get_object_or_404(
        ModeloProducto.objects.select_related("familia").prefetch_related(
            "parametros_asignados__parametro", "precios"
        ),
        pk=pk,
        publicado=True,
        activo=True,
    )
    contexto = _contexto_base(request)
    contexto["modelo"] = modelo
    # El estimador de la ficha consume la API publica del cotizador
    contexto["clave_api"] = settings.API_PUBLICA_CLAVE_CLIENTES
    return render(request, "web/ficha_modelo.html", contexto)


# ---------------------------------------------------------------------------
# Solicitudes de presupuesto
# ---------------------------------------------------------------------------
@login_required
def solicitar_presupuesto(request):
    """CU-COM-01. El cliente lo asigna el sistema, nunca el formulario."""
    cliente = _cliente_de(request)
    if cliente is None:
        messages.error(request, "Su cuenta no tiene un cliente asociado.")
        return redirect("web:inicio")

    inicial = {}
    modelo_id = request.GET.get("modelo")
    if modelo_id:
        inicial["modelo"] = modelo_id
    # Cantidad que viene del estimador de precio (API del cotizador)
    cantidad = request.GET.get("cantidad", "")
    if cantidad.isdigit() and int(cantidad) > 0:
        inicial["cantidad"] = int(cantidad)

    form = SolicitudPresupuestoForm(
        request.POST or None, cliente=cliente, initial=inicial
    )

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            solicitud = form.save(commit=False)
            solicitud.cliente = cliente
            solicitud.numero = SolicitudPresupuesto.generar_numero()
            solicitud.estado = EstadoDocumento.objects.get(
                tipo_documento="solicitud", codigo="recibida"
            )
            solicitud.save()

            for parametro, valor in form.especificaciones_ingresadas():
                SolicitudEspecificacion.objects.create(
                    solicitud=solicitud, parametro=parametro, valor=valor
                )

            SolicitudHistorial.objects.create(
                solicitud=solicitud,
                estado_nuevo=solicitud.estado,
                usuario=request.user,
                observacion="Solicitud recibida desde la aplicacion web.",
            )
            transaction.on_commit(
                lambda: notificaciones.notificar_solicitud_recibida(solicitud)
            )
            transaction.on_commit(
                lambda: notificaciones.avisar_solicitud_nueva(solicitud)
            )

        messages.success(
            request,
            f"Solicitud {solicitud.numero} enviada. El area comercial la "
            "revisara y le hara llegar una cotizacion.",
        )
        return redirect("web:mis_solicitudes")

    contexto = _contexto_base(request)
    contexto["form"] = form
    return render(request, "web/solicitar.html", contexto)


@require_safe
@login_required
def mis_solicitudes(request):
    cliente = _cliente_de(request)
    solicitudes = (
        SolicitudPresupuesto.objects.filter(cliente=cliente)
        .select_related("estado", "modelo")
        .prefetch_related("especificaciones__parametro")
        .order_by("-creado_en")
    )
    contexto = _contexto_base(request)
    contexto["solicitudes"] = solicitudes
    return render(request, "web/mis_solicitudes.html", contexto)


# ---------------------------------------------------------------------------
# Cotizaciones
# ---------------------------------------------------------------------------
@require_safe
@login_required
def mis_cotizaciones(request):
    cliente = _cliente_de(request)
    cotizaciones = (
        # Borradores y cotizaciones en aprobacion son internos: el cliente no los ve
        Cotizacion.objects.filter(cliente=cliente)
        .exclude(estado__codigo__in=ESTADOS_INTERNOS_COTIZACION)
        .select_related("estado")
        .prefetch_related("lineas__modelo")
        .order_by("-creado_en")
    )
    contexto = _contexto_base(request)
    contexto["cotizaciones"] = cotizaciones
    return render(request, "web/mis_cotizaciones.html", contexto)


@require_safe
@login_required
def detalle_cotizacion(request, pk):
    cliente = _cliente_de(request)
    cotizacion = get_object_or_404(
        Cotizacion.objects.exclude(estado__codigo__in=ESTADOS_INTERNOS_COTIZACION)
        .select_related("estado", "solicitud")
        .prefetch_related("lineas__modelo", "historial__estado_nuevo",
                          "historial__estado_anterior"),
        pk=pk,
        cliente=cliente,
    )
    contexto = _contexto_base(request)
    contexto["cotizacion"] = cotizacion
    contexto["historial"] = historial_para_cliente(cotizacion)
    return render(request, "web/detalle_cotizacion.html", contexto)


def historial_para_cliente(cotizacion) -> list[dict]:
    """
    Historial de la cotizacion tal como lo ve el cliente.

    Los pasos internos (borrador, aprobacion por descuento) y sus notas son del
    area comercial: el cliente ve la cotizacion desde que se le emite.
    """
    pasos = []
    for h in cotizacion.historial.all():
        if h.estado_nuevo.codigo in ESTADOS_INTERNOS_COTIZACION:
            continue
        anterior_visible = (h.estado_anterior is not None and
                            h.estado_anterior.codigo not in ESTADOS_INTERNOS_COTIZACION)
        pasos.append({
            "anterior": h.estado_anterior.nombre if anterior_visible else "",
            "estado": h.estado_nuevo.nombre,
            "observacion": h.observacion if anterior_visible else "",
            "fecha_hora": h.fecha_hora,
        })
    return pasos


def _cambiar_estado_cotizacion(cotizacion, codigo, usuario, observacion=""):
    anterior = cotizacion.estado
    cotizacion.estado = EstadoDocumento.objects.get(
        tipo_documento="cotizacion", codigo=codigo
    )
    cotizacion.save(update_fields=["estado"])
    CotizacionHistorial.objects.create(
        cotizacion=cotizacion,
        estado_anterior=anterior,
        estado_nuevo=cotizacion.estado,
        usuario=usuario,
        observacion=observacion,
    )


@login_required
def aceptar_cotizacion(request, pk):
    """
    CU-COM-08. La vigencia se verifica al confirmar y no solo al desplegar:
    una cotizacion puede vencer entre ambos momentos.
    """
    if request.method != "POST":
        return redirect("web:detalle_cotizacion", pk=pk)

    cliente = _cliente_de(request)
    cotizacion = get_object_or_404(Cotizacion, pk=pk, cliente=cliente)

    if cotizacion.estado.codigo != "emitida":
        messages.error(request, "Esta cotizacion ya no admite respuesta.")
        return redirect("web:detalle_cotizacion", pk=pk)

    if not cotizacion.esta_vigente:
        _cambiar_estado_cotizacion(
            cotizacion, "vencida", request.user,
            "Vencida al intentar aceptarla desde la web.",
        )
        messages.error(
            request,
            f"La cotizacion vencio el {cotizacion.vence_el:%d-%m-%Y}. "
            "Solicite una nueva.",
        )
        return redirect("web:detalle_cotizacion", pk=pk)

    orden = comercial_services.aceptar_cotizacion(cotizacion, request.user)
    messages.success(
        request,
        f"Cotizacion {cotizacion.numero} aceptada. Se genero la orden de compra "
        f"{orden.numero}: puede pagar el anticipo en Pedidos.",
    )
    return redirect("web:detalle_cotizacion", pk=pk)


@login_required
def rechazar_cotizacion(request, pk):
    if request.method != "POST":
        return redirect("web:detalle_cotizacion", pk=pk)

    cliente = _cliente_de(request)
    cotizacion = get_object_or_404(Cotizacion, pk=pk, cliente=cliente)

    if cotizacion.estado.codigo != "emitida":
        messages.error(request, "Esta cotizacion ya no admite respuesta.")
        return redirect("web:detalle_cotizacion", pk=pk)

    motivo = request.POST.get("motivo", "").strip()
    if not motivo:
        messages.error(request, "Debe indicar el motivo del rechazo.")
        return redirect("web:detalle_cotizacion", pk=pk)

    _cambiar_estado_cotizacion(cotizacion, "rechazada", request.user, motivo)
    messages.info(request, f"Cotizacion {cotizacion.numero} rechazada.")
    return redirect("web:detalle_cotizacion", pk=pk)


# ---------------------------------------------------------------------------
# Pedidos y seguimiento
# ---------------------------------------------------------------------------
@require_safe
@login_required
def mis_pedidos(request):
    cliente = _cliente_de(request)
    ordenes = (
        OrdenCompra.objects.filter(cliente=cliente)
        .select_related("estado", "cotizacion")
        .prefetch_related("ordenes_trabajo__estado", "documentos_cobro")
        .order_by("-creado_en")
    )
    # Codigo para consultar el pedido en la API publica de seguimiento
    ordenes = list(ordenes)
    for orden in ordenes:
        orden.codigo_seguimiento = codigo_seguimiento(orden)
    contexto = _contexto_base(request)
    contexto["ordenes"] = ordenes
    contexto["seccion"] = "pedidos"
    return render(request, "web/mis_pedidos.html", contexto)


@require_safe
def seguimiento_publico(request):
    """
    Consulta de un pedido con su numero y codigo, sin iniciar sesion.

    La pagina consume la API publica de seguimiento desde el navegador con la
    clave de API del portal web.
    """
    contexto = _contexto_base(request)
    contexto.update({
        "numero": request.GET.get("numero", "").strip(),
        "codigo": request.GET.get("codigo", "").strip(),
        "clave_api": settings.API_PUBLICA_CLAVE_PORTAL,
    })
    return render(request, "web/seguimiento_publico.html", contexto)


@require_safe
@login_required
def seguimiento(request, pk):
    """Avance de fabricacion visible para el cliente (RF-OT-09)."""
    cliente = _cliente_de(request)
    orden_trabajo = get_object_or_404(
        OrdenTrabajo.objects.select_related("estado", "modelo", "orden_compra")
        .prefetch_related("tareas", "historial__estado_nuevo"),
        pk=pk,
        orden_compra__cliente=cliente,
    )
    contexto = _contexto_base(request)
    contexto["ot"] = orden_trabajo
    return render(request, "web/seguimiento.html", contexto)


@require_safe
@login_required
def perfil(request):
    cliente = _cliente_de(request)
    contexto = _contexto_base(request)
    contexto["cliente"] = cliente
    contexto["seccion"] = "perfil"
    return render(request, "web/perfil.html", contexto)


def _auditar_web(usuario, entidad, pk, anterior, nuevo):
    from apps.seguridad.models import Auditoria

    Auditoria.objects.create(
        usuario=usuario, entidad=entidad, id_registro=str(pk),
        accion=Auditoria.Accion.MODIFICACION, valor_anterior=anterior,
        valor_nuevo=nuevo, origen=Auditoria.Origen.WEB,
    )


@login_required
def perfil_empresa(request):
    """El cliente actualiza los datos de su empresa y el correo de su cuenta."""
    cliente = _cliente_de(request)
    if cliente is None:
        return redirect("web:perfil")
    campos = ["razon_social", "nombre_fantasia", "giro"]
    anterior = {c: getattr(cliente, c) for c in campos} | {"email": request.user.email}
    formulario = EmpresaForm(request.POST or None, instance=cliente, usuario=request.user)
    if request.method == "POST" and formulario.is_valid():
        with transaction.atomic():
            formulario.save()
            request.user.email = formulario.cleaned_data["email"]
            request.user.save(update_fields=["email"])
            nuevo = {c: getattr(cliente, c) for c in campos} | {"email": request.user.email}
            if nuevo != anterior:
                _auditar_web(request.user, "cliente", cliente.pk, anterior, nuevo)
        messages.success(request, "Datos actualizados.")
        return redirect("web:perfil")
    contexto = _contexto_base(request)
    contexto.update({"form": formulario, "seccion": "perfil",
                     "titulo": "Datos de la empresa",
                     "descripcion": f"RUT {cliente.rut}. El RUT y el tipo de persona no se "
                                    "modifican; si estan errados, contacte al area comercial."})
    return render(request, "web/perfil_formulario.html", contexto)


@login_required
def perfil_clave(request):
    """Cambio de contrasena: exige la actual y mantiene la sesion abierta."""
    from django.contrib.auth import update_session_auth_hash

    formulario = CambiarClaveForm(request.user, request.POST or None)
    if request.method == "POST" and formulario.is_valid():
        usuario = formulario.save()
        update_session_auth_hash(request, usuario)
        _auditar_web(usuario, "usuario", usuario.pk, {}, {"evento": "cambio de contrasena"})
        messages.success(request, "Contrasena actualizada.")
        return redirect("web:perfil")
    contexto = _contexto_base(request)
    contexto.update({"form": formulario, "seccion": "perfil", "titulo": "Cambiar contrasena",
                     "descripcion": "Ingrese su contrasena actual y la nueva dos veces. "
                                    "Debe tener al menos 10 caracteres."})
    return render(request, "web/perfil_formulario.html", contexto)


# ---------------------------------------------------------------------------
# Direcciones del cliente (RF-CLI-04)
# ---------------------------------------------------------------------------
def _direccion_del_cliente(request, pk):
    from apps.clientes.models import DireccionCliente

    return get_object_or_404(DireccionCliente, pk=pk, cliente=_cliente_de(request))


@login_required
def direccion_formulario(request, pk=None):
    """Agregar o editar una direccion propia; se geocodifica al guardar."""
    from apps.clientes.geocodificacion import geocodificar

    cliente = _cliente_de(request)
    if cliente is None:
        return redirect("web:perfil")
    direccion = _direccion_del_cliente(request, pk) if pk else None
    formulario = DireccionForm(request.POST or None, instance=direccion)
    if request.method == "POST" and formulario.is_valid():
        nueva = formulario.save(commit=False)
        nueva.cliente = cliente
        nueva.validada = False
        nueva.latitud = nueva.longitud = None
        nueva.save()
        geocodificar(nueva)   # si el servicio no responde, queda sin validar
        messages.success(request, "Direccion guardada.")
        return redirect("web:perfil")
    contexto = _contexto_base(request)
    contexto.update({"form": formulario, "direccion": direccion, "seccion": "perfil"})
    return render(request, "web/direccion_form.html", contexto)


@login_required
@require_POST
def direccion_eliminar(request, pk):
    from django.db.models import ProtectedError

    direccion = _direccion_del_cliente(request, pk)
    try:
        direccion.delete()
        messages.success(request, "Direccion eliminada.")
    except ProtectedError:
        messages.error(request, "Esta direccion esta asociada a una solicitud de presupuesto y "
                                "no puede eliminarse. Puede editarla o agregar una nueva.")
    return redirect("web:perfil")


# ---------------------------------------------------------------------------
# Pago en linea (CU-PAG-02)
# ---------------------------------------------------------------------------
def _documento_del_cliente(request, pk):
    """El documento solo es visible para el cliente dueno de la orden (RN-16)."""
    return get_object_or_404(
        DocumentoCobro.objects.select_related("orden_compra__estado"),
        pk=pk,
        orden_compra__cliente=_cliente_de(request),
    )


@require_safe
@login_required
def documento_cobro(request, pk):
    documento = _documento_del_cliente(request, pk)
    contexto = _contexto_base(request)
    contexto["seccion"] = "pedidos"
    contexto["documento"] = documento
    contexto["transacciones"] = documento.transacciones.all()

    try:
        cobros.validar_pagable(documento)
        contexto["puede_pagar"] = True
    except cobros.ErrorCobro as error:
        contexto["puede_pagar"] = False
        contexto["motivo_no_pagable"] = str(error)

    if contexto["puede_pagar"]:
        dolar = cobros.tipo_cambio_usd()
        if dolar is not None:
            contexto["dolar"] = dolar
            contexto["monto_usd"] = cobros.convertir_a_usd(documento.monto_clp, dolar.valor)
        else:
            contexto["puede_pagar"] = False
            contexto["motivo_no_pagable"] = (
                "No hay tipo de cambio disponible para calcular el cobro. Intente mas tarde."
            )

    return render(request, "web/documento_cobro.html", contexto)


@login_required
@require_POST
def pagar_documento(request, pk):
    """Crea la orden de pago en PayPal y redirige al cliente a aprobarla."""
    documento = _documento_del_cliente(request, pk)
    try:
        resultado = cobros.iniciar_pago(
            documento,
            url_retorno=request.build_absolute_uri(reverse("web:pago_retorno")),
            url_cancelacion=request.build_absolute_uri(reverse("web:pago_cancelado")),
        )
    except cobros.ErrorCobro as error:
        messages.error(request, str(error))
        return redirect("web:documento_cobro", pk=pk)

    if not resultado.exitoso:
        messages.error(request, resultado.mensaje)
        return redirect("web:documento_cobro", pk=pk)

    return redirect(resultado.url_aprobacion)


def _transaccion_de_retorno(request):
    """PayPal devuelve el identificador de su orden en el parametro token."""
    return get_object_or_404(
        TransaccionPago.objects.select_related("documento_cobro"),
        id_externo=request.GET.get("token", ""),
        documento_cobro__orden_compra__cliente=_cliente_de(request),
    )


@require_safe
@login_required
def pago_retorno(request):
    """El cliente aprobo el pago en PayPal: se captura y se concilia."""
    transaccion = _transaccion_de_retorno(request)
    resultado = cobros.confirmar_pago(transaccion, request.user)
    if resultado.exitoso:
        messages.success(request, resultado.mensaje)
    else:
        messages.error(request, resultado.mensaje)
    return redirect("web:documento_cobro", pk=transaccion.documento_cobro_id)


@require_safe
@login_required
def pago_cancelado(request):
    transaccion = _transaccion_de_retorno(request)
    cobros.cancelar_pago(transaccion)
    messages.info(request, "Pago cancelado. El documento sigue pendiente.")
    return redirect("web:documento_cobro", pk=transaccion.documento_cobro_id)



# ---------------------------------------------------------------------------
# Documentos PDF (RF-CAT-09, RF-COM-09, RF-CAL-05)
# ---------------------------------------------------------------------------
def _pdf(contenido: bytes, nombre: str) -> HttpResponse:
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
    return respuesta


@require_safe
@login_required
def ficha_pdf(request, pk):
    """Ficha tecnica descargable de un modelo publicado."""
    from apps.catalogo.pdf import ficha_pdf as generar

    modelo = get_object_or_404(
        ModeloProducto.objects.select_related("familia"), pk=pk, publicado=True, activo=True
    )
    return _pdf(generar(modelo), f"Ficha-{modelo.codigo}.pdf")


@require_safe
@login_required
def cotizacion_pdf(request, pk):
    """Cotizacion emitida del cliente en PDF (RN-16: solo las propias)."""
    from apps.comercial.pdf import cotizacion_pdf as generar

    cotizacion = get_object_or_404(
        Cotizacion.objects.exclude(estado__codigo__in=["borrador", "en_aprobacion"]),
        pk=pk, cliente=_cliente_de(request),
    )
    return _pdf(generar(cotizacion), f"{cotizacion.numero}.pdf")


@require_safe
@login_required
def informe_ensayos(request, pk):
    """Informe de ensayos de una orden de trabajo del cliente."""
    from apps.calidad.pdf import informe_ensayos_pdf

    orden_trabajo = get_object_or_404(
        OrdenTrabajo.objects.select_related("modelo", "orden_compra__cliente", "estado"),
        pk=pk, orden_compra__cliente=_cliente_de(request),
    )
    if not orden_trabajo.controles_calidad.exists():
        messages.info(request, "Esta orden aun no tiene ensayos registrados.")
        return redirect("web:seguimiento", pk=pk)
    return _pdf(informe_ensayos_pdf(orden_trabajo), f"Ensayos-{orden_trabajo.numero}.pdf")



# ---------------------------------------------------------------------------
# Privacidad y recuperacion de contrasena (RNF-17, RF-SEG-05)
# ---------------------------------------------------------------------------
@require_safe
def privacidad(request):
    return render(request, "web/privacidad.html", _contexto_base(request))


class RecuperarClaveView(PasswordResetView):
    template_name = "web/clave_recuperar.html"
    form_class = RecuperarClaveForm
    success_url = reverse_lazy("web:clave_enviada")


class ClaveEnviadaView(PasswordResetDoneView):
    template_name = "web/clave_enviada.html"


class NuevaClaveView(PasswordResetConfirmView):
    template_name = "web/clave_nueva.html"
    form_class = NuevaClaveForm
    success_url = reverse_lazy("web:clave_lista")


class ClaveListaView(PasswordResetCompleteView):
    template_name = "web/clave_lista.html"
