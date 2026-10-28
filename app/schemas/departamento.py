from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.ciclo_vida import MAX_ETAPAS
from app.models.enums import AmbitoPlantilla, DepartamentoProyecto, EstadoProyecto


class PlantillaEtapaIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    descripcion: str | None = None
    estados_permitidos: list[EstadoProyecto] = Field(
        default_factory=list,
        description="Opcionales: En Revisión, Pausado, Cancelado. Activo siempre se permite, "
        "Sin Iniciar se agrega a la primera etapa y Completado a la última.",
    )

    @field_validator("nombre")
    @classmethod
    def recortar(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("El nombre no puede estar vacío")
        return v


class PlantillaEtapasIn(BaseModel):
    """Lista completa y ordenada: reemplaza las etapas del departamento."""

    etapas: list[PlantillaEtapaIn] = Field(min_length=1, max_length=MAX_ETAPAS)

    @model_validator(mode="after")
    def nombres_unicos(self) -> "PlantillaEtapasIn":
        nombres = [e.nombre.lower() for e in self.etapas]
        if len(nombres) != len(set(nombres)):
            raise ValueError("Hay etapas con el mismo nombre")
        return self


class PlantillaProyectoIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    descripcion: str | None = None
    etapas: list[PlantillaEtapaIn] | None = Field(
        default=None, min_length=1, max_length=MAX_ETAPAS, description="Sin etapas, se copian las de `copiar_de` (o las de la base)"
    )
    copiar_de: int | None = Field(default=None, description="Plantilla del mismo departamento de la que se copian las etapas")

    @model_validator(mode="after")
    def nombres_unicos(self) -> "PlantillaProyectoIn":
        nombres = [e.nombre.lower() for e in self.etapas or []]
        if len(nombres) != len(set(nombres)):
            raise ValueError("Hay etapas con el mismo nombre")
        return self


class PlantillaProyectoUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=100)
    descripcion: str | None = None
    etapas: list[PlantillaEtapaIn] | None = Field(default=None, min_length=1, max_length=MAX_ETAPAS, description="Reemplaza la lista")

    @model_validator(mode="after")
    def nombres_unicos(self) -> "PlantillaProyectoUpdate":
        nombres = [e.nombre.lower() for e in self.etapas or []]
        if len(nombres) != len(set(nombres)):
            raise ValueError("Hay etapas con el mismo nombre")
        return self


class PlantillaEtapaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    departamento: AmbitoPlantilla
    orden: int
    nombre: str
    descripcion: str | None
    estados_permitidos: list[EstadoProyecto]


class PlantillaProyectoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_plantilla_proyecto: int
    departamento: AmbitoPlantilla
    nombre: str
    descripcion: str | None
    es_base: bool
    etapas: list[PlantillaEtapaRead]
    proyectos: int = Field(default=0, description="Proyectos creados con ella")


class EtiquetaIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=60)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$", description="Hexadecimal, p. ej. #2563eb")

    @field_validator("nombre")
    @classmethod
    def recortar(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("El nombre no puede estar vacío")
        return v


class EtiquetaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_etiqueta: int
    departamento: DepartamentoProyecto
    nombre: str
    color: str
