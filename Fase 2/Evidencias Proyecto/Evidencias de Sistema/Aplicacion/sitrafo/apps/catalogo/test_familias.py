"""
Valores de lista restringidos por familia (observacion de la comision en la
presentacion final): un transformador monofasico no puede quedar con un grupo
de conexion trifasico como Dyn11, ni en el modelo del catalogo ni en la
solicitud del cliente (web o API).
"""
import importlib

import pytest
from django.apps import apps as registro
from django.core.management import call_command
from django.urls import reverse
from rest_framework.test import APIClient

from apps.catalogo.models import (
    FamiliaProducto,
    ModeloParametro,
    ModeloProducto,
    ParametroTecnico,
    ValorParametro,
)
from apps.clientes.models import Cliente
from apps.comercial.models import EstadoDocumento, SolicitudPresupuesto
from apps.seguridad import matriz
from apps.seguridad.models import Rol, Usuario, UsuarioRol


@pytest.fixture
def grupos(db):
    call_command("cargar_roles", verbosity=0)
    trifasica = FamiliaProducto.objects.create(nombre="Distribucion trifasicos")
    monofasica = FamiliaProducto.objects.create(nombre="Distribucion monofasicos")
    grupo = ParametroTecnico.objects.create(codigo="grupo_conexion", nombre="Grupo de conexion",
                                            unidad="", tipo_dato="lista", obligatorio=False)
    valores = {}
    for i, (codigo, familia) in enumerate([("Dyn11", trifasica), ("Yzn11", trifasica),
                                           ("Ii0", monofasica)]):
        valores[codigo] = ValorParametro.objects.create(parametro=grupo, valor=codigo, orden=i)
        valores[codigo].familias.add(familia)
    mono = ModeloProducto.objects.create(familia=monofasica, codigo="TM-025",
                                         nombre="Monofasico 25 kVA", publicado=True)
    tri = ModeloProducto.objects.create(familia=trifasica, codigo="TD-100",
                                        nombre="Trifasico 100 kVA", publicado=True)
    admin = Usuario.objects.create_user("administrador", "a@sitrafo.cl", "Clave123456",
                                        es_interno=True)
    UsuarioRol.objects.create(usuario=admin, rol=Rol.objects.get(nombre=matriz.ADMIN))
    api = APIClient()
    api.force_authenticate(admin)
    return {"tri": trifasica, "mono": monofasica, "grupo": grupo, "valores": valores,
            "modelo_mono": mono, "modelo_tri": tri, "api": api}


def _cliente_web(client, django_user_model):
    cliente = Cliente.objects.create(rut="76543210-3", razon_social="Electrica del Maipo SpA",
                                     tipo_persona="juridica")
    usuario = django_user_model.objects.create_user("maipo", "c@c.cl", "ClaveSegura2026",
                                                    cliente=cliente, es_interno=False)
    EstadoDocumento.objects.create(tipo_documento="solicitud", codigo="recibida",
                                   nombre="Recibida")
    client.force_login(usuario)
    return client


def _solicitud(grupos, modelo, grupo_conexion):
    return {"modelo": modelo.pk if modelo else "", "cantidad": 1,
            f"param_{grupos['grupo'].id_parametro}": grupo_conexion}


# -- Solicitud del cliente en la web -------------------------------------------
def test_monofasico_con_grupo_trifasico_se_rechaza(grupos, client, django_user_model):
    web = _cliente_web(client, django_user_model)

    respuesta = web.post(reverse("web:solicitar"),
                         _solicitud(grupos, grupos["modelo_mono"], "Dyn11"))

    html = respuesta.content.decode()
    assert respuesta.status_code == 200
    assert "Dyn11 no corresponde a la familia Distribucion monofasicos" in html
    assert "Valores validos: Ii0" in html
    assert not SolicitudPresupuesto.objects.exists()


def test_cada_familia_acepta_sus_propios_grupos(grupos, client, django_user_model):
    web = _cliente_web(client, django_user_model)

    web.post(reverse("web:solicitar"), _solicitud(grupos, grupos["modelo_mono"], "Ii0"))
    web.post(reverse("web:solicitar"), _solicitud(grupos, grupos["modelo_tri"], "Dyn11"))
    respuesta = web.post(reverse("web:solicitar"),
                         _solicitud(grupos, grupos["modelo_tri"], "Ii0"))

    assert SolicitudPresupuesto.objects.count() == 2
    assert "Ii0 no corresponde a la familia Distribucion trifasicos" in \
        respuesta.content.decode()


def test_sin_modelo_de_referencia_no_hay_familia_que_contradecir(grupos, client,
                                                                django_user_model):
    web = _cliente_web(client, django_user_model)
    web.post(reverse("web:solicitar"), _solicitud(grupos, None, "Dyn11"))
    assert SolicitudPresupuesto.objects.count() == 1


def test_la_pagina_entrega_las_familias_para_filtrar_la_lista(grupos, client,
                                                             django_user_model):
    web = _cliente_web(client, django_user_model)
    html = web.get(reverse("web:solicitar")).content.decode()
    assert 'id="familias-por-valor"' in html
    assert "js/solicitud.js" in html
    assert f'"Dyn11": [{grupos["tri"].pk}]' in html


