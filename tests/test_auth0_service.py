"""Cómo se reconoce a quien entra con Auth0: por correo o número de empleado, nunca por nombre ni RFC."""
import pytest

from app.models.enums import TipoRecurso
from app.models.organizacion import Usuario
from app.services.auth0_service import elegible, identificadores, normalizar_numero


def test_correo_en_minusculas():
    i = identificadores({"email": "Mauro@Petroil.com.mx", "email_verified": True})
    assert i.correo == "mauro@petroil.com.mx"
    assert i.numero is None


def test_email_con_numero_de_empleado():
    i = identificadores({"email": "1001234"}, por_numero=True)
    assert i.numero == "1234"
    assert i.correo is None
    assert i.mostrado == "1001234"


def test_correo_y_username():
    i = identificadores({"email": "x@petroil.com.mx", "email_verified": True, "username": "1000123"}, por_numero=True)
    assert i.correo == "x@petroil.com.mx"
    assert i.numero == "123"


def test_correo_sin_verificar_si_liga():
    # En petroil-employees (sin registro) el correo lo pone Petroil al crear la cuenta; nadie lo verifica por enlace.
    i = identificadores({"email": "Mauro@Petroil.com.mx", "email_verified": False})
    assert i.correo == "mauro@petroil.com.mx"


def test_numero_no_liga_si_no_esta_habilitado():
    assert identificadores({"username": "1001234"}).numero is None


def test_rfc_no_se_usa():
    i = identificadores({"nickname": "MOMA800101XXX"})
    assert i.correo is None
    assert i.numero is None


@pytest.mark.parametrize(("valor", "esperado"), [("1001234", "1234"), ("1000123", "123"), (" 0123 ", "123"), ("1234", "1234")])
def test_normalizar_numero(valor, esperado):
    assert normalizar_numero(valor) == esperado


def _persona(**cambios) -> Usuario:
    datos = {"activo": True, "tipo_recurso": TipoRecurso.INTERNO.value, "id_auth0": None, **cambios}
    return Usuario(**datos)


def test_elegible_persona_activa_sin_cuenta():
    assert elegible(_persona())


def test_no_elegible_si_ya_tiene_otra_cuenta():
    assert not elegible(_persona(id_auth0="auth0|otra"))


def test_no_elegible_si_esta_inactiva():
    assert not elegible(_persona(activo=False))


def test_no_elegible_si_es_activo():
    assert not elegible(_persona(tipo_recurso=TipoRecurso.ACTIVO.value))
