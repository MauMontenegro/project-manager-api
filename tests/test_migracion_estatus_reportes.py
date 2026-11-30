"""0054: las gráficas guardadas que filtran proyectos por estatus usan los nombres nuevos."""
import importlib.util
from pathlib import Path

_ruta = Path(__file__).parent.parent / "alembic/versions/0054_estatus_en_reportes.py"
_spec = importlib.util.spec_from_file_location("m0054", _ruta)
m0054 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m0054)


def _widget(fuente, estados):
    return {"id": "w", "consulta": {"fuente": fuente, "filtros": {"estado": estados, "departamento": ["Procesos"]}}}


def test_renombra_estatus_en_widgets_de_proyectos():
    nuevos = m0054.renombrar_widgets([_widget("proyectos", ["Activo", "Completado", "Pausado"])], m0054.CAMBIOS)
    assert nuevos[0]["consulta"]["filtros"] == {"estado": ["En curso", "Finalizado", "Pausado"], "departamento": ["Procesos"]}


def test_no_toca_el_estado_de_otras_fuentes():
    original = [_widget("tareas", ["Activo"])]
    assert m0054.renombrar_widgets(original, m0054.CAMBIOS) == original


def test_widgets_sin_filtro_de_estado_quedan_igual():
    original = [{"id": "w", "consulta": {"fuente": "proyectos", "filtros": {}}}]
    assert m0054.renombrar_widgets(original, m0054.CAMBIOS) == original
