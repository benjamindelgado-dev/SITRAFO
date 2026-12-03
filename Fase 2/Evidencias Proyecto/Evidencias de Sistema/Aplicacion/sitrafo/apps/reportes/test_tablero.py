"""
Pruebas de los tableros de indicadores: el del administrador (API que consume
la aplicacion de escritorio) y el resumen del cliente en el portal web.
"""
from decimal import Decimal

import pytest
from django.core.management import call_command

from apps.calidad.test_flujo import planta  # noqa: F401
from apps.clientes.models import Cliente
from apps.comercial.test_flujo import _cotizar, flujo  # noqa: F401
from apps.inventario.models import CategoriaMaterial, Material
from apps.pagos.models import DocumentoCobro
from apps.reportes.tablero import resumen_cliente
from apps.reportes.tests import _api
from apps.seguridad import matriz
from apps.seguridad.models import Usuario

URL = "/api/v1/reportes/tablero/"


def _aceptar(flujo):  # noqa: F811
    cotizacion = _cotizar(flujo)
    flujo["interno"].post(f"/api/v1/cotizaciones/{cotizacion['id_cotizacion']}/emitir/")
    flujo["externo"].post(f"/api/v1/cotizaciones/{cotizacion['id_cotizacion']}/aceptar/")
    return cotizacion


@pytest.mark.django_db
def test_tablero_sin_datos_no_inventa_porcentajes():
    call_command("cargar_roles", verbosity=0)
    datos = _api(matriz.COMERCIAL).get(URL)
    assert datos.status_code == 200, datos.data
    indicadores = datos.data["indicadores"]
    assert indicadores["vendido_uf"] == "0.00"
    # Sin cotizaciones ni entregas no hay porcentaje que mostrar
    assert indicadores["conversion_pct"] is None
    assert indicadores["cumplimiento_plazos_pct"] is None
    assert [e["cantidad"] for e in datos.data["embudo"]] == [0, 0, 0]


def test_tablero_refleja_el_flujo_comercial(flujo):  # noqa: F811
    _aceptar(flujo)
    anticipo = DocumentoCobro.objects.get(tipo=DocumentoCobro.Tipo.ANTICIPO)

    datos = flujo["interno"].get(URL).data
    assert [e["cantidad"] for e in datos["embudo"]] == [1, 1, 1]
    assert datos["indicadores"]["conversion_pct"] == "100.0"
    assert Decimal(datos["indicadores"]["vendido_uf"]) > 0
    assert len(datos["ventas_por_mes"]) == 1
    # El anticipo emitido y no pagado queda por cobrar
    assert Decimal(datos["indicadores"]["por_cobrar_uf"]) == \
        anticipo.monto_uf.quantize(Decimal("0.01"))


@pytest.mark.django_db
def test_tablero_lista_materiales_bajo_minimo():
    call_command("cargar_roles", verbosity=0)
    categoria = CategoriaMaterial.objects.create(nombre="Aislantes")
    Material.objects.create(categoria=categoria, codigo="AC-01", nombre="Aceite dielectrico",
                            unidad_medida="l", stock_minimo=Decimal("10"))
    datos = _api(matriz.BODEGA).get(URL).data
    assert datos["indicadores"]["materiales_bajo_minimo"] == 1
    critico = datos["materiales_bajo_minimo"][0]
    assert critico["codigo"] == "AC-01"
    # Sugerido = 2 x minimo - stock actual (mismo criterio de la API de materiales)
    assert critico["stock"] == "0.00" and critico["sugerido"] == "20.00"


def test_tablero_segun_rol_y_validacion_de_fechas(planta):  # noqa: F811
    # Una OT recien generada, sin horas ni consumos, aun no tiene costo real
    planta["ot"].costo_real_uf = None
    planta["ot"].save(update_fields=["costo_real_uf"])
    call_command("cargar_roles", verbosity=0)
    assert _api(matriz.OPERARIO).get(URL).status_code == 403
    calidad = _api(matriz.CALIDAD)
    datos = calidad.get(URL)
    assert datos.status_code == 200, datos.data
    assert datos.data["indicadores"]["costo_real_uf"] == "0.00"
    assert calidad.get("/api/v1/reportes/costos/").status_code == 200
    assert calidad.get(URL + "?desde=2026-12-01&hasta=2026-01-01").status_code == 400
    assert calidad.get(URL + "?desde=ayer").status_code == 400


# ---------------------------------------------------------------------------
# Dashboard del cliente en el portal web
# ---------------------------------------------------------------------------
def test_resumen_del_cliente_en_el_portal(flujo, client):  # noqa: F811
    _aceptar(flujo)
    anticipo = DocumentoCobro.objects.get(tipo=DocumentoCobro.Tipo.ANTICIPO)
    cuenta = Usuario.objects.get(username="maipo")

    resumen = resumen_cliente(cuenta.cliente)
    assert resumen["pedidos"] == 1
    assert resumen["pagado_uf"] == 0 and resumen["pagado_ancho"] == 0
    assert resumen["pendiente_uf"] == anticipo.monto_uf

    client.force_login(cuenta)
    pagina = client.get("/").content.decode()
    assert "Mi resumen" in pagina and "Por pagar" in pagina
    # Los graficos son SVG sin estilos en linea (CSP)
    assert "<svg" in pagina and 'style="' not in pagina.split("Mi resumen")[1]


def test_resumen_no_muestra_documentos_de_otro_cliente(flujo, client,  # noqa: F811
                                                        django_user_model):
    _aceptar(flujo)
    otro = Cliente.objects.create(rut="77777777-7", razon_social="Otra Empresa Ltda",
                                  tipo_persona="juridica")
    cuenta = django_user_model.objects.create_user("otra", "o@o.cl", "ClaveSegura2026",
                                                   cliente=otro)
    resumen = resumen_cliente(otro)
    assert resumen["pedidos"] == 0 and resumen["pendiente_uf"] == 0

    client.force_login(cuenta)
    # Sin pedidos propios no se muestra el tablero
    assert "Mi resumen" not in client.get("/").content.decode()
