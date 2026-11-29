"""
Rutas de la API REST de SITRAFO.

Unico punto de acceso a los datos. La aplicacion de escritorio y la
aplicacion web consumen estos mismos endpoints (RNF-05).
"""
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import (
    TokenBlacklistView,
    TokenRefreshView,
    TokenVerifyView,
)

from apps.calidad.views import ControlCalidadViewSet, NoConformidadViewSet, ProtocoloViewSet
from apps.catalogo.views import (
    FamiliaProductoViewSet,
    ModeloProductoViewSet,
    ParametroTecnicoViewSet,
)
from apps.clientes.views import (
    ClienteViewSet,
    ComunaViewSet,
    ContactoClienteViewSet,
    DireccionClienteViewSet,
    RegionViewSet,
)
from apps.comercial.views import (
    CotizacionViewSet,
    EstadoDocumentoViewSet,
    OrdenCompraViewSet,
    SolicitudPresupuestoViewSet,
)
from apps.configuracion.views import (
    AvisoSitioViewSet,
    FeriadoViewSet,
    LogIntegracionViewSet,
    ParametroSistemaViewSet,
    pendientes,
)
from apps.inventario.views import (
    BodegaViewSet,
    CategoriaViewSet,
    MaterialViewSet,
    ProveedorViewSet,
)
from apps.produccion.views import EmpleadoViewSet, OrdenTrabajoViewSet, TareaViewSet
from apps.reportes.views import ReporteView, TableroView
from apps.seguridad.views import (
    AuditoriaViewSet,
    IngresoConControl,
    RolViewSet,
    UsuarioViewSet,
    yo,
)

router = DefaultRouter()

# Clientes
router.register("regiones", RegionViewSet, basename="region")
router.register("comunas", ComunaViewSet, basename="comuna")
router.register("clientes", ClienteViewSet, basename="cliente")
router.register("contactos", ContactoClienteViewSet, basename="contacto")
router.register("direcciones", DireccionClienteViewSet, basename="direccion")

# Catalogo
router.register("familias", FamiliaProductoViewSet, basename="familia")
router.register("modelos", ModeloProductoViewSet, basename="modelo")
router.register("parametros-tecnicos", ParametroTecnicoViewSet, basename="parametro")

# Comercial
router.register("estados", EstadoDocumentoViewSet, basename="estado")
router.register("solicitudes", SolicitudPresupuestoViewSet, basename="solicitud")
router.register("cotizaciones", CotizacionViewSet, basename="cotizacion")
router.register("ordenes-compra", OrdenCompraViewSet, basename="orden-compra")

# Produccion e inventario
router.register("ordenes-trabajo", OrdenTrabajoViewSet, basename="orden-trabajo")
router.register("tareas", TareaViewSet, basename="tarea")
router.register("empleados", EmpleadoViewSet, basename="empleado")
router.register("materiales", MaterialViewSet, basename="material")
router.register("bodegas", BodegaViewSet, basename="bodega")
router.register("categorias-material", CategoriaViewSet, basename="categoria-material")
router.register("proveedores", ProveedorViewSet, basename="proveedor")

# Calidad
router.register("protocolos", ProtocoloViewSet, basename="protocolo")
router.register("controles-calidad", ControlCalidadViewSet, basename="control-calidad")
router.register("no-conformidades", NoConformidadViewSet, basename="no-conformidad")

# Seguridad
router.register("usuarios", UsuarioViewSet, basename="usuario")
router.register("roles", RolViewSet, basename="rol")
router.register("auditoria", AuditoriaViewSet, basename="auditoria")

# Configuracion y canal web (solo usuarios internos)
router.register("parametros", ParametroSistemaViewSet, basename="parametro-sistema")
router.register("avisos", AvisoSitioViewSet, basename="aviso")
router.register("feriados", FeriadoViewSet, basename="feriado")
router.register("log-integraciones", LogIntegracionViewSet, basename="log-integracion")

urlpatterns = [
    path("auth/token/", IngresoConControl.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("auth/token/verify/", TokenVerifyView.as_view(), name="token_verify"),
    # Cierre de sesion: revoca el token de renovacion (RNF-04)
    path("auth/salir/", TokenBlacklistView.as_view(), name="token_blacklist"),
    path("auth/yo/", yo, name="yo"),
    path("pendientes/", pendientes, name="pendientes"),
    # El tablero va antes que la ruta generica de reportes
    path("reportes/tablero/", TableroView.as_view(), name="reporte-tablero"),
    path("reportes/<str:tipo>/", ReporteView.as_view(), name="reporte"),
    path("", include(router.urls)),
]
