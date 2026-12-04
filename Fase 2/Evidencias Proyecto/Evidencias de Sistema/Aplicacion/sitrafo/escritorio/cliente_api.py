"""
Cliente de la API REST de SITRAFO.

Unico punto de acceso a los datos desde la aplicacion de escritorio
(RNF-05). Ninguna otra parte de esta aplicacion debe hablar con la base de
datos ni construir peticiones HTTP por su cuenta.
"""
from __future__ import annotations

import requests


class ErrorAPI(Exception):
    """Error devuelto por la API, con su codigo y su mensaje."""

    def __init__(self, mensaje: str, codigo: int = 0, metodo: str = ""):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.codigo = codigo
        # Metodo HTTP de la peticion que fallo. Un 403 al leer (GET) significa
        # que el rol ya no ve la seccion; un 403 al ejecutar una accion es una
        # regla de negocio (por ejemplo, aprobar una cotizacion propia).
        self.metodo = metodo


class ClienteAPI:
    """Envoltorio de la API REST con autenticacion por token."""

    def __init__(self, url_base: str = "http://localhost:8000/api/v1"):
        self.url_base = url_base.rstrip("/")
        self.sesion = requests.Session()
        self.token: str | None = None
        self.refresh: str | None = None
        self.usuario: str | None = None
        self.identidad: dict = {}

    # -- Autenticacion ------------------------------------------------------
    def cambiar_servidor(self, url_base: str) -> None:
        self.cerrar_sesion()
        self.url_base = url_base.rstrip("/")

    def autenticar(self, username: str, password: str) -> None:
        try:
            respuesta = self.sesion.post(
                f"{self.url_base}/auth/token/",
                json={"username": username, "password": password},
                timeout=30,
            )
        except (requests.exceptions.InvalidURL, requests.exceptions.MissingSchema,
                requests.exceptions.InvalidSchema):
            raise ErrorAPI("La direccion del servidor no es valida. Revisela con "
                           "\"Cambiar servidor\".") from None
        except requests.exceptions.Timeout:
            raise ErrorAPI("El servidor tardo demasiado en responder. Intente de nuevo.") from None
        except requests.exceptions.RequestException:
            raise ErrorAPI("No se pudo conectar con el servidor. Revise su conexion a internet "
                           "y la direccion del servidor.") from None
        if respuesta.status_code == 401:
            raise ErrorAPI("Usuario o contrasena incorrectos.", 401)
        self._verificar(respuesta)

        datos = respuesta.json()
        self.token = datos["access"]
        self.refresh = datos.get("refresh")
        self.usuario = username
        self.sesion.headers["Authorization"] = f"Bearer {self.token}"

    def cargar_identidad(self) -> dict:
        """Roles y permisos efectivos del usuario (GET /auth/yo/)."""
        self.identidad = self.obtener("auth/yo/")
        return self.identidad

    def puede(self, permiso: str) -> bool:
        """
        Si el rol del usuario autoriza el permiso.

        Solo decide que se muestra en pantalla: la API vuelve a verificar
        cada operacion y rechaza lo no autorizado aunque la interfaz fallara.
        """
        if self.identidad.get("es_superusuario"):
            return True
        return permiso in self.identidad.get("permisos", [])

    @property
    def roles(self) -> list[str]:
        if self.identidad.get("es_superusuario"):
            return ["Superusuario"]
        return self.identidad.get("roles", [])

    def cerrar_sesion(self) -> None:
        """Revoca el token de renovacion en el servidor (RNF-04) y lo descarta."""
        if self.refresh:
            try:
                self.sesion.post(f"{self.url_base}/auth/salir/", json={"refresh": self.refresh},
                                 timeout=5)
            except requests.exceptions.RequestException:
                pass   # sin conexion: el token vence solo
        self.sesion.headers.pop("Authorization", None)
        self.token = None
        self.refresh = None
        self.usuario = None
        self.identidad = {}
        self.sesion.headers.pop("Authorization", None)

    def renovar_token(self) -> bool:
        """Renueva el token vencido. Devuelve si lo consiguio."""
        if not self.refresh:
            return False
        respuesta = self.sesion.post(
            f"{self.url_base}/auth/token/refresh/",
            json={"refresh": self.refresh},
            timeout=10,
        )
        if not respuesta.ok:
            return False
        self.token = respuesta.json()["access"]
        self.sesion.headers["Authorization"] = f"Bearer {self.token}"
        return True

    # -- Verbos -------------------------------------------------------------
    def descargar(self, ruta: str, params: dict | None = None) -> bytes:
        """GET que devuelve un archivo (PDF o Excel) en vez de JSON."""
        url = f"{self.url_base}/{ruta.lstrip('/')}"
        try:
            respuesta = self.sesion.get(url, params=params, timeout=60)
            if respuesta.status_code == 401 and self.renovar_token():
                respuesta = self.sesion.get(url, params=params, timeout=60)
        except requests.exceptions.RequestException as exc:
            raise ErrorAPI("No se pudo descargar el archivo desde el servidor.") from exc
        self._verificar(respuesta)
        return respuesta.content

    def obtener(self, ruta: str, params: dict | None = None):
        # Los listados del escritorio muestran todo en una tabla: se pide el
        # maximo por pagina para no perder filas cuando hay mas de 25
        params = {"page_size": 500, **(params or {})}
        return self._peticion("GET", ruta, params=params)

    def crear(self, ruta: str, datos: dict):
        return self._peticion("POST", ruta, json=datos)

    def actualizar(self, ruta: str, datos: dict):
        return self._peticion("PATCH", ruta, json=datos)

    def eliminar(self, ruta: str):
        return self._peticion("DELETE", ruta)

    def accion(self, ruta: str, datos: dict | None = None):
        return self._peticion("POST", ruta, json=datos or {})

    # -- Interno ------------------------------------------------------------
    def _peticion(self, metodo: str, ruta: str, reintentado: bool = False, **kwargs):
        url = f"{self.url_base}/{ruta.lstrip('/')}"
        try:
            respuesta = self.sesion.request(metodo, url, timeout=15, **kwargs)
        except requests.exceptions.ConnectionError as exc:
            raise ErrorAPI(
                "No se pudo conectar con el servidor. Verifique que el "
                "backend este en ejecucion."
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise ErrorAPI("El servidor no respondio a tiempo.") from exc

        # Token vencido: se renueva una vez y se reintenta
        if respuesta.status_code == 401 and not reintentado and self.renovar_token():
            return self._peticion(metodo, ruta, reintentado=True, **kwargs)

        try:
            self._verificar(respuesta)
        except ErrorAPI as error:
            error.metodo = metodo.upper()
            raise
        if respuesta.status_code == 204 or not respuesta.content:
            return None
        return respuesta.json()

    @staticmethod
    def _verificar(respuesta) -> None:
        if respuesta.ok:
            return

        try:
            cuerpo = respuesta.json()
        except ValueError:
            raise ErrorAPI(
                f"Error {respuesta.status_code} del servidor.",
                respuesta.status_code,
            ) from None

        if isinstance(cuerpo, dict):
            mensaje = cuerpo.get("detalle") or cuerpo.get("detail")
            if not mensaje:
                partes = []
                for campo, errores in cuerpo.items():
                    texto = errores if isinstance(errores, str) else ", ".join(map(str, errores))
                    partes.append(f"{campo}: {texto}")
                mensaje = " | ".join(partes)
        else:
            mensaje = str(cuerpo)

        raise ErrorAPI(mensaje or "Error desconocido.", respuesta.status_code)

    # -- Atajos por dominio -------------------------------------------------
    def pendientes(self):
        """Bandeja de pendientes del usuario segun su rol."""
        return self.obtener("pendientes/")

    def modelos(self, params=None):
        return self.obtener("modelos/", params)

    def modelo(self, id_modelo: int):
        return self.obtener(f"modelos/{id_modelo}/")

    def crear_modelo(self, datos: dict):
        return self.crear("modelos/", datos)

    def actualizar_modelo(self, id_modelo: int, datos: dict):
        return self.actualizar(f"modelos/{id_modelo}/", datos)

    def familias(self):
        respuesta = self.obtener("familias/", {"page_size": 200})
        return respuesta.get("results", respuesta)

    def crear_familia(self, nombre: str):
        return self.crear("familias/", {"nombre": nombre})

    def parametros_tecnicos(self):
        respuesta = self.obtener("parametros-tecnicos/", {"page_size": 200})
        return respuesta.get("results", respuesta) if isinstance(respuesta, dict) else respuesta

    def crear_parametro_tecnico(self, datos: dict):
        return self.crear("parametros-tecnicos/", datos)

    def actualizar_parametro_tecnico(self, id_parametro: int, datos: dict):
        return self.actualizar(f"parametros-tecnicos/{id_parametro}/", datos)

    def eliminar_parametro_tecnico(self, id_parametro: int):
        return self.eliminar(f"parametros-tecnicos/{id_parametro}/")

    def agregar_valor_parametro(self, id_parametro: int, valor: str):
        return self.accion(f"parametros-tecnicos/{id_parametro}/agregar_valor/",
                           {"valor": valor})

    def estado_valor_parametro(self, id_parametro: int, id_valor: int, activo: bool):
        return self.accion(f"parametros-tecnicos/{id_parametro}/estado_valor/",
                           {"id_valor": id_valor, "activo": activo})

    def familias_valor_parametro(self, id_parametro: int, id_valor: int, familias: list[int]):
        return self.accion(f"parametros-tecnicos/{id_parametro}/familias_valor/",
                           {"id_valor": id_valor, "familias": familias})

    def todas_las_familias(self):
        respuesta = self.obtener("familias/", {"page_size": 200, "todas": 1})
        return respuesta.get("results", respuesta) if isinstance(respuesta, dict) else respuesta

    def actualizar_familia(self, id_familia: int, datos: dict):
        return self.actualizar(f"familias/{id_familia}/", datos)

    def desactivar_familia(self, id_familia: int):
        return self.eliminar(f"familias/{id_familia}/")

    def reactivar_familia(self, id_familia: int):
        return self.accion(f"familias/{id_familia}/reactivar/")

    def receta(self, id_modelo: int):
        return self.obtener(f"modelos/{id_modelo}/receta/")

    def guardar_receta(self, id_modelo: int, materiales: list, tareas: list):
        return self.accion(f"modelos/{id_modelo}/guardar_receta/",
                           {"materiales": materiales, "tareas": tareas})

    def costeo_modelo(self, id_modelo: int):
        return self.obtener(f"modelos/{id_modelo}/costeo/")

    def agregar_tarea_ot(self, id_ot: int, nombre: str, horas: str, empleado=None):
        return self.accion(f"ordenes-trabajo/{id_ot}/agregar_tarea/",
                           {"nombre": nombre, "horas_estimadas": horas, "empleado": empleado})

    def quitar_tarea_ot(self, id_ot: int, id_tarea: int):
        return self.accion(f"ordenes-trabajo/{id_ot}/quitar_tarea/", {"tarea": id_tarea})

    def cargar_tareas_estandar(self, id_ot: int):
        return self.accion(f"ordenes-trabajo/{id_ot}/cargar_tareas_estandar/")

    def guardar_lineas(self, id_cotizacion: int, lineas: list):
        return self.accion(f"cotizaciones/{id_cotizacion}/lineas/", {"lineas": lineas})

    def nueva_version(self, id_cotizacion: int, motivo: str):
        return self.accion(f"cotizaciones/{id_cotizacion}/nueva_version/", {"motivo": motivo})

    def empleados_todos(self):
        return self.obtener("empleados/", {"todos": 1})

    def crear_empleado(self, datos: dict):
        return self.crear("empleados/", datos)

    def actualizar_empleado(self, id_empleado: int, datos: dict):
        return self.actualizar(f"empleados/{id_empleado}/", datos)

    def fijar_tarifa(self, id_empleado: int, valor: str, desde: str | None = None):
        datos = {"valor_hora_uf": valor}
        if desde:
            datos["vigente_desde"] = desde
        return self.accion(f"empleados/{id_empleado}/tarifa/", datos)

    def alternar_publicacion(self, id_modelo: int):
        return self.accion(f"modelos/{id_modelo}/publicar/")

    def clientes(self, params=None):
        return self.obtener("clientes/", params)

    def crear_cliente(self, datos: dict):
        return self.crear("clientes/", datos)

    def actualizar_cliente(self, id_cliente: int, datos: dict):
        return self.actualizar(f"clientes/{id_cliente}/", datos)

    def documentos_cliente(self, id_cliente: int):
        return self.obtener(f"clientes/{id_cliente}/documentos/")

    def cuentas_cliente(self, id_cliente: int):
        return self.obtener(f"clientes/{id_cliente}/cuentas/")

    def estado_cuenta_cliente(self, id_cliente: int, id_cuenta: int, suspender: bool):
        accion = "suspender_cuenta" if suspender else "reactivar_cuenta"
        return self.accion(f"clientes/{id_cliente}/{accion}/", {"cuenta": id_cuenta})

    def crear_contacto(self, datos: dict):
        return self.crear("contactos/", datos)

    def crear_direccion(self, datos: dict):
        return self.crear("direcciones/", datos)

    def actualizar_contacto(self, id_contacto: int, datos: dict):
        return self.actualizar(f"contactos/{id_contacto}/", datos)

    def eliminar_contacto(self, id_contacto: int):
        return self.eliminar(f"contactos/{id_contacto}/")

    def actualizar_direccion(self, id_direccion: int, datos: dict):
        return self.actualizar(f"direcciones/{id_direccion}/", datos)

    def eliminar_direccion(self, id_direccion: int):
        return self.eliminar(f"direcciones/{id_direccion}/")

    def comunas(self):
        return self.obtener("comunas/")

    def anular(self, recurso: str, id_documento: int, motivo: str):
        """recurso: solicitudes, cotizaciones u ordenes-compra (RF-COM-15)."""
        return self.accion(f"{recurso}/{id_documento}/anular/", {"motivo": motivo})

    def cotizacion_pdf(self, id_cotizacion: int) -> bytes:
        return self.descargar(f"cotizaciones/{id_cotizacion}/pdf/")

    def tablero(self, desde: str, hasta: str):
        return self.obtener("reportes/tablero/", {"desde": desde, "hasta": hasta})

    def reporte(self, tipo: str, desde: str, hasta: str, formato: str = "json"):
        params = {"desde": desde, "hasta": hasta, "formato": formato}
        if formato == "json":
            return self.obtener(f"reportes/{tipo}/", params)
        return self.descargar(f"reportes/{tipo}/", params)

    def solicitudes(self, params=None):
        return self.obtener("solicitudes/", params)

    def asignar_solicitud(self, id_solicitud: int):
        return self.accion(f"solicitudes/{id_solicitud}/asignar/")

    def costeo_solicitud(self, id_solicitud: int, margen=None):
        params = {"margen": margen} if margen is not None else None
        return self.obtener(f"solicitudes/{id_solicitud}/costeo/", params)

    def cotizar_solicitud(self, id_solicitud: int, datos: dict):
        return self.accion(f"solicitudes/{id_solicitud}/cotizar/", datos)

    def cotizaciones(self, params=None):
        return self.obtener("cotizaciones/", params)

    def devolver_cotizacion(self, id_cotizacion: int, motivo: str):
        return self.accion(f"cotizaciones/{id_cotizacion}/devolver/", {"motivo": motivo})

    def emitir_cotizacion(self, id_cotizacion: int):
        return self.accion(f"cotizaciones/{id_cotizacion}/emitir/")

    def solicitar_aprobacion(self, id_cotizacion: int):
        return self.accion(f"cotizaciones/{id_cotizacion}/solicitar_aprobacion/")

    def enviar_cotizacion(self, id_cotizacion: int):
        return self.accion(f"cotizaciones/{id_cotizacion}/enviar_correo/")

    def generar_orden_compra(self, id_cotizacion: int):
        return self.accion(f"cotizaciones/{id_cotizacion}/generar_orden_compra/")

    def ordenes_compra(self, params=None):
        return self.obtener("ordenes-compra/", params)

    def confirmar_orden_compra(self, id_orden: int):
        return self.accion(f"ordenes-compra/{id_orden}/confirmar/")

    def generar_ordenes_trabajo(self, id_orden_compra: int):
        return self.accion(f"ordenes-compra/{id_orden_compra}/generar_ordenes_trabajo/")

    # -- Produccion -------------------------------------------------------
    def ordenes_trabajo(self, params=None):
        return self.obtener("ordenes-trabajo/", params)

    def orden_trabajo(self, id_ot: int):
        return self.obtener(f"ordenes-trabajo/{id_ot}/")

    def iniciar_ot(self, id_ot: int):
        return self.accion(f"ordenes-trabajo/{id_ot}/iniciar/")

    def enviar_ot_a_calidad(self, id_ot: int):
        return self.accion(f"ordenes-trabajo/{id_ot}/enviar_calidad/")

    def cerrar_ot(self, id_ot: int, justificacion: str = ""):
        return self.accion(f"ordenes-trabajo/{id_ot}/cerrar/",
                           {"justificacion": justificacion})

    def tareas(self, params=None):
        return self.obtener("tareas/", params)

    def asignar_tarea(self, id_tarea: int, id_empleado: int):
        return self.accion(f"tareas/{id_tarea}/asignar/", {"empleado": id_empleado})

    def registrar_horas(self, id_tarea: int, horas, empleado=None, fecha=None):
        datos = {"horas": str(horas)}
        if empleado:
            datos["empleado"] = empleado
        if fecha:
            datos["fecha"] = fecha
        return self.accion(f"tareas/{id_tarea}/registrar_horas/", datos)

    def registrar_consumo(self, id_tarea: int, material: int, bodega: int, cantidad,
                          empleado=None):
        datos = {"material": material, "bodega": bodega, "cantidad": str(cantidad)}
        if empleado:
            datos["empleado"] = empleado
        return self.accion(f"tareas/{id_tarea}/registrar_consumo/", datos)

    def anular_horas(self, id_tarea: int, id_registro: int, motivo: str):
        return self.accion(f"tareas/{id_tarea}/anular_horas/",
                           {"registro": id_registro, "motivo": motivo})

    def terminar_tarea(self, id_tarea: int):
        return self.accion(f"tareas/{id_tarea}/terminar/")

    def empleados(self):
        return self.obtener("empleados/")

    # -- Calidad ---------------------------------------------------------------
    def protocolos(self, params=None):
        return self.obtener("protocolos/", params)

    def crear_protocolo(self, datos: dict):
        return self.crear("protocolos/", datos)

    def actualizar_protocolo(self, id_protocolo: int, datos: dict):
        return self._peticion("PUT", f"protocolos/{id_protocolo}/", json=datos)

    def controles_calidad(self, params=None):
        return self.obtener("controles-calidad/", params)

    def iniciar_control(self, id_ot: int, id_protocolo: int):
        return self.crear("controles-calidad/", {"orden_trabajo": id_ot,
                                                 "protocolo": id_protocolo})

    def registrar_resultado(self, id_control: int, datos: dict):
        return self.accion(f"controles-calidad/{id_control}/registrar_resultado/", datos)

    def aprobar_control(self, id_control: int):
        return self.accion(f"controles-calidad/{id_control}/aprobar/")

    def no_conformidades(self, params=None):
        return self.obtener("no-conformidades/", params)

    def cerrar_no_conformidad(self, id_nc: int, accion: str):
        return self.accion(f"no-conformidades/{id_nc}/cerrar/",
                           {"accion_correctiva": accion})

    # -- Auditoria ----------------------------------------------------------
    def auditoria(self, params=None):
        return self.obtener("auditoria/", params)

    def entidades_auditadas(self):
        return self.obtener("auditoria/entidades/")

    def matriz_rol(self, id_rol: int):
        return self.obtener(f"roles/{id_rol}/matriz/")

    def cambiar_permiso_rol(self, id_rol: int, codigo: str, otorgar: bool):
        return self.accion(f"roles/{id_rol}/permiso/", {"codigo": codigo, "otorgar": otorgar})

    def avisos(self):
        respuesta = self.obtener("avisos/")
        return respuesta.get("results", respuesta)

    def crear_aviso(self, datos: dict):
        return self.crear("avisos/", datos)

    def actualizar_aviso(self, id_aviso: int, datos: dict):
        return self.actualizar(f"avisos/{id_aviso}/", datos)

    def devolucion(self, id_material: int, datos: dict):
        return self.accion(f"materiales/{id_material}/devolucion/", datos)

    def crear_bodega(self, datos: dict):
        return self.crear("bodegas/", datos)

    def todas_las_bodegas(self):
        return self.obtener("bodegas/", {"todas": 1})

    def actualizar_bodega(self, id_bodega: int, datos: dict):
        return self.actualizar(f"bodegas/{id_bodega}/", datos)

    def estado_bodega(self, id_bodega: int, activar: bool):
        return self.accion(f"bodegas/{id_bodega}/{'reactivar' if activar else 'desactivar'}/")

    # -- Usuarios y roles --------------------------------------------------
    def usuarios(self):
        return self.obtener("usuarios/")

    def roles_disponibles(self):
        return self.obtener("roles/")

    def crear_usuario(self, datos: dict):
        return self.crear("usuarios/", datos)

    def actualizar_usuario(self, id_usuario: int, datos: dict):
        return self.actualizar(f"usuarios/{id_usuario}/", datos)

    def suspender_usuario(self, id_usuario: int):
        return self.accion(f"usuarios/{id_usuario}/suspender/")

    def reactivar_usuario(self, id_usuario: int):
        return self.accion(f"usuarios/{id_usuario}/reactivar/")

    def restablecer_clave(self, id_usuario: int):
        return self.accion(f"usuarios/{id_usuario}/restablecer_clave/")

    def materiales(self):
        return self.obtener("materiales/")

    def bodegas(self):
        return self.obtener("bodegas/")

    # -- Inventario ----------------------------------------------------------
    def materiales_bajo_minimo(self):
        return self.obtener("materiales/", {"bajo_minimo": 1})

    def crear_material(self, datos: dict):
        return self.crear("materiales/", datos)

    def actualizar_material(self, id_material: int, datos: dict):
        return self.actualizar(f"materiales/{id_material}/", datos)

    def recepcionar(self, id_material: int, datos: dict):
        return self.accion(f"materiales/{id_material}/recepcion/", datos)

    def ajustar_stock(self, id_material: int, datos: dict):
        return self.accion(f"materiales/{id_material}/ajuste/", datos)

    def kardex(self, id_material: int, id_bodega=None, desde=None, hasta=None):
        params = {"bodega": id_bodega, "desde": desde, "hasta": hasta}
        return self.obtener(f"materiales/{id_material}/kardex/",
                            {k: v for k, v in params.items() if v})

    def categorias_material(self):
        return self.obtener("categorias-material/")

    def crear_categoria_material(self, nombre: str):
        return self.crear("categorias-material/", {"nombre": nombre})

    def proveedores(self):
        return self.obtener("proveedores/")

    def crear_proveedor(self, datos: dict):
        return self.crear("proveedores/", datos)

    def actualizar_proveedor(self, id_proveedor: int, datos: dict):
        return self.actualizar(f"proveedores/{id_proveedor}/", datos)

    def parametros(self, ambito: str | None = None):
        params = {"ambito": ambito} if ambito else None
        return self.obtener("parametros/", params)

    def alternar_parametro(self, clave: str):
        return self.accion(f"parametros/{clave}/alternar/")

    def actualizar_parametro(self, clave: str, valor: str):
        return self.actualizar(f"parametros/{clave}/", {"valor": valor})

    def log_integraciones(self, params=None):
        return self.obtener("log-integraciones/", params)