def test_valor_sin_familias_sirve_para_todas(grupos, client, django_user_model):
    grupos["valores"]["Dyn11"].familias.clear()
    web = _cliente_web(client, django_user_model)
    web.post(reverse("web:solicitar"), _solicitud(grupos, grupos["modelo_mono"], "Dyn11"))
    assert SolicitudPresupuesto.objects.count() == 1


# -- Solicitud por la API (mismo control que la web) ---------------------------
def test_la_api_de_solicitudes_aplica_la_misma_regla(grupos, django_user_model):
    cliente = Cliente.objects.create(rut="76543210-3", razon_social="Electrica del Maipo SpA",
                                     tipo_persona="juridica")
    cuenta = django_user_model.objects.create_user("maipo", "c@c.cl", "ClaveSegura2026",
                                                   cliente=cliente)
    EstadoDocumento.objects.create(tipo_documento="solicitud", codigo="recibida",
                                   nombre="Recibida")
    api = APIClient()
    api.force_authenticate(cuenta)
    respuesta = api.post("/api/v1/solicitudes/", {
        "modelo": grupos["modelo_mono"].pk, "cantidad": 1,
        "especificaciones": [{"parametro": grupos["grupo"].pk, "valor": "Dyn11"}],
    }, format="json")
    assert respuesta.status_code == 400
    assert "Dyn11 no corresponde" in str(respuesta.data)


# -- Catalogo: valor por defecto del modelo ------------------------------------
def _modelo_api(grupos, familia, grupo_conexion):
    return grupos["api"].post("/api/v1/modelos/", {
        "familia": familia.pk, "codigo": "TM-050", "nombre": "Monofasico 50 kVA",
        "parametros": [{"parametro": grupos["grupo"].pk, "valor_defecto": grupo_conexion}],
    }, format="json")


def test_el_modelo_no_acepta_un_grupo_de_otra_familia(grupos):
    respuesta = _modelo_api(grupos, grupos["mono"], "Dyn11")
    assert respuesta.status_code == 409
    assert "Dyn11 no corresponde" in str(respuesta.data)

    assert _modelo_api(grupos, grupos["mono"], "Ii0").status_code == 201


def test_cambiar_de_familia_un_modelo_revisa_sus_valores(grupos):
    ModeloParametro.objects.create(modelo=grupos["modelo_tri"], parametro=grupos["grupo"],
                                   valor_defecto="Dyn11")
    respuesta = grupos["api"].patch(f"/api/v1/modelos/{grupos['modelo_tri'].pk}/",
                                    {"familia": grupos["mono"].pk}, format="json")
    assert respuesta.status_code == 409
    grupos["modelo_tri"].refresh_from_db()
    assert grupos["modelo_tri"].familia == grupos["tri"]


# -- Administracion de las familias de cada valor -----------------------------
def test_el_administrador_asigna_familias_a_un_valor(grupos):
    dyn5 = ValorParametro.objects.create(parametro=grupos["grupo"], valor="Dyn5", orden=9)
    url = f"/api/v1/parametros-tecnicos/{grupos['grupo'].pk}/familias_valor/"

    respuesta = grupos["api"].post(url, {"id_valor": dyn5.pk, "familias": [grupos["tri"].pk]},
                                   format="json")

    assert respuesta.status_code == 200, respuesta.data
    assert list(dyn5.familias.all()) == [grupos["tri"]]
    datos = next(v for v in respuesta.data["valores"] if v["valor"] == "Dyn5")
    assert datos["familias"] == [grupos["tri"].pk]


def test_no_se_restringe_un_valor_que_usa_un_modelo_de_otra_familia(grupos):
    yzn = grupos["valores"]["Yzn11"]
    yzn.familias.clear()
    ModeloParametro.objects.create(modelo=grupos["modelo_mono"], parametro=grupos["grupo"],
                                   valor_defecto="Yzn11")
    url = f"/api/v1/parametros-tecnicos/{grupos['grupo'].pk}/familias_valor/"

    respuesta = grupos["api"].post(url, {"id_valor": yzn.pk, "familias": [grupos["tri"].pk]},
                                   format="json")

    assert respuesta.status_code == 409
    assert "TM-025" in respuesta.data["detalle"]
    assert not yzn.familias.exists()


# -- Migracion de los datos existentes ----------------------------------------
def test_la_migracion_ordena_los_grupos_existentes(db):
    trifasica = FamiliaProducto.objects.create(nombre="Distribucion trifasicos")
    monofasica = FamiliaProducto.objects.create(nombre="Distribucion monofasicos")
    grupo = ParametroTecnico.objects.create(codigo="grupo_conexion", nombre="Grupo de conexion",
                                            unidad="", tipo_dato="lista")
    for i, codigo in enumerate(["Dyn11", "Dyn5", "Yzn11"]):
        ValorParametro.objects.create(parametro=grupo, valor=codigo, orden=i)
    mono = ModeloProducto.objects.create(familia=monofasica, codigo="TM-025", nombre="Mono")
    ModeloParametro.objects.create(modelo=mono, parametro=grupo, valor_defecto="Yzn11")

    migracion = importlib.import_module("apps.catalogo.migrations.0004_familias_por_valor")
    migracion.asignar_familias(registro, None)

    assert list(grupo.valores.get(valor="Dyn11").familias.all()) == [trifasica]
    assert list(grupo.valores.get(valor="Ii0").familias.all()) == [monofasica]
    assert grupo.valores.filter(valor="Ii6").exists()
    assert ModeloParametro.objects.get(modelo=mono).valor_defecto == "Ii0"
